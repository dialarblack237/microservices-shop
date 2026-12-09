import json
import logging
import time

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from common.context import new_request_id, request_id_var, sanitize_request_id
from common.db import check_db, make_engine
from common.health import install_health
from common.jsonlog import JsonFormatter, configure_logging
from common.observability import install_observability
from common.security import (AuthError, Principal, create_token, decode_token, get_principal, require_roles)
from common.settings import DEV_JWT_SECRET, env_bool, env_float, env_int, load_jwt_secret

SECRET = "unit-secret-unit-secret-unit-secret-0123"


# ---- settings
def test_env_int_default_and_parse(monkeypatch):
    monkeypatch.delenv("X_INT", raising=False)
    assert env_int("X_INT", 5) == 5
    monkeypatch.setenv("X_INT", "12")
    assert env_int("X_INT", 5) == 12


def test_env_int_invalid_raises(monkeypatch):
    monkeypatch.setenv("X_INT", "abc")
    with pytest.raises(ValueError):
        env_int("X_INT", 1)


def test_env_float_and_blank_uses_default(monkeypatch):
    monkeypatch.setenv("X_F", "2.5")
    assert env_float("X_F", 1.0) == 2.5
    monkeypatch.setenv("X_F", "  ")
    assert env_float("X_F", 1.0) == 1.0


@pytest.mark.parametrize("raw,expected", [("true", True), ("1", True), ("No", False), ("off", False)])
def test_env_bool(monkeypatch, raw, expected):
    monkeypatch.setenv("X_B", raw)
    assert env_bool("X_B") is expected


def test_env_bool_invalid(monkeypatch):
    monkeypatch.setenv("X_B", "maybe")
    with pytest.raises(ValueError):
        env_bool("X_B")


