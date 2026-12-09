"""Liveness (/health) and readiness (/ready) endpoints."""
from __future__ import annotations

import logging
from typing import Callable, Mapping

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from . import __version__

log = logging.getLogger(__name__)


def install_health(app: FastAPI, service: str, readiness_checks: Mapping[str, Callable[[], None]] | None = None) -> None:
    checks = dict(readiness_checks or {})

    @app.get("/health", tags=["ops"])
    def health() -> dict:
        return {"status": "ok", "service": service, "version": __version__}

    @app.get("/ready", tags=["ops"])
    def ready():
        results: dict[str, str] = {}
        for name, check in checks.items():
            try:
                check()
                results[name] = "ok"
            except Exception as exc:  # noqa: BLE001 - report any dependency failure
                log.warning("readiness check failed", extra={"check": name, "error": str(exc)})
                results[name] = "failed"
        ok = all(v == "ok" for v in results.values())
        body = {"status": "ok" if ok else "unavailable", "service": service, "checks": results}
        return JSONResponse(body, status_code=200 if ok else 503)
