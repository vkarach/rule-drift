import pytest

from ruledrift import adapters
from ruledrift.detect import detect
from ruledrift.normalize import count_terms, normalize
from ruledrift.parsing import parse
from ruledrift.pipeline import _against_base


def extract(language, source):
    data = source.encode()
    return adapters.extract(language, "rules", parse(language, data), data)


@pytest.mark.parametrize(("language", "source"), [
    ("javascript", """function guarded(o) {
        if (o.enabled) { if (!o.ready || o.hold) return false; }
        return true;
    }
    const direct = o => o.ready && !o.hold;"""),
    ("python", """def guarded(o):
    if o.enabled:
        if not o.ready or o.hold:
            return False
    return True

def direct(o):
    return o.ready and not o.hold
"""),
])
def test_nested_guards_keep_the_enclosing_condition(language, source):
    guarded, direct = extract(language, source)

    assert guarded.tree[0:2] == ("and", ("attr", "$0", "enabled"))
    assert guarded.tree != direct.tree
    assert not any(finding.rule == "RD001" for finding in detect([guarded, direct]))


@pytest.mark.parametrize(("operator", "language", "template"), [
    (" and ", "python", "def check(o):\n    return {}"),
    (" or ", "python", "def check(o):\n    return {}"),
    (" && ", "javascript", "const check = o => {};"),
    (" || ", "javascript", "const check = o => {};"),
])
def test_long_conditions_survive_extraction_and_normalization(operator, language, template):
    condition = operator.join(f"o.f{index}" for index in range(1200))

    [fragment] = extract(language, template.format(condition))

    assert fragment.text == condition
    assert count_terms(normalize(fragment)) == 1200


def test_javascript_null_tests_keep_strict_and_loose_semantics():
    different = extract("javascript", """
        const a = o => o === null && ready();
        const b = o => !(o != null) && ready();
    """)
    equivalent = extract("javascript", """
        const a = o => o.enabled && o.value === null;
        const c = o => o.enabled && !(o.value !== null);
    """)

    assert not any(finding.rule == "RD001" for finding in detect(different))
    [finding] = detect(equivalent)
    assert finding.rule == "RD001"


def test_python_identity_to_none_is_an_existence_check():
    fragments = extract("python", """
def first(x):
    return x is not None and x.ready

def second(y):
    return None is not y and y.ready
""")

    assert all(count_terms(normalize(fragment)) == 1 for fragment in fragments)
    assert not detect(fragments)


def test_destructured_property_names_survive_aliasing():
    first, second, alias = extract("javascript", """
        const first = ({ready}, o) => ready && o.allowed;
        const second = ({paid}, o) => paid && o.allowed;
        const alias = ({ready: active}, o) => active && o.allowed;
    """)

    assert not detect([first, second])
    [finding] = detect([first, alias])
    assert finding.rule == "RD001"


def test_local_shadowing_does_not_inherit_the_parameter_property():
    unshadowed, shadowed = extract("javascript", """
        const plain = ({ready}, o) => ready && o.allowed;
        function local({ready}, o) {
            { const ready = o.available; return ready && o.allowed; }
        }
    """)

    assert unshadowed.tree[1] == ("destructured", "parameter[0].ready", "$0")
    assert shadowed.tree[1] == ("attr", "$0", "available")  # the local const, not the parameter


def test_destructuring_defaults_keep_property_and_value():
    first, different_key, different_default, alias = extract("javascript", """
        const first = ({ready=false}, o) => ready && o.allowed;
        const differentKey = ({paid=false}, o) => paid && o.allowed;
        const differentDefault = ({ready=true}, o) => ready && o.allowed;
        const alias = ({ready: active = false}, o) => active && o.allowed;
    """)

    assert not any(finding.rule == "RD001" for finding in detect([first, different_key, different_default]))
    assert detect([first, alias])[0].rule == "RD001"


def test_reassigned_parameter_no_longer_refers_to_the_original_property():
    fragments = extract("javascript", """
        function a({ready}, o) { ready = o.approved; return ready && o.allowed; }
        function b({paid}, o) { paid = o.approved; return paid && o.allowed; }
    """)

    assert [fragment.tree[1] for fragment in fragments] == ["$0", "$0"]
    assert [finding.rule for finding in detect(fragments)] == ["RD001"]


def test_enclosing_guard_resolves_each_shadowed_js_name_at_its_source():
    guarded, direct = extract("javascript", """
        function guarded(o) {
            if (o.enabled) {
                const o = other();
                if (o.hold) return false;
            }
            return true;
        }
        const direct = o => !(o.enabled && o.hold);
    """)

    assert guarded.tree == ("and", ("attr", "$0", "enabled"), ("attr", ("call", "other"), "hold"))
    assert not any(finding.rule == "RD001" for finding in detect([guarded, direct]))