def test_jwt_secret_dev_default_allowed_outside_production(monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    assert load_jwt_secret() == DEV_JWT_SECRET


def test_jwt_secret_rejected_in_production(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        load_jwt_secret()
    monkeypatch.setenv("JWT_SECRET", "short")
    with pytest.raises(RuntimeError):
        load_jwt_secret()
    monkeypatch.setenv("JWT_SECRET", "x" * 40)
    assert load_jwt_secret() == "x" * 40


# ---- context
def test_sanitize_request_id():
    assert sanitize_request_id("abc-123_x.y") == "abc-123_x.y"
    assert sanitize_request_id("bad value") is None
    assert sanitize_request_id("x" * 65) is None
    assert sanitize_request_id(None) is None


def test_new_request_id_unique():
    assert new_request_id() != new_request_id()


# ---- logging
def test_json_formatter_includes_context_and_extras():
    token = request_id_var.set("rid-1")
    try:
        rec = logging.LogRecord("x", logging.INFO, __file__, 1, "hello %s", ("world",), None)
        rec.order_id = 7
        out = json.loads(JsonFormatter("svc").format(rec))
    finally:
        request_id_var.reset(token)
    assert out["message"] == "hello world" and out["service"] == "svc" and out["request_id"] == "rid-1"
    assert out["order_id"] == 7 and out["level"] == "INFO"


def test_json_formatter_exception():
    try:
        raise ValueError("bad")
    except ValueError:
        import sys
        rec = logging.LogRecord("x", logging.ERROR, __file__, 1, "oops", (), sys.exc_info())
    assert "ValueError: bad" in json.loads(JsonFormatter("svc").format(rec))["exception"]


def test_configure_logging_is_idempotent():
    configure_logging("svc"); configure_logging("svc")
    handlers = [h for h in logging.getLogger().handlers if getattr(h, "_ms_json", False)]
    assert len(handlers) == 1


# ---- security
def test_token_roundtrip():
    p = decode_token(create_token(SECRET, "5", "a@b.co", "admin"), SECRET)
    assert p == Principal("5", "a@b.co", "admin") and p.is_admin


def test_expired_token_rejected():
    tok = create_token(SECRET, "5", "a@b.co", "user", ttl_seconds=10, now=time.time() - 100)
    with pytest.raises(AuthError):
        decode_token(tok, SECRET)


def test_wrong_secret_and_garbage_rejected():
    with pytest.raises(AuthError):
        decode_token(create_token(SECRET, "5", "a@b.co", "user"), "different-secret-different-secret-12345")
    with pytest.raises(AuthError):
        decode_token("not.a.jwt", SECRET)


def test_alg_none_token_rejected():
    import base64
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    forged = f'{b({"alg": "none", "typ": "JWT"})}.{b({"sub": "1", "iss": "microservices-shop", "exp": 9999999999})}.'
    with pytest.raises(AuthError):
        decode_token(forged, SECRET)


def test_wrong_issuer_rejected():
    import jwt
    tok = jwt.encode({"sub": "1", "iss": "evil", "exp": int(time.time()) + 60}, SECRET, algorithm="HS256")
    with pytest.raises(AuthError):
        decode_token(tok, SECRET)


def _guarded_app():
    app = FastAPI()
    app.state.jwt_secret = SECRET

    @app.get("/me")
    def me(p: Principal = Depends(get_principal)):
        return {"sub": p.sub}

    @app.get("/admin")
    def admin(p: Principal = Depends(require_roles("admin"))):
        return {"ok": True}

    return TestClient(app)


def test_dependencies_401_403_200():
    c = _guarded_app()
    assert c.get("/me").status_code == 401
    user = {"Authorization": "Bearer " + create_token(SECRET, "1", "u@x.co", "user")}
    admin = {"Authorization": "Bearer " + create_token(SECRET, "2", "a@x.co", "admin")}
    assert c.get("/me", headers=user).json() == {"sub": "1"}
    assert c.get("/admin", headers=user).status_code == 403
    assert c.get("/admin", headers=admin).status_code == 200


# ---- db / health / observability
def test_make_engine_sqlite_memory_shares_connection():
    from sqlalchemy import text
    e = make_engine("sqlite://")
    with e.begin() as c:
        c.execute(text("CREATE TABLE t (x int)")); c.execute(text("INSERT INTO t VALUES (1)"))
    with e.connect() as c:
        assert c.execute(text("SELECT count(*) FROM t")).scalar() == 1
    check_db(e)()


def test_health_and_ready_with_failing_check():
    app = FastAPI()

    def bad():
        raise RuntimeError("db down")

    install_health(app, "demo", {"good": lambda: None, "bad": bad})
    c = TestClient(app)
    assert c.get("/health").json()["status"] == "ok"
    r = c.get("/ready")
    assert r.status_code == 503 and r.json()["checks"] == {"good": "ok", "bad": "failed"}


def test_metrics_use_route_template_not_raw_path():
    app = FastAPI()
    install_observability(app, "demo")

    @app.get("/items/{item_id}")
    def item(item_id: int):
        return {"id": item_id}

    c = TestClient(app)
    c.get("/items/1"); c.get("/items/2"); c.get("/missing")
    text = c.get("/metrics").text
    assert 'path="/items/{item_id}",service="demo",status="200"} 2.0' in text
    assert 'path="unmatched"' in text and "/items/1" not in text


def test_two_apps_in_one_process_have_isolated_registries():
    a, b = FastAPI(), FastAPI()
    install_observability(a, "a"); install_observability(b, "b")
    ca, cb = TestClient(a), TestClient(b)
    ca.get("/metrics"); ca.get("/metrics")
    text_b = cb.get("/metrics").text
    assert 'http_requests_total{method="GET",path="/metrics",service="a"' not in text_b
    assert 'path="/metrics",service="a",status="200"} 2.0' in ca.get("/metrics").text


def test_unhandled_error_counted_as_500():
    app = FastAPI()
    install_observability(app, "demo")

    @app.get("/boom")
    def boom():
        raise RuntimeError("x")

    c = TestClient(app, raise_server_exceptions=False)
    assert c.get("/boom").status_code == 500
    assert 'status="500"' in c.get("/metrics").text
