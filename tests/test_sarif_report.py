import json
from dataclasses import replace
from pathlib import Path

from fixtures.fragments import PATCH_B

from ruledrift.cli import main
from ruledrift.model import Finding, Report
from ruledrift.report.sarif_report import to_sarif

EXAMPLE = Path(__file__).parent.parent / "examples" / "patch_b"


def _run(tmp_path, name="out"):
    assert main(["check", str(EXAMPLE), "--no-cache", "--out", str(tmp_path / name)]) in (0, 1)
    return (tmp_path / name / "report.sarif").read_text(encoding="utf-8")


def _report(*findings):
    return Report("0.1.0", "0" * 64, "1" * 64, "HIGH", list(findings))


def _finding(**kw):
    return Finding(id="x", rule="RD002", risk="HIGH", locations=tuple(PATCH_B), **kw)


def test_patch_b_example(tmp_path):
    doc = json.loads(_run(tmp_path))
    assert doc["version"] == "2.1.0"
    (result,) = doc["runs"][0]["results"]
    assert result["ruleId"] == "RD001" and result["level"] == "warning"
    lines = [l["physicalLocation"]["region"]["startLine"] for l in result["locations"]]
    assert len(lines) == 3 and lines == sorted(lines) and all(n > 0 for n in lines)


def test_rule_ids_are_declared(tmp_path):
    run = json.loads(_run(tmp_path))["runs"][0]
    declared = {r["id"] for r in run["tool"]["driver"]["rules"]}
    assert {r["ruleId"] for r in run["results"]} <= declared


def test_high_is_error():
    (result,) = json.loads(to_sarif(_report(_finding())))["runs"][0]["results"]
    assert result["level"] == "error"


def test_identical_output(tmp_path):
    assert _run(tmp_path, "a") == _run(tmp_path, "b")


def test_ignored_is_suppressed():
    (result,) = json.loads(to_sarif(_report(replace(_finding(), ignored=True))))["runs"][0]["results"]
    assert result["suppressions"] == [{"kind": "external"}]
