import runpy
import sys

import pytest

from ruledrift.model import Experiment, Finding, Fragment, Location, PathResult, Report
from ruledrift.report.agent_report import to_agent
from ruledrift.report.compare_report import to_compare
from ruledrift.report.json_report import to_json
from ruledrift.report.text_report import experiment_lines, to_text

COPY = Fragment("python", Location("a.py", 3, 3), (0, 1), "", "accept", (), (), "x.ready")
BARE = Finding("id1", "RD001", "MEDIUM", ())


def report(*findings, risk="MEDIUM", **extra):
    return Report("0.1.0", "0" * 64, "1" * 64, risk, list(findings), **extra)


def experiment(after_one_edit, **extra):
    paths = (PathResult("portal", "PASS", "PASS"), PathResult("api", after_one_edit, "PASS"))
    return Experiment("a.py:f", "label", 2, paths, **extra)


def test_agent_report_skips_what_a_finding_does_not_have():
    text = to_agent(report(BARE))

    assert "[RD001 MEDIUM] id=id1" in text
    assert "condition:" not in text and "fix:" not in text


@pytest.mark.parametrize("after_one_edit, missed", [("FAIL", "api"), ("PASS", "nothing")])
def test_agent_report_summarizes_the_experiment(after_one_edit, missed):
    text = to_agent(report(experiment=experiment(after_one_edit)))

    assert f"experiment: require label; one edit in a.py:f misses {missed}; edits required 2" in text


def test_agent_report_lists_ignored_findings_apart():
    ignored = Finding("id2", "RD001", "MEDIUM", (COPY,), ignored=True)

    assert "older, not judged: RD001 a.py:3" in to_agent(report(ignored, risk="LOW"))


def test_agent_report_below_the_limit_allows_the_hand_over():
    text = to_agent(report(BARE), "HIGH")

    assert "next: problems are below the limit" in text


def test_compare_prefers_fewer_edits_when_the_risk_is_equal():
    few = report(Finding("a", "RD001", "MEDIUM", (COPY,), edits_required=2))
    many = report(Finding("b", "RD001", "MEDIUM", (COPY,), edits_required=4))

    assert to_compare(many, few, ("many", "few")).startswith("few is easier to change: 2 vs 4 edits per rule change")
    assert to_compare(few, many, ("few", "many")).startswith("few is easier to change: 2 vs 4 edits per rule change")


def test_text_report_names_an_unknown_rule_without_a_location():
    text = to_text(report(Finding("id3", "RD999", "MEDIUM", ())))

    assert "1. RD999  [RD999" in text


def test_experiment_where_one_edit_is_enough():
    lines = experiment_lines(experiment("PASS", error="probe timed out"))

    assert lines[0] == "Experiment: one edit in a.py:f reaches every path"
    assert lines[-1] == "   stopped: probe timed out"


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
@pytest.mark.parametrize("limit, verdict", [([], "BLOCKED"), (["HIGH"], "PASSED")])
def test_saved_report_can_be_previewed(tmp_path, monkeypatch, capsys, limit, verdict):
    saved = tmp_path / "report.json"
    saved.write_text(to_json(report(BARE)), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["text_report", str(saved), *limit])

    runpy.run_module("ruledrift.report.text_report", run_name="__main__")

    assert verdict in capsys.readouterr().out
