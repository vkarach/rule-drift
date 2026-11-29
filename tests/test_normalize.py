"""Unit & acceptance tests for ruledrift.normalize (Cases 4, 5, 10, 13 + algebraic laws)."""

from ruledrift.model import Fragment, Location
from ruledrift.normalize import count_terms, normalize


def _frag(tree: tuple, *, form: str = "accept", bindings: tuple = (("$0", "o"),)) -> Fragment:
    return Fragment(
        language="python",
        loc=Location("dispatch.py", 1, 1),
        span=(0, 20),
        symbol="check",
        form=form,  # type: ignore[arg-type]
        tree=tree,
        bindings=bindings,
        text="",
    )


def test_case4_renamed_vars_reordered_operands_and_demorgan():
    t1 = ("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold")))
    t2 = ("and", ("not", ("attr", "req", "hold")), ("attr", "req", "ready"))
    t3 = ("not", ("or", ("attr", "job", "hold"), ("not", ("attr", "job", "ready"))))

    n1 = normalize(_frag(t1))
    n2 = normalize(_frag(t2))
    n3 = normalize(_frag(t3))

    assert n1 == n2 == n3
    assert count_terms(n1) == 2


def test_case4_two_distinct_vars_order_independent():
    t1 = ("and", ("attr", "a", "ready"), ("not", ("attr", "b", "hold")))
    t2 = ("and", ("not", ("attr", "y", "hold")), ("attr", "x", "ready"))
    assert normalize(_frag(t1)) == normalize(_frag(t2))


def test_case5_opposite_polarity_stays_distinct():
    t1 = ("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold")))
    t2 = ("and", ("attr", "$0", "ready"), ("attr", "$0", "hold"))
    assert normalize(_frag(t1)) != normalize(_frag(t2))


def test_case10_merged_reject_guards_equal_accept_condition():
    reject_tree = ("or", ("not", ("attr", "$0", "ready")), ("attr", "$0", "hold"))
    accept_tree = ("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold")))
    assert normalize(_frag(reject_tree, form="reject")) == normalize(_frag(accept_tree, form="accept"))


def test_case13_existence_checks_dropped_before_counting():
    t1 = ("and", "$0", ("attr", "$0", "active"))
    assert count_terms(normalize(_frag(t1))) == 1

    t2 = ("and", ("cmp", "!=", "data", None), ("attr", "data", "active"))
    assert count_terms(normalize(_frag(t2))) == 1

    t_guarded = ("and", ("!=", "order", None), ("attr", "order", "ready"), ("not", ("attr", "order", "hold")))
    t_plain = ("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold")))
    assert normalize(_frag(t_guarded)) == normalize(_frag(t_plain))


def test_reject_branch_with_explicit_null_check_matches_the_same_member_test():
    bare = ("and", ("not", "allow"), ("attr", "item", "archived"))
    guarded = ("and", *bare[1:], ("not", ("null_test", "identity", "item")))
    unrelated = ("and", *bare[1:], ("not", ("null_test", "identity", "other")))
    assert normalize(_frag(guarded, form="reject")) == normalize(_frag(bare, form="reject"))
    assert normalize(_frag(unrelated, form="reject")) != normalize(_frag(bare, form="reject"))


def test_a_null_branch_can_make_a_different_decision():
    member = ("attr", "item", "active")
    null = ("null_test", "identity", "item")
    alternatives = ("or", null, ("and", "enabled", member))
    guarded = ("and", ("not", null), ("or", "enabled", member))

    assert normalize(_frag(alternatives)) != normalize(_frag(alternatives[2]))
    assert normalize(_frag(guarded)) != normalize(_frag(guarded[2]))


def test_algebraic_comparison_and_bool_literal_equivalence():
    t1 = (
        "and",
        ("not", ("cmp", "<=", ("attr", "o", "amount"), 0)),
        ("cmp", "==", ("attr", "o", "ready"), True),
    )
    t2 = (
        "and",
        ("<", 0, ("attr", "req", "amount")),
        ("attr", "req", "ready"),
    )
    assert normalize(_frag(t1)) == normalize(_frag(t2))
    assert count_terms(normalize(_frag(t1))) == 2


def test_distributive_factoring_and_absorption_laws():
    # portal: o.ready && (o.vip || o.paid)
    factored = (
        "and",
        ("attr", "o", "ready"),
        ("or", ("attr", "o", "vip"), ("attr", "o", "paid")),
    )
    # api: (req.ready && req.vip) || (req.ready && req.paid)
    expanded = (
        "or",
        ("and", ("attr", "req", "ready"), ("attr", "req", "vip")),
        ("and", ("attr", "req", "ready"), ("attr", "req", "paid")),
    )
    assert normalize(_frag(factored)) == normalize(_frag(expanded))

    # Absorption: o.ready && (o.ready || o.vip) && !o.hold  ===  o.ready && !o.hold
    redundant = (
        "and",
        ("attr", "o", "ready"),
        ("or", ("attr", "o", "ready"), ("attr", "o", "vip")),
        ("not", ("attr", "o", "hold")),
    )
    clean = ("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold")))
    assert normalize(_frag(redundant)) == normalize(_frag(clean))


