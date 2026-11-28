from dataclasses import replace

import pytest

from ruledrift import detect as detect_mod
from ruledrift.detect import detect
from ruledrift.hints import build_hint
from ruledrift.model import Fragment, Location
from ruledrift.normalize import _rename_and_sort

X = ("attr", ("var", "$0"), "x")
Y = ("attr", ("var", "$0"), "y")
Z = ("attr", ("var", "$0"), "z")
READY = ("attr", ("var", "$0"), "ready")
MANY = tuple(("attr", "$0", f"flag{i:02}") for i in range(24))


def cmp(op, value, left=X):
    kind = {int: "int", float: "float", str: "str"}[type(value)]
    return ("cmp", op, left, ("lit", kind, value))


def fragment(file, *terms, symbol="f"):
    tree = ("and", *terms)
    return Fragment("python", Location(file, 1, 1), (0, 1), symbol, "accept", tree, (("$0", "o"),), "")


def attrs(*names):
    return tuple(("attr", "$0", name) for name in names)


@pytest.mark.parametrize(
    "first, second, value",
    [
        ("!=", "==", "5"),
        ("<", "<=", "5"),
        (">", ">=", "5"),
        ("<", "!=", "6"),
        ("is", "==", "5"),
    ],
)
def test_differing_operator_gets_a_number_that_separates_it(first, second, value):
    witness = detect_mod._numeric_counterexample(cmp(first, 5), cmp(second, 5))

    assert witness.startswith(f"x = {value}: satisfies ")


def test_int_and_float_spelling_of_a_limit_have_no_witness():
    drift = detect_mod._check_aligned_pair_drift(("and", READY, cmp("==", 1)), ("and", READY, cmp("==", 1.0)))

    assert (drift[0], drift[2]) == ("comparison", None)


def test_extra_term_is_found_in_the_first_copy_too():
    drift = detect_mod._check_aligned_pair_drift(("and", X, Y, Z), ("and", X, Y))

    assert drift == ("extra_term", "extra/missing term: z", None)


@pytest.mark.parametrize(
    "first, second",
    [
        (("cmp", "<", X, Y), ("cmp", "<", X, Z)),
        (cmp("==", 1), ("null_test", "nullish", X)),
        (("cmp", "==", X, ("lit", "null", None)), ("null_test", "strict", X)),
    ],
    ids=["other operand", "number against null", "same null check"],
)
def test_unrelated_term_change_is_not_a_comparison_drift(first, second):
    drift = detect_mod._check_aligned_pair_drift(("and", READY, first), ("and", READY, second))

    assert drift is None or drift[0] != "comparison"


def test_loose_null_check_differs_from_strict_on_undefined():
    strict = ("cmp", "==", X, ("lit", "null", None))
    drift = detect_mod._check_aligned_pair_drift(("and", READY, strict), ("and", READY, ("null_test", "nullish", X)))

    assert (drift[0], drift[2]) == ("comparison", "x=undefined")


def test_pair_too_large_to_prove_is_not_reported():
    assert detect_mod._check_aligned_pair_drift(("or", *MANY), ("or", *MANY[:-1])) is None


def test_five_local_objects_are_compared_without_permutations():
    tree = ("and", *(("attr", ("var", f"${i}"), "ok") for i in range(5)))
    other = ("and", *tree[1:3])

    assert detect_mod._iter_var_alignments(tree, other) == [(tree, other, {}, {})]


def test_union_keeps_the_smallest_index_as_root():
    groups = detect_mod._UnionFind(3)
    groups.union(2, 0)
    groups.union(0, 2)

    assert [groups.find(i) for i in range(3)] == [0, 1, 0]


def test_separate_drift_groups_report_only_their_own_difference():
    findings = detect(
        [
            fragment("a.py", *attrs("a", "b", "c")),
            fragment("b.py", *attrs("a", "b")),
            fragment("p.py", *attrs("p", "q", "r")),
            fragment("q.py", *attrs("p", "q")),
        ]
    )

    headlines = sorted(f.difference[0] for f in findings)
    assert [h.split(" (")[0] for h in headlines] == ["missing term: c", "missing term: r"]


