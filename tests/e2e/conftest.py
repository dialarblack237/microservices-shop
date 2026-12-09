"""Boots auth, catalog, orders and the gateway in one process, wired together with in-memory ASGI transports."""
from dataclasses import dataclass
from typing import Callable

import httpx
import pytest

from auth_service.config import Settings as AuthSettings
from auth_service.main import create_app as create_auth
from catalog_service.config import Settings as CatalogSettings
from catalog_service.main import create_app as create_catalog
from gateway_service.config import Settings as GatewaySettings
from gateway_service.main import create_app as create_gateway
from orders_service.config import Settings as OrdersSettings
from orders_service.main import create_app as create_orders

SECRET = "e2e-secret-e2e-secret-e2e-secret-0123456789"


class SwitchTransport(httpx.AsyncBaseTransport):
    """Wraps a transport so a test can kill it or fail selected requests."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.down = False
        self.fail_when: Callable[[httpx.Request], bool] | None = None
        self.calls: list[tuple[str, str]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        if self.down or (self.fail_when and self.fail_when(request)):
            raise httpx.ConnectError("simulated outage", request=request)
        return await self.inner.handle_async_request(request)


@dataclass
class Stack:
    client: httpx.AsyncClient
    gateway_to_catalog: SwitchTransport
    orders_to_catalog: SwitchTransport
    catalog_client: httpx.AsyncClient   # talks to catalog directly, bypassing the gateway
    gateway_app: object


def build_stack(**gateway_overrides) -> Stack:
    auth = create_auth(AuthSettings(database_url="sqlite://", jwt_secret=SECRET, password_iterations=1000,
                                    admin_email="admin@shop.test", admin_password="admin-pass-123"))
    catalog = create_catalog(CatalogSettings(database_url="sqlite://", jwt_secret=SECRET, seed_demo_data=True))
    catalog_asgi = httpx.ASGITransport(app=catalog)
    orders_to_catalog = SwitchTransport(catalog_asgi)
    orders = create_orders(OrdersSettings(database_url="sqlite://", jwt_secret=SECRET, catalog_url="http://catalog"),
                           catalog_transport=orders_to_catalog)
    gateway_to_catalog = SwitchTransport(catalog_asgi)
    gateway = create_gateway(
        GatewaySettings(jwt_secret=SECRET, auth_url="http://auth", catalog_url="http://catalog",
                        orders_url="http://orders", **gateway_overrides),
        transports={"auth": httpx.ASGITransport(app=auth), "catalog": gateway_to_catalog,
                    "orders": httpx.ASGITransport(app=orders)},
    )
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=gateway), base_url="http://gateway")
    direct = httpx.AsyncClient(transport=catalog_asgi, base_url="http://catalog")
    return Stack(client, gateway_to_catalog, orders_to_catalog, direct, gateway)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def stack():
    s = build_stack()
    yield s
    await s.client.aclose()
    await s.catalog_client.aclose()


@pytest.fixture
async def small_limit_stack():
    s = build_stack(rate_limit_capacity=5, rate_limit_per_second=0.01)
    yield s
    await s.client.aclose()


@pytest.fixture
async def breaker_stack():
    s = build_stack(breaker_failure_threshold=3, breaker_reset_seconds=60)
    yield s
    await s.client.aclose()


async def signup(client, email="alice@example.com", password="s3cretpass") -> dict:
    r = await client.post("/api/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    r = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


async def admin_headers(client) -> dict:
    r = await client.post("/api/auth/login", json={"email": "admin@shop.test", "password": "admin-pass-123"})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


async def stock_of(client, product_id: int) -> int:
    return (await client.get(f"/api/products/{product_id}")).json()["stock"]
