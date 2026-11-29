import json

import pytest

from ruledrift.adapters.python import extract
from ruledrift.cli import main
from ruledrift.model import Location
from ruledrift.parsing import parse

CASE_10 = b"""def guarded(order):
    if not order.ready:
        return False
    # Both checks reject the order.
    if order.hold:
        return False
    return True

def direct(o):
    return o.ready and not o.hold
"""


def test_consecutive_reject_guards_share_one_tree_and_keep_the_last_span():
    guard, direct = extract("rules.py", parse("python", CASE_10), CASE_10)

    assert (guard.symbol, direct.symbol) == ("guarded", "direct")
    assert (guard.form, direct.form) == ("reject", "accept")
    assert guard.loc == Location("rules.py", 2, 5)
    assert CASE_10[slice(*guard.span)] == b"order.hold"
    assert guard.text == "not order.ready or order.hold"
    assert guard.bindings == (("$0", "order"),)
    assert guard.tree == ("or", ("not", ("attr", "$0", "ready")), ("attr", "$0", "hold"))


def test_case_10_cli_groups_guarded_and_direct_conditions(tmp_path, capsys):
    source = tmp_path / "rules.py"
    source.write_bytes(CASE_10)
    out = tmp_path / "out"

    assert main(["check", str(source), "--out", str(out), "--no-cache"]) == 1

    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    [finding] = report["findings"]
    assert (report["risk"], finding["rule"], finding["edits_required"]) == ("MEDIUM", "RD001", 2)
    assert [fragment["symbol"] for fragment in finding["locations"]] == ["guarded", "direct"]
    out = capsys.readouterr().out
    assert all(loc in out for loc in ("rules.py:2", "rules.py:10"))  # every copy, one per line


@pytest.mark.parametrize(("outcome", "form"), [
    ("return (None)", "reject"),
    ('raise ValueError("blocked")', "reject"),
    ("raise", "reject"),
    ("return True", "accept"),
])
def test_guards_with_equal_outcomes_are_merged(outcome, form):
    source = f"""def check(first, second):
    if first: {outcome}
    if second: {outcome}
""".encode()

    [fragment] = extract("rules.py", parse("python", source), source)

    assert fragment.form == form
    assert fragment.tree == ("or", "$0", "$1")
    assert fragment.bindings == (("$0", "first"), ("$1", "second"))


def test_refusals_with_different_answers_join_and_intervening_statements_end_the_group():
    source = b"""def check(order):
    if order.a: return False
    if order.b: return None
    if order.c: raise ValueError("one")
    if order.d: raise ValueError("two")
    notify(order)
    if order.e: raise ValueError("two")
"""

    fragments = extract("rules.py", parse("python", source), source)

    assert [fragment.text for fragment in fragments] == [
        "order.a or order.b or order.c or order.d", "order.a", "order.b", "order.c", "order.d", "order.e",
    ]
    assert all(fragment.form == "reject" for fragment in fragments)


def test_guards_are_not_merged_across_blocks_or_with_an_else_branch():
    source = b"""def check(order):
    if order.outer:
        if order.a: return False
    if order.b: return False
    if order.c:
        return False
    else:
        notify(order)
    if order.d: return False
    if order.e: return 0
    if order.f: return True
"""

    fragments = extract("rules.py", parse("python", source), source)

    assert [(fragment.text, fragment.form) for fragment in fragments] == [
        ("order.a", "reject"), ("order.b", "reject"), ("order.c", "reject"), ("order.d", "reject"),
        ("order.e", "accept"), ("order.f", "accept"),
    ]
