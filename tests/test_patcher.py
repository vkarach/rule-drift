"""Unit & acceptance tests for Stage 4 X1 patcher (Cases E1, E2, E4)."""

import pytest

from ruledrift.experiment.patcher import PatchError, patch_files, resolve_candidate_object
from ruledrift.model import Fragment, Location


def _span_of(source: str, needle: str) -> tuple[int, int]:
    raw = source.encode("utf-8")
    start = raw.index(needle.encode("utf-8"))
    return (start, start + len(needle.encode("utf-8")))


def test_e1_patch_single_shared_js_accept():
    src = "const canDispatch = o =>\n  o.ready && !o.hold;\n"
    cond = "o.ready && !o.hold"
    frag = Fragment(
        language="javascript",
        loc=Location("dispatch.js", 2, 2),
        span=_span_of(src, cond),
        symbol="canDispatch",
        form="accept",
        tree=("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold"))),
        bindings=(("$0", "o"),),
        text=cond,
    )
    res = patch_files({"dispatch.js": src}, [frag], "label")
    assert "(o.ready && !o.hold) && o.label" in res.patched_files["dispatch.js"]
    assert "--- a/dispatch.js" in res.unified_diff
    assert "+++ b/dispatch.js" in res.unified_diff
    assert "+  (o.ready && !o.hold) && o.label;" in res.unified_diff


def test_e4_renamed_objects_and_reject_guard_js():
    portal_src = "export const portal = order => order.ready && !order.hold;\n"
    api_src = (
        "export function api(req) {\n"
        "  if (!req.ready) return false;\n"
        "  if (req.hold) return false;\n"
        "  return true;\n"
        "}\n"
    )
    batch_src = "export const batch = job => !(job.hold || !job.ready);\n"

    f_portal = Fragment(
        language="javascript",
        loc=Location("portal.js", 1, 1),
        span=_span_of(portal_src, "order.ready && !order.hold"),
        symbol="portal",
        form="accept",
        tree=("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold"))),
        bindings=(("$0", "order"),),
        text="order.ready && !order.hold",
    )
    f_api = Fragment(
        language="javascript",
        loc=Location("api.js", 2, 3),
        span=_span_of(api_src, "req.hold"),
        symbol="api",
        form="reject",
        tree=("or", ("not", ("attr", "$0", "ready")), ("attr", "$0", "hold")),
        bindings=(("$0", "req"),),
        text="if (!req.ready) return false; if (req.hold) return false;",
    )
    f_batch = Fragment(
        language="javascript",
        loc=Location("batch.js", 1, 1),
        span=_span_of(batch_src, "!(job.hold || !job.ready)"),
        symbol="batch",
        form="accept",
        tree=("not", ("or", ("attr", "$0", "hold"), ("not", ("attr", "$0", "ready")))),
        bindings=(("$0", "job"),),
        text="!(job.hold || !job.ready)",
    )

    res = patch_files(
        {"portal.js": portal_src, "api.js": api_src, "batch.js": batch_src},
        [f_portal, f_api, f_batch],
        "label",
    )
    assert "(order.ready && !order.hold) && order.label" in res.patched_files["portal.js"]
    assert "if ((req.hold) || !req.label) return false;" in res.patched_files["api.js"]
    assert "(!(job.hold || !job.ready)) && job.label" in res.patched_files["batch.js"]
    assert res.patched_locations == ("api.js:2", "batch.js:1", "portal.js:1")


def test_python_accept_and_reject_guards_executed_live():
    src = (
        "def portal(order):\n"
        "    return order.ready and not order.hold\n"
        "\n"
        "def api(req):\n"
        "    if not req.ready:\n"
        "        return False\n"
        "    if req.hold:\n"
        "        return False\n"
        "    return True\n"
    )
    f1 = Fragment(
        language="python",
        loc=Location("dispatch.py", 2, 2),
        span=_span_of(src, "order.ready and not order.hold"),
        symbol="portal",
        form="accept",
        tree=("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold"))),
        bindings=(("$0", "order"),),
        text="order.ready and not order.hold",
    )
    f2 = Fragment(
        language="python",
        loc=Location("dispatch.py", 5, 7),
        span=_span_of(src, "req.hold"),
        symbol="api",
        form="reject",
        tree=("or", ("not", ("attr", "$0", "ready")), ("attr", "$0", "hold")),
        bindings=(("$0", "req"),),
        text="req.hold",
    )
    res = patch_files({"dispatch.py": src}, [f1, f2], "label")
    patched = res.patched_files["dispatch.py"]
    assert "return (order.ready and not order.hold) and order.label" in patched
    assert "if (req.hold) or not req.label:" in patched

    ns: dict[str, object] = {}
    exec(patched, ns)  # noqa: S102

    class Order:
        def __init__(self, ready: bool, hold: bool, label: bool) -> None:
            self.ready = ready
            self.hold = hold
            self.label = label

    portal_fn = ns["portal"]
    api_fn = ns["api"]
    assert callable(portal_fn) and callable(api_fn)
    assert portal_fn(Order(True, False, True)) is True
    assert portal_fn(Order(True, False, False)) is False
    assert api_fn(Order(True, False, True)) is True
    assert api_fn(Order(True, False, False)) is False
    assert api_fn(Order(False, False, True)) is False
    assert api_fn(Order(True, True, True)) is False


def test_ambiguous_or_missing_candidate_object_raises_patch_error():
    ambiguous = Fragment(
        language="python",
        loc=Location("x.py", 1, 1),
        span=(0, 10),
        symbol="f",
        form="accept",
        tree=("and", ("attr", "$0", "ready"), ("attr", "$1", "active")),
        bindings=(("$0", "order"), ("$1", "user")),
        text="",
    )
    with pytest.raises(PatchError, match="ambiguous"):
        resolve_candidate_object(ambiguous)

    missing = Fragment(
        language="python",
        loc=Location("x.py", 1, 1),
        span=(0, 10),
        symbol="f",
        form="accept",
        tree=("and", ("attr", "$0", "ready"), ("attr", "$0", "active")),
        bindings=(),
        text="",
    )
    with pytest.raises(PatchError, match="no candidate object"):
        resolve_candidate_object(missing)


def test_optional_attr_resolves_candidate_object_with_extra_binding():
    frag = Fragment(
        language="javascript",
        loc=Location("dispatch.js", 3, 3),
        span=(0, 20),
        symbol="portal",
        form="accept",
        tree=("and", ("optional_attr", "$0", "ready"), ("not", ("optional_attr", "$0", "hold"))),
        bindings=(("$0", "order"), ("$1", "ctx")),
        text="order?.ready && !order?.hold",
    )
    assert resolve_candidate_object(frag) == "order"
