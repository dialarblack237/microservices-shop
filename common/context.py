"""Request-scoped context shared by logging, metrics and outbound HTTP calls."""
from __future__ import annotations

import re
import uuid
from contextvars import ContextVar

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_VALID_ID = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")


def sanitize_request_id(value: str | None) -> str | None:
    """Accept client supplied ids only if they are short and header/log safe."""
    if value and _VALID_ID.match(value):
        return value
    return None


def new_request_id() -> str:
    return uuid.uuid4().hex


def get_request_id() -> str:
    return request_id_var.get()
