"""Hand-written fragments of patch B, so detect can be built before the adapters."""
from ruledrift.model import Fragment, Location

READY_NOT_HOLD = ("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold")))


def _frag(line: int, symbol: str) -> Fragment:
    return Fragment(
        language="python",
        loc=Location("dispatch.py", line, line),
        span=(0, 0),
        symbol=symbol,
        form="accept",
        tree=READY_NOT_HOLD,
        bindings=(("$0", "o"),),
        text="o.ready and not o.hold",
    )


PATCH_B = [_frag(4, "portal"), _frag(5, "api"), _frag(6, "batch")]
