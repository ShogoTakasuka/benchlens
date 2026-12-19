"""eLabFTW proxy layer: server-side authorization, upstream errors, target policy.

Upstream eLabFTW servers are mocked with respx; no network access. Names are
resolved by the fake resolver in conftest (FAKE_DNS).

Authorization model under test: the browser never holds the API key. A
logged-in session connects to a profile, and the proxy resolves the profile's
encrypted key on the server for every request.

Target policy under test (proxy_policy.py): with PROXY_ALLOWED_HOSTS empty the
proxy reaches public servers only and connects to the address it checked, so
the mocked upstream route is the resolved IP while the hostname travels in the
Host header and the TLS extension; with an allowlist, targets must match an
entry exactly. Upstream bytes are never served inline with an upstream-chosen
content type.
"""

import asyncio

import httpx
import pytest
import respx

import main

# The frontend requests /api/proxy/encodeURIComponent(baseUrl)/api/v2/...;
# the ASGI server decodes the percent-encoding once before routing.
DEMO = "https%3A%2F%2Fdemo.elabftw.net"
DEMO_HOST = "demo.elabftw.net"
DEMO_IP = "93.184.216.10"          # conftest's fake resolver answer for DEMO_HOST
API_KEY = "server-side-elabftw-api-key"


def json_response(payload, status=200):
    return httpx.Response(status, json=payload, headers={"content-type": "application/json"})


@pytest.fixture()
def connected(logged_in):
    """Logged-in client connected to a demo.elabftw.net profile."""
    r = logged_in.post(
        "/api/profiles",
        json={"name": "Demo", "server_url": "https://demo.elabftw.net", "api_key": API_KEY},
    )
    assert r.status_code == 200, r.text
    profile_id = r.json()["id"]
    assert logged_in.post(f"/api/profiles/{profile_id}/connect").status_code == 200
    return logged_in


# --- Authorization is resolved on the server ---

@respx.mock
def test_dynamic_proxy_injects_key_from_session(connected):
    route = respx.get(host=DEMO_IP, path="/api/v2/experiments").mock(
        return_value=json_response([{"id": 1, "title": "exp"}])
    )
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/experiments")
    assert r.status_code == 200
    assert r.json() == [{"id": 1, "title": "exp"}]
    sent = route.calls.last.request
    assert sent.headers["Authorization"] == API_KEY
    # The connection is pinned to the checked address; the name stays for the
    # Host header and for TLS (SNI / certificate verification).
    assert sent.url.host == DEMO_IP
    assert sent.headers["Host"] == DEMO_HOST
    assert sent.extensions.get("sni_hostname") == DEMO_HOST


@respx.mock
def test_client_supplied_authorization_header_is_ignored(connected):
    route = respx.get(host=DEMO_IP, path="/api/v2/info").mock(return_value=json_response({}))
    r = connected.get(
        f"/api/proxy/{DEMO}/api/v2/info",
        headers={"Authorization": "attacker-chosen-key"},
    )
    assert r.status_code == 200
    assert route.calls.last.request.headers["Authorization"] == API_KEY


def test_proxy_requires_login(client):
    r = client.get(f"/api/proxy/{DEMO}/api/v2/experiments")
    assert r.status_code == 401


def test_proxy_requires_connected_profile(logged_in):
    r = logged_in.get(f"/api/proxy/{DEMO}/api/v2/experiments")
    assert r.status_code == 401


def test_proxy_rejects_after_disconnect(connected):
    connected.post("/api/profiles/disconnect")
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/experiments")
    assert r.status_code == 401


def test_proxy_rejects_after_logout(connected):
    connected.post("/api/auth/logout")
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/experiments")
    assert r.status_code == 401


# --- Request forwarding ---

@respx.mock
def test_dynamic_proxy_forwards_query_parameters(connected):
    route = respx.get(host=DEMO_IP, path="/api/v2/experiments").mock(return_value=json_response([]))
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/experiments?limit=5&q=abc")
    assert r.status_code == 200
    assert route.calls.last.request.url.params["limit"] == "5"
    assert route.calls.last.request.url.params["q"] == "abc"


@respx.mock
def test_dynamic_proxy_post_forwards_body_and_key(connected):
    route = respx.post(host=DEMO_IP, path="/api/v2/experiments").mock(
        return_value=httpx.Response(201, headers={"content-type": "text/plain"})
    )
    r = connected.post(f"/api/proxy/{DEMO}/api/v2/experiments", json={"title": "new"})
    assert r.status_code == 201  # non-JSON upstream responses pass the status through
    assert route.called
    sent = route.calls.last.request
    assert b'"title"' in sent.content
    assert sent.headers["Authorization"] == API_KEY
    assert sent.headers["Host"] == DEMO_HOST


