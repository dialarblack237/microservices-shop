import pytest

from conftest import bearer, token


def test_livez_and_metrics(gw):
    assert gw.get("/livez").json() == {"status": "ok", "service": "gateway"}
    assert "gateway_circuit_breaker_state" in gw.get("/metrics").text


def test_health_aggregate_all_ok(gw):
    r = gw.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert set(r.json()["upstreams"]) == {"auth", "catalog", "orders"}


def test_health_aggregate_degraded_when_upstream_unhealthy(gw, ups):
    ups.health["orders"] = 503
    r = gw.get("/health")
    assert r.status_code == 503 and r.json()["status"] == "degraded"
    assert r.json()["upstreams"]["orders"]["status"] == "down" and r.json()["upstreams"]["auth"]["status"] == "ok"


def test_health_aggregate_degraded_when_upstream_unreachable(gw, ups):
    ups.mode["catalog"] = "connect"
    assert gw.get("/health").json()["upstreams"]["catalog"]["status"] == "down"


def test_unknown_route_404(gw):
    assert gw.get("/nope").status_code == 404
    assert gw.get("/internal/reservations").status_code == 404


def test_internal_endpoints_not_exposed(gw):
    assert gw.post("/api/orders/../../internal/reservations", headers=bearer()).status_code in (400, 404)
    assert gw.get("/api/products/%2e%2e/%2e%2e/internal/reservations").status_code == 400


def test_protected_route_requires_token(gw):
    r = gw.get("/api/orders")
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("hdr", [
    "Bearer garbage", "Basic abc", "Bearer",
    "Bearer " + token(secret="other-secret-other-secret-other-secret-1"),
    "Bearer " + token(ttl=-10),
])
def test_invalid_tokens_rejected(gw, hdr):
    assert gw.get("/api/orders", headers={"Authorization": hdr}).status_code == 401


def test_valid_token_is_proxied_with_rewritten_path(gw, ups):
    r = gw.get("/api/orders/5", params={"a": "1", "b": "x y"}, headers=bearer())
    assert r.status_code == 200
    assert r.json()["upstream"] == "orders" and r.json()["path"] == "/orders/5"
    assert "a=1" in r.json()["query"] and "b=x" in r.json()["query"]
    assert ups.last("orders").headers["authorization"].startswith("Bearer ")


def test_post_body_and_method_forwarded(gw):
    r = gw.post("/api/orders", content='{"items":[]}', headers={**bearer(), "Content-Type": "application/json"})
    assert r.json()["method"] == "POST" and r.json()["body"] == '{"items":[]}'


def test_public_login_and_register_need_no_token(gw):
    assert gw.post("/api/auth/login", json={"email": "a@b.co", "password": "x"}).json()["path"] == "/login"
    assert gw.post("/api/auth/register", json={}).json()["path"] == "/register"


def test_auth_me_requires_token(gw):
    assert gw.get("/api/auth/me").status_code == 401
    assert gw.get("/api/auth/me", headers=bearer()).json()["path"] == "/me"


def test_product_reads_public_writes_protected(gw):
    assert gw.get("/api/products").status_code == 200
    assert gw.get("/api/products/9").json()["path"] == "/products/9"
    assert gw.post("/api/products", json={}).status_code == 401
    assert gw.delete("/api/products/1").status_code == 401
    assert gw.post("/api/products", json={}, headers=bearer(role="admin")).status_code == 200


def test_request_id_generated_propagated_and_returned(gw, ups):
    r = gw.get("/api/products")
    rid = r.headers["x-request-id"]
    assert len(rid) == 32 and ups.last("catalog").headers["x-request-id"] == rid


def test_client_request_id_is_propagated(gw, ups):
    r = gw.get("/api/products", headers={"X-Request-ID": "client-id-1"})
    assert r.headers["x-request-id"] == "client-id-1" and ups.last().headers["x-request-id"] == "client-id-1"


def test_malicious_request_id_replaced(gw, ups):
    r = gw.get("/api/products", headers={"X-Request-ID": "a b;c"})
    assert r.headers["x-request-id"] != "a b;c"


def test_forwarding_headers_and_hop_by_hop_stripped(gw, ups):
    r = gw.get("/api/products", headers={"X-Forwarded-For": "6.6.6.6", "Connection": "keep-alive"})
    req = ups.last("catalog")
    assert req.headers["x-forwarded-for"] == "testclient"  # spoofed value ignored unless TRUST_PROXY
    assert "connection" not in r.headers or r.headers["connection"] != "close"


