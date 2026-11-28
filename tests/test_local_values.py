"""A rule reads the same whether its values are inline, held in local names, or spelled another way."""
import pytest

from ruledrift import config, pipeline

CANONICAL = ('def check(o):\n    return o.status == "paid" and o.total >= 100 and not o.hold\n')


def _rules(tmp_path, first, second):
    (tmp_path / "a.py").write_text(first, encoding="utf-8")
    (tmp_path / "b.py").write_text(second, encoding="utf-8")
    return sorted({f.rule for f in pipeline.run(tmp_path, config.load(tmp_path)).findings})


@pytest.mark.parametrize("code", [
    'def check(o):\n    state = o.status\n    amount = o.total\n    blocked = o.hold\n'
    '    return state == "paid" and amount >= 100 and not blocked\n',
    'def check(o):\n    paid = o.status == "paid"\n    rest = o.total >= 100 and not o.hold\n    return paid and rest\n',
    'def check(o):\n    state, amount = o.status, o.total\n    return state == "paid" and amount >= 100 and not o.hold\n',
    'def check(o):\n    amount = o.total\n    log(o)\n    return o.status == "paid" and amount >= 100 and not o.hold\n',
    'def check(o):\n    enough = o.total >= 100\n    if o.status == "paid" and enough and not o.hold:\n'
    '        return True\n    return False\n',
    'PAID = "paid"\nMINIMUM = 100\n\ndef check(o):\n    return o.status == PAID and o.total >= MINIMUM and not o.hold\n',
    'def check(o):\n    return o["status"] == "paid" and o["total"] >= 100 and not o["hold"]\n',
    'def check(o):\n    return o.get("status") == "paid" and o.get("total") >= 100 and not o.get("hold")\n',
    'def check(o):\n    return bool(o.status == "paid" and o.total >= 100 and not o.hold)\n',
    'def check(o):\n    return all([o.status == "paid", o.total >= 100, not o.hold])\n',
    'def check(o):\n    return not any([o.status != "paid", o.total < 100, o.hold])\n',
], ids=["aliases", "split", "unpack", "call-between", "branch-local", "module-constants", "subscript",
        "get", "bool", "all", "not-any"])
def test_the_same_rule_written_differently_is_a_copy(tmp_path, code):
    assert _rules(tmp_path, CANONICAL, code) == ["RD001"]


@pytest.mark.parametrize("code", [
    'def check(o):\n    state = o.status\n    amount = o.total\n    return state == "paid" and amount >= 125 and not o.hold\n',
    'MINIMUM = 125\n\ndef check(o):\n    return o.status == "paid" and o.total >= MINIMUM and not o.hold\n',
    'def check(o):\n    return all([o.status == "paid", o.total >= 100])\n',
], ids=["alias", "module-constant", "all"])
def test_drift_is_found_through_local_names(tmp_path, code):
    assert _rules(tmp_path, CANONICAL, code) == ["RD002"]


@pytest.mark.parametrize("code", [
    'def check(o):\n    amount = o.total\n    amount = amount - o.discount\n    log(o)\n'
    '    return o.status == "paid" and amount >= 100 and not o.hold\n',
    'def check(o):\n    amount = o.total\n    o.total = 0\n    return o.status == "paid" and amount >= 100 and not o.hold\n',
    'def check(o):\n    amount = o.total\n    o = refresh(o)\n    return o.status == "paid" and amount >= 100 and not o.hold\n',
    'def check(o):\n    if o.bulk:\n        amount = o.total\n    return o.status == "paid" and amount >= 100 and not o.hold\n',
    'MINIMUM = 100\nMINIMUM = load()\n\ndef check(o):\n    return o.status == "paid" and o.total >= MINIMUM and not o.hold\n',
    'MINIMUM = 100\n\ndef reset():\n    global MINIMUM\n    MINIMUM = 0\n\n\ndef check(o):\n'
    '    return o.status == "paid" and o.total >= MINIMUM and not o.hold\n',
    'MINIMUM = 100\n\ndef check(o, MINIMUM):\n    return o.status == "paid" and o.total >= MINIMUM and not o.hold\n',
], ids=["reassigned", "mutated", "source-rebound", "one-branch", "constant-reassigned", "constant-global", "shadowed"])
def test_a_value_that_may_differ_is_not_substituted(tmp_path, code):
    assert "RD001" not in _rules(tmp_path, CANONICAL, code)
