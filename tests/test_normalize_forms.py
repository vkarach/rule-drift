import pytest

from ruledrift import normalize as n

X = ("attr", "$0", "x")
Y = ("attr", "$0", "y")
Z = ("attr", "$0", "z")
TRUE = ("lit", "bool", True)
FALSE = ("lit", "bool", False)


def lit(value):
    return n._make_lit(value)


def same(left, right):
    assert n.normalize_tree(left) == n.normalize_tree(right)


def text(tree, **kwargs):
    return n.render_tree(n.normalize_tree(tree, **kwargs))


@pytest.mark.parametrize(
    "raw, value",
    [
        (("literal", "true", None), True),
        (("literal", "false", None), False),
        (("literal", "bool", True), True),
        (("literal", "bool", "False"), False),
        (("literal", "int", "0x10"), 16),
        (("literal", "float", "1.5"), 1.5),
        (("literal", "number", "2.0"), 2),
        (("literal", "other", 3), 3),
        (("const", 2.5), 2.5),
        (("lit",), None),
        (("null",), None),
        (("none",), None),
    ],
)
def test_adapter_literal_spellings_become_one_canonical_literal(raw, value):
    assert n.normalize_tree(("cmp", "==", X, raw)) == n.normalize_tree(("cmp", "==", X, lit(value)))


@pytest.mark.parametrize("raw", [("global", "undefined"), ("expr", "undefined")])
def test_undefined_stays_distinct_from_null(raw):
    tree = n.normalize_tree(("cmp", "==", X, raw))

    assert tree[3] == ("lit", "undefined", None)
    assert tree != n.normalize_tree(("cmp", "==", X, lit(None)))


@pytest.mark.parametrize("kind, raw", [("int", "ten"), ("float", "wide")])
def test_unparsable_number_stays_opaque(kind, raw):
    assert n.normalize_tree(("literal", kind, raw)) == ("opaque", raw)


@pytest.mark.parametrize("node", [(), []])
def test_unknown_leaf_stays_opaque(node):
    assert n.normalize_tree(("call", "f", node))[2] == ("opaque", repr(node))


@pytest.mark.parametrize(
    "raw, canonical",
    [
        (("sym", "flag"), ("name", "flag")),
        (("group", X), X),
        (("unary", "!", X), ("not", X)),
        (("binop", "&&", X, Y), ("and", X, Y)),
        (("binary", "||", X, Y), ("or", X, Y)),
        (("binary", ">", X, 1), ("cmp", ">", X, 1)),
        (("predicate", "===", X, 1), ("cmp", "==", X, 1)),
        (("predicate", "in", X, ("expr", "('a', 'b')")), ("or", ("cmp", "==", X, ("lit", "str", "a")), ("cmp", "==", X, ("lit", "str", "b")))),
        (("compare", X, "not", "in", ("expr", "['a']")), ("cmp", "!=", X, ("lit", "str", "a"))),
        (("compare", X, "is", "not", ("none",)), ("cmp", "!=", X, ("none",))),
        (("in", X, (("lit", "int", 1), ("lit", "int", 2))), ("or", ("cmp", "==", X, 1), ("cmp", "==", X, 2))),
        (("call", ("name", "check"), X), ("call", "check", X)),
    ],
)
def test_equivalent_spellings_normalize_alike(raw, canonical):
    same(raw, canonical)


@pytest.mark.parametrize("tag, expected", [("in", FALSE), ("not_in", TRUE)])
@pytest.mark.parametrize("container", [("expr", "()"), ()])
def test_membership_in_an_empty_container_is_constant(tag, expected, container):
    assert n.normalize_tree((tag, X, container)) == expected


@pytest.mark.parametrize("source", ["allowed regions", "5", "(other,)"])
def test_membership_in_a_dynamic_container_is_kept(source):
    result = n.normalize_tree(("in", X, ("expr", source)))

    assert (result[0], result[2]) == ("in", ("opaque", source))


@pytest.mark.parametrize(
    "container",
    [
        ("attr", "$0", "allowed"),
        ("name", "ALLOWED"),
        ("call", "regions", ("name", "$0")),
        ("subscript", ("name", "TABLE"), ("name", "$0")),
        ("literal", "string", "abc"),
    ],
)
def test_membership_differs_from_equality(container):
    result = n.normalize_tree(("predicate", "in", X, container))

    assert result[0] == "in"
    assert result != n.normalize_tree(("cmp", "==", X, container))


