import pytest

from ruledrift import config, pipeline, recommend
from ruledrift.adapters import javascript
from ruledrift.parsing import parse

RULE = 'o.status === "paid" && o.total >= 100 && !o.hold'
BASE = f"export function first(o) {{\n  return {RULE};\n}}\n"


def check(tmp_path, copy: str, base: str = BASE, ext: str = "js") -> list[str]:
    (tmp_path / f"a.{ext}").write_text(base, encoding="utf-8")
    (tmp_path / f"b.{ext}").write_text(copy, encoding="utf-8")
    return [f.rule for f in pipeline.run(tmp_path, config.Config()).findings]


def function(body: str, params: str = "o") -> str:
    return f"export function second({params}) {{\n{body}\n}}\n"


def forms(rule: str) -> dict[str, str]:
    bare = rule.replace("o.", "")
    return {
        "if_else": function(f"  if ({rule}) {{\n    return true;\n  }} else {{\n    return false;\n  }}"),
        "ternary": function(f"  return {rule} ? true : false;"),
        "reverse_ternary": function(f"  return !({rule}) ? false : true;"),
        "arrow_ternary": f'export const second = (o) => {rule} ? "yes" : "no";\n',
        "boolean_call": function(f"  return Boolean({rule});"),
        "destructure_param": function(f"  return {bare};", "{ status, total, hold }"),
        "string_result": function(f'  if ({rule}) {{\n    return "approved";\n  }}\n  return "rejected";'),
        "object_result": function(f"  if (!({rule})) {{\n    return {{ ok: false }};\n  }}\n  return {{ ok: true }};"),
        "work_if": function(f"  if ({rule}) {{\n    ship(o);\n  }}"),
        "awaited_work": f"export async function second(o) {{\n  if ({rule}) {{\n    await ship(o);\n  }}\n}}\n",
        "method": f"export class Order {{\n  second() {{\n    return {rule.replace('o.', 'this.')};\n  }}\n}}\n",
        "named_const": "const MINIMUM = 100;\n" + function(f"  return {rule.replace('100', 'MINIMUM')};"),
        "exported_const": "export const MINIMUM = 100;\n" + function(f"  return {rule.replace('100', 'MINIMUM')};"),
    }


@pytest.mark.parametrize("form", list(forms(RULE)))
def test_a_copy_in_another_form_is_found(tmp_path, form):
    assert check(tmp_path, forms(RULE)[form]) == ["RD001"]


@pytest.mark.parametrize("form", list(forms(RULE)))
def test_drift_in_another_form_is_found(tmp_path, form):
    copy = forms(RULE.replace("100", "125"))[form].replace("MINIMUM = 100", "MINIMUM = 125")

    assert check(tmp_path, copy) == ["RD002"]


@pytest.mark.parametrize(
    "copy",
    [
        function(f"  const MINIMUM = o.floor;\n  return {RULE.replace('100', 'MINIMUM')};"),
        "let MINIMUM = 100;\n" + function(f"  return {RULE.replace('100', 'MINIMUM')};"),
        function(f"  return {RULE.replace('o.', '')};", "{ status, total, hold = true }"),
        function(f"  if ({RULE}) {{\n    o.seen = true;\n  }}"),
    ],
    ids=["shadowed-const", "mutable-global", "defaulted-parameter", "assignment-only"],
)
def test_a_form_that_may_differ_is_not_an_exact_copy(tmp_path, copy):
    assert "RD001" not in check(tmp_path, copy)


def test_a_local_boolean_function_is_not_the_builtin(tmp_path):
    copy = "const Boolean = (v) => !v;\n" + function(f"  return Boolean({RULE});")

    assert "RD001" not in check(tmp_path, copy)


def test_different_conditions_before_different_calls_stay_apart(tmp_path):
    def work(name: str, action: str, total: int) -> str:
        rule = RULE.replace("100", str(total))
        return f"export function {name}(o) {{\n  if ({rule}) {{\n    {action}(o);\n  }}\n}}\n"

    assert check(tmp_path, work("second", "refund", 125), work("first", "ship", 100)) == []


@pytest.mark.parametrize("flag", ["ok", "success"])
def test_a_refusal_object_rejects_in_python_too(tmp_path, flag):
    rule = 'o.status == "paid" and o.total >= 100 and not o.hold'
    copy = f'def second(o):\n    if not ({rule}):\n        return {{"{flag}": False}}\n    return {{"{flag}": True}}\n'

    assert check(tmp_path, copy, f"def first(o):\n    return {rule}\n", "py") == ["RD001"]


@pytest.mark.parametrize(
    "copy",
    [
        function(f"  return {RULE.replace('o.', '')};", "{ status, total, hold }"),
        f"export class Order {{\n  second() {{\n    return {RULE.replace('o.', 'this.')};\n  }}\n}}\n",
    ],
    ids=["destructured", "method"],
)
def test_the_advised_helper_never_uses_a_name_that_does_not_exist(tmp_path, copy):
    check(tmp_path, copy)

    code = recommend.main([str(tmp_path), "--no-verify", "--out", str(tmp_path / "out")])

    advice = (tmp_path / "out" / "recommendations.json").read_text(encoding="utf-8")
    assert code == 0
    assert "$" not in advice


def test_the_advised_helper_does_not_take_a_parameter_called_this(tmp_path):
    method = f"export class Order {{\n  first() {{\n    return {RULE.replace('o.', 'this.')};\n  }}\n}}\n"
    check(tmp_path, forms(RULE)["method"], method)

    recommend.main([str(tmp_path), "--no-verify", "--out", str(tmp_path / "out")])

    advice = (tmp_path / "out" / "recommendations.json").read_text(encoding="utf-8")
    assert "(this) {" not in advice
    assert "(self) {" in advice


@pytest.mark.parametrize("container", ["[]", "{}", "[o]", "{ seen: o }"])
def test_a_stateful_container_is_not_replaced_by_its_first_value(container):
    source = f"function f(o) {{ const stack = {container}; fill(stack); return stack.size && o.ready; }}".encode()

    [fragment] = javascript.extract("a.js", parse("javascript", source), source)

    assert fragment.tree[1] == ("attr", "$0", "size")


def test_a_constant_list_is_still_compared_by_value():
    source = b'function f(o) { const OPEN = ["new", "paid"]; return OPEN.includes(o.state) && o.ready; }'

    [fragment] = javascript.extract("a.js", parse("javascript", source), source)

    assert "paid" in repr(fragment.tree)


def test_a_call_before_a_bare_return_is_an_action(tmp_path):
    copy = function(f"  if ({RULE}) {{\n    ship(o);\n    return;\n  }}\n  refund(o);")

    assert check(tmp_path, copy) == ["RD001"]
