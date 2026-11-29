"""Several rules in one project, none of them repeated."""


def can_checkout(cart):
    return cart.items and not cart.locked and cart.total > 0


def can_cancel(order):
    return order.status == "pending" and not order.shipped


def needs_review(review):
    return review.rating <= 2 or review.reported


def is_vip(customer):
    return customer.orders_count >= 50 and customer.years >= 3
