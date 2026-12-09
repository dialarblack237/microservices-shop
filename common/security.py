"""JWT helpers and FastAPI dependencies shared by every service."""
from __future__ import annotations

import time
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request

ALGORITHM = "HS256"
ISSUER = "microservices-shop"
ROLE_USER = "user"
ROLE_ADMIN = "admin"
ROLE_SERVICE = "service"


class AuthError(Exception):
    """Raised when a token is missing, malformed, expired or otherwise invalid."""


@dataclass(frozen=True)
class Principal:
    sub: str
    email: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN


def create_token(secret: str, sub: str, email: str, role: str, ttl_seconds: int = 3600, now: float | None = None) -> str:
    issued = int(now if now is not None else time.time())
    claims = {"sub": str(sub), "email": email, "role": role, "iss": ISSUER, "iat": issued, "exp": issued + ttl_seconds}
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def decode_token(token: str, secret: str) -> Principal:
    try:
        claims = jwt.decode(
            token, secret, algorithms=[ALGORITHM], issuer=ISSUER, options={"require": ["exp", "sub", "iss"]}
        )
    except jwt.PyJWTError as exc:
        raise AuthError(str(exc)) from exc
    return Principal(sub=str(claims["sub"]), email=str(claims.get("email", "")), role=str(claims.get("role", ROLE_USER)))


def bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return None


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def get_principal(request: Request) -> Principal:
    """Dependency: require a valid bearer token signed with app.state.jwt_secret."""
    token = bearer_token(request)
    if token is None:
        raise _unauthorized("Missing bearer token")
    try:
        return decode_token(token, request.app.state.jwt_secret)
    except AuthError:
        raise _unauthorized("Invalid or expired token") from None


def require_roles(*roles: str):
    """Dependency factory: valid token AND role in `roles` (else 403)."""

    def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if principal.role not in roles:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return principal

    return dependency
