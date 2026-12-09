import pytest

from conftest import auth, place
from orders_service.main import merge_lines
from orders_service.schemas import OrderCreate


def test_health_ready_metrics(client):
    assert client.get("/health").json()["service"] == "orders"
    assert client.get("/ready").status_code == 200
    assert "orders_created_total" in client.get("/metrics").text


def test_merge_lines_sums_duplicates_in_order():
    o = OrderCreate(items=[{"product_id": 2, "quantity": 1}, {"product_id": 1, "quantity": 2},
                           {"product_id": 2, "quantity": 3}])
    assert merge_lines(o) == [(2, 4), (1, 2)]


def test_orders_require_auth(client):
    assert client.get("/orders").status_code == 401
    assert client.post("/orders", json={"items": []}).status_code == 401


def test_service_token_cannot_use_orders_api(client):
    assert client.get("/orders", headers=auth("x", "service")).status_code == 403


def test_create_order_confirms_and_reserves(client, catalog):
    r = place(client, [{"product_id": 1, "quantity": 2}, {"product_id": 2, "quantity": 1}])
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "confirmed" and body["user_id"] == "1"
    assert body["total_cents"] == 2 * 1200 + 2500
    assert [i["product_name"] for i in body["items"]] == ["Mug", "Shirt"]
    assert catalog.stock(1) == 8 and catalog.stock(2) == 4


def test_duplicate_lines_are_merged_into_one_reservation(client, catalog):
    r = place(client, [{"product_id": 1, "quantity": 1}, {"product_id": 1, "quantity": 2}])
    assert r.status_code == 201 and len(r.json()["items"]) == 1 and r.json()["items"][0]["quantity"] == 3
    assert catalog.stock(1) == 7


def test_request_id_and_service_token_forwarded_to_catalog(client, catalog):
    client.post("/orders", json={"items": [{"product_id": 1, "quantity": 1}]},
                headers={**auth("1"), "X-Request-ID": "trace-42"})
    assert catalog.seen_headers[0]["x-request-id"] == "trace-42"


@pytest.mark.parametrize("items", [
    [], [{"product_id": 1, "quantity": 0}], [{"product_id": 0, "quantity": 1}],
    [{"product_id": 1, "quantity": 1001}], [{"product_id": 1}], [{"product_id": 1, "quantity": 1}] * 51,
])
def test_create_validation(client, items):
    assert place(client, items).status_code == 422


def test_insufficient_stock_returns_409_and_nothing_reserved(client, catalog):
    r = place(client, [{"product_id": 1, "quantity": 11}])
    assert r.status_code == 409 and "Insufficient" in r.json()["detail"]
    assert catalog.stock(1) == 10


def test_compensation_releases_earlier_lines_when_later_line_fails(client, catalog):
    r = place(client, [{"product_id": 1, "quantity": 3}, {"product_id": 2, "quantity": 99}])
    assert r.status_code == 409
    assert catalog.stock(1) == 10 and catalog.stock(2) == 5  # product 1 was reserved then released
    assert ("POST", "/internal/reservations/order-%d-1/release" % r.json()["order_id"]) in catalog.calls


def test_failed_order_is_recorded_as_failed(client, catalog):
    r = place(client, [{"product_id": 1, "quantity": 1}, {"product_id": 999, "quantity": 1}])
    assert r.status_code == 404
    order = client.get(f"/orders/{r.json()['order_id']}", headers=auth("1")).json()
    assert order["status"] == "failed" and "not found" in order["failure_reason"] and order["items"] == []


def test_catalog_5xx_gives_503_and_compensates(client, catalog):
    catalog.fail_reserve_for = {2}
    r = place(client, [{"product_id": 1, "quantity": 2}, {"product_id": 2, "quantity": 1}])
    assert r.status_code == 503 and catalog.stock(1) == 10


def test_catalog_timeout_after_reserve_is_still_compensated(client, catalog):
    catalog.timeout_reserve_for = {1}
    r = place(client, [{"product_id": 1, "quantity": 4}])
    assert r.status_code == 503
    assert catalog.stock(1) == 10  # reservation made by the timed-out call was released


def test_compensation_failure_is_reported_in_reason(client, catalog):
    catalog.fail_release = True
    r = place(client, [{"product_id": 1, "quantity": 1}, {"product_id": 2, "quantity": 99}])
    assert r.status_code == 409 and "stock release failed" in r.json()["failure_reason"]
    assert 'orders_compensations_total{result="failed"} 2.0' in client.get("/metrics").text