@respx.mock
def test_dynamic_proxy_patch_forwards_key(connected):
    route = respx.patch(host=DEMO_IP, path="/api/v2/experiments/1").mock(
        return_value=httpx.Response(200, headers={"content-type": "text/plain"})
    )
    r = connected.patch(f"/api/proxy/{DEMO}/api/v2/experiments/1", json={"title": "x"})
    assert r.status_code == 200
    assert route.calls.last.request.headers["Authorization"] == API_KEY


@respx.mock
def test_dynamic_proxy_upstream_failure_returns_502(logged_in):
    logged_in.post(
        "/api/profiles",
        json={"name": "Down", "server_url": "https://unreachable.example.org", "api_key": API_KEY},
    )
    pid = logged_in.get("/api/profiles").json()[0]["id"]
    logged_in.post(f"/api/profiles/{pid}/connect")
    respx.get(host="93.184.216.20", path="/api/v2/info").mock(side_effect=httpx.ConnectError("refused"))
    r = logged_in.get("/api/proxy/https%3A%2F%2Funreachable.example.org/api/v2/info")
    assert r.status_code == 502
    assert "refused" not in r.text  # internal exception text is not echoed


# --- Proxy target allowlist (PROXY_ALLOWED_HOSTS) ---

@respx.mock
def test_allowlist_permits_listed_host(connected, monkeypatch):
    monkeypatch.setattr(main.settings, "proxy_allowed_hosts", "demo.elabftw.net")
    # An allowlisted target is trusted as given: no resolution, no pinning.
    route = respx.get("https://demo.elabftw.net/api/v2/info").mock(return_value=json_response({}))
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/info")
    assert r.status_code == 200
    assert route.called


def test_allowlist_rejects_other_hosts(connected, monkeypatch):
    monkeypatch.setattr(main.settings, "proxy_allowed_hosts", "demo.elabftw.net")
    r = connected.get("/api/proxy/https%3A%2F%2Fevil.example.com/api/v2/info")
    assert r.status_code == 403


def test_allowlist_pins_scheme_and_port(logged_in, monkeypatch):
    """`demo.elabftw.net` means https on 443 only; other schemes/ports need their own entry."""
    monkeypatch.setattr(main.settings, "proxy_allowed_hosts", "demo.elabftw.net")

    def create(url):
        return logged_in.post("/api/profiles", json={"name": "p", "server_url": url, "api_key": API_KEY})

    assert create("https://demo.elabftw.net").status_code == 200
    assert create("https://demo.elabftw.net:443").status_code == 200
    for url in ("http://demo.elabftw.net", "https://demo.elabftw.net:8443"):
        r = create(url)
        assert r.status_code == 422, url
        assert "PROXY_ALLOWED_HOSTS" in r.json()["detail"]
    monkeypatch.setattr(main.settings, "proxy_allowed_hosts", "demo.elabftw.net, https://demo.elabftw.net:8443")
    assert create("https://demo.elabftw.net:8443").status_code == 200


@respx.mock
def test_allowlist_entry_may_name_a_private_server(logged_in, monkeypatch):
    """An eLabFTW server on the LAN is reached by listing it explicitly."""
    monkeypatch.setattr(main.settings, "proxy_allowed_hosts", "http://10.0.0.5:8080")
    r = logged_in.post(
        "/api/profiles",
        json={"name": "LAN", "server_url": "http://10.0.0.5:8080", "api_key": API_KEY},
    )
    assert r.status_code == 200, r.text
    assert logged_in.post(f"/api/profiles/{r.json()['id']}/connect").status_code == 200
    route = respx.get("http://10.0.0.5:8080/api/v2/info").mock(return_value=json_response({}))
    assert logged_in.get("/api/proxy/http%3A%2F%2F10.0.0.5%3A8080/api/v2/info").status_code == 200
    assert route.called
    # The same server on another port is not covered by the entry.
    r = logged_in.post("/api/profiles", json={"name": "x", "server_url": "http://10.0.0.5:8081", "api_key": API_KEY})
    assert r.status_code == 422


