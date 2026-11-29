import json

import pytest

from ruledrift import adapters
from ruledrift.cli import main
from ruledrift.model import Fragment, Location
from ruledrift.parsing import parse

CASE_10 = b"""function guarded(order) {
    if (!order.ready) return false;
    // Both checks reject the order.
    if ((order.hold)) {
        return (false);
    }
    return true;
}

const direct = o => o.ready && !o.hold;
"""


def extract(source: bytes) -> list[Fragment]:
    return adapters.extract("javascript", "rules.js", parse("javascript", source), source)


def test_adjacent_guards_share_a_tree_and_keep_last_condition_span():
    guarded, direct = extract(CASE_10)

    assert (guarded.symbol, guarded.form) == ("guarded", "reject")
    assert guarded.tree == ("or", ("not", ("attr", "$0", "ready")), ("attr", "$0", "hold"))
    assert guarded.bindings == (("$0", "order"),)
    assert guarded.loc == Location("rules.js", 2, 4)
    assert CASE_10[slice(*guarded.span)] == b"(order.hold)"
    assert guarded.text == "!order.ready || (order.hold)"
    assert (direct.symbol, direct.form) == ("direct", "accept")


def test_javascript_case_10_groups_guards_and_direct_condition(tmp_path):
    source = tmp_path / "rules.js"
    source.write_bytes(CASE_10)
    out = tmp_path / "out"

    assert main(["check", str(source), "--out", str(out), "--no-cache"]) == 1

    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    [finding] = report["findings"]
    assert (report["risk"], finding["rule"], finding["edits_required"]) == ("MEDIUM", "RD001", 2)
    assert [fragment["symbol"] for fragment in finding["locations"]] == ["guarded", "direct"]


@pytest.mark.parametrize(("outcome", "form"), [
    ("return null", "reject"),
    ("throw new Error('blocked')", "reject"),
    ("return true", "accept"),
])
def test_guard_outcomes_merge_with_or_without_semicolons(outcome, form):
    source = f"""const check = (a, b) => {{
    if (a) {outcome};
    if (b) {{ {outcome} }}
}};
""".encode()

    [fragment] = extract(source)

    assert (fragment.symbol, fragment.form, fragment.tree) == ("check", form, ("or", "$0", "$1"))
    assert fragment.bindings == (("$0", "a"), ("$1", "b"))


def test_alternatives_and_intervening_statements_keep_guard_groups_separate():
    source = b"""function check(o) {
    if (o.ready) {
        if (o.inner) return false;
    }
    if (o.a) return false;
    if (o.b) return null;
    if (o.c) throw new Error("one");
    if (o.d) throw new Error("two");
    record(o);
    if (o.e) throw new Error("two");
    if (o.f) return false; else if (o.g) return false;
    if (o.h) return 0;
    if (o.i) return;
    if (o.j) { record(o); return false; }
}
"""

    fragments = extract(source)

    assert [fragment.text for fragment in fragments] == [
        "o.inner", "o.a || o.b || o.c || o.d", "o.a", "o.b", "o.c", "o.d", "o.e", "o.f", "o.g", "o.h", "o.i", "o.j",
    ]
    assert [fragment.text for fragment in fragments if fragment.form == "accept"] == ["o.h"]
