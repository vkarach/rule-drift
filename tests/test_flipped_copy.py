"""A copy with a flipped term or connective no longer states the same rule."""
import pytest

from ruledrift import config, pipeline

PY = "def a(o):\n    return {0}\n\n\ndef b(o):\n    return {1}\n"
JS = "export function a(o) {{ return {0}; }}\nexport function b(o) {{ return {1}; }}\n"


def _rules(tmp_path, name, code):
    (tmp_path / name).write_text(code, encoding="utf-8")
    return [f.rule for f in pipeline.run(tmp_path, config.load(tmp_path)).findings]


@pytest.mark.parametrize("name,template,rule,copy", [
    ("m.py", PY, "o.active and o.age >= 18 and not o.banned", "not o.active and o.age >= 18 and not o.banned"),
    ("m.py", PY, "o.active and o.age >= 18 and not o.banned", "o.active and o.age >= 18 and o.banned"),
    ("m.py", PY, "o.active and o.age >= 18 and not o.banned", "o.active or o.age >= 18 or not o.banned"),
    ("m.js", JS, "o.active && o.age >= 18 && !o.banned", "o.active && o.age >= 18 && o.banned"),
    ("m.js", JS, "o.active && o.age >= 18 && !o.banned", "o.active || o.age >= 18 || !o.banned"),
])
def test_flipped_copy_is_drift(tmp_path, name, template, rule, copy):
    assert _rules(tmp_path, name, template.format(rule, copy)) == ["RD002"]


@pytest.mark.parametrize("rule,copy", [
    ("o.ready and o.force", "o.ready and not o.force"),
    ("o.left and o.right", "o.left or o.right"),
])
def test_two_term_opposites_are_separate_rules(tmp_path, rule, copy):
    assert "RD002" not in _rules(tmp_path, "m.py", PY.format(rule, copy))
