import re
from dataclasses import replace
from pathlib import Path

import pytest
from fixtures.fragments import PATCH_B, READY_NOT_HOLD

from ruledrift.adapters.python import extract
from ruledrift.detect import detect
from ruledrift.model import Location
from ruledrift.parsing import parse

EXAMPLES = Path(__file__).parent.parent / "examples"
DISPATCH = b"o.ready and not o.hold"


def test_patch_a_extracts_the_function_once():
    source = (EXAMPLES / "patch_a" / "dispatch.py").read_bytes()
    start = source.index(DISPATCH)
    expected = replace(
        PATCH_B[0], loc=Location("dispatch.py", 5, 5),
        span=(start, start + len(DISPATCH)), symbol="can_dispatch",
    )

    assert extract("dispatch.py", parse("python", source), source) == [expected]


def test_patch_b_extracts_all_three_lambdas_in_source_order():
    source = (EXAMPLES / "patch_b" / "dispatch.py").read_bytes()
    spans = [match.span() for match in re.finditer(re.escape(DISPATCH), source)]
    expected = [replace(fragment, span=span) for fragment, span in zip(PATCH_B, spans, strict=True)]

    assert extract("dispatch.py", parse("python", source), source) == expected


def test_registration_rule_matches_with_different_parameter_names():
    source = (EXAMPLES / "registration" / "registration.py").read_bytes()

    web, mobile = extract("registration.py", parse("python", source), source)

    assert (web.symbol, mobile.symbol) == ("register_web", "register_mobile")
    assert (web.bindings, mobile.bindings) == ((("$0", "applicant"),), (("$0", "candidate"),))
    assert web.tree == mobile.tree == (
        "and",
        ("and", ("attr", "$0", "email_verified"), ("cmp", ">=", ("attr", "$0", "age"), ("lit", "int", 18))),
        ("cmp", "==", ("attr", "$0", "status"), ("lit", "str", "pending")),
    )


@pytest.mark.parametrize("changed", [
    "a.age > 18", "a.years >= 18", "a.age >= 21", "a.age >= 18 or not a.verified",
])
def test_condition_changes_remain_visible(changed):
    source = (
        "checks = {\n"
        "    'original': lambda a: a.age >= 18,\n"
        f"    'changed': lambda a: {changed},\n"
        "}\n"
    ).encode()

    original, modified = extract("rules.py", parse("python", source), source)

    assert original.tree != modified.tree


def test_numeric_comparison_drift_reaches_detector():
    source = b"""checks = {
    'web': lambda a: a.verified and 18 <= a.age,
    'mobile': lambda a: a.verified and 21 <= a.age,
}
"""

    fragments = extract("rules.py", parse("python", source), source)
    [finding] = detect(fragments)

    assert finding.rule == "RD002"
    assert finding.risk == "LOW"  # 18 vs 21 may be two rules, reported without blocking
    assert finding.locations == tuple(fragments)
    assert "18" in finding.difference[0] and "21" in finding.difference[0]


def _drift(source: bytes):
    return detect(extract("rules.py", parse("python", source), source))


def test_other_age_limit_is_another_rule_not_blocking():
    [finding] = _drift(b"""def can_buy_beer_sk(c):
    return c.verified and not c.banned and c.age >= 18


def can_buy_beer_us(c):
    return c.verified and not c.banned and c.age >= 21
""")

    assert (finding.rule, finding.risk) == ("RD002", "LOW")


@pytest.mark.parametrize("limit", [b"> 30", b">= 31", b"<= 30"])
def test_boundary_drift_of_the_same_limit_still_blocks(limit):
    [finding] = _drift(b"""def can_borrow(c):
    return c.verified and not c.banned and c.age >= 30


def can_lend(c):
    return c.verified and not c.banned and c.age """ + limit + b"\n")

    assert (finding.rule, finding.risk) == ("RD002", "HIGH")


def test_multiline_condition_keeps_utf8_byte_offsets_and_ignores_comments():
    expression = b"(o.ready  # ready\r\n                and not o.hold)"
    prefix = "# café\r\nchecks = {'pórtal': lambda o: ".encode()
    source = prefix + expression + b"}\r\n"

    [fragment] = extract("rules.py", parse("python", source), source)

    assert fragment.symbol == "pórtal"
    assert fragment.tree == READY_NOT_HOLD
    assert fragment.loc == Location("rules.py", 2, 3)
    assert fragment.span == (len(prefix), len(prefix) + len(expression))
    assert fragment.text == expression.decode()


def test_local_value_is_substituted_but_called_function_name_is_kept():
    source = b"""def check(order, limit=3):
    ready = order.ready
    return ready and can_dispatch(order, minimum=limit)
"""

    [fragment] = extract("rules.py", parse("python", source), source)

    assert fragment.bindings == (("$0", "order"), ("$1", "limit"))
    assert fragment.tree == (
        "and", ("attr", "$0", "ready"), ("call", "can_dispatch", "$0", ("keyword", "minimum", "$1")))


def test_single_parameter_condition_keeps_tuple_tree():
    source = b"checks = {'enabled': lambda flag: flag}"

    [fragment] = extract("rules.py", parse("python", source), source)

    assert fragment.tree == ("name", "$0")
    assert fragment.bindings == (("$0", "flag"),)


def test_condition_from_valid_function_survives_syntax_error_elsewhere():
    source = b"""def broken(o):
    return (o.ready and )

def valid(o):
    return o.ready and not o.hold
"""
    tree = parse("python", source)

    assert tree.root_node.has_error
    [fragment] = extract("rules.py", tree, source)
    assert fragment.symbol == "valid"
    assert fragment.tree == READY_NOT_HOLD


def test_value_returned_by_a_non_boolean_function_is_not_a_rule():
    printer = b'''def show(node, tag):
    if tag in ("var", "lit") and node:
        return node
    return str(node)


def allowed(user, tag):
    if tag in ("var", "lit") and user.active:
        return user.vip
    return False
'''
    under_if = {f.symbol for f in extract("x.py", parse("python", printer), printer) if "predicate" in str(f.tree)}
    assert under_if == {"allowed"}, under_if
