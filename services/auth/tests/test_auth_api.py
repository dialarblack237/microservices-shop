import time

import jwt
import pytest

from common.security import decode_token
from conftest import SECRET, login, register


def test_health_and_ready(client):
    assert client.get("/health").json()["service"] == "auth"
    r = client.get("/ready")
    assert r.status_code == 200 and r.json()["checks"]["database"] == "ok"


def test_register_creates_user_role_user(client):
    r = register(client)
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == "alice@example.com" and body["role"] == "user"
    assert "password" not in body and "password_hash" not in body


def test_register_normalizes_email(client):
    r = register(client, email="  Bob@Example.COM ")
    assert r.status_code == 201 and r.json()["email"] == "bob@example.com"


def test_register_duplicate_conflict_case_insensitive(client):
    register(client, email="dup@example.com")
    assert register(client, email="DUP@example.com").status_code == 409


@pytest.mark.parametrize("payload", [
    {"email": "not-an-email", "password": "longenough"},
    {"email": "a@b.co", "password": "short"},
    {"email": "a@b.co"},
    {"password": "longenough"},
])
def test_register_validation_errors(client, payload):
    assert client.post("/register", json=payload).status_code == 422


def test_register_cannot_choose_role(client):
    r = client.post("/register", json={"email": "evil@example.com", "password": "longenough", "role": "admin"})
    assert r.status_code == 201 and r.json()["role"] == "user"


def test_login_returns_valid_jwt(client):
    register(client)
    r = login(client)
    assert r.status_code == 200
    data = r.json()
    assert data["token_type"] == "bearer" and data["expires_in"] == 600
    principal = decode_token(data["access_token"], SECRET)
    assert principal.email == "alice@example.com" and principal.role == "user"


def test_login_wrong_password_401(client):
    register(client)
    assert login(client, password="wrong-password").status_code == 401


def test_login_unknown_user_same_error(client):
    register(client)
    a = login(client, email="ghost@example.com")
    b = login(client, password="wrong-password")
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_token_expiry_is_ttl(client):
    register(client)
    token = login(client).json()["access_token"]
    claims = jwt.decode(token, SECRET, algorithms=["HS256"], issuer="microservices-shop")
    assert 590 <= claims["exp"] - int(time.time()) <= 601


def test_me_requires_token(client):
    r = client.get("/me")
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_me_returns_profile(client):
    register(client)
    token = login(client).json()["access_token"]
    r = client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json()["email"] == "alice@example.com"


def test_me_rejects_tampered_token(client):
    register(client)
    token = login(client).json()["access_token"]
    r = client.get("/me", headers={"Authorization": f"Bearer {token}x"})
    assert r.status_code == 401


def test_me_rejects_token_signed_with_other_secret(client):
    bad = jwt.encode({"sub": "1", "iss": "microservices-shop", "exp": int(time.time()) + 60},
                     "another-secret-another-secret-12345", algorithm="HS256")
    assert client.get("/me", headers={"Authorization": f"Bearer {bad}"}).status_code == 401


def test_seeded_admin_can_login_with_admin_role(client):
    r = login(client, email="admin@shop.test", password="admin-pass-123")
    assert r.status_code == 200
    assert decode_token(r.json()["access_token"], SECRET).role == "admin"


def test_list_users_forbidden_for_regular_user(client):
    register(client)
    token = login(client).json()["access_token"]
    assert client.get("/users", headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_admin_lists_users_and_changes_role(client):
    register(client)
    admin = login(client, email="admin@shop.test", password="admin-pass-123").json()["access_token"]
    h = {"Authorization": f"Bearer {admin}"}
    users = client.get("/users", headers=h).json()
    assert {u["email"] for u in users} == {"admin@shop.test", "alice@example.com"}
    uid = next(u["id"] for u in users if u["email"] == "alice@example.com")
    r = client.put(f"/users/{uid}/role", json={"role": "admin"}, headers=h)
    assert r.status_code == 200 and r.json()["role"] == "admin"
    assert client.put("/users/9999/role", json={"role": "admin"}, headers=h).status_code == 404
    assert client.put(f"/users/{uid}/role", json={"role": "root"}, headers=h).status_code == 422


def test_metrics_endpoint_counts_requests(client):
    register(client)
    text = client.get("/metrics").text
    assert 'http_requests_total{method="POST",path="/register",service="auth",status="201"}' in text
    assert "http_request_duration_seconds_bucket" in text


def test_request_id_echoed_and_generated(client):
    assert client.get("/health", headers={"X-Request-ID": "abc-123"}).headers["x-request-id"] == "abc-123"
    generated = client.get("/health").headers["x-request-id"]
    assert len(generated) == 32
    assert client.get("/health", headers={"X-Request-ID": "bad id\x7f!"}).headers["x-request-id"] != "bad id\x7f!"
