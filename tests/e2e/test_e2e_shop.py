"""End-to-end scenarios through the gateway against real auth, catalog and orders apps (all in-process)."""
import pytest

from conftest import admin_headers, signup, stock_of

pytestmark = pytest.mark.anyio


async def test_register_login_and_me_through_gateway(stack):
    h = await signup(stack.client)
    me = await stack.client.get("/api/auth/me", headers=h)
    assert me.status_code == 200 and me.json()["email"] == "alice@example.com" and me.json()["role"] == "user"


async def test_login_with_wrong_password_is_401(stack):
    await signup(stack.client)
    r = await stack.client.post("/api/auth/login", json={"email": "alice@example.com", "password": "wrong-pass"})
    assert r.status_code == 401


async def test_list_products_is_public(stack):
    r = await stack.client.get("/api/products")
    assert r.status_code == 200 and r.json()["total"] == 3
    assert (await stack.client.get("/api/products/1")).json()["sku"] == "MUG-001"


async def test_create_order_decrements_stock_and_totals(stack):
    h = await signup(stack.client)
    assert await stock_of(stack.client, 1) == 50
    r = await stack.client.post("/api/orders", headers=h, json={"items": [
        {"product_id": 1, "quantity": 3}, {"product_id": 2, "quantity": 2}]})
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["status"] == "confirmed" and order["total_cents"] == 3 * 1200 + 2 * 2500
    assert await stock_of(stack.client, 1) == 47 and await stock_of(stack.client, 2) == 28
    fetched = await stack.client.get(f"/api/orders/{order['id']}", headers=h)
    assert fetched.status_code == 200 and fetched.json()["items"][0]["product_name"] == "Ceramic Mug"


async def test_orders_require_login(stack):
    assert (await stack.client.post("/api/orders", json={"items": [{"product_id": 1, "quantity": 1}]})).status_code == 401


async def test_insufficient_stock_rejected_and_stock_untouched(stack):
    h = await signup(stack.client)
    r = await stack.client.post("/api/orders", headers=h, json={"items": [{"product_id": 1, "quantity": 51}]})
    assert r.status_code == 409
    assert await stock_of(stack.client, 1) == 50


async def test_compensation_when_second_line_lacks_stock(stack):
    h = await signup(stack.client)
    r = await stack.client.post("/api/orders", headers=h, json={"items": [
        {"product_id": 1, "quantity": 10}, {"product_id": 3, "quantity": 500}]})
    assert r.status_code == 409
    assert await stock_of(stack.client, 1) == 50 and await stock_of(stack.client, 3) == 200
    failed = (await stack.client.get(f"/api/orders/{r.json()['order_id']}", headers=h)).json()
    assert failed["status"] == "failed" and failed["items"] == []


async def test_compensation_when_catalog_dies_mid_order(stack):
    h = await signup(stack.client)
    reserve_calls = []

    def fail_second_reserve(request):
        if request.url.path == "/internal/reservations":
            reserve_calls.append(1)
            return len(reserve_calls) == 2
        return False

    stack.orders_to_catalog.fail_when = fail_second_reserve
    r = await stack.client.post("/api/orders", headers=h, json={"items": [
        {"product_id": 1, "quantity": 5}, {"product_id": 2, "quantity": 5}]})
    assert r.status_code == 503
    assert await stock_of(stack.client, 1) == 50 and await stock_of(stack.client, 2) == 30
    released = [c for c in stack.orders_to_catalog.calls if c[1].endswith("/release")]
    assert released, "first reservation must have been released"


async def test_other_users_order_is_404_and_lists_are_isolated(stack):
    alice = await signup(stack.client, "alice@example.com")
    bob = await signup(stack.client, "bob@example.com")
    order = (await stack.client.post("/api/orders", headers=alice,
                                     json={"items": [{"product_id": 3, "quantity": 1}]})).json()
    assert (await stack.client.get(f"/api/orders/{order['id']}", headers=bob)).status_code == 404
    assert (await stack.client.post(f"/api/orders/{order['id']}/cancel", headers=bob)).status_code == 404
    assert (await stack.client.get("/api/orders", headers=bob)).json() == []
    assert len((await stack.client.get("/api/orders", headers=alice)).json()) == 1
    assert (await stack.client.get(f"/api/orders/{order['id']}", headers=alice)).status_code == 200


async def test_admin_sees_other_users_orders(stack):
    alice = await signup(stack.client)
    order = (await stack.client.post("/api/orders", headers=alice,
                                     json={"items": [{"product_id": 3, "quantity": 1}]})).json()
    admin = await admin_headers(stack.client)
    assert (await stack.client.get(f"/api/orders/{order['id']}", headers=admin)).status_code == 200