def test_malformed_allowlist_fails_closed(connected, monkeypatch):
    monkeypatch.setattr(main.settings, "proxy_allowed_hosts", "ftp://x")
    with respx.mock:
        route = respx.get(host=DEMO_IP).mock(return_value=json_response({}))
        r = connected.get(f"/api/proxy/{DEMO}/api/v2/info")
    assert r.status_code == 403
    assert not route.called


def test_key_is_never_sent_to_a_host_other_than_the_profiles(connected, monkeypatch):
    """Even with an empty allowlist, the connected profile's key must only go
    to that profile's own server. A request for any other host is refused
    before any outbound call is made."""
    monkeypatch.setattr(main.settings, "proxy_allowed_hosts", "")
    with respx.mock:
        route = respx.get(host="93.184.216.50").mock(return_value=json_response({}))
        r = connected.get("/api/proxy/https%3A%2F%2Fanywhere.example.org/api/v2/info")
    assert r.status_code == 403
    assert not route.called


def test_origin_match_ignores_default_port_and_case(connected):
    """https://DEMO.elabftw.net:443 is the same origin as the profile's https://demo.elabftw.net."""
    with respx.mock:
        respx.get(host=DEMO_IP, path="/api/v2/info").mock(return_value=json_response({}))
        r = connected.get("/api/proxy/https%3A%2F%2FDEMO.elabftw.net%3A443/api/v2/info")
    assert r.status_code == 200


# --- Default mode: public servers only, checked on the resolved addresses ---

@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8081",
    "http://localhost",                    # resolves to 127.0.0.1 (fake resolver)
    "http://10.0.0.5",
    "http://192.168.1.10:8080",
    "http://169.254.169.254/latest/meta-data",
    "http://[::1]:8080",
    "http://[fd00::1]",
    "http://[::ffff:10.0.0.5]",
    "http://[64:ff9b::7f00:1]",
    "http://internal.lab.lan",             # name -> 10.0.0.5
    "https://dual.example.org",            # one public and one private answer
])
def test_profile_for_private_target_is_refused_by_default(logged_in, url):
    r = logged_in.post("/api/profiles", json={"name": "x", "server_url": url, "api_key": API_KEY})
    assert r.status_code == 422, (url, r.text)
    assert "private or local network" in r.json()["detail"]
    assert "PROXY_ALLOWED_HOSTS" in r.json()["detail"]  # tells the operator the way out


def test_profile_for_unresolvable_host_is_refused(logged_in):
    r = logged_in.post("/api/profiles", json={"name": "x", "server_url": "https://nxdomain.example.org", "api_key": API_KEY})
    assert r.status_code == 422
    assert "could not be resolved" in r.json()["detail"]


def test_name_rebound_to_a_private_address_is_refused_at_request_time(connected, fake_dns):
    """The profile was created while the name was public; the proxy re-checks per request."""
    fake_dns["demo.elabftw.net"] = ["10.0.0.7"]
    with respx.mock:
        route = respx.get(host="10.0.0.7").mock(return_value=json_response({}))
        r = connected.get(f"/api/proxy/{DEMO}/api/v2/info")
    assert r.status_code == 403
    assert "private or local network" in r.json()["detail"]
    assert not route.called


@respx.mock
def test_public_ip_literal_target_is_used_directly(logged_in):
    r = logged_in.post("/api/profiles", json={"name": "ip", "server_url": "http://93.184.216.5:8080", "api_key": API_KEY})
    assert r.status_code == 200, r.text
    assert logged_in.post(f"/api/profiles/{r.json()['id']}/connect").status_code == 200
    route = respx.get("http://93.184.216.5:8080/api/v2/info").mock(return_value=json_response({}))
    assert logged_in.get("/api/proxy/http%3A%2F%2F93.184.216.5%3A8080/api/v2/info").status_code == 200
    assert route.called


@respx.mock
def test_outbound_env_proxy_keeps_pinning(connected, monkeypatch):
    """With HTTPS_PROXY set the request still goes to the checked address (the
    proxy is asked for the IP), with the hostname in the Host header."""
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.lab.lan:3128")
    route = respx.get(host=DEMO_IP, path="/api/v2/info").mock(return_value=json_response({}))
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/info")
    assert r.status_code == 200
    assert route.called
    assert route.calls.last.request.headers["Host"] == DEMO_HOST