@pytest.mark.parametrize("raw", [("predicate", "not in", X, Y), ("compare", X, "not", "in", Y), ("not_in", X, Y)])
def test_excluded_membership_is_the_negated_membership(raw):
    assert n.normalize_tree(raw) == ("not", n.normalize_tree(("in", X, Y)))


@pytest.mark.parametrize(
    "tree",
    [
        lambda a, b: ("in", ("attr", ("name", a), "x"), ("attr", ("name", b), "allowed")),
        lambda a, b: ("and", ("attr", ("name", b), "on"), ("not_in", ("name", a), ("attr", ("name", b), "allowed"))),
    ],
)
def test_local_names_inside_membership_do_not_matter(tree):
    assert n.normalize_tree(tree("$0", "$1")) == n.normalize_tree(tree("$7", "$3"))


def test_membership_operands_are_never_swapped():
    assert n.normalize_tree(("in", X, Y)) != n.normalize_tree(("in", Y, X))


def test_membership_operands_are_normalized():
    left = ("in", ("cmp", "==", X, True), ("call", "f", ("cmp", "<", 1, Y)))

    same(left, ("in", X, ("call", "f", ("cmp", ">", Y, 1))))


@pytest.mark.parametrize(
    "tag, expected",
    [("in", "x in allowed"), ("not_in", "!(x in allowed)")],
)
def test_membership_reads_as_membership(tag, expected):
    tree = n.normalize_tree((tag, X, ("attr", "$0", "allowed")))

    assert n.render_tree(tree, human=True) == expected


def test_membership_in_a_member_makes_its_owner_check_redundant():
    owner = ("attr", "$0", "plan")
    member = ("in", X, ("attr", owner, "regions"))

    same(("and", owner, member), member)


@pytest.mark.parametrize(
    "tree, anchored",
    [(("in", ("var", "$0"), ("var", "$1")), False), (("in", ("var", "$0"), ("attr", "$1", "allowed")), True)],
)
def test_membership_is_domain_specific_only_with_a_domain_operand(tree, anchored):
    assert n.has_domain_anchor(n.normalize_tree(tree)) is anchored


def test_chain_with_a_dangling_operator_stays_opaque():
    assert n.normalize_tree(("compare", X, "<", Y, "<"))[0] == "opaque"


def test_unknown_operator_node_is_preserved():
    assert text(("xor", X, "raw")) == "xor($0.x, raw)"


@pytest.mark.parametrize(
    "raw, canonical",
    [
        (("not", TRUE), FALSE),
        (("cmp", "==", True, X), X),
        (("cmp", "!=", True, X), ("not", X)),
    ],
)
def test_boolean_literals_fold_on_either_side(raw, canonical):
    same(raw, canonical)


@pytest.mark.parametrize(
    "op, expected",
    [("==", True), ("!=", False), ("<", False), ("<=", True), (">", False), (">=", True)],
)
def test_comparison_that_cancels_to_constants_is_decided(op, expected):
    assert n.normalize_tree(("cmp", op, ("sub", X, X), 0)) == lit(expected)


@pytest.mark.parametrize(
    "raw, canonical",
    [
        (("cmp", ">=", ("sub", 10, X), 0), ("cmp", "<=", X, 10)),
        (("cmp", ">=", ("add", ("sub", 0, X), Y), 0), ("cmp", ">=", Y, X)),
        (("cmp", ">=", ("sub", Y, X), 0), ("cmp", "<=", X, Y)),
        (("cmp", ">=", ("sub", Y, X), 5), ("cmp", "<=", ("sub", X, Y), -5)),
        (("cmp", ">=", ("add", ("sub", 0, X), X), 0), TRUE),
        (("cmp", ">=", ("add", X, 1), X), TRUE),
        (("cmp", ">=", ("add", X, X), ("add", X, Y)), ("cmp", ">=", X, Y)),
    ],
)
def test_linear_comparisons_reduce_to_one_form(raw, canonical):
    same(raw, canonical)


@pytest.mark.parametrize("left", [("add", X, Y), ("add", ("add", X, Y), Z)])
def test_arithmetic_outside_the_supported_shape_is_kept(left):
    assert "+" in text(("cmp", ">=", left, 0))


@pytest.mark.parametrize(
    "left, right",
    [
        (("not", X), ("or", X, Y)),
        (("call", ("attr", "$0", "m"), X), ("call", "f", Y)),
        (("keyword", "k", X), ("lit", "str", "a")),
        (("cmp", "==", X, 1), ("predicate", "instanceof", Y, Z)),
    ],
)
def test_operand_order_does_not_change_the_result(left, right):
    same(("cmp", "==", left, right), ("cmp", "==", right, left))


