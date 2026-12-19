"""
Outbound target policy for the eLabFTW proxies.

The connect-to-any-server proxy (/api/proxy/*) opens connections from the
app host to whatever server URL a user put in a profile. This module decides
which targets that may be, in one of two modes chosen by PROXY_ALLOWED_HOSTS:

* Allowlist empty (default): any *public* eLabFTW server may be used. A target
  is refused when its hostname resolves to a loopback, link-local, private,
  reserved or multicast address, so a registered user cannot make the backend
  reach services on the app host's own network (SSRF). To keep a DNS answer
  from changing between the check and the connection (DNS rebinding), the
  request is sent to the address that was checked, while the hostname is kept
  for TLS (SNI and certificate verification). This also holds when an
  outbound proxy is configured through HTTP(S)_PROXY / ALL_PROXY: the proxy
  is asked for the checked address, not for the name, so it cannot be
  redirected by a changing DNS answer either. (NO_PROXY is matched by httpx
  against the pinned address, so a hostname entry in NO_PROXY no longer
  exempts that server from the proxy; list the address instead.)
* Allowlist set: a target must match one entry exactly (scheme, host and
  port). Entries are trusted as given, so a server on a private network is
  fine here; this is the mode for an eLabFTW server on the LAN.

The operator-configured fixed target (ELABFTW_URL) is always allowed. No
request is made from this module; it only inspects URLs and resolves names.
"""

from __future__ import annotations

import asyncio
import contextvars
import ipaddress
import logging
import re
import socket
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from threading import Lock
from typing import Dict, Iterable, List, Optional, Set
from urllib.parse import urlsplit, urlunsplit

from request_limits import SlotGate

logger = logging.getLogger(__name__)

# Seconds to wait for name resolution before refusing the target.
RESOLVE_TIMEOUT = 10.0
RESOLVE_THREADS = 16
RESOLVE_PER_USER = 2
resolve_user = contextvars.ContextVar("resolve_user", default=None)
_resolve_gate = SlotGate(total=RESOLVE_THREADS, per_user=RESOLVE_PER_USER, max_waiting=None)
_resolve_executor = None
_resolve_executor_lock = Lock()

# IPv6 prefixes that carry an IPv4 address in their low 32 bits. The embedded
# address is checked with the IPv4 rules, so ::ffff:10.0.0.5 or 64:ff9b::7f00:1
# cannot be used to reach a private host through an IPv6 literal.
_EMBEDDED_IPV4_PREFIXES = (
    ipaddress.ip_network("::/96"),            # IPv4-compatible (deprecated)
    ipaddress.ip_network("::ffff:0:0/96"),    # IPv4-mapped
    ipaddress.ip_network("::ffff:0:0:0/96"),  # SIIT (RFC 2765)
    ipaddress.ip_network("64:ff9b::/96"),     # NAT64 well-known prefix
    ipaddress.ip_network("64:ff9b:1::/48"),   # NAT64 local-use prefix
)


class TargetRefused(Exception):
    """The target is outside this deployment's outbound policy.

    str(exc) is a user-facing reason that names nothing about the network
    beyond the address class of the refused target.
    """


@dataclass
class ResolvedTarget:
    """What to send for an accepted target: the URL to request and, for a
    pinned connection, the Host header and TLS extension that keep the
    hostname while the connection goes to the checked address."""

    url: str
    headers: Dict[str, str] = field(default_factory=dict)
    extensions: Dict[str, str] = field(default_factory=dict)
    pinned_address: Optional[str] = None


