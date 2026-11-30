import subprocess
from pathlib import Path

import pytest
from fixtures.fragments import PATCH_B

from ruledrift.cli import main
from ruledrift.model import Finding, Report
from ruledrift.report.agent_report import to_agent

PATCH_B_DIR = Path(__file__).parent.parent / "examples" / "patch_b"


def _check(path, tmp_path, *extra):
    return main(["check", str(path), "--format", "agent", "--no-cache", "--out", str(tmp_path / "out"), *extra])


def test_passed_output():
    out = to_agent(Report("0.1.0", "0" * 64, "1" * 64, "LOW"))
    assert out == ("RULEDRIFT PASSED risk=LOW problems=0 fail_on=MEDIUM\n"
                   "next: no problems, you can hand the code over.\n")


def test_unreadable_is_incomplete_not_pass():
    out = to_agent(Report("0.1.0", "0" * 64, "1" * 64, "LOW", unreadable=["a.py"]))
    assert out.startswith("RULEDRIFT INCOMPLETE") and "cannot read: a.py" in out and "not a pass" in out


def test_blocked_on_patch_b(tmp_path, capsys):
    assert _check(PATCH_B_DIR, tmp_path) == 1
    out = capsys.readouterr().out
    assert out.startswith("RULEDRIFT BLOCKED risk=MEDIUM problems=1 fail_on=MEDIUM")
    for line in (4, 5, 6):
        assert f"dispatch.py:{line}" in out
    assert "\033" not in out and "Never add ids" in out


def test_finding_fields():
    f = Finding("x", "RD002", "HIGH", tuple(PATCH_B), difference=("d1", "d2"), hint="do it")
    out = to_agent(Report("0.1.0", "0" * 64, "1" * 64, "HIGH", [f]))
    assert "difference: d1\n  difference: d2\n  fix: do it" in out


def test_case_16_new_untracked_copy_names_existing_location(tmp_path, capsys):
    proj = tmp_path / "proj"
    proj.mkdir()

    def git(*a):
        subprocess.run(["git", *a], cwd=proj, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "t")
    git("config", "user.email", "t@t")
    (proj / "rules.py").write_text("def can_dispatch(o):\n    return o.ready and not o.hold\n")
    git("add", ".")
    git("commit", "-q", "-m", "init")
    (proj / "api.py").write_text("def api_ok(order):\n    return order.ready and not order.hold\n")
    assert _check(proj, tmp_path, "--base", "HEAD") == 1
    out = capsys.readouterr().out
    assert "rules.py:2" in out and "api.py:2" in out


def test_output_is_identical_on_two_runs(tmp_path, capsys):
    _check(PATCH_B_DIR, tmp_path)
    first = capsys.readouterr().out
    _check(PATCH_B_DIR, tmp_path)
    assert capsys.readouterr().out == first


def test_gate_line_marks_blocking_finding():
    f = Finding("x", "RD002", "HIGH", tuple(PATCH_B))
    out = to_agent(Report("0.1.0", "0" * 64, "1" * 64, "HIGH", [f]), fail_on="MEDIUM")
    assert "  gate: blocks\n" in out


def test_gate_line_below_limit():
    f = Finding("x", "RD001", "LOW", tuple(PATCH_B))
    out = to_agent(Report("0.1.0", "0" * 64, "1" * 64, "LOW", [f]), fail_on="MEDIUM")
    assert "  gate: below MEDIUM\n" in out