def test_numeric_bound_subsumption():
    # amount > 0 && amount >= 10 && paid  ===  amount >= 10 && paid
    redundant = (
        "and",
        ("cmp", ">", ("attr", "o", "amount"), 0),
        ("cmp", ">=", ("attr", "o", "amount"), 10),
        ("attr", "o", "paid"),
    )
    tight = (
        "and",
        ("cmp", ">=", ("attr", "req", "amount"), 10),
        ("attr", "req", "paid"),
    )
    assert normalize(_frag(redundant)) == normalize(_frag(tight))


def test_bool_and_int_literals_do_not_collide():
    t_bool = ("and", ("attr", "$0", "ready"), ("cmp", "==", ("attr", "$0", "flag"), True))
    t_int = ("and", ("attr", "$0", "ready"), ("cmp", "==", ("attr", "$0", "flag"), 1))
    assert normalize(_frag(t_bool)) != normalize(_frag(t_int))


def test_js_undefined_existence_check_and_human_render_without_internal_tags():
    from ruledrift.normalize import render_tree

    js_guarded = (
        "and",
        ("not", ("null_test", "nullish", "$0")),
        ("cmp", "!=", "$0", ("expr", "undefined")),
        ("attr", "$0", "active"),
        ("attr", "$0", "verified"),
    )
    js_plain = ("and", ("attr", "$0", "active"), ("attr", "$0", "verified"))
    assert normalize(_frag(js_guarded)) == normalize(_frag(js_plain))

    # Human rendering must never leak internal wrapper tags like opaque(...) or destructured(...)
    assert render_tree(("opaque", "typeof x"), human=True) == "typeof x"
    assert render_tree(("opaque", "typeof x"), human=False) == "opaque(typeof x)"
    assert render_tree(("destructured", "parameter[0].ready", ("var", "$0")), human=True) == "ready"
    assert render_tree(("predicate", "instanceof", ("var", "$0"), ("sym", "Error")), human=True) == "$0 instanceof Error"
    assert render_tree(("subscript", ("var", "$0"), ("lit", "str", "key")), human=True) == "$0['key']"


def test_negated_arithmetic_and_subscript_placeholder_lowering():
    from ruledrift.normalize import normalize_with_names, render_tree

    # Negating opaque arithmetic expressions must keep parentheses: !(a.i - b.i)
    assert render_tree(("not", ("opaque", "a.i - b.i")), human=True) == "!(a.i - b.i)"
    assert render_tree(("not", ("opaque", "(a.i - b.i)")), human=True) == "!(a.i - b.i)"
    assert render_tree(("not", ("opaque", "(a) - (b)")), human=True) == "!((a) - (b))"

    # Raw "$0" inside subscript/optional_subscript must be lowered to ("var", "$0") and named cleanly
    frag = _frag(
        ("and", ("not", ("subscript", "$0", ("global", "kNeedDrain"))), ("attr", "$0", "ready")),
        bindings=(("$0", "client"),),
    )
    tree, names = normalize_with_names(frag)
    rendered = render_tree(tree, human=True, names=names)
    assert "!client[kNeedDrain]" in rendered
    assert "$(" not in rendered and "$0" not in rendered


def test_js_array_includes_matches_disjunction():
    from ruledrift import adapters
    from ruledrift.parsing import parse

    src_a = b"export const a = u => u.active && ['SK', 'CZ', 'DE'].includes(u.region);\n"
    src_b = b"export const b = x => x.active && (x.region === 'SK' || x.region === 'CZ' || x.region === 'DE');\n"
    fa = adapters.extract("javascript", "a.js", parse("javascript", src_a), src_a)[0]
    fb = adapters.extract("javascript", "b.js", parse("javascript", src_b), src_b)[0]
    assert normalize(fa) == normalize(fb)


def test_js_array_includes_with_one_element_or_a_variable_array():
    from ruledrift import adapters
    from ruledrift.parsing import parse

    def tree(src: bytes):
        return normalize(adapters.extract("javascript", "a.js", parse("javascript", src), src)[0])

    one = tree(b"export const a = u => u.active && ['SK'].includes(u.region);\n")
    assert one == tree(b"export const a = u => u.active && u.region === 'SK';\n")
    # an array that is not a literal stays a call
    assert "includes" in str(tree(b"export const a = u => u.active && REGIONS.includes(u.region);\n"))


def test_render_tree_keeps_receiver_when_attr_collides_with_local_name():
    from ruledrift.normalize import render_tree

    tree = ("cmp", "==", ("attr", ("var", "$0"), "name"), ("var", "$1"))
    rendered = render_tree(tree, human=True, names={"$0": "cookie", "$1": "name"})
    assert rendered == "cookie.name == name"
    # Without a colliding local name, human rendering stays concise
    short = render_tree(("attr", ("var", "$0"), "active"), human=True, names={"$0": "user"})
    assert short == "active"
