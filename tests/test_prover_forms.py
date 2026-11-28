import pytest

from ruledrift import prover as p

OBJ = ("var", "$0")
FALSE = ("lit", "bool", False)


def attr(name):
    return ("attr", OBJ, name)


X, S, A, B, FLAG = attr("x"), attr("s"), attr("a"), attr("b"), attr("flag")


def num(op, value, left=X):
    return ("cmp", op, left, ("lit", "int" if isinstance(value, int) else "float", value))


def text(op, value):
    return ("cmp", op, S, ("lit", "str", value))


def rel(op, left=A, right=B):
    return ("cmp", op, left, right)


def either(*terms):
    return ("or", *terms)


def both(*terms):
    return ("and", *terms)


def flipped_by_flag(term):
    return either(both(FLAG, ("not", term)), both(("not", FLAG), term))


@pytest.mark.parametrize(
    "left, right, formula",
    [
        (num(">=", 10), num(">", 10), "x == 10"),
        (num(">", 5), num(">", 10), "5 < x <= 10"),
        (num(">=", 5), num(">=", 10), "5 <= x < 10"),
        (num(">", 5), FALSE, "x > 5"),
        (num(">=", 5), FALSE, "x >= 5"),
        (num("<", 5), FALSE, "x < 5"),
        (num("<=", 5), FALSE, "x <= 5"),
        (both(FLAG, num(">", 5)), FALSE, "flag && x > 5"),
        (flipped_by_flag(num(">", 5)), num(">", 5), "flag"),
        (text("==", "a"), FALSE, "s == 'a'"),
        (text("!=", "a"), FALSE, "s not in ['a']"),
        (both(FLAG, text("==", "a")), FALSE, "flag && s == 'a'"),
        (rel("<="), rel("<"), "a == b"),
        (both(FLAG, rel("<")), FALSE, "flag && a < b"),
        (both(FLAG, ("not", A)), FALSE, "!a && flag"),
    ],
)
def test_difference_is_described_in_the_smallest_form(left, right, formula):
    assert p.semantic_compare(left, right).diff_formula == formula


@pytest.mark.parametrize(
    "left",
    [
        either(num("==", 1), num("==", 3), num("==", 5), num("==", 7)),
        either(text("==", "a"), text("==", "b"), text("==", "c"), text("==", "d")),
        both(num(">", 5), text("==", "a")),
    ],
)
def test_difference_too_wide_to_summarize_keeps_only_the_witness(left):
    diff = p.semantic_compare(left, FALSE)

    assert diff.diff_formula is None
    assert diff.compact_witness


def test_equivalent_rules_have_no_witness():
    diff = p.semantic_compare(rel("<="), either(rel("<"), rel("==")))

    assert (diff.equivalent, diff.jaccard, diff.compact_witness, diff.diff_formula) == (True, 1.0, None, None)


def test_stricter_rule_implies_the_looser_one_only():
    diff = p.semantic_compare(num(">", 10), num(">", 5))

    assert (diff.implies_1_to_2, diff.implies_2_to_1) == (True, False)
    assert diff.compact_witness == "x=10"


@pytest.mark.parametrize("op, values", [("<", {"a": 10, "b": 20}), (">", {"a": 20, "b": 10})])
def test_relational_witness_gives_concrete_numbers(op, values):
    diff = p.semantic_compare(rel(op), FALSE)

    assert dict(diff.witness_values) == values


def test_fractional_gap_between_integers_is_sampled():
    diff = p.semantic_compare(both(num(">", 1), num("<", 2)), FALSE)

    assert dict(diff.witness_values) == {"x": 1.5}
    assert diff.diff_formula == "1 < x < 2"


def test_fractional_threshold_is_printed_as_written():
    assert "2.5" in p.semantic_fingerprint(num(">", 2.5)).key()


def test_gap_without_a_float_value_has_no_executable_witness():
    diff = p.semantic_compare(num(">", 2**53), num(">=", 2**53 + 1))

    assert diff.compact_witness == "x=9007199254740992.5"
    assert diff.diff_formula == "9007199254740992 < x < 9007199254740993"
    assert diff.witness_values is None


