from dataclasses import replace
from pathlib import Path

from fixtures.fragments import PATCH_B

from ruledrift.model import Finding, Report
from ruledrift.report.json_report import from_json, to_json
from ruledrift.report.text_report import not_checked, to_text

SAMPLE = Path(__file__).parent / "fixtures" / "report.json"
DUPLICATE = Finding(
    id="dup", rule="RD001", risk="MEDIUM", locations=tuple(PATCH_B), edits_required=3,
    hint="Extract the rule into one function and call it from portal, api and batch.",
)
DRIFT = Finding(
    id="drift", rule="RD002", risk="HIGH", locations=tuple(PATCH_B),
    difference=("missing term: o.label (present in 2 of 3 copies)",), hint="Add o.label in batch.",
)


def _report(*findings: Finding, risk="LOW", base="") -> Report:
    return Report("0.1.0", "0" * 64, "1" * 64, risk, list(findings), base=base)


def test_verdict_is_the_first_line():
    assert to_text(_report(DUPLICATE, risk="MEDIUM")).startswith("✗ BLOCKED — 1 problem")
    assert to_text(_report()).startswith("✓ PASSED — no problems found")


def test_problem_below_the_limit_passes():
    out = to_text(_report(DUPLICATE, risk="MEDIUM"), fail_on="HIGH")
    assert out.startswith("✓ PASSED — 1 problem below the HIGH limit")


def test_every_problem_names_rule_risk_place_and_fix():
    out = to_text(_report(DRIFT, DUPLICATE, risk="HIGH"))
    assert "1. Copied conditions no longer match  [RD002 · HIGH]" in out
    assert "missing term: o.label (present in 2 of 3 copies)" in out
    assert "2. Same condition copied in 3 places  [RD001 · MEDIUM]" in out
    assert all(loc in out for loc in ("dispatch.py:4", "dispatch.py:5", "dispatch.py:6"))  # every copy, one per line
    assert "fix        Extract the rule into one function" in out


def test_older_and_ignored_findings_are_listed_apart_from_the_verdict():
    new = replace(DUPLICATE, introduced_by_patch=True)
    old = replace(DRIFT, id="old")
    out = to_text(_report(new, old, replace(DUPLICATE, id="ign", ignored=True), risk="MEDIUM", base="a" * 40))
    head, tail = out.split("older findings, not part of the verdict: 2")
    assert "[RD001 · MEDIUM]" in head and "RD002" not in head
    assert "not touched by this patch" in tail and "(ignored)" in tail
    assert "base aaaaaaaaaaaa" in tail


def test_details_only_with_verbose():
    report = _report()
    assert to_text(report) == "✓ PASSED — no problems found\n\nruledrift 0.1.0 · input 111111111111\n"
    out = to_text(report, details=[("files", "2 (python 2)"), ("loops", "3")])
    assert "details" in out and "files      2 (python 2)" in out and "loops      3" in out
    assert "ruledrift 0.1.0 · input 111111111111" in out


def test_color_only_when_asked():
    report = _report(DUPLICATE, risk="MEDIUM")
    assert "\033[" not in to_text(report)
    colored = to_text(report, color=True).splitlines()
    assert "\033[1;38;2;255;85;85m" in colored[0]
    assert not any("\033[1;" in line for line in colored[1:])


def test_not_checked_states_the_reason():
    assert not_checked("path shop does not exist") == "! NOT CHECKED — path shop does not exist\n"


def test_same_report_gives_the_same_text():
    assert to_text(_report(DRIFT, risk="HIGH")) == to_text(_report(DRIFT, risk="HIGH"))


def test_report_json_round_trips():
    text = SAMPLE.read_text(encoding="utf-8")
    assert to_json(from_json(text)) == text
