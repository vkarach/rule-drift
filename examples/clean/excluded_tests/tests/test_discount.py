from types import SimpleNamespace

from discount import has_discount


def expected(c):
    return c.member and c.orders_count >= 5


def expected_again(c):
    return c.member and c.orders_count >= 5


def test_member_with_orders():
    c = SimpleNamespace(member=True, orders_count=7)
    assert has_discount(c) == expected(c) == expected_again(c)