async def test_cancel_restores_stock_and_pay_flow(stack):
    h = await signup(stack.client)
    order = (await stack.client.post("/api/orders", headers=h,
                                     json={"items": [{"product_id": 2, "quantity": 4}]})).json()
    assert await stock_of(stack.client, 2) == 26
    paid = await stack.client.post(f"/api/orders/{order['id']}/pay", headers=h)
    assert paid.json()["status"] == "paid"
    cancelled = await stack.client.post(f"/api/orders/{order['id']}/cancel", headers=h)
    assert cancelled.json()["status"] == "cancelled" and await stock_of(stack.client, 2) == 30


async def test_admin_only_product_writes(stack):
    user = await signup(stack.client)
    admin = await admin_headers(stack.client)
    body = {"sku": "NEW-1", "name": "Gadget", "price_cents": 100, "stock": 1}
    assert (await stack.client.post("/api/products", json=body)).status_code == 401
    assert (await stack.client.post("/api/products", json=body, headers=user)).status_code == 403
    assert (await stack.client.patch("/api/products/1", json={"price_cents": 1}, headers=user)).status_code == 403
    assert (await stack.client.delete("/api/products/1", headers=user)).status_code == 403
    created = await stack.client.post("/api/products", json=body, headers=admin)
    assert created.status_code == 201
    assert (await stack.client.patch(f"/api/products/{created.json()['id']}", json={"price_cents": 5},
                                     headers=admin)).json()["price_cents"] == 5
    assert (await stack.client.delete(f"/api/products/{created.json()['id']}", headers=admin)).status_code == 204


async def test_user_cannot_promote_self_via_register_or_reach_admin_endpoints(stack):
    user = await signup(stack.client)
    assert (await stack.client.get("/api/auth/users", headers=user)).status_code == 403


async def test_internal_stock_api_not_reachable_via_gateway_and_needs_service_role(stack):
    user = await signup(stack.client)
    body = {"reservation_id": "x", "product_id": 1, "quantity": 1}
    assert (await stack.client.post("/internal/reservations", json=body, headers=user)).status_code == 404
    direct = await stack.catalog_client.post("/internal/reservations", json=body, headers=user)
    assert direct.status_code == 403
    assert await stock_of(stack.client, 1) == 50


async def test_forged_token_rejected_at_gateway(stack):
    import jwt
    forged = jwt.encode({"sub": "1", "role": "admin", "iss": "microservices-shop", "exp": 9999999999},
                        "attacker-secret-attacker-secret-0000", algorithm="HS256")
    r = await stack.client.post("/api/products", json={}, headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 401


async def test_rate_limit_429(small_limit_stack):
    codes = [(await small_limit_stack.client.get("/api/products")).status_code for _ in range(7)]
    assert codes[:5] == [200] * 5 and codes[5:] == [429, 429]
    r = await small_limit_stack.client.get("/api/products")
    assert int(r.headers["retry-after"]) >= 1


async def test_circuit_breaker_opens_when_catalog_is_down(breaker_stack):
    s = breaker_stack
    h = await signup(s.client)
    s.gateway_to_catalog.down = True
    assert [(await s.client.get("/api/products")).status_code for _ in range(3)] == [502, 502, 502]
    calls_before = len(s.gateway_to_catalog.calls)
    r = await s.client.get("/api/products")
    assert r.status_code == 503 and "retry-after" in r.headers
    assert len(s.gateway_to_catalog.calls) == calls_before  # breaker short-circuited, catalog not contacted
    # other services keep working
    assert (await s.client.get("/api/auth/me", headers=h)).status_code == 200
    assert (await s.client.get("/api/orders", headers=h)).status_code == 200
    metrics = (await s.client.get("/metrics")).text
    assert 'gateway_circuit_breaker_state{upstream="catalog"} 1.0' in metrics


async def test_health_aggregate_reports_each_service(stack):
    r = await stack.client.get("/health")
    assert r.status_code == 200
    assert {k: v["status"] for k, v in r.json()["upstreams"].items()} == {"auth": "ok", "catalog": "ok", "orders": "ok"}
    stack.gateway_to_catalog.down = True
    r = await stack.client.get("/health")
    assert r.status_code == 503 and r.json()["upstreams"]["catalog"]["status"] == "down"


async def test_request_id_flows_through_gateway(stack):
    r = await stack.client.get("/api/products", headers={"X-Request-ID": "e2e-trace-1"})
    assert r.headers["x-request-id"] == "e2e-trace-1"


async def test_gateway_metrics_after_traffic(stack):
    await stack.client.get("/api/products")
    text = (await stack.client.get("/metrics")).text
    assert 'gateway_upstream_requests_total{status="200",upstream="catalog"}' in text
    assert "http_request_duration_seconds_bucket" in text
