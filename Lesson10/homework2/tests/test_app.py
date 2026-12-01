import sqlite3

import pytest
from flask_jwt_extended import decode_token

from app import create_app


@pytest.fixture()
def app(tmp_path):
    application = create_app({
        "TESTING": True,
        "SECRET_KEY": "f" * 64,
        "JWT_SECRET_KEY": "j" * 64,
        "DATABASE_PATH": str(tmp_path / "social.db"),
        "FORCE_HTTPS": False,  # Local test client uses HTTP.
        "RATELIMIT_STORAGE_URI": "memory://",
        "DEMO_USER_EMAIL": "an@example.com",
        "DEMO_USER_PASSWORD": "an-password-strong",
        "DEMO_SECOND_EMAIL": "binh@example.com",
        "DEMO_SECOND_PASSWORD": "binh-password-strong",
    })
    yield application


@pytest.fixture()
def client(app):
    return app.test_client()


def signin(client, who="an"):
    body = (
        {"email": "an@example.com", "password": "an-password-strong"}
        if who == "an" else
        {"email": "binh@example.com", "password": "binh-password-strong"}
    )
    response = client.post("/auth/login", json=body)
    assert response.status_code == 200
    return response.json


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def create_post(client, token, **kwargs):
    body = {"content": "Hello", "visibility": "private"}
    body.update(kwargs)
    return client.post("/posts", json=body, headers=bearer(token))


