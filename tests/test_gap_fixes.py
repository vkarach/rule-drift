import json
from pathlib import Path

import pytest

from ruledrift.cli import main

COPY = "def f1(o):\n    return o.paid and not o.hold\n\n\ndef f2(o):\n    return o.paid and not o.hold\n"


def check(tmp_path: Path, files: dict[str, str | bytes]) -> tuple[int, dict]:
    project = tmp_path / "p"
    for name, text in files.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    out = tmp_path / "out"
    code = main(["check", str(project), "--out", str(out), "--no-cache"])
    return code, json.loads((out / "report.json").read_text(encoding="utf-8"))


def rules(report: dict) -> list[str]:
    return [finding["rule"] for finding in report["findings"]]


def pair(first: str, second: str) -> str:
    return f"def f1(o):\n{first}\n\n\ndef f2(o):\n{second}\n"


@pytest.mark.parametrize("name, text", [
    ("a.py", "def f(o):\n    return " + "not " * 3000 + "o.a and o.b\n"),
    ("a.py", "def f(o):\n    return " + "not (" * 11 + "o.a and o.b" + ")" * 11 + "\n"),
    ("a.js", "const f = (o) => " + "!" * 11 + "o.a && o.b;\n"),
])
def test_long_negation_run_is_critical_and_the_rest_is_checked(tmp_path, name, text):
    code, report = check(tmp_path, {name: text, "b.py": COPY})
    assert code == 2
    assert len(report["critical"]) == 1 and "negations in a row (limit 10)" in report["critical"][0]
    assert rules(report) == ["RD001"]


def test_ten_negations_are_analysed(tmp_path):
    code, report = check(tmp_path, {"a.py": "def f(o):\n    return " + "not " * 10 + "o.a and o.b\n"})
    assert code == 0
    assert "critical" not in report


def test_critical_shows_in_the_console(tmp_path, capsys):
    check(tmp_path, {"a.py": "def f(o):\n    return " + "not " * 12 + "o.a and o.b\n"})
    output = capsys.readouterr().out
    assert output.startswith("INCOMPLETE CHECK, not a pass: 1 condition could not be analysed")
    assert "critical: a.py:2: 12 negations in a row" in output


def test_negated_term_is_drift(tmp_path):
    code, report = check(tmp_path, {"a.py": pair("    return o.paid and not o.hold and o.label",
                                                 "    return o.paid and o.hold and o.label")})
    assert (code, rules(report)) == (1, ["RD002"])
    assert any("hold" in d for d in report["findings"][0]["difference"])


def test_negated_term_needs_two_shared_terms(tmp_path):
    code, _ = check(tmp_path, {"a.py": pair("    return o.paid and not o.hold", "    return o.paid and o.hold")})
    assert code == 0


def test_string_typo_is_drift(tmp_path):
    code, report = check(tmp_path, {"a.py": pair("    return o.status == 'pending' and o.ok and o.x",
                                                 "    return o.status == 'pendng' and o.ok and o.x")})
    assert (code, rules(report)) == (1, ["RD002"])


@pytest.mark.parametrize("first, second", [
    ("'card'", "'bank'"),
    ("'item1'", "'item2'"),
    ("'admin'", "'guest'"),
])
def test_different_string_cases_are_not_drift(tmp_path, first, second):
    code, _ = check(tmp_path, {"a.py": pair(f"    return o.kind == {first} and o.ok",
                                            f"    return o.kind == {second} and o.ok")})
    assert code == 0


def test_not_equal_to_different_strings_is_not_drift(tmp_path):
    code, _ = check(tmp_path, {"a.py": pair("    return o.t != 'a' and o.ok", "    return o.t != 'b' and o.ok")})
    assert code == 0


@pytest.mark.parametrize("operator", ["==", "!="])
def test_string_typo_in_a_two_term_rule_is_drift(tmp_path, operator):
    code, report = check(tmp_path, {"a.py": pair(f"    return o.status {operator} 'pending' and o.ok",
                                                 f"    return o.status {operator} 'pendng' and o.ok")})
    assert (code, rules(report)) == (1, ["RD002"])


@pytest.mark.parametrize("name, text", [
    ("a.py", "def f1(o):\n    return getattr(o, 'paid', True) and not o.hold\n"),
    ("a.py", "def f1(o, getattr):\n    return getattr(o, 'paid') and not o.hold\n"),
])
def test_getattr_with_another_meaning_is_not_a_field(tmp_path, name, text):
    _, report = check(tmp_path, {name: text + "\n\ndef f2(o):\n    return o.paid and not o.hold\n"})
    assert "RD001" not in rules(report)


@pytest.mark.parametrize("first", [
    "    if not o.paid:\n        return False\n    elif o.hold:\n        return False\n    return True",
    "    if not o.paid:\n        return False\n    elif o.hold:\n        return False\n"
    "    if o.x:\n        return False\n    return True",
    "    return bool(o.paid and not o.hold)",
    "    return getattr(o, 'paid') and not o.hold",
])
def test_python_form_is_matched(tmp_path, first):
    second = "    return o.paid and not o.hold"
    if "o.x" in first:
        second = "    return o.paid and not o.hold and not o.x"
    code, report = check(tmp_path, {"a.py": pair(first, second)})
    assert (code, rules(report)) == (1, ["RD001"])


