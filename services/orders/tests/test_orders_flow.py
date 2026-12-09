import pytest

from orders_service import flow


def test_happy_path_transitions_allowed():
    chain = [flow.PENDING, flow.CONFIRMED, flow.PAID, flow.SHIPPED, flow.DELIVERED]
    for a, b in zip(chain, chain[1:]):
        assert flow.can_transition(a, b)


@pytest.mark.parametrize("a,b", [
    (flow.PENDING, flow.PAID), (flow.CONFIRMED, flow.SHIPPED), (flow.SHIPPED, flow.CANCELLED),
    (flow.DELIVERED, flow.CANCELLED), (flow.CANCELLED, flow.CONFIRMED), (flow.FAILED, flow.CONFIRMED),
    (flow.PAID, flow.CONFIRMED), ("bogus", flow.PAID),
])
def test_invalid_transitions(a, b):
    assert not flow.can_transition(a, b)


def test_cancel_allowed_only_before_shipping():
    assert flow.can_transition(flow.CONFIRMED, flow.CANCELLED) and flow.can_transition(flow.PAID, flow.CANCELLED)


@pytest.mark.parametrize("s", [flow.DELIVERED, flow.CANCELLED, flow.FAILED])
def test_terminal_states(s):
    assert flow.is_terminal(s)


def test_non_terminal_states():
    assert not flow.is_terminal(flow.PAID)
