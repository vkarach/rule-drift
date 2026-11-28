"""Patch A from the slides: the dispatch rule is defined once."""


def can_dispatch(o):
    return o.ready and not o.hold


checks = {
    "portal": can_dispatch,
    "api": can_dispatch,
    "batch": can_dispatch,
}