def origin_of(url: str) -> str:
    """Normalise a URL to scheme://host[:port] (lower-case, default port folded)."""
    u = urlsplit(url)
    scheme = (u.scheme or "https").lower()
    host = (u.hostname or "").lower()
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    try:
        port = u.port
    except ValueError:
        port = None
    if port is None or (scheme == "https" and port == 443) or (scheme == "http" and port == 80):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def parse_allowlist(raw: str) -> Set[str]:
    """
    Parse PROXY_ALLOWED_HOSTS into a set of origins.

    Entries are comma-separated `[scheme://]host[:port]`; an entry without a
    scheme means https, and a missing port means the scheme's default. Each
    entry pins scheme, host and port, so `elab.example.org` allows exactly
    https://elab.example.org:443 and `http://10.0.0.5:8080` exactly that.
    Raises ValueError for an entry that is not of this shape.
    """
    origins: Set[str] = set()
    for entry in (raw or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        if "://" not in entry:
            entry = "https://" + entry
        u = urlsplit(entry)
        if u.scheme.lower() not in ("http", "https") or not u.hostname:
            raise ValueError(f"PROXY_ALLOWED_HOSTS entry {entry!r} is not of the form [scheme://]host[:port]")
        try:
            u.port
        except ValueError:
            raise ValueError(f"PROXY_ALLOWED_HOSTS entry {entry!r} has an invalid port")
        origins.add(origin_of(entry))
    return origins


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> Optional[ipaddress.IPv4Address]:
    """The IPv4 address carried inside a transition-mechanism IPv6 address, if any."""
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip.teredo is not None:
        return ip.teredo[1]  # (server, client): the client is the real endpoint
    for net in _EMBEDDED_IPV4_PREFIXES:
        if ip in net:
            return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def is_public_address(address: str) -> bool:
    """
    True only for an address on the public Internet.

    Refuses loopback, link-local, private (RFC 1918 / ULA), site-local,
    reserved, multicast and unspecified addresses, anything the standard
    library does not consider global, and IPv6 addresses that embed such an
    IPv4 address. Unparsable input is not public.
    """
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])  # drop an IPv6 scope id
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.is_site_local:
            return False
        inner = _embedded_ipv4(ip)
        if inner is not None and not is_public_address(str(inner)):
            return False
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return False
    return True


def resolve_gate_counts():
    return _resolve_gate.counts()


def _get_resolve_executor():
    global _resolve_executor
    with _resolve_executor_lock:
        if _resolve_executor is None:
            _resolve_executor = ThreadPoolExecutor(
                max_workers=RESOLVE_THREADS, thread_name_prefix="resolve"
            )
        return _resolve_executor


async def _resolve_with_slot(host: str, port: int):
    token = await _resolve_gate.acquire(resolve_user.get())
    try:
        work = _get_resolve_executor().submit(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
    except BaseException:
        token.release()
        raise

    # A running resolver keeps its slot after the request times out or cancels.
    work.add_done_callback(lambda _: token.release())
    try:
        return await asyncio.wrap_future(work)
    except asyncio.CancelledError:
        work.cancel()
        raise


async def resolve_addresses(host: str, port: int) -> List[str]:
    """
    All addresses `host` resolves to, in resolver order, without duplicates.

    Raises TargetRefused when the name does not resolve (or not in time).
    Module-level so tests can replace it with a fake resolver.
    """
    try:
        infos = await asyncio.wait_for(_resolve_with_slot(host, port), RESOLVE_TIMEOUT)
    except (socket.gaierror, UnicodeError) as e:
        raise TargetRefused(f"the host {host!r} could not be resolved") from e
    except asyncio.TimeoutError:
        raise TargetRefused(f"the host {host!r} could not be resolved in time")
    addresses: List[str] = []
    for _family, _type, _proto, _canon, sockaddr in infos:
        address = str(sockaddr[0])
        if address not in addresses:
            addresses.append(address)
    return addresses


def _literal_ip(host: str) -> Optional[str]:
    """
    `host` normalised when the whole of it is an IP literal (urlsplit strips
    the brackets); None for a name. A zone id (fe80::1%eth0) is part of the
    literal, and such an address is link-local, so it is refused downstream.
    Nothing is cut off here: a host that is not entirely an address is a name
    and goes through the hostname rules.
    """
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return None


# A hostname is letters, digits and hyphens in dot-separated labels (RFC 1123),
# checked on the IDNA-encoded form. Anything else ('%', '_', a bracket) is
# refused rather than passed on for the HTTP client and the resolver to
# interpret in their own ways.
_HOSTNAME_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\.?$"
)


