"""Branches of one function look alike, but they are one decision, not copies of a rule."""


def shipping_price(order):
    if order.express and order.weight > 20:
        return 40
    elif order.express and order.weight > 5:
        return 25
    elif order.express:
        return 15
    return 5