def test_fixed_target_profile_is_allowed_even_on_a_private_address(logged_in, fake_dns):
    """ELABFTW_URL (conftest: http://elabftw.test) is operator-configured and always allowed."""
    fake_dns["elabftw.test"] = ["10.0.0.9"]
    r = logged_in.post("/api/profiles", json={"name": "Fixed", "server_url": "http://elabftw.test", "api_key": API_KEY})
    assert r.status_code == 200, r.text


# --- Only the eLabFTW API may be proxied ---

@pytest.mark.parametrize("path", [
    "login.php",
    "app/download.php?f=x",
    "api/v1/info",
    "apiv2/info",
    "api/v2/../../login.php",
    "api/v2/%2e%2e/login.php",
    "",
])
def test_non_api_paths_are_refused(connected, path):
    with respx.mock:
        route = respx.get(host=DEMO_IP).mock(return_value=json_response({}))
        r = connected.get(f"/api/proxy/{DEMO}/{path}")
    assert r.status_code == 403, path
    assert not route.called


def test_non_api_paths_are_refused_for_writes(connected):
    with respx.mock:
        route = respx.post(host=DEMO_IP).mock(return_value=json_response({}))
        assert connected.post(f"/api/proxy/{DEMO}/login.php", json={}).status_code == 403
        assert connected.patch(f"/api/proxy/{DEMO}/app/x", json={}).status_code == 403
    assert not route.called


# --- Upstream content is never served inline with an upstream-chosen type ---

@respx.mock
def test_html_from_upstream_becomes_a_download(connected):
    respx.get(host=DEMO_IP, path="/api/v2/experiments/1/uploads/9").mock(
        return_value=httpx.Response(200, content=b"<script>alert(1)</script>", headers={"content-type": "text/html; charset=utf-8"})
    )
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/experiments/1/uploads/9?format=binary")
    assert r.status_code == 200
    assert r.content == b"<script>alert(1)</script>"  # bytes are untouched...
    assert r.headers["content-type"] == "application/octet-stream"  # ...but never rendered
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == "sandbox"


@respx.mock
def test_svg_from_upstream_is_not_served_inline(connected):
    respx.get(host=DEMO_IP, path="/api/v2/experiments/1/uploads/7").mock(
        return_value=httpx.Response(200, content=b"<svg onload=alert(1)/>", headers={"content-type": "image/svg+xml"})
    )
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/experiments/1/uploads/7?format=binary")
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment")


@respx.mock
def test_raster_image_is_served_inline_with_nosniff(connected):
    respx.get(host=DEMO_IP, path="/api/v2/experiments/1/uploads/3").mock(
        return_value=httpx.Response(200, content=b"\x89PNG...", headers={"content-type": "image/png"})
    )
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/experiments/1/uploads/3?format=binary")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert "content-disposition" not in r.headers
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == "sandbox"
    assert r.headers["cache-control"] == "no-store"  # authenticated bytes never outlive a logout in the HTTP cache


@respx.mock
def test_json_responses_carry_nosniff(connected):
    respx.get(host=DEMO_IP, path="/api/v2/info").mock(return_value=json_response({"v": 1}))
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/info")
    assert r.json() == {"v": 1}
    assert r.headers["x-content-type-options"] == "nosniff"


# --- Fixed-URL proxy (/api/elabftw/*) ---

@pytest.fixture()
def connected_fixed(logged_in):
    """Logged-in client connected to a profile that names the fixed ELABFTW_URL target."""
    r = logged_in.post(
        "/api/profiles",
        json={"name": "Fixed", "server_url": "http://elabftw.test", "api_key": API_KEY},
    )
    pid = r.json()["id"]
    assert logged_in.post(f"/api/profiles/{pid}/connect").status_code == 200
    return logged_in


@respx.mock
def test_fixed_proxy_injects_key_from_session(connected_fixed):
    connected = connected_fixed
    route = respx.get("http://elabftw.test/api/v2/info").mock(
        return_value=json_response({"version": "5.0"})
    )
    r = connected.get("/api/elabftw/api/v2/info")
    assert r.status_code == 200
    assert r.json() == {"version": "5.0"}
    assert route.calls.last.request.headers["Authorization"] == API_KEY


def test_fixed_proxy_requires_connected_profile(logged_in):
    assert logged_in.get("/api/elabftw/api/v2/info").status_code == 401


def test_fixed_proxy_refuses_key_of_a_profile_for_another_server(connected):
    """Connected to demo.elabftw.net; the fixed target is elabftw.test -> no key leaks there."""
    assert connected.get("/api/elabftw/api/v2/info").status_code == 403


