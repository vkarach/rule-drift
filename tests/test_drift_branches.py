"""Branches of one dispatch are different rules, not drifted copies."""
from ruledrift import config, pipeline


def _rules(tmp_path, code):
    (tmp_path / "m.py").write_text(code, encoding="utf-8")
    return [f.rule for f in pipeline.run(tmp_path, config.load(tmp_path)).findings]


def test_same_guard_in_exclusive_branches_is_not_drift(tmp_path):
    code = (
        "def f(node, tag, left, right):\n"
        "    if tag == 'add' and len(node) == 3:\n"
        "        if left is None or right is None:\n"
        "            return None\n"
        "        return left\n"
        "    if tag == 'sub' and len(node) == 3:\n"
        "        if left is None or right is None:\n"
        "            return None\n"
        "        return right\n"
    )
    assert "RD002" not in _rules(tmp_path, code)


def test_guards_on_different_string_cases_are_not_drift(tmp_path):
    code = (
        "def a(previous, last):\n"
        "    if previous is not None:\n"
        "        if last is None or last.type not in {'break_statement', 'return_statement', 'throw_statement'}:\n"
        "            return False\n"
        "    return True\n"
        "def b(parent, context):\n"
        "    if parent.type in {'switch_case', 'switch_default'}:\n"
        "        if context is not None or parent.type == 'switch_default':\n"
        "            return False\n"
        "    return True\n"
    )
    assert "RD002" not in _rules(tmp_path, code)


def test_real_drift_is_still_found(tmp_path):
    code = (
        "def portal(o):\n    return o.ready and not o.hold and o.label\n"
        "def api(o):\n    return o.ready and not o.hold and o.label\n"
        "def batch(o):\n    return o.ready and not o.hold\n"
    )
    assert _rules(tmp_path, code) == ["RD002"]


def test_branches_of_one_function_are_not_drift(tmp_path):
    # the nested filters inherit the outer if, so they look like near copies of it
    code = (
        "def split(items, mask, rule):\n"
        "    if mask is not None and any(mask) and not all(mask):\n"
        "        new = [x for x, t in zip(items, mask) if t]\n"
        "        old = [x for x, t in zip(items, mask) if not t]\n"
        "        if rule == 'RD002':\n"
        "            return new\n"
        "        return old\n"
        "    return items\n"
    )
    assert "RD002" not in _rules(tmp_path, code)


def test_guard_followed_by_a_delegating_return_is_a_duplicate_not_drift(tmp_path):
    (tmp_path / "portal.py").write_text(
        "def portal(c):\n    return c.status == 'active' and c.balance > 0 and c.tier != 'blocked'\n",
        encoding="utf-8",
    )
    code = (
        "from portal import portal\n"
        "def charge(c):\n"
        "    if c.status != 'active' or c.balance <= 0 or c.tier == 'blocked':\n"
        "        return False\n"
        "    return portal(c)\n"
    )
    assert _rules(tmp_path, code) == ["RD001"]


def test_drift_across_functions_of_one_file_is_still_found(tmp_path):
    code = (
        "def portal(o):\n"
        "    return o.ready and not o.hold and o.label\n"
        "def api(o):\n"
        "    return o.ready and not o.hold and o.label\n"
        "def batch(o):\n"
        "    return o.ready and not o.hold\n"
    )
    assert "RD002" in _rules(tmp_path, code)
