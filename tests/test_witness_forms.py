import pytest

from ruledrift.model import Finding, Fragment, Location
from ruledrift.witness_test import synthesize_witness_test

X = ("attr", "$0", "x")


def above(value):
    return ("cmp", ">", X, ("lit", "int", value))


WIDE = ("or", *(("cmp", "==", X, ("lit", "int", value)) for value in (1, 3, 5, 7)))


def fragment(tree, symbol="allow", language="python", file="rules.py"):
    return Fragment(language, Location(file, 1, 1), (0, 0), symbol, "accept", tree, (("$0", "o"),), "")


def finding(*fragments, rule="RD002"):
    return Finding("abc123", rule, "HIGH", fragments)


@pytest.mark.parametrize(
    "case",
    [
        finding(fragment(above(5)), fragment(above(10)), rule="RD001"),
        finding(fragment(above(5))),
        finding(fragment(above(5)), fragment(above(5))),
        finding(fragment(("attr", ("attr", "$0", "owner"), "vip")), fragment(above(5))),
        finding(fragment(above(5), symbol=""), fragment(above(10))),
        finding(fragment(above(5), language="ruby"), fragment(above(10), language="ruby")),
    ],
    ids=["not drift", "one copy", "equivalent", "nested payload", "unnamed", "unknown language"],
)
def test_no_test_is_synthesized_without_a_runnable_counterexample(case):
    assert synthesize_witness_test(case) is None


def test_equivalent_copies_are_skipped_when_picking_the_pair():
    result = synthesize_witness_test(
        finding(fragment(above(5), "a"), fragment(above(5), "b"), fragment(above(10), "c"))
    )

    assert (result.frag_a.symbol, result.frag_b.symbol) == ("a", "c")


def test_python_test_without_a_formula_is_valid_code():
    result = synthesize_witness_test(finding(fragment(WIDE, "a"), fragment(above(100), "b", file="pkg/other.py")))

    assert result.diff_formula is None
    assert "Diverges when" not in result.source_code
    assert "from pkg.other import b as b_b" in result.source_code
    compile(result.source_code, result.filename, "exec")


@pytest.mark.parametrize("language", ["javascript", "typescript"])
def test_javascript_test_without_a_formula_imports_both_copies(language):
    result = synthesize_witness_test(
        finding(
            fragment(WIDE, "a", language, "a.js"),
            fragment(above(100), "b", language, "lib/b.js"),
        )
    )

    assert result.filename == "ruledrift_witness_abc123.test.mjs"
    assert 'import { b as b_b } from "./lib/b.js";' in result.source_code
    assert "Diverges when" not in result.source_code


@pytest.mark.xfail(strict=True, reason="lstrip('./') also eats the dot of a hidden folder")
def test_javascript_import_keeps_a_hidden_folder_name():
    result = synthesize_witness_test(
        finding(
            fragment(above(5), "a", "javascript", ".app/a.js"),
            fragment(above(10), "b", "javascript", "b.js"),
        )
    )

    assert 'from "./.app/a.js";' in result.source_code
