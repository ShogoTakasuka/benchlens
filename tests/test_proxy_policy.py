"""Unit tests for proxy_policy: address classification, allowlist parsing, pinning.

Pure functions plus resolve_target with a stubbed resolver; nothing here
touches the network or the app.
"""

import asyncio

import pytest

import proxy_policy
from proxy_policy import (
    ResolvedTarget,
    TargetRefused,
    is_public_address,
    origin_of,
    parse_allowlist,
    resolve_target,
)


# --- Address classification ---

@pytest.mark.parametrize("address", [
    "93.184.216.10", "8.8.8.8", "2001:4860:4860::8888", "2606:4700::1111",
])
def test_public_addresses(address):
    assert is_public_address(address)


@pytest.mark.parametrize("address", [
    "127.0.0.1", "127.8.8.8",            # loopback
    "10.0.0.5", "172.16.5.5", "192.168.1.10",  # RFC 1918
    "169.254.169.254",                   # link-local (cloud metadata)
    "0.0.0.0", "255.255.255.255", "224.0.0.1", "240.0.0.1",
    "::1", "::", "fe80::1", "fd00::1", "fc00::1", "fec0::1", "ff02::1",
    "::ffff:10.0.0.5", "::ffff:127.0.0.1",  # IPv4-mapped
    "::a00:5",                           # IPv4-compatible 10.0.0.5
    "64:ff9b::7f00:1",                   # NAT64 well-known prefix -> 127.0.0.1
    "64:ff9b:1::a00:5",                  # NAT64 local-use prefix -> 10.0.0.5
    "2002:0a00:0005::1",                 # 6to4 -> 10.0.0.5
    "2001:0:0:0:0:0:f5ff:fffa",          # Teredo client 10.0.0.5 (obfuscated)
    "2001:db8::1",                       # documentation range, not global
    "fe80::1%en0",                       # scope id is ignored, still link-local
    "not-an-address",
])
def test_non_public_addresses(address):
    assert not is_public_address(address)


# --- Origins and the allowlist ---

def test_origin_of_folds_default_ports_and_case():
    assert origin_of("HTTPS://Demo.Elabftw.net:443/api/v2") == "https://demo.elabftw.net"
    assert origin_of("http://elab.lab.lan:80/") == "http://elab.lab.lan"
    assert origin_of("http://elab.lab.lan:8080") == "http://elab.lab.lan:8080"
    assert origin_of("http://[::1]:8081/x") == "http://[::1]:8081"


def test_parse_allowlist_pins_scheme_host_and_port():
    assert parse_allowlist("") == set()
    assert parse_allowlist("elab.example.org") == {"https://elab.example.org"}
    assert parse_allowlist(" elab.example.org:8443 , http://10.0.0.5:8080,http://lan.local ") == {
        "https://elab.example.org:8443", "http://10.0.0.5:8080", "http://lan.local",
    }


@pytest.mark.parametrize("raw", ["ftp://x", "://", "elab.example.org:notaport", "https://"])
def test_parse_allowlist_rejects_malformed_entries(raw):
    with pytest.raises(ValueError):
        parse_allowlist(raw)


# --- resolve_target ---

def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def stub_resolver(monkeypatch):
    table = {"demo.elabftw.net": ["93.184.216.10", "2606:4700::10"], "internal.lab.lan": ["10.0.0.5"],
             "dual.example.org": ["93.184.216.80", "192.168.1.9"]}

    async def resolve(host, port):
        if host not in table:
            raise TargetRefused(f"the host {host!r} could not be resolved")
        return list(table[host])

    monkeypatch.setattr(proxy_policy, "resolve_addresses", resolve)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    return table


def test_default_mode_pins_public_target_to_checked_ipv4(stub_resolver):
    t = run(resolve_target("https://demo.elabftw.net/api/v2/experiments?limit=5", allowlist=""))
    assert t == ResolvedTarget(
        url="https://93.184.216.10/api/v2/experiments?limit=5",
        headers={"Host": "demo.elabftw.net"},
        extensions={"sni_hostname": "demo.elabftw.net"},
        pinned_address="93.184.216.10",
    )


def test_default_mode_keeps_explicit_port_in_pin_and_host_header(stub_resolver):
    t = run(resolve_target("http://demo.elabftw.net:8080/api/v2/info", allowlist=""))
    assert t.url == "http://93.184.216.10:8080/api/v2/info"
    assert t.headers == {"Host": "demo.elabftw.net:8080"}
    assert t.extensions == {}  # SNI only matters for TLS


@pytest.mark.parametrize("url", [
    "http://internal.lab.lan/api/v2/info",
    "https://dual.example.org/api/v2/info",     # any private answer refuses the whole name
    "http://10.0.0.5:8080/api/v2/info",
    "http://[::ffff:10.0.0.5]/api/v2/info",
    "http://169.254.169.254/latest/meta-data",
])
def test_default_mode_refuses_private_targets(stub_resolver, url):
    with pytest.raises(TargetRefused, match="private or local network"):
        run(resolve_target(url, allowlist=""))