def test_long_list_of_copies_without_a_term_is_shortened():
    copies = [fragment("full.py", *attrs("a", "b", "c"))]
    copies += [fragment(f"short{i}.py", *attrs("a", "b")) for i in range(4)]

    (finding,) = detect(copies)

    assert "absent in short0.py:1, short1.py:1, short2.py:1 +1 more; present in 1 of 5" in finding.difference[0]


def test_comparison_drift_lists_every_copy_on_each_side():
    shared = attrs("a", "b")
    strict, loose = cmp(">", 30), cmp(">=", 30)
    copies = [
        fragment("api.py", *shared, *attrs("c"), strict),
        fragment("batch.py", *shared, loose),
        fragment("portal.py", *shared, *attrs("c"), loose),
    ]

    (finding,) = detect(copies)

    assert "comparison differs: x > 30 (api.py:1) vs x >= 30 (batch.py:1, portal.py:1)" in finding.difference


def test_long_side_of_a_comparison_is_shortened():
    copies = [fragment("a.py", READY, cmp(">", 5))]
    copies += [fragment(f"b{i}.py", READY, cmp(">=", 5)) for i in range(5)]

    (finding,) = detect(copies)

    assert finding.difference[0] == (
        "comparison differs: x > 5 (a.py:1) vs x >= 5 (b0.py:1, b1.py:1, b2.py:1 +2 more)"
    )


def test_drift_too_large_to_prove_has_no_witness():
    (finding,) = detect([fragment("a.py", *MANY), fragment("b.py", *MANY[:-1])])

    assert [d for d in finding.difference if d.startswith("witness:")] == []
    assert finding.difference[0].startswith("missing term: flag23")


def test_term_whose_name_every_copy_has_is_not_blamed_on_a_file():
    both = (("attr", "$0", "a"), ("call", "ok", "$0"))
    two_objects = (("$0", "o"), ("$1", "p"))
    copies = [fragment("a.py", *both, ("call", "ok", "$1")), fragment("b.py", *both)]
    (finding,) = detect([replace(copy, bindings=two_objects) for copy in copies])

    assert finding.difference[0].startswith("extra/missing term: ok(")


def test_drift_without_a_separating_value_has_no_witness():
    shared = (
        ("null_test", "strict", ("attr", "$0", "a")),
        ("cmp", "<", ("attr", "$0", "y"), ("lit", "bool", True)),
        ("cmp", "<", ("attr", "$1", "m"), ("lit", "int", 1)),
    )
    extra = ("cmp", "!=", ("attr", "$1", "m"), ("lit", "float", 1.0))
    (finding,) = detect([fragment("a.py", *shared, extra), fragment("b.py", *shared)])

    assert len(finding.difference) == 1


@pytest.mark.parametrize("limit", [2**53, 10**20])
def test_neighbouring_large_integers_are_drift(limit):
    findings = detect([fragment("a.py", READY, cmp("==", limit)), fragment("b.py", READY, cmp("==", limit + 1))])

    assert [f.rule for f in findings] == ["RD002"]


@pytest.mark.parametrize("op", [">", ">=", "<", "<=", "=="])
@pytest.mark.parametrize("limit, other", [(2**53, 2**53 + 1), (1000000.5, 1000000.6)])
def test_close_limits_are_never_merged(op, limit, other):
    findings = detect([fragment("a.py", READY, cmp(op, limit)), fragment("b.py", READY, cmp(op, other))])

    assert [f.rule for f in findings] == ["RD002"]


def test_large_limit_witness_names_the_exact_number():
    witness = detect_mod._numeric_counterexample(cmp("<", 2**53), cmp("<=", 2**53))

    assert witness.startswith("x = 9007199254740992: satisfies ")


def named(file, local_names, *terms):
    bindings = tuple((f"${index}", name) for index, name in enumerate(local_names))
    return replace(fragment(file, *terms), bindings=bindings)


def report_text(finding):
    return "\n".join((*finding.difference, finding.hint))


