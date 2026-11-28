"""A condition and its opposite are two halves of one decision, not drifted copies.

Known false positive: RuleDrift currently reports each pair as RD002
("comparison differs"), although the two conditions never hold at the same time.
"""


def adult_flow(person):
    return person.age >= 18 and person.verified


def minor_flow(person):
    return person.age < 18 and person.verified


def remind_to_ship(order):
    return order.status == "paid" and order.total > 100


def remind_to_pay(order):
    return order.status != "paid" and order.total > 100