@pytest.mark.parametrize(
    "terms, kept",
    [
        ([(">=", 1), (">=", 5)], (">=", 5)),
        ([(">=", 5), (">", 1)], (">=", 5)),
        ([("<=", 1), ("<=", 5)], ("<=", 1)),
        ([("<=", 1), ("<", 5)], ("<=", 1)),
        ([("==", 5), (">", 1)], ("==", 5)),
        ([("==", 5), (">=", 1)], ("==", 5)),
        ([("==", 1), ("<", 5)], ("==", 1)),
        ([("==", 1), ("<=", 5)], ("==", 1)),
        ([("==", 5), ("!=", 3)], ("==", 5)),
    ],
)
def test_looser_numeric_bound_is_dropped(terms, kept):
    tree = ("and", *(("cmp", op, X, value) for op, value in terms))

    same(tree, ("cmp", kept[0], X, kept[1]))


@pytest.mark.parametrize("op, kept", [(">", 2**53 + 1), (">=", 2**53 + 1), ("<", 2**53), ("<=", 2**53)])
def test_tighter_of_two_large_bounds_is_kept(op, kept):
    tree = ("and", ("cmp", op, X, 2**53), ("cmp", op, X, 2**53 + 1))

    same(tree, ("cmp", op, X, kept))


@pytest.mark.parametrize(
    "raw, canonical",
    [
        (("cmp", ">=", ("add", X, 1), 2**53 + 2), ("cmp", ">=", X, 2**53 + 1)),
        (("cmp", "==", ("sub", X, 2**53), 1), ("cmp", "==", X, 2**53 + 1)),
        (("cmp", ">", ("sub", Y, X), 2**53 + 1), ("cmp", "<", ("sub", X, Y), -(2**53) - 1)),
    ],
)
def test_arithmetic_with_large_integers_stays_exact(raw, canonical):
    same(raw, canonical)


@pytest.mark.parametrize(
    "first, second",
    [((">", 1), ("==", 0)), (("==", 1), ("==", 2)), ((">", 1), ("==", ("lit", "str", "a")))],
)
def test_bounds_that_do_not_imply_each_other_are_both_kept(first, second):
    tree = ("and", ("cmp", first[0], X, first[1]), ("cmp", second[0], X, second[1]))

    assert n.count_terms(n.normalize_tree(tree)) == 2


def test_shorter_branch_absorbs_the_longer_one():
    same(("or", ("and", X, Y), ("and", X, Y, Z)), ("and", X, Y))


@pytest.mark.parametrize(
    "access",
    [("call", ("attr", "$0", "ready")), ("cmp", ">=", ("sub", ("attr", "$0", "a"), ("attr", "$0", "b")), 2)],
)
def test_existence_check_is_dropped_when_a_member_is_used(access):
    same(("and", "$0", access), access)


def test_arithmetic_alone_anchors_a_rule():
    assert n.has_domain_anchor(n.normalize_tree(("cmp", ">=", ("sub", X, Y), "limit")))
    assert not n.has_domain_anchor(())


def test_arithmetic_renders_with_its_operator():
    assert text(("cmp", ">", ("add", X, Y), ("global", "LIMIT"))) == "($0.x + $0.y) > LIMIT"


def test_method_call_on_a_variable_is_renamed_with_the_rest():
    left = ("and", ("call", ("attr", "$7", "ok"), ("attr", "$9", "id")), ("attr", "$7", "live"))
    right = ("and", ("attr", "$1", "live"), ("call", ("attr", "$1", "ok"), ("attr", "$3", "id")))

    same(left, right)


def test_variables_inside_arithmetic_are_renamed():
    left = ("cmp", ">", ("add", ("attr", "$4", "a"), ("attr", "$8", "b")), ("global", "LIMIT"))
    right = ("cmp", ">", ("add", ("attr", "$0", "a"), ("attr", "$1", "b")), ("global", "LIMIT"))

    same(left, right)


def test_renaming_keeps_variable_comparison_in_text_order():
    tree = n.normalize_tree(("cmp", "<", ("attr", "$9", "same"), ("attr", "$2", "same")))

    assert n.render_tree(tree) == "$0.same < $1.same"


READY = ("attr", "$o", "ready")
USED_MINUS_LIMIT = ("sub", "$used", "$limit")
LIMIT_MINUS_USED = ("sub", "$limit", "$used")


