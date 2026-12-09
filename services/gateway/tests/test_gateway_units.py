import pytest

from gateway_service.breaker import CLOSED, HALF_OPEN, OPEN, CircuitBreaker
from gateway_service.ratelimit import TokenBucketLimiter
from gateway_service.routes import ROUTES, Route, has_dot_segments, match_route
from conftest import FakeClock


# ---- circuit breaker
def make_breaker(clock, threshold=3, reset=10.0, events=None):
    cb = (lambda n, s: events.append(s)) if events is not None else None
    return CircuitBreaker("x", threshold, reset, clock, cb)


def test_breaker_starts_closed_and_allows():
    b = make_breaker(FakeClock())
    assert b.state == CLOSED and b.allow()


def test_breaker_opens_after_threshold_consecutive_failures():
    b = make_breaker(FakeClock())
    for _ in range(2):
        b.record_failure()
    assert b.state == CLOSED
    b.record_failure()
    assert b.state == OPEN and not b.allow()


def test_breaker_success_resets_failure_count():
    b = make_breaker(FakeClock())
    b.record_failure(); b.record_failure(); b.record_success(); b.record_failure(); b.record_failure()
    assert b.state == CLOSED


def test_breaker_half_open_after_timeout_allows_single_trial():
    clock = FakeClock()
    b = make_breaker(clock)
    for _ in range(3):
        b.record_failure()
    clock.advance(10)
    assert b.allow() and b.state == HALF_OPEN
    assert not b.allow()  # only one trial in flight


def test_breaker_trial_success_closes():
    clock = FakeClock()
    b = make_breaker(clock)
    for _ in range(3):
        b.record_failure()
    clock.advance(10); b.allow(); b.record_success()
    assert b.state == CLOSED and b.allow()


def test_breaker_trial_failure_reopens_and_restarts_timer():
    clock = FakeClock()
    b = make_breaker(clock)
    for _ in range(3):
        b.record_failure()
    clock.advance(10); b.allow(); b.record_failure()
    assert b.state == OPEN
    clock.advance(5)
    assert not b.allow()
    clock.advance(5)
    assert b.allow()


def test_breaker_lost_trial_expires():
    clock = FakeClock()
    b = make_breaker(clock)
    for _ in range(3):
        b.record_failure()
    clock.advance(10); assert b.allow()
    clock.advance(10)
    assert b.allow()  # previous trial never reported back


def test_breaker_state_change_callback_and_retry_after():
    clock, events = FakeClock(), []
    b = make_breaker(clock, events=events)
    for _ in range(3):
        b.record_failure()
    assert b.retry_after() == 10
    clock.advance(10); b.allow(); b.record_success()
    assert events == [OPEN, HALF_OPEN, CLOSED]


# ---- rate limiter
def test_limiter_allows_burst_then_blocks():
    lim = TokenBucketLimiter(3, 1.0, FakeClock())
    assert [lim.check("a").allowed for _ in range(4)] == [True, True, True, False]


def test_limiter_remaining_and_retry_after():
    lim = TokenBucketLimiter(2, 0.5, FakeClock())
    assert lim.check("a").remaining == 1
    lim.check("a")
    d = lim.check("a")
    assert not d.allowed and d.retry_after == 2 and d.remaining == 0


def test_limiter_refills_over_time():
    clock = FakeClock()
    lim = TokenBucketLimiter(1, 1.0, clock)
    lim.check("a")
    assert not lim.check("a").allowed
    clock.advance(1.0)
    assert lim.check("a").allowed


def test_limiter_does_not_exceed_capacity_after_long_idle():
    clock = FakeClock()
    lim = TokenBucketLimiter(2, 1.0, clock)
    lim.check("a"); clock.advance(1000)
    assert [lim.check("a").allowed for _ in range(3)] == [True, True, False]


def test_limiter_keys_are_independent():
    lim = TokenBucketLimiter(1, 1.0, FakeClock())
    lim.check("a")
    assert not lim.check("a").allowed and lim.check("b").allowed


def test_limiter_prunes_idle_keys_and_bounds_memory():
    clock = FakeClock()
    lim = TokenBucketLimiter(5, 100.0, clock, max_keys=10)
    for i in range(10):
        lim.check(f"k{i}")
    clock.advance(1)
    lim.check("new")
    assert len(lim) <= 10
    for i in range(50):
        lim.check(f"busy{i}")  # none refill before next call at the same instant
    assert len(lim) <= 10


def test_limiter_rejects_bad_config():
    with pytest.raises(ValueError):
        TokenBucketLimiter(0, 1.0)


# ---- routes
@pytest.mark.parametrize("path,expected", [
    ("/api/auth/login", "auth"), ("/api/products", "catalog"), ("/api/products/5", "catalog"),
    ("/api/orders/3/cancel", "orders"),
])
def test_match_route(path, expected):
    assert match_route(path).upstream == expected


@pytest.mark.parametrize("path", ["/", "/api", "/api/productsX", "/internal/reservations", "/api/ordersx/1"])
def test_no_route(path):
    assert match_route(path) is None


def test_upstream_path_rewrite():
    r = {x.prefix: x for x in ROUTES}
    assert r["/api/products"].upstream_path("/api/products/7") == "/products/7"
    assert r["/api/products"].upstream_path("/api/products") == "/products"
    assert r["/api/auth"].upstream_path("/api/auth/login") == "/login"
    assert r["/api/auth"].upstream_path("/api/auth") == "/"


def test_public_rules():
    r = {x.prefix: x for x in ROUTES}
    assert r["/api/products"].is_public("GET", "/api/products/1")
    assert not r["/api/products"].is_public("POST", "/api/products")
    assert r["/api/auth"].is_public("POST", "/api/auth/login")
    assert not r["/api/auth"].is_public("GET", "/api/auth/me")
    assert not r["/api/orders"].is_public("GET", "/api/orders")


def test_longest_prefix_wins():
    routes = (Route("/a", "x", ""), Route("/a/b", "y", ""))
    assert match_route("/a/b/c", routes).upstream == "y"


def test_dot_segments():
    assert has_dot_segments("/api/products/../x") and has_dot_segments("/a/./b")
    assert not has_dot_segments("/api/products/1.5")