@pytest.mark.parametrize(("language", "source"), [
    ("javascript", """function a(check = () => order.ready && !order.hold) { var order; }
    function b(check = () => item.ready && !item.hold) { var item; }"""),
    ("python", """def a(order, check=lambda: order.ready and not order.hold): pass
def b(item, check=lambda: item.ready and not item.hold): pass
"""),
])
def test_default_parameter_closure_cannot_see_the_function_body(language, source):
    fragments = extract(language, source)

    assert len(fragments) == 2
    assert all(not fragment.bindings for fragment in fragments)
    assert not detect(fragments)


def test_python_else_and_elif_guards_keep_earlier_branch_conditions():
    elif_guard, else_guard = extract("python", """def check(o):
    if o.first:
        pass
    elif o.second:
        if o.blocked:
            return False
    else:
        if o.hold:
            return False
""")

    first = ("attr", "$0", "first")
    second = ("attr", "$0", "second")
    assert elif_guard.tree == ("and", ("not", first), second, ("attr", "$0", "blocked"))
    assert else_guard.tree == ("and", ("not", first), ("not", second), ("attr", "$0", "hold"))


def test_base_detects_a_duplicate_created_by_editing_only_outer_guard():
    source = """function guarded(o) {
    if (o.active) {
        if (!o.ready || o.hold) return false;
    }
    return true;
}
const direct = o => !o.enabled || (o.ready && !o.hold);
"""
    before = extract("javascript", source)
    after = extract("javascript", source.replace("o.active", "o.enabled"))

    assert not detect(before)
    [finding] = _against_base(detect(after), {"rules": [(2, 2)]}, before)
    assert finding.introduced_by_patch
    assert after[0].text == "!o.ready || o.hold"


def test_prover_correlates_null_and_nullish_tests_on_the_same_value():
    equivalent = extract("javascript", """
        const a = o => o.value === null && o.ready;
        const b = o => o.value === null && o.value == null && o.ready;
    """)
    contradictions = extract("javascript", """
        const a = o => o.value === null && o.value != null && o.ready;
        const b = o => o.value === null && o.value != null && o.ready;
    """)

    assert [finding.rule for finding in detect(equivalent)] == ["RD001"]
    assert not detect(contradictions)


def test_nullish_vs_string_check_still_reports_comparison_drift():
    fragments = extract("javascript", """
        const a = o => o.value != null && o.ready;
        const b = o => o.value !== "blocked" && o.ready;
    """)

    [finding] = detect(fragments)
    assert (finding.rule, finding.risk) == ("RD002", "HIGH")
    assert "comparison differs" in finding.difference[0]
    assert any(line.startswith("witness: ") for line in finding.difference[1:])


@pytest.mark.parametrize(("language", "source"), [
    ("javascript", """function portal(order) { return () => order.ready && !order.hold; }
    function api(item) { return () => item.ready && !item.hold; }"""),
    ("python", """def portal(order):
    return lambda: order.ready and not order.hold

def api(item):
    return lambda: item.ready and not item.hold
"""),
    ("python", """def portal(ctx):
    with ctx as order:
        return order.ready and not order.hold

def api(ctx):
    with ctx as item:
        return item.ready and not item.hold
"""),
    ("javascript", """function portal(items) {
        for (const order of items) { if (!order.ready || order.hold) return false; }
    }
    function api(items) {
        for (const item of items) { if (!item.ready || item.hold) return false; }
    }"""),
])
def test_captured_and_scoped_locals_can_be_renamed(language, source):
    first, second = extract(language, source)

    assert len(first.bindings) == len(second.bindings) == 1
    [finding] = detect([first, second])
    assert finding.rule == "RD001"


def test_switch_guard_keeps_case_selector_and_last_span():
    fragments = extract("javascript", """
        function check(o) {
            switch (o.mode) {
                case 1: if (!o.ready) return false; if (o.hold) return false; break;
                case 2: if (o.blocked) return false;
            }
        }
        const direct = o => o.mode !== 1 || (o.ready && !o.hold);
    """)

    guarded, later, direct = fragments
    assert guarded.tree[0:2] == ("and", ("cmp", "==", ("attr", "$0", "mode"), ("lit", "int", 1)))
    assert later.tree == ("and", ("cmp", "==", ("attr", "$0", "mode"), ("lit", "int", 2)), ("attr", "$0", "blocked"))
    [finding] = detect([guarded, direct])
    assert finding.rule == "RD001"


def test_switch_does_not_claim_a_unique_path_after_fallthrough():
    [first] = extract("javascript", """
        function check(o) {
            switch (o.mode) {
                case 1: if (o.hold) return false;
                case 2: { if (o.blocked) return false; }
            }
        }
    """)

    assert first.text == "o.hold"


def test_invalid_outer_predicate_does_not_break_extraction_of_other_rules():
    fragments = extract("javascript", """
        function broken(o) {
            if (o.active && ) { if (o.hold) return false; }
        }
        const valid = o => o.ready && !o.hold;
    """)

    assert [fragment.symbol for fragment in fragments] == ["valid"]


def test_throw_formatting_does_not_split_guards():
    [fragment] = extract("javascript", """
        function check(o) {
            if (!o.ready) throw new Error("blocked");
            if (o.hold) throw new Error(/* explanation */ "blocked");
        }
    """)

    assert fragment.form == "reject"
    assert fragment.tree[0] == "or"