def test_fixed_proxy_refuses_non_api_paths(connected_fixed):
    with respx.mock:
        route = respx.get(host="elabftw.test").mock(return_value=json_response({}))
        assert connected_fixed.get("/api/elabftw/login.php").status_code == 403
        assert connected_fixed.post("/api/elabftw/app/x", json={}).status_code == 403
    assert not route.called


@respx.mock
def test_fixed_proxy_hardens_upstream_content(connected_fixed):
    respx.get("http://elabftw.test/api/v2/experiments/1/uploads/9").mock(
        return_value=httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"})
    )
    r = connected_fixed.get("/api/elabftw/api/v2/experiments/1/uploads/9?format=binary")
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment")


# --- Upstream status codes are passed through (not flattened to 200) ---

@respx.mock
def test_upstream_status_is_passed_through_for_json(connected):
    respx.get(host=DEMO_IP, path="/api/v2/experiments/999").mock(
        return_value=json_response({"description": "not found"}, status=404)
    )
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/experiments/999")
    assert r.status_code == 404
    assert r.json()["description"] == "not found"


def test_fixed_proxy_anonymous_is_401_even_when_unconfigured(client, monkeypatch):
    monkeypatch.setattr(main, "elabftw_client", None)
    assert client.get("/api/elabftw/api/v2/info").status_code == 401


@respx.mock
def test_upstream_status_is_passed_through_for_non_json(connected):
    respx.get(host=DEMO_IP, path="/api/v2/uploads/1").mock(
        return_value=httpx.Response(404, content=b"nope", headers={"content-type": "text/plain"})
    )
    r = connected.get(f"/api/proxy/{DEMO}/api/v2/uploads/1")
    assert r.status_code == 404 and r.content == b"nope"


# --- Security headers on the app's own responses ---

def test_api_responses_carry_nosniff(client):
    assert client.get("/api/config").headers["x-content-type-options"] == "nosniff"