def test_get_own_order(client):
    oid = place(client, [{"product_id": 1, "quantity": 1}]).json()["id"]
    r = client.get(f"/orders/{oid}", headers=auth("1"))
    assert r.status_code == 200 and r.json()["id"] == oid


def test_other_users_order_is_404(client):
    oid = place(client, [{"product_id": 1, "quantity": 1}]).json()["id"]
    assert client.get(f"/orders/{oid}", headers=auth("2")).status_code == 404
    assert client.post(f"/orders/{oid}/cancel", headers=auth("2")).status_code == 404
    assert client.post(f"/orders/{oid}/pay", headers=auth("2")).status_code == 404


def test_admin_can_read_any_order(client):
    oid = place(client, [{"product_id": 1, "quantity": 1}]).json()["id"]
    assert client.get(f"/orders/{oid}", headers=auth("99", "admin")).status_code == 200


def test_list_only_own_orders_newest_first(client):
    a = place(client, [{"product_id": 1, "quantity": 1}], auth("1")).json()["id"]
    b = place(client, [{"product_id": 1, "quantity": 1}], auth("1")).json()["id"]
    place(client, [{"product_id": 1, "quantity": 1}], auth("2"))
    ids = [o["id"] for o in client.get("/orders", headers=auth("1")).json()]
    assert ids == [b, a]
    assert len(client.get("/orders", headers=auth("99", "admin")).json()) == 3


def test_list_status_filter_and_validation(client):
    place(client, [{"product_id": 1, "quantity": 1}])
    place(client, [{"product_id": 999, "quantity": 1}])
    h = auth("1")
    assert len(client.get("/orders", params={"status": "failed"}, headers=h).json()) == 1
    assert client.get("/orders", params={"status": "nonsense"}, headers=h).status_code == 422
    assert client.get("/orders", params={"limit": 0}, headers=h).status_code == 422


def test_get_unknown_order_404(client):
    assert client.get("/orders/12345", headers=auth("1")).status_code == 404


def test_pay_then_cannot_pay_twice(client):
    oid = place(client, [{"product_id": 1, "quantity": 1}]).json()["id"]
    assert client.post(f"/orders/{oid}/pay", headers=auth("1")).json()["status"] == "paid"
    assert client.post(f"/orders/{oid}/pay", headers=auth("1")).status_code == 409


def test_cancel_releases_stock(client, catalog):
    oid = place(client, [{"product_id": 1, "quantity": 4}]).json()["id"]
    assert catalog.stock(1) == 6
    r = client.post(f"/orders/{oid}/cancel", headers=auth("1"))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert catalog.stock(1) == 10
    assert client.post(f"/orders/{oid}/cancel", headers=auth("1")).status_code == 409


def test_cancel_fails_closed_when_release_fails(client, catalog):
    oid = place(client, [{"product_id": 1, "quantity": 4}]).json()["id"]
    catalog.fail_release = True
    assert client.post(f"/orders/{oid}/cancel", headers=auth("1")).status_code == 503
    assert client.get(f"/orders/{oid}", headers=auth("1")).json()["status"] == "confirmed"


def test_admin_status_flow_and_guards(client):
    oid = place(client, [{"product_id": 1, "quantity": 1}]).json()["id"]
    admin = auth("99", "admin")
    assert client.put(f"/orders/{oid}/status", json={"status": "shipped"}, headers=admin).status_code == 409
    client.post(f"/orders/{oid}/pay", headers=auth("1"))
    assert client.put(f"/orders/{oid}/status", json={"status": "shipped"}, headers=auth("1")).status_code == 403
    assert client.put(f"/orders/{oid}/status", json={"status": "shipped"}, headers=admin).json()["status"] == "shipped"
    assert client.put(f"/orders/{oid}/status", json={"status": "delivered"}, headers=admin).json()["status"] == "delivered"
    assert client.put(f"/orders/{oid}/status", json={"status": "bogus"}, headers=admin).status_code == 422
    assert client.put("/orders/999/status", json={"status": "shipped"}, headers=admin).status_code == 404


def test_shipped_order_cannot_be_cancelled(client):
    oid = place(client, [{"product_id": 1, "quantity": 1}]).json()["id"]
    client.post(f"/orders/{oid}/pay", headers=auth("1"))
    client.put(f"/orders/{oid}/status", json={"status": "shipped"}, headers=auth("99", "admin"))
    assert client.post(f"/orders/{oid}/cancel", headers=auth("1")).status_code == 409