def test_difference_names_the_local_object_not_a_placeholder():
    ready = ("attr", "$0", "ready")
    full = named("a.py", ["order"], ready, X, ("call", "ok", "$0"))
    (finding,) = detect([full, named("b.py", ["o"], ready, X)])

    assert finding.difference[0].startswith("missing term: ok(order) (absent in b.py:1; present in 1 of 2")
    assert "$" not in report_text(finding)


@pytest.mark.parametrize(
    "first, second",
    [
        (("cmp", "<", "$0", "$1"), ("cmp", "<=", "$0", "$1")),
        (("cmp", "<", "$0", 5), ("cmp", "<", "$0", 9)),
        (("cmp", "==", "$0", ("lit", "str", "a")), ("null_test", "nullish", "$0")),
        (("or", ("cmp", "<", "$0", "$1"), ("call", "ok", "$1")), ("cmp", "<", "$0", "$1")),
    ],
)
def test_every_kind_of_difference_uses_local_names(first, second):
    shared = (("attr", "$2", "ready"), ("attr", "$2", "open"))
    local_names = ["used", "limit", "order"]
    (finding,) = detect(
        [named("a.py", local_names, *shared, first), named("b.py", local_names, *shared, second)]
    )

    assert "used" in report_text(finding)
    assert "$" not in report_text(finding)


def test_receiver_keeps_its_own_name():
    ready = ("attr", "$0", "ready")
    full = named("a.py", ["self", "user"], ready, ("attr", "$1", "ok"), ("call", "allowed", "$0", "$1"))
    (finding,) = detect([full, named("b.py", ["self", "user"], ready, ("attr", "$1", "ok"))])

    assert finding.difference[0].startswith("missing term: allowed(self, user) (absent in b.py:1")


def two_objects(file, *terms):
    return named(file, ["a", "b"], ("attr", "$0", "ok"), ("attr", "$1", "ok"), *terms)


def test_comparison_of_one_attribute_on_two_objects_names_both():
    left, right = ("attr", "$0", "x"), ("attr", "$1", "x")
    (finding,) = detect(
        [two_objects("a.py", ("cmp", "<", left, right)), two_objects("b.py", ("cmp", "<=", left, right))]
    )

    assert finding.difference[0] == "comparison differs: a.x < b.x (a.py:1) vs a.x <= b.x (b.py:1)"
    assert "a.x == b.x" in report_text(finding)


def test_witness_tells_two_objects_with_one_attribute_apart():
    (finding,) = detect([two_objects("a.py", ("attr", "$0", "x")), two_objects("b.py")])

    assert finding.difference[-1] == "witness: a.ok=true, b.ok=true, x=false"


def test_renaming_flips_a_comparison_to_keep_operand_order():
    renamed = _rename_and_sort(("cmp", "<", ("var", "a"), ("var", "b")), {"a": "$1", "b": "$0"})

    assert renamed == ("cmp", ">", ("var", "$0"), ("var", "$1"))


def unnamed(count):
    return [fragment(f"{chr(97 + i)}.py", *attrs("a", "b"), symbol="") for i in range(count)]


def test_hint_shortens_a_long_list_of_copies():
    assert "(a.py:1, b.py:1, c.py:1, +2 more)" in build_hint("RD001", unnamed(5), ())


@pytest.mark.parametrize("headline", ["comparison differs: x > 1 vs x > 2", "diverges when: x"])
def test_drift_hint_names_locations_when_copies_are_unnamed(headline):
    assert "across a.py:1, b.py:1 and extract" in build_hint("RD002", unnamed(2), (headline,))


def test_hint_aligns_a_term_missing_from_several_copies():
    copies = [fragment("a.py", symbol="f"), fragment("b.py", symbol="g")]
    headline = "missing term: ready (absent in a.py:1, b.py:1; present in 1 of 3 copies)"

    assert build_hint("RD002", copies, (headline,)).startswith("Align 'ready' across f and g ")


def test_hint_keeps_a_whole_comparison_term():
    headline = "missing term: total > 5 (absent in b.py:1; present in 1 of 2 copies)"

    assert build_hint("RD002", unnamed(2), (headline,)).startswith("Add missing 'total > 5' to b.py:1 ")
