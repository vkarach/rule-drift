import pytest

from ruledrift import adapters
from ruledrift.parsing import parse

A = ("attr", "$0", "a")


def extract(source):
    data = source.encode()
    return adapters.extract("python", "rules.py", parse("python", data), data)


@pytest.mark.parametrize(
    "source",
    [
        "def f(o):\n    if o.a and o.b:\n        o.log()\n        return False\n",
        "class A:\n    if flag.a and flag.b:\n        return False\n",
        "def f(o):\n    if:\n        if o.a:\n            raise ValueError\n",
        "def f(o):\n    if o.x:\n        pass\n    elif:\n        pass\n    else:\n        if o.a:\n            return False\n",
    ],
)
def test_statement_that_is_not_a_provable_rule_is_skipped(source):
    assert extract(source) == []


def test_annotated_parameter_is_local():
    (fragment,) = extract("def f(o: Order):\n    return o.a and o.b\n")

    assert fragment.bindings == (("$0", "o"),)


@pytest.mark.parametrize(
    "key, symbol",
    [("KEY", "KEY"), ("1", "1"), ('b"raw"', 'b"raw"'), ('"ready"', "ready")],
)
def test_lambda_is_named_after_its_dictionary_key(key, symbol):
    (fragment,) = extract(f"RULES = {{{key}: (lambda o: o.a and o.b)}}\n")

    assert fragment.symbol == symbol


def test_sibling_lambdas_share_the_names_of_the_outer_function():
    source = "def f(a):\n    x = lambda b: a.x and b.y\n    y = lambda c: a.x and c.y\n"

    first, second = extract(source)

    assert first.tree == second.tree == ("and", ("attr", "$0", "x"), ("attr", "$1", "y"))


@pytest.mark.parametrize(
    "body, receiver",
    [
        ("if (n := o.count) > 1:\n        pass", "$0"),
        ("with open(o.path) as n:\n        pass", "$0"),
        ("with n.lock:\n        pass", ("global", "n")),
        ("global n\n    n = 1", ("global", "n")),
        ("n.total = 1", ("global", "n")),
    ],
)
def test_binding_statements_decide_what_is_local(body, receiver):
    (fragment,) = extract(f"def f(o):\n    {body}\n    return n.a and o.b\n")

    assert fragment.tree[1] == ("attr", receiver, "a")


X = ("attr", "$0", "x")


@pytest.mark.parametrize(
    "expression, term",
    [
        ("any(i.ok for i in o.items)", ("call", "any", ("expr", "(i.ok for i in o.items)"))),
        ("o.x is o.y", ("predicate", "is", X, ("attr", "$0", "y"))),
        ('o.x == f"{o.y}"', ("cmp", "==", X, ("expr", 'f"{o.y}"'))),
        ("o.x == '\\udcff'", ("cmp", "==", X, ("expr", "'\\udcff'"))),
        ("o.x < -o.y", ("cmp", "<", X, ("expr", "-o.y"))),
        ("o.x == True", ("cmp", "==", X, ("lit", "bool", True))),
        ("o.x > 1.5", ("cmp", ">", X, ("lit", "float", 1.5))),
        ("o.x > 1e999", ("cmp", ">", X, ("expr", "1e999"))),
        ("o.x == 2j", ("cmp", "==", X, ("expr", "2j"))),
    ],
)
def test_expression_is_lowered_without_losing_meaning(expression, term):
    (fragment,) = extract(f"def f(o):\n    return o.a and {expression}\n")

    assert fragment.tree == ("and", A, term)
