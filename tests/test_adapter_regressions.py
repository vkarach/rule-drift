import pytest

from ruledrift import adapters
from ruledrift.detect import detect
from ruledrift.normalize import count_terms, normalize
from ruledrift.parsing import parse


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

    assert not detect(different)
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
    assert shadowed.tree[1] == "$0"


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

    guarded, direct = fragments
    assert guarded.tree[0:2] == ("and", ("cmp", "==", ("attr", "$0", "mode"), ("lit", "int", 1)))
    [finding] = detect([guarded, direct])
    assert finding.rule == "RD001"


def test_throw_formatting_does_not_split_guards():
    [fragment] = extract("javascript", """
        function check(o) {
            if (!o.ready) throw new Error("blocked");
            if (o.hold) throw new Error(/* explanation */ "blocked");
        }
    """)

    assert fragment.form == "reject"
    assert fragment.tree[0] == "or"
