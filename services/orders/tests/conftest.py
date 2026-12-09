import json

import httpx
import pytest
from fastapi.testclient import TestClient

from common.security import create_token, decode_token
from orders_service.config import Settings
from orders_service.main import create_app

SECRET = "test-secret-test-secret-test-secret-123"


def auth(sub="1", role="user"):
    return {"Authorization": "Bearer " + create_token(SECRET, sub, f"u{sub}@example.com", role)}


class FakeCatalog:
    """Scriptable in-memory stand-in for the catalog service's internal API."""

    def __init__(self):
        self.products = {1: {"name": "Mug", "price": 1200, "stock": 10}, 2: {"name": "Shirt", "price": 2500, "stock": 5}}
        self.reservations = {}
        self.calls = []
        self.fail_reserve_for = set()     # product ids -> respond 503
        self.timeout_reserve_for = set()  # product ids -> raise timeout AFTER reserving
        self.fail_release = False         # release answers 503
        self.seen_headers = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen_headers.append(dict(request.headers))
        claims = decode_token(request.headers["authorization"].split()[1], SECRET)
        assert claims.role == "service"
        path = request.url.path
        self.calls.append((request.method, path))
        if path == "/internal/reservations":
            body = json.loads(request.content)
            pid, qty, rid = body["product_id"], body["quantity"], body["reservation_id"]
            if pid in self.fail_reserve_for:
                return httpx.Response(503, json={"detail": "boom"})
            product = self.products.get(pid)
            if product is None:
                return httpx.Response(404, json={"detail": f"Product {pid} not found"})
            if rid in self.reservations:
                r = self.reservations[rid]
            else:
                if product["stock"] < qty:
                    return httpx.Response(409, json={"detail": f"Insufficient stock for product {pid}"})
                product["stock"] -= qty
                r = self.reservations[rid] = {"pid": pid, "qty": qty, "status": "reserved"}
            if pid in self.timeout_reserve_for:
                raise httpx.ReadTimeout("slow", request=request)
            return httpx.Response(200, json={"reservation_id": rid, "product_id": pid, "product_name": product["name"],
                                             "unit_price_cents": product["price"], "quantity": qty,
                                             "status": r["status"]})
        if path.startswith("/internal/reservations/") and path.endswith("/release"):
            if self.fail_release:
                return httpx.Response(503, json={"detail": "down"})
            rid = path.split("/")[3]
            r = self.reservations.get(rid)
            if r is None:
                return httpx.Response(404, json={"detail": "Reservation not found"})
            if r["status"] == "reserved":
                self.products[r["pid"]]["stock"] += r["qty"]
                r["status"] = "released"
            return httpx.Response(200, json={"reservation_id": rid, "status": "released"})
        return httpx.Response(404)

    def stock(self, pid):
        return self.products[pid]["stock"]


@pytest.fixture
def catalog():
    return FakeCatalog()


@pytest.fixture
def client(catalog):
    app = create_app(Settings(database_url="sqlite://", jwt_secret=SECRET, catalog_url="http://catalog"),
                     catalog_transport=httpx.MockTransport(catalog.handler))
    return TestClient(app)


def place(client, items, headers=None):
    return client.post("/orders", json={"items": items}, headers=headers or auth("1"))
