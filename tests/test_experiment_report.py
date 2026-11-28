import json
from pathlib import Path

from ruledrift.cli import main
from ruledrift.model import Experiment, PathResult
from ruledrift.report.text_report import experiment_lines

TELECOM = Path(__file__).resolve().parents[1] / "examples" / "telecom_roaming"


def test_one_edit_that_misses_paths_is_named():
    e = Experiment(target="portal.py:portal", attribute="label", edits_required=3, tests_after="PASS", paths=(
        PathResult("portal", "PASS", "PASS"), PathResult("api", "FAIL", "PASS"), PathResult("batch", "FAIL", "PASS")))
    lines = experiment_lines(e)
    assert lines[0] == "Experiment: one edit in portal.py:portal misses 2 paths (api, batch); 3 edits needed"
    assert lines[4].split() == ["api", "FAIL", "PASS"]
    assert lines[-1] == "   existing tests after every edit: PASS"


def test_experiment_that_did_not_run_says_why():
    assert experiment_lines(Experiment(error="experiment.toml not found")) == ["Experiment: experiment.toml not found"]


def test_check_with_experiment_on_the_telecom_demo(tmp_path, capsys):
    assert main(["check", str(TELECOM / "patch_b"), "--experiment", "--no-cache", "--out", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "misses 2 paths (api, batch); 3 edits needed" in out
    paths = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["experiment"]["paths"]
    assert [(p["name"], p["after_one_edit"], p["after_all_edits"]) for p in paths] == [
        ("portal", "PASS", "PASS"), ("api", "FAIL", "PASS"), ("batch", "FAIL", "PASS")]