def test_health_and_security_headers(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json == {"status": "ok"}
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert "default-src" in r.headers.get("Content-Security-Policy", "")
    assert r.headers.get("X-Frame-Options") == "DENY"


def test_login_returns_lesson6_token_pair_and_claims(app, client):
    r = signin(client)
    assert set(r) == {"access_token", "refresh_token", "token_type", "expires_in"}
    assert r["expires_in"] == 900
    with app.app_context():
        token = decode_token(r["access_token"])
    assert token["type"] == "access"
    assert token["scopes"] == ["posts:read", "posts:write"]
    assert token["exp"] - token["iat"] == 900


def test_login_wrong_password_is_generic(client):
    r = client.post("/auth/login", json={"email": "an@example.com", "password": "wrong"})
    assert r.status_code == 401
    assert r.json["error"] == "invalid_credentials"
    unknown = client.post("/auth/login", json={"email": "unknown@example.com", "password": "wrong"})
    assert unknown.status_code == 401
    assert unknown.json == r.json


@pytest.mark.parametrize("body", [
    {"email": "an@example.com"},
    {"email": "bad", "password": "xxx"},
    {"email": "an@example.com", "password": "x", "is_admin": True},
    ["not-object"],
])
def test_login_validation(client, body):
    r = client.post("/auth/login", json=body)
    assert r.status_code == 400
    assert r.json["error"] == "invalid_request"


def test_login_ip_rate_limit(client):
    for _ in range(5):
        r = client.post("/auth/login", json={"email": "unknown@example.com", "password": "x"})
        assert r.status_code == 401
    sixth = client.post("/auth/login", json={"email": "unknown@example.com", "password": "x"})
    assert sixth.status_code == 429
    assert sixth.json["error"] == "rate_limited"


def test_no_or_invalid_jwt(client):
    assert client.get("/posts/1").status_code == 401
    assert client.get("/posts/1", headers=bearer("not-a-token")).status_code == 401
    assert client.post("/posts", json={"content": "hi"}).status_code == 401


def test_post_crud_and_response_shape(client):
    token = signin(client)["access_token"]
    r = create_post(client, token)
    assert r.status_code == 201
    pid = r.json["id"]
    assert set(r.json) == {"id", "author_id", "content", "visibility", "created_at"}
    assert isinstance(r.json["author_id"], str)
    read = client.get(f"/posts/{pid}", headers=bearer(token))
    assert read.status_code == 200
    assert read.json == r.json
    change = client.patch(f"/posts/{pid}", json={"content": "Edited"}, headers=bearer(token))
    assert change.status_code == 200
    assert change.json["content"] == "Edited"
    deleted = client.delete(f"/posts/{pid}", headers=bearer(token))
    assert deleted.status_code == 204
    assert client.get(f"/posts/{pid}", headers=bearer(token)).status_code == 404


def test_private_post_requires_owner(client):
    owner_token = signin(client, "an")["access_token"]
    other_token = signin(client, "binh")["access_token"]
    created = create_post(client, owner_token)
    pid = created.json["id"]
    r = client.get(f"/posts/{pid}", headers=bearer(other_token))
    assert r.status_code == 403
    assert r.json["error"] == "forbidden"


def test_public_post_is_readable_by_other_authenticated_user(client):
    owner_token = signin(client, "an")["access_token"]
    other_token = signin(client, "binh")["access_token"]
    pid = create_post(client, owner_token, visibility="public").json["id"]
    assert client.get(f"/posts/{pid}", headers=bearer(other_token)).status_code == 200


def test_read_only_user_cannot_create_or_modify(client):
    read_only = signin(client, "binh")["access_token"]
    r = create_post(client, read_only)
    assert r.status_code == 403
    assert r.json["error"] == "insufficient_scope"


@pytest.mark.parametrize("body", [
    {"content": ""},
    {"content": "a" * 1001},
    {"content": 12},
    {"content": "Hi", "is_admin": True},
    {"content": "Hi", "visibility": "secret"},
    ["not-object"],
])
def test_post_input_validation(client, body):
    token = signin(client)["access_token"]
    r = client.post("/posts", json=body, headers=bearer(token))
    assert r.status_code == 400
    assert r.json["error"] == "invalid_request"


def test_sql_content_is_stored_as_data(client):
    token = signin(client)["access_token"]
    injection = "x'); DROP TABLE posts; --"
    created = create_post(client, token, content=injection)
    assert created.status_code == 201
    pid = created.json["id"]
    assert client.get(f"/posts/{pid}", headers=bearer(token)).json["content"] == injection


def test_cannot_modify_another_users_post(client):
    owner = signin(client, "an")["access_token"]
    other = signin(client, "binh")["access_token"]
    pid = create_post(client, owner).json["id"]
    # Second user has no write scope, so authz check rejects before ownership.
    assert client.delete(f"/posts/{pid}", headers=bearer(other)).status_code == 403


def test_refresh_rotates_and_reuse_revokes_entire_session(client):
    original = signin(client)
    rotate = client.post("/auth/refresh", headers=bearer(original["refresh_token"]))
    assert rotate.status_code == 200
    new_pair = rotate.json
    assert new_pair["refresh_token"] != original["refresh_token"]
    assert client.post("/auth/refresh", headers=bearer(new_pair["access_token"])).status_code == 401
    reused = client.post("/auth/refresh", headers=bearer(original["refresh_token"]))
    assert reused.status_code == 401
    # Reuse invalidates the family; new access and refresh tokens must also fail.
    assert client.get("/posts/1", headers=bearer(new_pair["access_token"])).status_code == 401
    assert client.post("/auth/refresh", headers=bearer(new_pair["refresh_token"])).status_code == 401


def test_invalid_post_id_and_missing_post(client):
    token = signin(client)["access_token"]
    assert client.get("/posts/0", headers=bearer(token)).status_code == 400
    assert client.get("/posts/999999", headers=bearer(token)).status_code == 404


def test_cache_no_store_on_auth_and_posts(client):
    r = client.post("/auth/login", json={"email": "wrong@example.com", "password": "anything"})
    assert r.headers.get("Cache-Control") == "no-store"
    assert client.get("/posts/1").headers.get("Cache-Control") == "no-store"


def test_scope_posts_read_required(app, client):
    # Simulate a signed-in account with write-only permission.
    with sqlite3.connect(app.config["DATABASE_PATH"]) as db:
        db.execute("UPDATE users SET scopes=? WHERE email=?", ("posts:write", "binh@example.com"))
        db.commit()
    access = signin(client, "binh")["access_token"]
    result = client.get("/posts/999999", headers=bearer(access))
    assert result.status_code == 403
    assert result.json["error"] == "insufficient_scope"


def test_v1_alias_follows_lesson6_servers_url(client):
    token = signin(client)["access_token"]
    created = client.post("/v1/posts", json={"content":"v1 style", "visibility":"public"}, headers=bearer(token))
    assert created.status_code == 201
    assert client.get(f"/v1/posts/{created.json['id']}", headers=bearer(token)).status_code == 200
    assert client.post("/v1/auth/refresh", headers=bearer(signin(client)["refresh_token"])).status_code == 200