def test_trust_proxy_uses_forwarded_for(make_gateway, ups):
    gw = make_gateway(trust_proxy=True)
    gw.get("/api/products", headers={"X-Forwarded-For": "9.9.9.9, 10.0.0.1"})
    assert ups.last("catalog").headers["x-forwarded-for"] == "9.9.9.9"


def test_response_headers_passthrough_including_multiple_cookies(gw):
    r = gw.get("/api/products")
    assert r.headers["x-upstream"] == "catalog"
    assert r.headers.get_list("set-cookie") == ["a=1", "b=2"]


def test_upstream_4xx_passthrough_does_not_trip_breaker(make_gateway, ups):
    gw = make_gateway(breaker_failure_threshold=2)
    for _ in range(5):
        assert gw.get("/api/products/missing").status_code == 404
    assert gw.get("/api/products").status_code == 200


def test_upstream_timeout_gives_504(gw, ups):
    ups.mode["catalog"] = "timeout"
    assert gw.get("/api/products").status_code == 504


def test_upstream_unreachable_gives_502(gw, ups):
    ups.mode["catalog"] = "connect"
    assert gw.get("/api/products").status_code == 502


def test_circuit_breaker_opens_then_recovers(make_gateway, ups, clock):
    gw = make_gateway(breaker_failure_threshold=3, breaker_reset_seconds=30)
    ups.mode["catalog"] = "500"
    assert [gw.get("/api/products").status_code for _ in range(3)] == [500, 500, 500]
    n = len(ups.requests)
    r = gw.get("/api/products")
    assert r.status_code == 503 and r.headers["retry-after"] == "30" and len(ups.requests) == n  # short-circuited
    assert gw.get("/api/orders", headers=bearer()).status_code == 200  # other upstreams unaffected
    ups.mode["catalog"] = "ok"
    clock.advance(31)
    assert gw.get("/api/products").status_code == 200  # half-open trial succeeds
    assert gw.get("/api/products").status_code == 200
    assert gw.app.state.breakers["catalog"].state == "closed"


def test_breaker_metrics_exposed(make_gateway, ups):
    gw = make_gateway(breaker_failure_threshold=1)
    ups.mode["orders"] = "connect"
    gw.get("/api/orders", headers=bearer())
    gw.get("/api/orders", headers=bearer())
    text = gw.get("/metrics").text
    assert 'gateway_circuit_breaker_state{upstream="orders"} 1.0' in text
    assert 'gateway_circuit_breaker_rejections_total{upstream="orders"} 1.0' in text


def test_rate_limit_429_with_retry_after(make_gateway):
    gw = make_gateway(rate_limit_capacity=3, rate_limit_per_second=0.5)
    codes = [gw.get("/api/products").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    r = gw.get("/api/products")
    assert r.headers["retry-after"] == "2" and r.headers["x-ratelimit-remaining"] == "0"


def test_rate_limit_recovers_with_time(make_gateway, clock):
    gw = make_gateway(rate_limit_capacity=1, rate_limit_per_second=1.0)
    gw.get("/api/products")
    assert gw.get("/api/products").status_code == 429
    clock.advance(1.0)
    assert gw.get("/api/products").status_code == 200


def test_rate_limit_exposes_remaining_header(make_gateway):
    gw = make_gateway(rate_limit_capacity=5)
    assert gw.get("/api/products").headers["x-ratelimit-remaining"] == "4"


def test_oversized_body_rejected_413(make_gateway, ups):
    gw = make_gateway(max_body_bytes=10)
    r = gw.post("/api/orders", content="x" * 50, headers=bearer())
    assert r.status_code == 413 and not [1 for n, _ in ups.requests if n == "orders"]


def test_metrics_label_by_route_prefix_and_count_upstream(gw):
    gw.get("/api/products/1"); gw.get("/api/products/2"); gw.get("/nope")
    text = gw.get("/metrics").text
    assert 'http_requests_total{method="GET",path="/api/products",service="gateway",status="200"} 2.0' in text
    assert 'path="unmatched"' in text
    assert 'gateway_upstream_requests_total{status="200",upstream="catalog"} 2.0' in text


def test_auth_failure_metric(gw):
    gw.get("/api/orders")
    assert "gateway_auth_failures_total 1.0" in gw.get("/metrics").text
