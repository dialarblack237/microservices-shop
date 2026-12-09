import httpx
import pytest
from fastapi.testclient import TestClient

from common.security import create_token
from gateway_service.config import Settings
from gateway_service.main import create_app

SECRET = "test-secret-test-secret-test-secret-123"


def token(role="user", sub="1", ttl=600, secret=SECRET):
    return create_token(secret, sub, f"u{sub}@example.com", role, ttl_seconds=ttl)


def bearer(**kw):
    return {"Authorization": f"Bearer {token(**kw)}"}


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Upstreams:
    """Mock upstream services recording every request they receive."""

    def __init__(self):
        self.requests = []   # (upstream, httpx.Request)
        self.mode = {}       # upstream -> "ok" | "500" | "timeout" | "connect"
        self.health = {}     # upstream -> status code for /health

    def transport(self, name):
        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append((name, request))
            if request.url.path == "/health":
                if self.mode.get(name) == "connect":
                    raise httpx.ConnectError("refused", request=request)
                return httpx.Response(self.health.get(name, 200), json={"status": "ok", "service": name})
            mode = self.mode.get(name, "ok")
            if mode == "timeout":
                raise httpx.ReadTimeout("timeout", request=request)
            if mode == "connect":
                raise httpx.ConnectError("refused", request=request)
            if mode == "500":
                return httpx.Response(500, json={"detail": "boom"})
            if request.url.path.endswith("/missing"):
                return httpx.Response(404, json={"detail": "nope"})
            return httpx.Response(200, json={"upstream": name, "path": request.url.path, "method": request.method,
                                             "query": request.url.query.decode(), "body": request.content.decode()},
                                  headers=[("set-cookie", "a=1"), ("set-cookie", "b=2"), ("connection", "close"),
                                           ("x-upstream", name)])
        return httpx.MockTransport(handler)

    def last(self, name=None):
        items = [r for n, r in self.requests if name in (None, n) and r.url.path != "/health"]
        return items[-1]


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def ups():
    return Upstreams()


@pytest.fixture
def make_gateway(ups, clock):
    def build(**overrides):
        settings = Settings(jwt_secret=SECRET, auth_url="http://auth", catalog_url="http://catalog",
                            orders_url="http://orders", **overrides)
        app = create_app(settings, {n: ups.transport(n) for n in ("auth", "catalog", "orders")}, clock=clock)
        return TestClient(app)
    return build


@pytest.fixture
def gw(make_gateway):
    return make_gateway()
