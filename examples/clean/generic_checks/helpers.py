"""Generic plumbing checks without domain fields are not business rules."""


def both_missing(a, b):
    return a is None and b is None


def both_missing_again(x, y):
    return x is None and y is None


def neither(a, b):
    return not a and not b


def neither_again(left, right):
    return not left and not right
