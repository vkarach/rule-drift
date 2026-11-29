"""The production rule is defined once; tests repeat it on purpose and are excluded by config."""


def has_discount(customer):
    return customer.member and customer.orders_count >= 5
