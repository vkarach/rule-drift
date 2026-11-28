"""Disjoint numeric ranges are different rules, not drifted copies.

Known false positive: RuleDrift currently reports these pairs as RD002
("comparison differs"), although no input satisfies both conditions.
"""


def child_ticket(person):
    return person.age < 12 and person.resident


def senior_ticket(person):
    return person.age >= 65 and person.resident


def heating_on(sensor):
    return sensor.temp < 10 and sensor.enabled


def cooling_on(sensor):
    return sensor.temp > 30 and sensor.enabled
