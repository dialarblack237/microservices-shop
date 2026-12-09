"""Order status flow (pure logic, no I/O)."""
from __future__ import annotations

PENDING = "pending"
CONFIRMED = "confirmed"
PAID = "paid"
SHIPPED = "shipped"
DELIVERED = "delivered"
CANCELLED = "cancelled"
FAILED = "failed"

ALL_STATUSES = (PENDING, CONFIRMED, PAID, SHIPPED, DELIVERED, CANCELLED, FAILED)

TRANSITIONS: dict[str, frozenset[str]] = {
    PENDING: frozenset({CONFIRMED, FAILED}),
    CONFIRMED: frozenset({PAID, CANCELLED}),
    PAID: frozenset({SHIPPED, CANCELLED}),
    SHIPPED: frozenset({DELIVERED}),
    DELIVERED: frozenset(),
    CANCELLED: frozenset(),
    FAILED: frozenset(),
}

# statuses in which stock is still held for the order
HOLDS_STOCK = frozenset({CONFIRMED, PAID, SHIPPED, DELIVERED})


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())


def is_terminal(status: str) -> bool:
    return not TRANSITIONS.get(status)