def test_default_mode_refuses_unresolvable_names(stub_resolver):
    with pytest.raises(TargetRefused, match="could not be resolved"):
        run(resolve_target("https://nxdomain.example.org/api/v2/info", allowlist=""))


def test_public_ip_literal_is_used_as_is(stub_resolver):
    t = run(resolve_target("http://93.184.216.5:8080/api/v2/info", allowlist=""))
    assert t == ResolvedTarget(url="http://93.184.216.5:8080/api/v2/info")


def test_env_proxy_does_not_disable_pinning(stub_resolver, monkeypatch):
    """With an outbound proxy configured the connection is still pinned: the
    proxy is handed the checked address, so a rebinding name cannot steer it."""
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.lab.lan:3128")
    t = run(resolve_target("https://demo.elabftw.net/api/v2/info", allowlist=""))
    assert t.pinned_address == "93.184.216.10"
    assert t.url == "https://93.184.216.10/api/v2/info"
    assert t.headers == {"Host": "demo.elabftw.net"}
    with pytest.raises(TargetRefused):
        run(resolve_target("https://internal.lab.lan/api/v2/info", allowlist=""))


def test_allowlist_mode_matches_origin_exactly_and_trusts_private_entries(stub_resolver):
    allow = "demo.elabftw.net, http://10.0.0.5:8080"
    assert run(resolve_target("https://demo.elabftw.net:443/api/v2/info", allowlist=allow)).url.startswith("https://demo.elabftw.net")
    assert run(resolve_target("http://10.0.0.5:8080/api/v2/info", allowlist=allow)).pinned_address is None
    for url in ("http://demo.elabftw.net/api/v2/info",         # scheme differs
                "https://demo.elabftw.net:8443/api/v2/info",   # port differs
                "http://10.0.0.5:8081/api/v2/info",            # port differs
                "https://other.example.org/api/v2/info"):
        with pytest.raises(TargetRefused, match="PROXY_ALLOWED_HOSTS"):
            run(resolve_target(url, allowlist=allow))


def test_implicit_origin_is_always_allowed(stub_resolver):
    t = run(resolve_target("http://internal.lab.lan/api/v2/info", allowlist="", implicit=("http://internal.lab.lan",)))
    assert t == ResolvedTarget(url="http://internal.lab.lan/api/v2/info")
    t = run(resolve_target("http://internal.lab.lan/api/v2/info", allowlist="demo.elabftw.net", implicit=("http://internal.lab.lan",)))
    assert t.url == "http://internal.lab.lan/api/v2/info"


def test_malformed_allowlist_fails_closed(stub_resolver):
    with pytest.raises(TargetRefused, match="misconfigured"):
        run(resolve_target("https://demo.elabftw.net/api/v2/info", allowlist="ftp://x"))


@pytest.mark.parametrize("url", ["ftp://demo.elabftw.net/x", "https:///x", "https://demo.elabftw.net:99999/x"])
def test_unusable_urls_are_refused(stub_resolver, url):
    with pytest.raises(TargetRefused):
        run(resolve_target(url, allowlist=""))


# --- The host must be an IP literal in full, or a valid hostname ---

@pytest.mark.parametrize("url", [
    "https://8.8.8.8%25.attacker.example/api/v2/info",   # '%' never turns a name into a literal
    "https://demo.elabftw.net%00/api/v2/info",
    "https://my_host.example/api/v2/info",
    "https://-bad.example/api/v2/info",
])
def test_hosts_that_are_not_valid_names_are_refused(stub_resolver, url):
    with pytest.raises(TargetRefused, match="hostname"):
        run(resolve_target(url, allowlist=""))


def test_zone_id_literal_is_a_link_local_address(stub_resolver):
    with pytest.raises(TargetRefused, match="private or local network"):
        run(resolve_target("http://[fe80::1%25eth0]/api/v2/info", allowlist=""))


def test_credentials_in_the_url_are_refused(stub_resolver):
    with pytest.raises(TargetRefused, match="credentials"):
        run(resolve_target("https://user:pw@demo.elabftw.net/api/v2/info", allowlist=""))


def test_idn_hostname_is_resolved_and_pinned_in_ascii(stub_resolver):
    ascii_host = "実験.example".encode("idna").decode("ascii")
    stub_resolver[ascii_host] = ["93.184.216.44"]
    t = run(resolve_target("https://実験.example/api/v2/info", allowlist=""))
    assert t.pinned_address == "93.184.216.44"
    assert t.headers == {"Host": ascii_host}
    assert t.extensions == {"sni_hostname": ascii_host}