@pytest.mark.parametrize(
    "left, right",
    [
        (("cmp", "<", "$used", "$limit"), ("cmp", ">", "$limit", "$used")),
        (("cmp", "<=", "$used", "$limit"), ("cmp", ">=", "$limit", "$used")),
        (("cmp", "==", "$used", "$limit"), ("cmp", "==", "$limit", "$used")),
        (("cmp", ">", USED_MINUS_LIMIT, 5), ("cmp", "<", LIMIT_MINUS_USED, -5)),
        (("cmp", "<", "$used", "$limit"), ("not", ("cmp", "<=", "$limit", "$used"))),
        (
            ("and", *(("cmp", "<", f"$low{i}", f"$high{i}") for i in range(3))),
            ("and", *(("cmp", ">", f"$high{i}", f"$low{i}") for i in range(3))),
        ),
    ],
)
def test_mirrored_comparison_of_two_variables_is_the_same_rule(left, right):
    same(("and", left, READY), ("and", right, READY))


def test_mirrored_comparison_inside_a_call_is_the_same_rule():
    same(
        ("call", "check", ("cmp", "<", "$used", "$limit"), "$used"),
        ("call", "check", ("cmp", ">", "$limit", "$used"), "$used"),
    )


def test_repeated_mirrored_comparison_is_stated_once():
    once = ("cmp", "<", "$used", "$limit")

    same(("and", once, ("cmp", ">", "$limit", "$used")), once)
    assert n.normalize_tree(("and", once, ("cmp", "<=", "$limit", "$used"))) == lit(False)


@pytest.mark.parametrize("op", ["<", "<=", ">", ">="])
def test_which_side_of_a_comparison_a_variable_is_on_still_matters(op):
    tree = lambda owner: ("and", ("cmp", op, "$used", "$limit"), ("attr", owner, "ready"))

    assert n.normalize_tree(tree("$used")) != n.normalize_tree(tree("$limit"))


def test_comparison_with_an_unknown_operator_keeps_its_operands_in_place():
    tree = n.normalize_tree(("compare", ("attr", "$1", "b"), "<>", ("attr", "$0", "a")))

    assert (tree[1], tree[2][2], tree[3][2]) == ("<>", "b", "a")


def test_receivers_are_pinned_when_every_variable_is_one():
    tree = ("and", ("attr", "$0", "a"), ("attr", "$1", "b"))

    assert text(tree, bindings=(("$0", "self"), ("$1", "this"))) == "$self.a && $self.b"


def test_many_interchangeable_variables_get_stable_names():
    names = ["$a", "$b", "$c", "$d", "$e"]
    forward = ("and", *(("attr", name, "ok") for name in names))
    backward = ("and", *(("attr", name, "ok") for name in reversed(names)))

    assert n.normalize_tree(forward) == n.normalize_tree(backward)
    assert text(forward) == "$0.ok && $1.ok && $2.ok && $3.ok && $4.ok"


@pytest.mark.parametrize(
    "raw, rendered",
    [
        (("binop", "%", X, Y), "binop(%, $0.x, $0.y)"),
        (("cmp", ">=", ("add", X, X), 0), "($0.x + $0.x) >= 0"),
    ],
)
def test_forms_without_a_dedicated_rewrite(raw, rendered):
    assert text(raw) == rendered


def test_negated_group_renders_with_parentheses():
    assert n.render_tree(("not", ("and", ("name", "a"), ("name", "b")))) == "!(name(a) && name(b))"


def test_empty_tree_has_no_terms():
    assert n.normalize_tree(()) == ()
    assert n.count_terms(()) == 0


def test_defensive_branches_of_the_internal_helpers():
    assert n._var_blind_key(7) == "7"
    assert n._canonicalize_linear_cmp("~", ("sub", X, X), lit(0)) is None
    assert n._simplify_boolean(("not", ("not", X))) == X
    assert n.count_terms(("not", ("and", X, Y))) == 2
    assert n.render_tree(("lit", "undefined", None)) == "undefined"


NESTED = [
    lambda v: ("subscript", v, ("literal", "int", "1")),
    lambda v: ("optional_subscript", v, ("literal", "int", "1")),
    lambda v: ("predicate", "instanceof", v, ("name", "Foo")),
    lambda v: ("optional_call", ("name", "f"), v),
]


@pytest.mark.parametrize("wrap", NESTED, ids=["index", "optional index", "predicate", "optional call"])
def test_objects_inside_nested_nodes_are_renamed_with_the_rest(wrap):
    def rule(flagged, wrapped):
        return n.normalize_tree(("and", ("attr", ("name", flagged), "ok"), wrap(("name", wrapped))))

    assert rule("$0", "$0") != rule("$1", "$0")
    assert rule("$1", "$0") == rule("$0", "$1")