@pytest.mark.parametrize("text", [
    "def f(v):\n    if not v or v[0] in ENDS:\n        raise ValueError\n    while v and v[0] not in ENDS:\n        v = g(v)\n",
    "def f(o):\n    if o.at < o.size:\n        while o.at < o.size and o.more:\n            o.step()\n"
    "        if o.at < o.size and o.more:\n            o.stop()\n",
    "def f(m):\n    if m:\n        for k, v in m.items():\n"
    "            assert type(k) is str\n            assert type(v) is str\n",
    pair("    while o.at < o.size and o.more:\n        o.step()",
         "    while o.at < o.size and o.more:\n        o.step()"),
])
def test_loop_mechanics_and_sibling_asserts_are_not_copies(tmp_path, text):
    code, report = check(tmp_path, {"a.py": text})
    assert (code, rules(report)) == (0, [])


@pytest.mark.parametrize("body", [
    "    while i < len(xs) and xs[i].ok:\n        i += 1\n    return i",
    "    assert o.con is not None and o.open\n    return o.con",
    "    assert o.paid and not o.hold",
])
def test_loop_bounds_and_invariants_are_not_rules(tmp_path, body):
    """On real code `while` and `assert` hold loop bounds and invariants, not copied rules."""
    text = f"def f1(o, xs, i=0):\n{body}\n\n\ndef f2(o, xs, i=0):\n{body}\n"
    code, _ = check(tmp_path, {"a.py": text})
    assert code == 0


def test_elif_chain_with_different_outcomes_is_not_a_guard_group(tmp_path):
    first = "    if not o.paid:\n        return False\n    elif o.vip:\n        return True\n    return o.ok"
    code, report = check(tmp_path, {"a.py": pair(first, "    return o.paid and not o.vip")})
    assert "RD001" not in rules(report)


def test_local_bool_and_getattr_are_not_rewritten(tmp_path):
    first = "    bool = len\n    return bool(o.paid and not o.hold)"
    code, report = check(tmp_path, {"a.py": pair(first, "    return o.paid and not o.hold")})
    assert code == 0


@pytest.mark.parametrize("first", [
    "function f1(o) { if (o.paid && !o.hold) { return true; } else { return false; } }",
    "function f1(o) { if (o.paid && !o.hold) return true; else return false; }",
    "const f1 = (o) => (o.paid && !o.hold ? 1 : 0);",
    "const f1 = (o) => Boolean(o.paid && !o.hold);",
])
def test_javascript_form_is_matched(tmp_path, first):
    code, report = check(tmp_path, {"a.js": first + "\nconst f2 = (o) => o.paid && !o.hold;\n"})
    assert (code, rules(report)) == (1, ["RD001"])


def test_javascript_if_else_rejecting_form(tmp_path):
    first = "function f1(o) { if (!o.paid || o.hold) { return false; } else { return true; } }"
    code, report = check(tmp_path, {"a.js": first + "\nconst f2 = (o) => o.paid && !o.hold;\n"})
    assert (code, rules(report)) == (1, ["RD001"])


def test_javascript_action_branches(tmp_path):
    code, report = check(tmp_path, {"a.js": "function f1(o) { if (o.paid && !o.hold) { mailer.send(o); } }\n"
                                            "function f2(o) { if (o.paid && !o.hold) { mailer.send(o); } }\n"})
    assert (code, rules(report)) == (1, ["RD001"])
    assert {c["decision"] for c in report["findings"][0]["locations"]} == {"call send"}


def test_javascript_distinct_actions_are_not_copies(tmp_path):
    code, _ = check(tmp_path, {"a.js": "function f1(o) { if (o.paid && o.email) { mail(o); } }\n"
                                       "function f2(o) { if (o.paid && o.sms) { text(o); } }\n"})
    assert code == 0


def test_javascript_constant_ternary_decides_nothing(tmp_path):
    code, report = check(tmp_path, {"a.js": "const f1 = (o) => (o.paid && !o.hold ? true : true);\n"
                                            "const f2 = (o) => (o.paid && !o.hold ? true : true);\n"})
    assert code == 0


def test_jsx_files_are_checked(tmp_path):
    code, report = check(tmp_path, {"a.jsx": "const f1 = (o) => o.paid && !o.hold;\n"
                                             "const f2 = (o) => o.paid && !o.hold;\n"
                                             "const View = () => <div className='x'>hi</div>;\n"})
    assert (code, rules(report)) == (1, ["RD001"])


@pytest.mark.parametrize("first, second, rule", [
    ("    return n > 5 and flag", "    return n > 6 and flag", "RD002"),
    ("    return o.a > 1 and o.b", "    return o.a > 1.5 and o.b", "RD002"),
    ("    return o.a and o.b and o.c", "    return o.a and o.b", "RD002"),
])
def test_prefilter_keeps_drift(tmp_path, first, second, rule):
    text = pair(first, second).replace("(o)", "(o, n=0, flag=True)")
    code, report = check(tmp_path, {"a.py": text})
    assert (code, rules(report)) == (1, [rule])


def test_many_unrelated_rules_are_fast(tmp_path):
    import time

    text = "".join(f"def f{i}(o):\n    return o.x{i} and not o.y{i} and o.z{i} > 3\n\n\n" for i in range(600))
    started = time.perf_counter()
    code, _ = check(tmp_path, {"a.py": text + COPY.replace("f1", "c1").replace("f2", "c2")})
    assert code == 1
    assert time.perf_counter() - started < 20
