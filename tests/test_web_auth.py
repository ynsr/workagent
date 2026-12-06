"""Tests for single-user web UI authentication (web_auth + webapp routes)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from workagent import store, web_auth
from tests.webapp_helpers import _app


def _configure_auth(username: str = "admin", password: str = "s3cr3t", *, hashed: bool = False) -> None:
    cfg = store.load_config()
    if hashed:
        cfg["auth"] = {"username": username, "password_hash": web_auth.hash_password(password)}
    else:
        cfg["auth"] = {"username": username, "password": password}
    store.save_config(cfg)


def test_auth_disabled_by_default(isolated_config):
    assert web_auth.is_auth_enabled() is False
    assert web_auth.verify_credentials("admin", "pass") is False


def test_verify_credentials_plaintext_and_hash(isolated_config):
    _configure_auth("alice", "wonderland", hashed=False)
    assert web_auth.is_auth_enabled() is True
    assert web_auth.verify_credentials("alice", "wonderland") is True
    assert web_auth.verify_credentials(" alice ", "wonderland") is True
    assert web_auth.verify_credentials("alice", "wrong") is False
    assert web_auth.verify_credentials("bob", "wonderland") is False

    _configure_auth("alice", "wonderland", hashed=True)
    assert web_auth.verify_credentials("alice", "wonderland") is True
    assert web_auth.verify_credentials("alice", "wrong") is False


def test_token_60_day_expiry_and_rotation(isolated_config):
    _configure_auth("admin", "pass1")
    now = 1_700_000_000
    token, exp = web_auth.create_token("admin", now=now)
    assert exp == now + 60 * 24 * 60 * 60

    payload = web_auth.verify_token(token, now=now + 59 * 86400)
    assert payload is not None
    assert payload["sub"] == "admin"
    assert payload["exp"] == exp

    # Expired at exactly exp
    assert web_auth.verify_token(token, now=exp) is None
    # Tampered signature rejected
    assert web_auth.verify_token(token + "x", now=now + 10) is None

    # Changing password invalidates existing tokens
    _configure_auth("admin", "pass2")
    assert web_auth.verify_token(token, now=now + 10) is None


def test_webapp_auth_disabled_allows_api(tmp_path, isolated_config):
    app, _ = _app(tmp_path)
    with TestClient(app, base_url="http://localhost:3344") as client:
        st = client.get("/api/auth/status")
        assert st.status_code == 200
        assert st.json() == {
            "enabled": False,
            "authenticated": True,
            "username": None,
            "expires_at": None,
        }
        assert client.get("/api/info").status_code == 200
        login = client.post("/api/auth/login", json={"username": "a", "password": "b"})
        assert login.status_code == 400
        assert login.json()["error"]["code"] == "auth_disabled"


def test_webapp_auth_login_cookie_and_logout_flow(tmp_path, isolated_config):
    _configure_auth("admin", "s3cr3t")
    app, _ = _app(tmp_path)
    with TestClient(app, base_url="http://localhost:3344") as client:
        # Protected API blocked when unauthenticated
        r = client.get("/api/info")
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "unauthorized"

        # SPA route still serves index.html so /login can render
        spa = client.get("/login")
        assert spa.status_code == 200

        # Auth status is exempt and reports unauthenticated
        st = client.get("/api/auth/status")
        assert st.status_code == 200
        assert st.json()["enabled"] is True
        assert st.json()["authenticated"] is False

        # Wrong credentials rejected
        bad = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        assert bad.status_code == 401
        assert bad.json()["error"]["code"] == "invalid_credentials"

        # Valid login sets 60-day HttpOnly cookie
        ok = client.post("/api/auth/login", json={"username": "admin", "password": "s3cr3t"})
        assert ok.status_code == 200
        body = ok.json()
        assert body["authenticated"] is True
        assert body["username"] == "admin"
        assert isinstance(body["expires_at"], int)
        set_cookie = ok.headers.get("set-cookie", "")
        assert f"{web_auth.COOKIE_NAME}=" in set_cookie
        assert f"Max-Age={web_auth.TOKEN_TTL_SECONDS}" in set_cookie
        assert "HttpOnly" in set_cookie

        # Now protected API and auth/status succeed
        assert client.get("/api/info").status_code == 200
        st2 = client.get("/api/auth/status").json()
        assert st2["authenticated"] is True
        assert st2["username"] == "admin"

        # Logout clears cookie and blocks API again
        out = client.post("/api/auth/logout", json={})
        assert out.status_code == 200
        assert client.get("/api/info").status_code == 401


def test_webapp_auth_bearer_header(tmp_path, isolated_config):
    _configure_auth("admin", "s3cr3t")
    token, _ = web_auth.create_token("admin")
    app, _ = _app(tmp_path)
    with TestClient(app, base_url="http://localhost:3344") as client:
        assert client.get("/api/info").status_code == 401
        ok = client.get("/api/info", headers={"Authorization": f"Bearer {token}"})
        assert ok.status_code == 200
