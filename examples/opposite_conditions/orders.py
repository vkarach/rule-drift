"""A condition and its opposite, each written out in full with the shared terms copied.

RuleDrift reports each pair as RD002 ("comparison differs"). The shared terms
(`verified`, `total > 100`) live in two places and can drift apart on the next change.
"""


def adult_flow(person):
    return person.age >= 18 and person.verified


def minor_flow(person):
    return person.age < 18 and person.verified


def remind_to_ship(order):
    return order.status == "paid" and order.total > 100


def remind_to_pay(order):
    return order.status != "paid" and order.total > 100
