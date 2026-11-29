"""Shapes of noise found on real libraries, and the tiers that keep doubtful findings from blocking."""
import json
from pathlib import Path

import pytest

from ruledrift.cli import main
from ruledrift.detect import _likely_typo, _near_value


def check(tmp_path: Path, files: dict[str, str]) -> tuple[int, list[dict]]:
    project = tmp_path / "p"
    for name, text in files.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    out = tmp_path / "out"
    code = main(["check", str(project), "--out", str(out), "--no-cache"])
    return code, json.loads((out / "report.json").read_text(encoding="utf-8"))["findings"]


def pair(first: str, second: str, params: str = "o") -> str:
    return f"def f1({params}):\n{first}\n\n\ndef f2({params}):\n{second}\n"


@pytest.mark.parametrize("method, risk, exit_code", [
    ('request.method == "POST"', "LOW", 0),
    ('request.method == "POST" and request.user.can_edit', "MEDIUM", 1),
])
def test_http_method_dispatch_on_its_own_is_advisory(tmp_path, method, risk, exit_code):
    def view(name, destination):
        return (f"def {name}(request):\n"
                '    if request.method == "GET":\n'
                "        return render(request)\n"
                f"    elif {method}:\n"
                f"        {destination} = request.data\n"
                f"        return save({destination})\n")

    code, findings = check(tmp_path, {"views.py": view("students", "students") + view("projects", "projects")})
    assert code == exit_code
    assert [(f["rule"], f["risk"]) for f in findings] == [("RD001", risk)]


@pytest.mark.parametrize("other, risk, exit_code", [
    ("supervisor", "LOW", 0),
    ("member", "HIGH", 1),
])
def test_nested_assignment_drift_needs_evidence_of_a_shared_target(tmp_path, other, risk, exit_code):
    first = "    if request.user.is_teacher:\n        if not member.active:\n            member.active = True"
    second = ("    if request.user.is_teacher:\n"
              "        if allowed(team):\n"
              f"            if not {other}.active:\n"
              f"                {other}.active = True")
    code, findings = check(tmp_path, {"views.py": pair(first, second, "request, team, member, supervisor")})
    assert code == exit_code
    assert [(f["rule"], f["risk"]) for f in findings] == [("RD002", risk)]


def test_conditional_pattern_match_still_counts_as_a_predicate(tmp_path):
    body = ("    if glob not in cache:\n"
            "        pattern = cache[glob] = compile(glob)\n"
            "        return pattern.match(name)\n"
            "    return cache[glob].match(name)")
    code, findings = check(tmp_path, {"matching.py": pair(body, body, "glob, name, cache")})
    assert code == 1
    assert [(f["rule"], {site["text"] for site in f["locations"]}) for f in findings] == [
        ("RD001", {"pattern.match(name)"}),
    ]


# --- what is not a condition ---

@pytest.mark.parametrize("body", [
    "    if o.ready:\n        return list(o.items)\n    return []",          # a builtin's value
    "    if o.ready:\n        return '.'.join(o.parts)\n    return ''",       # a string method's value
    "    if o.ready:\n        return o.name or ''\n    return None",          # a value with a fallback
    "    if o.ready:\n        return ERR\n    return OK",                    # a module constant
])
def test_returned_values_are_not_conditions(tmp_path, body):
    code, findings = check(tmp_path, {"a.py": pair(body, body)})
    assert (code, findings) == (0, [])


def test_unknown_local_returned_is_not_a_condition(tmp_path):
    first = "    for x in o.items:\n        if x.ok:\n            found = x\n    return found"
    second = "    for y in o.rows:\n        if y.ready:\n            found = y\n    return found"
    code, findings = check(tmp_path, {"a.py": pair(first, second)})
    assert not any(c["text"] == "found" for f in findings for c in f["locations"])


def test_return_not_implemented_tests_nothing(tmp_path):
    methods = "".join(
        f"    def {name}(self, other):\n        if not isinstance(other, V):\n"
        f"            return NotImplemented\n        return V(self.n)\n\n"
        for name in ("__and__", "__or__"))
    code, findings = check(tmp_path, {"a.py": "class V:\n" + methods})
    assert (code, findings) == (0, [])