def test_html_responses_carry_frame_ancestors_policy(client, tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<!doctype html><title>t</title>", encoding="utf-8")
    monkeypatch.setattr(main, "FRONTEND_DIST", tmp_path)
    r = client.get("/")
    assert r.headers["content-type"].startswith("text/html")
    assert "frame-ancestors 'self'" in r.headers["content-security-policy"]
    assert r.headers["referrer-policy"] == "no-referrer"


# --- Host names are validated before anything is resolved ---

@pytest.mark.parametrize("url", [
    "https://8.8.8.8%25.attacker.example",   # a '%' must not make a name look like an IP literal
    "https://my_host.example",
    "https://demo.elabftw.net%00",
])
def test_profile_with_an_invalid_hostname_is_refused(logged_in, url):
    r = logged_in.post("/api/profiles", json={"name": "x", "server_url": url, "api_key": API_KEY})
    assert r.status_code == 422, (url, r.text)
    assert "hostname" in r.json()["detail"]


def test_credentials_in_a_profile_url_are_dropped_at_creation(logged_in):
    """_normalize_server_url keeps only scheme, host, port and path, so a userinfo
    part never reaches the database or the proxy."""
    r = logged_in.post("/api/profiles", json={"name": "x", "server_url": "https://user:pw@demo.elabftw.net", "api_key": API_KEY})
    assert r.status_code == 200, r.text
    assert r.json()["server_url"] == "https://demo.elabftw.net"


def test_credentials_in_a_proxy_target_are_refused(connected):
    with respx.mock:
        route = respx.get(host=DEMO_IP).mock(return_value=json_response({}))
        r = connected.get("/api/proxy/https%3A%2F%2Fuser%3Apw%40demo.elabftw.net/api/v2/info")
    assert r.status_code == 403
    assert "credentials" in r.json()["detail"]
    assert not route.called


# --- Log lines never carry raw control characters from a request ---

def test_refused_target_is_logged_escaped(connected, caplog):
    import logging
    caplog.set_level(logging.WARNING, logger="main")
    # A host with an ESC byte reaches the origin check first (the profile is
    # demo.elabftw.net), whose warning names the refused target.
    r = connected.get("/api/proxy/https%3A%2F%2Fevil%1bcexample.com/api/v2/info")
    assert r.status_code == 403
    joined = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "Refused to forward profile credentials" in joined
    assert "\x1b" not in joined and "\\x1b" in joined


def test_malformed_proxy_target_is_refused_not_a_proxy_error(connected):
    r = connected.get("/api/proxy/https%3A%2F%2Fevil%5B2Jexample.com/api/v2/info")  # stray '[' in the host
    assert r.status_code == 403
    assert r.json()["detail"] == "Malformed proxy target"


@pytest.mark.parametrize("provider", ["antigravity", "agy"])
@respx.mock
def test_old_llm_record_remains_readable(connected, monkeypatch, provider):
    # LLM answers live in eLabFTW experiment bodies, not a local provider table.
    # Preserve both the body and opaque metadata; no provider lookup or migration.
    def unexpected(*args, **kwargs):
        pytest.fail("Reading an old record must not invoke an LLM")

    monkeypatch.setattr(main.llm_registry, "chat", unexpected)
    record = {
        "id": 1,
        "title": "Existing experiment",
        "body": f"<p>Saved answer ({provider}): sample result</p>",
        "metadata": {"provider": provider, "model": provider},
    }
    route = respx.get(host=DEMO_IP, path="/api/v2/experiments/1").mock(
        return_value=json_response(record)
    )
    response = connected.get(f"/api/proxy/{DEMO}/api/v2/experiments/1")
    assert response.status_code == 200
    assert response.json() == record
    assert route.call_count == 1


@pytest.mark.parametrize("session,method", [
    ("connected", "GET"), ("connected", "POST"), ("connected", "PATCH"),
    ("connected_fixed", "GET"), ("connected_fixed", "POST"),
])
def test_relay_path_boundaries(request, monkeypatch, session, method):
    browser = request.getfixturevalue(session)
    fixed = session == "connected_fixed"
    prefix = ("/api/elabftw" if fixed else f"/api/proxy/{DEMO}") + "/api/v2/"
    upstream = "http://elabftw.test" if fixed else f"https://{DEMO_IP}"
    # Encode the dots after %3F so httpx cannot collapse them before ASGI decoding.
    invalid = [
        ".%09./.%09./admin/status", ".%0D./login.php", "%09../login.php", "..%09/login.php",
        "..%252f..%252flogin.php", "..%255c", "%252e%252e%252f", "...",
        "x%3F/%2E%2E/%2E%2E/login.php", "x%23y", "a%20b", "実験",
    ]
    valid = ["experiments/", "teams/current/experiments_categories", "unfinished_experiments",
             ".name//A-1_~.jpg"]
    if method == "GET":
        valid.extend(["experiments/1/uploads/2?format=binary", "experiments?limit=5&q=abc",
                      "experiments?q=実験", "experiments?q=a/b", "experiments?q=../x"])

    async def check():
        # ASGITransport decodes once, like uvicorn. TestClient decodes twice.
        transport = httpx.ASGITransport(app=main.app)
        failures = []
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver",
                                     cookies=browser.cookies) as client:
            async def refused(path):
                before = len(router.calls)
                response = await client.request(method, prefix + path)
                if (response.status_code != 403 or len(router.calls) != before
                        or response.json().get("detail") != "Invalid proxy path"):
                    failures.append((path, response.status_code, len(router.calls) - before))

            for path in invalid:
                await refused(path)
            for path in valid:
                response = await client.request(method, prefix + path)
                assert response.status_code == 200, response.text
                sent = router.calls.last.request
                expected = httpx.URL(upstream + "/api/v2/" + path)
                assert sent.method == method and sent.url.path == expected.path
                assert sent.url.params == expected.params
            monkeypatch.setattr(main, "_check_api_path", lambda path: None)
            for path in ("%2E%2E", "a%252Fb", "a%255Cb", "..%252f..%252flogin.php"):
                await refused(path)
        assert not failures, failures

    with respx.mock(assert_all_called=False) as router:
        router.route().mock(side_effect=lambda request: json_response({"ok": True}))
        asyncio.run(check())


def test_forward_api_rejects_encoded_dots_before_relay(monkeypatch):
    async def unexpected_forward(*args, **kwargs):
        pytest.fail("Invalid path reached relay.forward")

    monkeypatch.setattr(main.relay, "forward", unexpected_forward)
    for path in ("/api/v2/%2E%2E/%2E%2E/login.php", "/api/v2/.%2e/x"):
        url = httpx.URL(f"https://{DEMO_HOST}{path}")
        assert url.raw_path == path.encode("ascii")
        with pytest.raises(main.HTTPException) as exc:
            asyncio.run(main._forward_api(None, "GET", url, {}))
        assert exc.value.status_code == 403
