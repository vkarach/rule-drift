import pytest

from ruledrift import adapters
from ruledrift.parsing import parse

A = ("attr", "$0", "a")


def extract(source):
    data = source.encode()
    return adapters.extract("javascript", "rules.js", parse("javascript", data), data)


def only(source):
    (fragment,) = extract(source)
    return fragment


@pytest.mark.parametrize(
    "source",
    [
        "if (o.a && o.b) { throw new Error(); }",
        "class A { static { if (o.a) return false; } }",
        "function f(o) { if (o.a) {} }",
        "function f(o) { if (o.a) ; }",
        "function f(o) { if (o.a) { o.seen = 1; return false; } }",
        "function f(o, k) { switch (k) { default: if (o.a) return false; } }",
        "function f(o, k) { switch (k) { case KIND: if (o.a) return false; } }",
        "function f(o, k) { switch (k) { case 1: break; case 1: if (o.a) return false; } }",
        "function f(o, k) { switch (k) { case 1: o.(; break; case 2: if (o.a) return false; } }",
    ],
)
def test_statement_that_is_not_a_provable_rule_is_skipped(source):
    assert extract(source) == []


@pytest.mark.parametrize(
    "cases",
    [
        'case "vip":',
        "default: break; case 2:",
        "case 1: { break; } case 2:",
        "case 1: break; /* next */ case 2:",
        "case 1: { break; /* done */ } /* next */ case 2:",
    ],
)
def test_case_with_its_own_entry_adds_the_selector_to_the_rule(cases):
    fragment = only(f"function f(o, k) {{ switch (k) {{ {cases} if (o.a) return false; }} }}")

    selector, term = fragment.tree[1], fragment.tree[2]
    assert (fragment.form, selector[:3], term) == ("reject", ("cmp", "==", "$0"), ("attr", "$1", "a"))


def test_case_guard_followed_by_return_true_accepts_the_case():
    fragment = only('function f(o, k) { switch (k) { case "a": if (!o.x || o.y) { return false; } return true; } }')

    selector, term = fragment.tree[1], fragment.tree[2]
    assert (fragment.form, selector[:3], term[0]) == ("accept", ("cmp", "==", "$0"), "not")


@pytest.mark.parametrize(
    "source, symbol",
    [
        ("const ready = ((o) => o.a && o.b);", "ready"),
        ("exports.ready = (o) => o.a && o.b;", "exports.ready"),
        ('const t = { ["ready"]: (o) => o.a && o.b };', "ready"),
        ('class A { ["ready"](o) { return o.a && o.b; } }', "A.ready"),
        ("const t = { [key]: (o) => o.a && o.b };", "[key]"),
    ],
)
def test_rule_is_named_after_what_holds_the_function(source, symbol):
    assert only(source).symbol == symbol


def test_bare_parameter_condition_is_wrapped_as_a_name():
    assert only("const same = x => x;").tree == ("name", "$0")


@pytest.mark.parametrize(
    "source, receiver",
    [
        ("function f(o) { for (var item in o) {} return item.a && o.b; }", "$0"),
        ("function f(o) { for (item in o) {} return item.a && o.b; }", ("global", "item")),
        ("function f(o) { for (item of o) { if (item.a) return false; } }", ("global", "item")),
        ("function f(o) { var item /* c */, other = 1; return item.a && o.b; }", "$0"),
    ],
)
def test_loop_and_var_declarations_decide_what_is_local(source, receiver):
    tree = only(source).tree
    first = tree[1] if tree[0] == "and" else tree

    assert first == ("attr", receiver, "a")


@pytest.mark.parametrize(
    "source, path",
    [
        ("const f = ({a /* c */}) => a.x && a.y;", "parameter[0].a"),
        ("const f = ({user: {a}}) => a.x && a.y;", "parameter[0].user.a"),
        ("const f = ({a, ...rest}) => a.x && rest.y;", "parameter[0].a"),
        ("function f({a}) { const n = 1; log(); n.m = 1; a = a.trim(); return a.x && a.y; }", "parameter[0].a"),
        ("function f({a}, g = (v) => a.x && v) {}", "outer[1].parameter[0].a"),
    ],
)
def test_destructured_parameter_keeps_its_property_path(source, path):
    assert only(source).tree[1] == ("attr", ("destructured", path, "$0"), "x")


@pytest.mark.parametrize(
    "expression, term",
    [
        ("o.x + 1", ("expr", "o.x + 1")),
        ("typeof o.x", ("expr", "typeof o.x")),
        ("o.x > -1", ("cmp", ">", ("attr", "$0", "x"), ("lit", "int", -1))),
        ("o.x > +2.5", ("cmp", ">", ("attr", "$0", "x"), ("lit", "float", 2.5))),
        ("o.x > -0x10", ("cmp", ">", ("attr", "$0", "x"), ("lit", "int", -16))),
        ("o.x > -1e999", ("cmp", ">", ("attr", "$0", "x"), ("expr", "-1e999"))),
        ("o.x > 0x1F", ("cmp", ">", ("attr", "$0", "x"), ("lit", "int", 31))),
        ("o.x > 1_000", ("cmp", ">", ("attr", "$0", "x"), ("lit", "int", 1000))),
        ("o.x > 1.5", ("cmp", ">", ("attr", "$0", "x"), ("lit", "float", 1.5))),
        ("o.x > 010", ("cmp", ">", ("attr", "$0", "x"), ("expr", "010"))),
        ("o.x > 10n", ("cmp", ">", ("attr", "$0", "x"), ("expr", "10n"))),
        ("o.x > 1e999", ("cmp", ">", ("attr", "$0", "x"), ("expr", "1e999"))),
        ("o.x === true", ("cmp", "==", ("attr", "$0", "x"), ("lit", "bool", True))),
        ("o.x === 'a\\n'", ("cmp", "==", ("attr", "$0", "x"), ("expr", "'a\\n'"))),
        ("has(null)", ("call", "has", ("lit", "null", None))),
        ("o[o.k]", ("subscript", "$0", ("attr", "$0", "k"))),
        ("o.is`vip`", ("call", ("attr", "$0", "is"), ("expr", "`vip`"))),
        ("(o.x).y", ("attr", ("attr", "$0", "x"), "y")),
        ("(o?.x.y).z", ("attr", ("group", ("attr", ("optional_attr", "$0", "x"), "y")), "z")),
        ("(o.m?.()).z", ("attr", ("group", ("optional_call", ("attr", "$0", "m"))), "z")),
    ],
)
def test_expression_is_lowered_without_losing_meaning(expression, term):
    assert only(f"const f = (o) => o.a && {expression};").tree == ("and", A, term)
