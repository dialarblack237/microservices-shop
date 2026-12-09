"""Gateway application factory."""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from typing import Callable
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import Counter, Gauge, Histogram

from common.context import get_request_id
from common.jsonlog import configure_logging
from common.observability import install_observability
from common.security import AuthError, bearer_token, decode_token

from .breaker import CLOSED, HALF_OPEN, OPEN, CircuitBreaker
from .config import Settings
from .ratelimit import TokenBucketLimiter
from .routes import ROUTES, Route, has_dot_segments, match_route

log = logging.getLogger("gateway")

HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
              "transfer-encoding", "upgrade"}
STRIP_REQUEST = HOP_BY_HOP | {"host", "content-length", "accept-encoding", "x-forwarded-for", "x-forwarded-host",
                              "x-forwarded-proto", "x-request-id"}
STRIP_RESPONSE = HOP_BY_HOP | {"content-length", "content-encoding", "x-request-id"}
STATE_VALUE = {CLOSED: 0, OPEN: 1, HALF_OPEN: 2}
METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]


def _error(status: int, detail: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"detail": detail, "request_id": get_request_id()}, status_code=status, headers=headers)


def create_app(
    settings: Settings | None = None,
    transports: dict[str, httpx.AsyncBaseTransport] | None = None,
    clock: Callable[[], float] = time.monotonic,
    routes: tuple[Route, ...] = ROUTES,
) -> FastAPI:
    """Build the gateway. `transports` lets tests mount in-process ASGI apps (or mocks) as upstreams."""
    settings = settings or Settings.from_env()
    configure_logging("gateway", settings.log_level)
    transports = transports or {}
    urls = settings.upstream_urls()
    clients = {
        name: httpx.AsyncClient(base_url=url, transport=transports.get(name),
                                timeout=httpx.Timeout(settings.upstream_timeout, connect=min(2.0, settings.upstream_timeout)))
        for name, url in urls.items()
    }

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        for c in clients.values():
            await c.aclose()

    app = FastAPI(title="API Gateway", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.jwt_secret = settings.jwt_secret
    metrics = install_observability(app, "gateway")

    upstream_requests = Counter("gateway_upstream_requests_total", "Requests sent to upstreams",
                                ["upstream", "status"], registry=metrics.registry)
    upstream_duration = Histogram("gateway_upstream_duration_seconds", "Upstream latency", ["upstream"],
                                  registry=metrics.registry)
    breaker_gauge = Gauge("gateway_circuit_breaker_state", "0=closed 1=open 2=half-open", ["upstream"],
                          registry=metrics.registry)
    breaker_rejections = Counter("gateway_circuit_breaker_rejections_total", "Requests rejected by an open breaker",
                                 ["upstream"], registry=metrics.registry)
    rate_limited = Counter("gateway_rate_limited_total", "Requests rejected with 429", registry=metrics.registry)
    auth_failures = Counter("gateway_auth_failures_total", "Requests rejected for missing/invalid token",
                            registry=metrics.registry)

    def on_state(name: str, state: str) -> None:
        breaker_gauge.labels(name).set(STATE_VALUE[state])
        log.warning("circuit breaker state change", extra={"upstream": name, "state": state})

    breakers = {
        name: CircuitBreaker(name, settings.breaker_failure_threshold, settings.breaker_reset_seconds, clock, on_state)
        for name in urls
    }
    for name in urls:
        breaker_gauge.labels(name).set(0)
    limiter = TokenBucketLimiter(settings.rate_limit_capacity, settings.rate_limit_per_second, clock)
    app.state.breakers = breakers
    app.state.limiter = limiter

    # ------------------------------------------------------------------ ops endpoints
    @app.get("/livez", tags=["ops"])
    def livez() -> dict:
        return {"status": "ok", "service": "gateway"}

    @app.get("/health", tags=["ops"])
    async def health():
        async def probe(name: str) -> tuple[str, dict]:
            start = time.perf_counter()
            try:
                resp = await clients[name].get("/health", timeout=settings.health_timeout,
                                               headers={"X-Request-ID": get_request_id()})
                status = "ok" if resp.status_code == 200 else "down"
            except httpx.HTTPError:
                status = "down"
            return name, {"status": status, "breaker": breakers[name].state,
                          "latency_ms": round((time.perf_counter() - start) * 1000, 1)}

        results = dict(await asyncio.gather(*(probe(n) for n in clients)))
        healthy = all(r["status"] == "ok" for r in results.values())
        return JSONResponse({"status": "ok" if healthy else "degraded", "service": "gateway", "upstreams": results},
                            status_code=200 if healthy else 503)

    # ------------------------------------------------------------------ proxy
    def client_key(request: Request) -> str:
        if settings.trust_proxy:
            forwarded = request.headers.get("x-forwarded-for", "")
            if forwarded:
                return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    @app.api_route("/{full_path:path}", methods=METHODS, include_in_schema=False)
    async def proxy(request: Request, full_path: str) -> Response:
        path = request.url.path
        request.scope["metrics_path"] = "unmatched"

        decision = limiter.check(client_key(request))
        if not decision.allowed:
            rate_limited.inc()
            return _error(429, "Rate limit exceeded", {"Retry-After": str(decision.retry_after),
                                                       "X-RateLimit-Limit": str(limiter.capacity),
                                                       "X-RateLimit-Remaining": "0"})

        if has_dot_segments(path):
            return _error(400, "Invalid path")
        route = match_route(path, routes)
        if route is None:
            return _error(404, "No route for this path")
        request.scope["metrics_path"] = route.prefix

        if not route.is_public(request.method, path):
            token = bearer_token(request)
            try:
                if token is None:
                    raise AuthError("missing token")
                decode_token(token, settings.jwt_secret)
            except AuthError:
                auth_failures.inc()
                return _error(401, "Missing or invalid bearer token", {"WWW-Authenticate": "Bearer"})

        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > settings.max_body_bytes:
            return _error(413, "Request body too large")
        body = await request.body()
        if len(body) > settings.max_body_bytes:
            return _error(413, "Request body too large")

        breaker = breakers[route.upstream]
        if not breaker.allow():
            breaker_rejections.labels(route.upstream).inc()
            return _error(503, f"Service '{route.upstream}' temporarily unavailable",
                          {"Retry-After": str(breaker.retry_after())})

        headers = [(k, v) for k, v in request.headers.items() if k.lower() not in STRIP_REQUEST]
        headers.append(("X-Request-ID", get_request_id()))
        headers.append(("X-Forwarded-For", client_key(request)))
        headers.append(("X-Forwarded-Host", request.headers.get("host", "")))
        upstream_path = quote(route.upstream_path(path), safe="/:@!$&'()*+,;=-._~")
        start = time.perf_counter()
        try:
            upstream = await clients[route.upstream].request(
                request.method, upstream_path, params=request.query_params.multi_items(), content=body, headers=headers)
        except httpx.TimeoutException:
            breaker.record_failure()
            upstream_requests.labels(route.upstream, "timeout").inc()
            return _error(504, f"Upstream '{route.upstream}' timed out")
        except httpx.HTTPError as exc:
            breaker.record_failure()
            upstream_requests.labels(route.upstream, "error").inc()
            log.warning("upstream error", extra={"upstream": route.upstream, "error": type(exc).__name__})
            return _error(502, f"Upstream '{route.upstream}' unreachable")
        finally:
            upstream_duration.labels(route.upstream).observe(time.perf_counter() - start)

        upstream_requests.labels(route.upstream, str(upstream.status_code)).inc()
        if upstream.status_code >= 500:
            breaker.record_failure()
        else:
            breaker.record_success()

        response = Response(content=upstream.content, status_code=upstream.status_code)
        for key, value in upstream.headers.multi_items():
            if key.lower() not in STRIP_RESPONSE:
                response.headers.append(key, value)
        response.headers["X-RateLimit-Limit"] = str(limiter.capacity)
        response.headers["X-RateLimit-Remaining"] = str(decision.remaining)
        return response

    return app