def _ascii_hostname(host: str) -> str:
    """The IDNA-encoded hostname, or raise TargetRefused if it is not a valid name."""
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise TargetRefused("the target host is not a valid hostname")
    if not _HOSTNAME_RE.match(ascii_host):
        raise TargetRefused("the target host contains characters that are not allowed in a hostname")
    return ascii_host


def uses_env_proxy(scheme: str, host: str) -> bool:
    """
    Whether httpx (trust_env) would send a request for scheme://host through an
    outbound proxy from HTTP_PROXY / HTTPS_PROXY / ALL_PROXY, honouring NO_PROXY.
    Only the environment is consulted (no platform proxy settings), matching httpx.
    Informational: the connection is pinned to the checked address either way.
    """
    proxies = urllib.request.getproxies_environment()
    if not (proxies.get(scheme) or proxies.get("all")):
        return False
    return not urllib.request.proxy_bypass_environment(host, proxies)


def _pick_address(addresses: List[str]) -> str:
    """Prefer an IPv4 answer (reachable from most hosts); otherwise the first one."""
    for a in addresses:
        if ":" not in a:
            return a
    return addresses[0]


async def resolve_target(url: str, *, allowlist: str, implicit: Iterable[Optional[str]] = ()) -> ResolvedTarget:
    """
    Decide whether `url` may be reached and how to request it.

    `allowlist` is the raw PROXY_ALLOWED_HOSTS value; `implicit` holds URLs whose
    origins are always allowed (the operator's ELABFTW_URL). Returns the
    request to make, or raises TargetRefused with a user-facing reason.
    """
    u = urlsplit(url)
    scheme = (u.scheme or "").lower()
    host = (u.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        raise TargetRefused("the target must be an http(s) URL with a host")
    if u.username is not None or u.password is not None:
        raise TargetRefused("the target must not carry credentials")
    try:
        port = u.port
    except ValueError:
        raise TargetRefused("the target has an invalid port")
    # Either the whole host is an IP literal, or it is a valid hostname; the
    # ASCII form is what gets resolved and sent in the Host header.
    literal = _literal_ip(host)
    ascii_host = host if literal is not None else _ascii_hostname(host)

    origin = origin_of(url)
    trusted = {origin_of(x) for x in implicit if x}
    try:
        allowed = parse_allowlist(allowlist)
    except ValueError as e:
        # Startup validation makes this unreachable in a running app; should a
        # bad value get in anyway, fail closed rather than open.
        logger.error(str(e))
        raise TargetRefused("PROXY_ALLOWED_HOSTS is misconfigured; ask the operator")
    if origin in trusted or origin in allowed:
        return ResolvedTarget(url=url)
    if allowed:
        raise TargetRefused(
            "the target is not in PROXY_ALLOWED_HOSTS (scheme, host and port must match an entry)"
        )

    # Default mode: public servers only, checked on the resolved addresses.
    if literal is not None:
        addresses = [literal]
    else:
        addresses = await resolve_addresses(ascii_host, port or (443 if scheme == "https" else 80))
    refused = [a for a in addresses if not is_public_address(a)]
    if refused or not addresses:
        raise TargetRefused(
            f"the target {origin} is on a private or local network; this deployment "
            "proxies only public eLabFTW servers unless PROXY_ALLOWED_HOSTS lists it"
        )
    if literal is not None:
        # An IP literal is exactly what the client will connect to: nothing to pin.
        return ResolvedTarget(url=url)

    # Pin the connection to the checked address; keep the name for Host and TLS.
    pinned = _pick_address(addresses)
    netloc = (f"[{pinned}]" if ":" in pinned else pinned) + (f":{port}" if port else "")
    return ResolvedTarget(
        url=urlunsplit((u.scheme, netloc, u.path, u.query, "")),
        headers={"Host": ascii_host + (f":{port}" if port else "")},
        extensions={"sni_hostname": ascii_host} if scheme == "https" else {},
        pinned_address=pinned,
    )
