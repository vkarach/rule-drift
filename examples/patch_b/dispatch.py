"""Patch B from the slides: the same dispatch rule is copied into every path."""

checks = {
    "portal": lambda o: o.ready and not o.hold,
    "api": lambda o: o.ready and not o.hold,
    "batch": lambda o: o.ready and not o.hold,
}
