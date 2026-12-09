"""Metrics (Prometheus), request-id propagation and access logging as one ASGI middleware."""
from __future__ import annotations

import logging
import time

from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.process_collector import ProcessCollector
from starlette.middleware.base import BaseHTTPMiddleware

from .context import new_request_id, request_id_var, sanitize_request_id

access_log = logging.getLogger("access")

_QUIET_PATHS = {"/metrics", "/health", "/livez", "/ready"}
_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


class Metrics:
    """Per-application metric set backed by its own registry (safe for several apps in one process)."""

    def __init__(self, service: str) -> None:
        self.service = service
        self.registry = CollectorRegistry()
        try:
            ProcessCollector(registry=self.registry)
        except Exception:  # pragma: no cover - platform without /proc
            pass
        self.requests = Counter(
            "http_requests_total", "HTTP requests handled", ["service", "method", "path", "status"],
            registry=self.registry,
        )
        self.duration = Histogram(
            "http_request_duration_seconds", "HTTP request latency in seconds", ["service", "method", "path"],
            buckets=_BUCKETS, registry=self.registry,
        )
        self.in_progress = Gauge(
            "http_requests_in_progress", "HTTP requests currently being served", ["service"], registry=self.registry,
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)


class ObservabilityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, service: str, metrics: Metrics) -> None:
        super().__init__(app)
        self.service = service
        self.metrics = metrics

    async def dispatch(self, request: Request, call_next):
        rid = sanitize_request_id(request.headers.get("x-request-id")) or new_request_id()
        request.state.request_id = rid
        token = request_id_var.set(rid)
        start = time.perf_counter()
        status = 500
        self.metrics.in_progress.labels(self.service).inc()
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            elapsed = time.perf_counter() - start
            self.metrics.in_progress.labels(self.service).dec()
            path = self._path_label(request)
            self.metrics.requests.labels(self.service, request.method, path, str(status)).inc()
            self.metrics.duration.labels(self.service, request.method, path).observe(elapsed)
            if request.url.path not in _QUIET_PATHS:
                access_log.info(
                    "request",
                    extra={
                        "method": request.method,
                        "path": request.url.path,
                        "status": status,
                        "duration_ms": round(elapsed * 1000, 2),
                    },
                )
            request_id_var.reset(token)

    @staticmethod
    def _path_label(request: Request) -> str:
        override = request.scope.get("metrics_path")
        if override:
            return override
        route = request.scope.get("route")
        template = getattr(route, "path", None)
        return template or "unmatched"


def install_observability(app: FastAPI, service: str) -> Metrics:
    """Attach the middleware and a /metrics endpoint; returns the Metrics holder."""
    metrics = Metrics(service)
    app.state.metrics = metrics
    app.add_middleware(ObservabilityMiddleware, service=service, metrics=metrics)

    @app.get("/metrics", include_in_schema=False)
    def metrics_endpoint() -> Response:
        return Response(metrics.render(), media_type=CONTENT_TYPE_LATEST)

    return metrics
