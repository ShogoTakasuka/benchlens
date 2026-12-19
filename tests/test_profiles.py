"""Profile management: CRUD, encrypted API-key storage, access control."""

API_KEY = "elabftw-api-key-plaintext-value"


def _create(client, name="Lab A", url="https://elab.example.org/", key=API_KEY):
    return client.post(
        "/api/profiles",
        json={"name": name, "server_url": url, "api_key": key},
    )


def test_profiles_require_authentication(client):
    assert client.get("/api/profiles").status_code == 401
    r = client.post(
        "/api/profiles",
        json={"name": "x", "server_url": "https://e.org", "api_key": "k"},
    )
    assert r.status_code == 401


def test_create_and_list_profile(logged_in):
    r = _create(logged_in)
    assert r.status_code == 200
    created = r.json()
    assert created["name"] == "Lab A"
    assert created["server_url"] == "https://elab.example.org"  # trailing slash stripped
    assert "api_key" not in created  # key never echoed in profile responses

    listed = logged_in.get("/api/profiles").json()
    assert [p["name"] for p in listed] == ["Lab A"]


def test_display_order_increments(logged_in):
    assert _create(logged_in, name="First").json()["display_order"] == 0
    assert _create(logged_in, name="Second").json()["display_order"] == 1


def test_api_key_is_stored_encrypted(logged_in):
    """The plaintext API key must not appear anywhere in the database file."""
    assert _create(logged_in).status_code == 200
    raw = logged_in.db_path.read_bytes()
    assert API_KEY.encode() not in raw


def test_no_endpoint_returns_the_api_key(logged_in):
    """The key must never be handed to the browser: /key no longer exists."""
    profile_id = _create(logged_in).json()["id"]
    r = logged_in.get(f"/api/profiles/{profile_id}/key")
    assert r.status_code in (404, 405)
    assert API_KEY not in r.text


# --- Active connection (session <-> profile) ---

def test_connect_marks_profile_active_without_exposing_key(logged_in):
    profile_id = _create(logged_in).json()["id"]
    r = logged_in.post(f"/api/profiles/{profile_id}/connect")
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == profile_id
    assert body["server_url"] == "https://elab.example.org"
    assert "api_key" not in body
    assert API_KEY not in r.text

    active = logged_in.get("/api/profiles/active")
    assert active.status_code == 200
    assert active.json()["id"] == profile_id
    assert API_KEY not in active.text


def test_active_is_null_before_connecting(logged_in):
    r = logged_in.get("/api/profiles/active")
    assert r.status_code == 200
    assert r.json() is None


def test_disconnect_clears_active_profile(logged_in):
    profile_id = _create(logged_in).json()["id"]
    logged_in.post(f"/api/profiles/{profile_id}/connect")
    assert logged_in.post("/api/profiles/disconnect").status_code == 200
    assert logged_in.get("/api/profiles/active").json() is None


def test_cannot_connect_to_another_users_profile(client):
    # alice creates a profile
    client.post("/api/auth/register", json={"username": "alice", "password": "secret123456"})
    client.post("/api/auth/login", json={"username": "alice", "password": "secret123456"})
    profile_id = _create(client).json()["id"]
    client.post("/api/auth/logout")
    # bob tries to connect to it
    client.post("/api/auth/register", json={"username": "bob", "password": "secret123456"})
    client.post("/api/auth/login", json={"username": "bob", "password": "secret123456"})
    assert client.post(f"/api/profiles/{profile_id}/connect").status_code == 404


def test_deleting_active_profile_clears_connection(logged_in):
    profile_id = _create(logged_in).json()["id"]
    logged_in.post(f"/api/profiles/{profile_id}/connect")
    assert logged_in.delete(f"/api/profiles/{profile_id}").status_code == 200
    assert logged_in.get("/api/profiles/active").json() is None


def test_active_endpoints_require_authentication(client):
    assert client.get("/api/profiles/active").status_code == 401
    assert client.post("/api/profiles/1/connect").status_code == 401
    assert client.post("/api/profiles/disconnect").status_code == 401


def test_delete_profile(logged_in):
    profile_id = _create(logged_in).json()["id"]
    assert logged_in.delete(f"/api/profiles/{profile_id}").status_code == 200
    assert logged_in.get("/api/profiles").json() == []


def test_delete_unknown_profile_404(logged_in):
    assert logged_in.delete("/api/profiles/9999").status_code == 404


def test_reorder_profile(logged_in):
    profile_id = _create(logged_in).json()["id"]
    r = logged_in.put(f"/api/profiles/{profile_id}/order", json={"display_order": 5})
    assert r.status_code == 200
    assert logged_in.get("/api/profiles").json()[0]["display_order"] == 5


def test_schemeless_server_url_is_normalised_to_https(logged_in):
    r = _create(logged_in, url="elab.example.org/")
    assert r.status_code == 200
    assert r.json()["server_url"] == "https://elab.example.org"


def test_server_url_without_host_is_rejected(logged_in):
    r = _create(logged_in, url="https://")
    assert r.status_code == 422


def test_more_than_two_profiles_can_be_created(logged_in):
    """Regression: the display_order query used scalar_one_or_none() and
    raised MultipleResultsFound (HTTP 500) on the third profile."""
    for i in range(5):
        r = _create(logged_in, name=f"Lab {i}", url=f"https://lab{i}.example.org")
        assert r.status_code == 200, r.text
    orders = [p["display_order"] for p in logged_in.get("/api/profiles").json()]
    assert orders == [0, 1, 2, 3, 4]


def test_non_http_scheme_is_rejected(logged_in):
    assert _create(logged_in, url="ftp://files.example.org").status_code == 422


def test_malformed_port_is_rejected_not_500(logged_in):
    assert _create(logged_in, url="http://x:abc").status_code == 422
    assert _create(logged_in, url="javascript:alert(1)").status_code == 422
