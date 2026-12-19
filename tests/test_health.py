"""Health endpoint: dependency reporting with mocked upstream."""

import httpx
import respx


@respx.mock
def test_health_dependency_up(client):
    respx.get("http://elabftw.test/").mock(return_value=httpx.Response(200))
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "healthy"
    assert body["dependencies"]["elabftw"] == "healthy"


@respx.mock
def test_health_reports_unreachable_dependency(client):
    respx.get("http://elabftw.test/").mock(side_effect=httpx.ConnectError("down"))
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["dependencies"]["elabftw"] == "unreachable"


def test_static_root_files_are_served_not_swallowed_by_spa(client, tmp_path, monkeypatch):
    """manifest.json (PWA) must be returned as-is, not replaced by index.html."""
    import main
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "manifest.json").write_text('{"name": "x"}')
    monkeypatch.setattr(main, "FRONTEND_DIST", dist)
    r = client.get("/manifest.json")
    assert r.status_code == 200
    assert r.json() == {"name": "x"}
    # unknown SPA route still falls back to index.html
    r = client.get("/some/client/route")
    assert r.status_code == 200 and "app" in r.text
    # path traversal is refused (falls back to index, never leaves dist)
    r = client.get("/../../etc/passwd")
    assert "root:" not in r.text


def test_health_reports_not_configured_when_no_fixed_target(client, monkeypatch):
    """With ELABFTW_URL unset (the default) no third party is contacted."""
    import main
    monkeypatch.setattr(main, "elabftw_client", None)
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["dependencies"]["elabftw"] == "not_configured"


def test_fixed_proxy_503_when_not_configured(logged_in, monkeypatch):
    import main
    monkeypatch.setattr(main, "elabftw_client", None)
    assert logged_in.get("/api/elabftw/api/v2/info").status_code == 503


def test_index_html_is_served_with_no_cache(client, tmp_path, monkeypatch):
    """A cached index.html would keep loading an old bundle after upgrades."""
    import main
    dist = tmp_path / "dist"; dist.mkdir()
    (dist / "index.html").write_text("<html>app</html>")
    monkeypatch.setattr(main, "FRONTEND_DIST", dist)
    for path in ("/", "/some/route"):
        r = client.get(path)
        assert r.status_code == 200
        assert "no-cache" in r.headers.get("cache-control", "")
