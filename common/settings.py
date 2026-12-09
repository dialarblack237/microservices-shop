"""Tiny helpers for reading typed settings from environment variables."""
from __future__ import annotations

import os

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}

DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-0123456789"


def env_str(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"environment variable {name} must be an integer, got {raw!r}") from exc


def env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"environment variable {name} must be a number, got {raw!r}") from exc


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(f"environment variable {name} must be a boolean, got {raw!r}")


def load_jwt_secret() -> str:
    """Return JWT_SECRET; refuse the insecure dev default when ENVIRONMENT=production."""
    secret = env_str("JWT_SECRET", DEV_JWT_SECRET)
    if env_str("ENVIRONMENT", "development").lower() == "production":
        if secret == DEV_JWT_SECRET or len(secret) < 32:
            raise RuntimeError("JWT_SECRET must be set to a random value of 32+ characters in production")
    return secret
