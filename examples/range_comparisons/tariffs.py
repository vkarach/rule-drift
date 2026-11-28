"""Two rules share every term except one comparison on the same field.

RuleDrift reports each pair as RD002 ("comparison differs") with a concrete input
on which they disagree. A reviewer decides whether the thresholds are meant to differ;
if they are, the shared part (`resident`, `enabled`) can still be extracted.
"""


def child_ticket(person):
    return person.age < 12 and person.resident


def senior_ticket(person):
    return person.age >= 65 and person.resident


def heating_on(sensor):
    return sensor.temp < 10 and sensor.enabled


def cooling_on(sensor):
    return sensor.temp > 30 and sensor.enabled