def test_comparison_methods_are_not_copies(tmp_path):
    methods = "".join(
        f"    def {name}(self, other):\n        return self.version {op} other.version and self.ok\n\n"
        for name, op in [("__lt__", "<"), ("__le__", "<="), ("__gt__", ">"), ("__ge__", ">=")])
    code, findings = check(tmp_path, {"a.py": "class V:\n" + methods})
    assert (code, findings) == (0, [])


# --- what is not a copy ---

def test_branches_differing_in_a_local_are_not_copies(tmp_path):
    text = ("def show(o, spaces, tabs, newlines):\n    if not o.wstt:\n"
            "        if spaces:\n            o.put(1)\n        if tabs:\n            o.put(2)\n"
            "        if newlines:\n            o.put(3)\n")
    code, findings = check(tmp_path, {"a.py": text})
    assert (code, findings) == (0, [])


def test_different_locals_under_the_same_ifs_are_not_copies(tmp_path):
    first = "    if o.ready and not o.hold:\n        if lineno > 0:\n            o.add(lineno)"
    second = "    if o.ready and not o.hold:\n        if tono > 0:\n            o.add(tono)"
    code, findings = check(tmp_path, {"a.py": f"def a(o, lineno):\n{first}\n\n\ndef b(o, tono):\n{second}\n"})
    assert (code, findings) == (0, [])


def test_renamed_parameters_are_still_copies(tmp_path):
    """Only single-local tests are context-only; a whole rule over renamed parameters is a copy."""
    text = ("def a(age, income):\n    return age >= 18 and income > 2500\n\n\n"
            "def b(years, salary):\n    return years >= 18 and salary > 2500\n")
    code, findings = check(tmp_path, {"a.py": text})
    assert (code, [f["rule"] for f in findings]) == (1, ["RD001"])


def test_same_method_name_in_two_classes_is_still_two_places(tmp_path):
    body = "        if value in self.KNOWN or value in self.EXTRA:\n            self.mark(value)\n"
    filler = "".join(f"\n    def helper{i}(self):\n        return {i}\n" for i in range(60))
    text = (f"class A:\n    def tokens(self, value):\n{body}{filler}\n\n"
            f"class B:\n    def tokens(self, item):\n{body.replace('value', 'item')}")
    code, findings = check(tmp_path, {"a.py": text})
    assert [f["rule"] for f in findings] == ["RD001"]


# --- tiers: report everything, block only what is clearly drift ---

@pytest.mark.parametrize("first, second, blocked", [
    ("'paid'", "'refunded'", False),   # another word: maybe a separate case, reported LOW
    ("'SAVE10'", "'SAVE20'", True),    # only the digits changed
    ("'pending'", "'pendng'", True),   # a slip
])
def test_changed_string_in_a_copy(tmp_path, first, second, blocked):
    code, findings = check(tmp_path, {"a.py": pair(f"    return o.status == {first} and o.total > 0 and o.ok",
                                                   f"    return o.status == {second} and o.total > 0 and o.ok")})
    assert [f["rule"] for f in findings] == ["RD002"]
    assert findings[0]["risk"] == ("HIGH" if blocked else "LOW")
    assert code == (1 if blocked else 0)


def test_shape_checks_are_reported_without_blocking(tmp_path):
    body = "    return isinstance(o, tuple) and len(o) == 2 and o.kind == 'pair'"
    code, findings = check(tmp_path, {"a.py": pair(body, body)})
    assert [(f["rule"], f["risk"]) for f in findings] == [("RD001", "LOW")]
    assert code == 0


def test_business_fields_still_block(tmp_path):
    body = "    return isinstance(o, Order) and o.paid and not o.hold"
    code, findings = check(tmp_path, {"a.py": pair(body, body)})
    assert [(f["rule"], f["risk"]) for f in findings] == [("RD001", "MEDIUM")]
    assert code == 1


@pytest.mark.parametrize("first, second, typo, near", [
    ("pending", "pendng", True, True),
    ("packed", "pakced", True, True),
    ("premium", "premiun", True, True),
    ("SAVE10", "SAVE20", False, True),
    ("item1", "item2", False, True),
    ("pending", "sending", False, False),
    ("shipped", "skipped", False, False),
    ("card", "bank", False, False),
    ("paid", "paid_x", False, False),
])
def test_typo_and_near_value(first, second, typo, near):
    assert (_likely_typo(first, second), _near_value(first, second)) == (typo, near)
