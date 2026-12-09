import pytest

from conftest import auth


def reserve(client, headers, rid="o1:1", pid=1, qty=2):
    return client.post("/internal/reservations", json={"reservation_id": rid, "product_id": pid, "quantity": qty},
                       headers=headers)


def stock(client, pid=1):
    return client.get(f"/products/{pid}").json()["stock"]


def test_reserve_decrements_stock_and_returns_price(client, svc):
    r = reserve(client, svc)
    assert r.status_code == 200
    body = r.json()
    assert body["unit_price_cents"] == 1200 and body["quantity"] == 2 and body["status"] == "reserved"
    assert stock(client) == 48


def test_reserve_requires_service_or_admin_role(client):
    assert reserve(client, {}).status_code == 401
    assert reserve(client, auth("user")).status_code == 403
    assert reserve(client, auth("admin")).status_code == 200


def test_reserve_unknown_product_404(client, svc):
    assert reserve(client, svc, pid=999).status_code == 404


def test_reserve_insufficient_stock_409_and_unchanged(client, svc):
    r = reserve(client, svc, qty=51)
    assert r.status_code == 409 and "Insufficient" in r.json()["detail"]
    assert stock(client) == 50


def test_reserve_exact_remaining_stock(client, svc):
    assert reserve(client, svc, qty=50).status_code == 200
    assert stock(client) == 0
    assert reserve(client, svc, rid="o2:1", qty=1).status_code == 409


def test_reserve_is_idempotent(client, svc):
    reserve(client, svc)
    again = reserve(client, svc)
    assert again.status_code == 200
    assert stock(client) == 48


def test_reserve_same_id_different_quantity_conflict(client, svc):
    reserve(client, svc)
    assert reserve(client, svc, qty=5).status_code == 409


@pytest.mark.parametrize("body", [
    {"reservation_id": "x", "product_id": 1, "quantity": 0},
    {"reservation_id": "x", "product_id": 1, "quantity": -3},
    {"reservation_id": "bad id", "product_id": 1, "quantity": 1},
    {"product_id": 1, "quantity": 1},
])
def test_reserve_validation(client, svc, body):
    assert client.post("/internal/reservations", json=body, headers=svc).status_code == 422


def test_release_restores_stock_and_is_idempotent(client, svc):
    reserve(client, svc)
    r = client.post("/internal/reservations/o1:1/release", headers=svc)
    assert r.status_code == 200 and r.json()["status"] == "released"
    assert stock(client) == 50
    client.post("/internal/reservations/o1:1/release", headers=svc)
    assert stock(client) == 50


def test_release_unknown_404_and_requires_role(client, svc):
    assert client.post("/internal/reservations/nope/release", headers=svc).status_code == 404
    assert client.post("/internal/reservations/nope/release", headers=auth("user")).status_code == 403


def test_reserve_after_release_with_same_id_conflicts(client, svc):
    reserve(client, svc)
    client.post("/internal/reservations/o1:1/release", headers=svc)
    assert reserve(client, svc).status_code == 409


def test_delete_product_with_reservations_conflicts(client, svc, admin):
    reserve(client, svc)
    assert client.delete("/products/1", headers=admin).status_code == 409
