"""One refund rule, defined once and reused by every channel."""


def can_refund(order):
    return order.paid and not order.shipped and order.days_since_purchase <= 30