@pytest.mark.parametrize("limit", [2**53 + 1, 10**20 + 1, 1e300])
def test_values_around_a_large_limit_stay_apart(limit):
    diff = p.semantic_compare(num("<", limit), num("<=", limit))
    exact = int(limit)

    assert dict(diff.witness_values) == {"x": exact}
    assert p.semantic_compare(num("<", limit), FALSE).witness_values == (("x", exact - 1),)


@pytest.mark.parametrize(
    "tautology",
    [
        either(FLAG, ("not", FLAG)),
        either(num(">", 5), num("<=", 5)),
        either(text("==", "a"), text("!=", "a")),
        either(rel("<"), rel(">=")),
        either(("null_test", "strict", X), ("not", ("null_test", "strict", X))),
    ],
)
def test_condition_that_never_matters_leaves_no_essential_atom(tautology):
    fingerprint = p.semantic_fingerprint(both(attr("live"), tautology))

    assert fingerprint.essential_atoms == {attr("live")}
    assert fingerprint.key() == p.semantic_fingerprint(attr("live")).key()


@pytest.mark.parametrize(
    "tree, essential",
    [
        (both(num(">", 1), either(num(">", 5), num("<=", 5))), {X}),
        (both(text("==", "a"), either(text("==", "b"), text("!=", "b"))), {S}),
        (both(rel("<"), either(rel("<", FLAG), rel(">=", FLAG))), {A, B}),
        (both(either(num(">", 1), num("<=", 1)), either(num(">", 5), num("==", 9))), {X}),
    ],
)
def test_redundant_split_of_a_value_is_removed(tree, essential):
    assert p.semantic_fingerprint(tree).essential_atoms == essential


@pytest.mark.parametrize(
    "noisy, plain",
    [
        (both(either(num(">", 1), num("<=", 1)), num(">", 5)), num(">", 5)),
        (either(both(num(">", 3), num(">", 5)), both(num("<=", 3), num(">", 5))), num(">", 5)),
        (both(text("==", "a"), either(text("==", "b"), text("!=", "b"))), text("==", "a")),
        (both(rel("<"), either(rel("<", FLAG), rel(">=", FLAG))), rel("<")),
    ],
)
def test_redundant_split_leaves_the_same_fingerprint(noisy, plain):
    assert p.semantic_fingerprint(noisy).key() == p.semantic_fingerprint(plain).key()


@pytest.mark.parametrize(
    "atom",
    [("cmp", "<", ("lit", "int", 1), X), ("cmp", "<", S, ("lit", "str", "m"))],
)
def test_comparison_without_a_theory_is_treated_as_a_flag(atom):
    assert p.semantic_fingerprint(atom).bool_atoms == (atom,)


@pytest.mark.parametrize(
    "tree",
    [
        both(*(attr(f"f{i}") for i in range(p.MAX_BOOL_ATOMS + 1))),
        both(*(rel("<", attr(f"l{i}"), attr(f"r{i}")) for i in range(5))),
    ],
)
def test_rule_beyond_the_search_budget_is_not_proved(tree):
    assert p.semantic_fingerprint(tree) is None
    assert p.semantic_compare(tree, FALSE) is None


def test_empty_condition_has_no_fingerprint():
    assert p.semantic_fingerprint(()) is None


def test_defensive_branches_of_the_internal_helpers():
    assert p._eval_num_cmp("~", 1.0, 1.0) is False
    assert p._numeric_cells([]) == [(0.0, "0")]
    assert p._collect_signature((), set(), {}, {}, set()) is None
    assert p._quine_mccluskey(0, 2) == []
    assert p._render_bool_cubes([], [FLAG]) == "false"
    assert p._describe_numeric_run("x", [1.0], 0, 2) == "true"
    assert p._minimize_xor_formula([FLAG], [], [], [], [1], [1]) is None
    assert p._synthesize_witness(FLAG, FLAG, [FLAG], [], [], [], [2], [2]) == (None, None)
