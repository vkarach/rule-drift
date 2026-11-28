import json
from pathlib import Path

from ruledrift.cli import main
from ruledrift.report.compare_report import names_for

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _compare(tmp_path, a, b, capsys):
    code = main(["compare", str(a), str(b), "--out", str(tmp_path)])
    return code, capsys.readouterr(), json.loads((tmp_path / "compare.json").read_text(encoding="utf-8"))


def test_case_12_patch_a_against_patch_b(tmp_path, capsys):
    code, out, data = _compare(tmp_path, EXAMPLES / "patch_a", EXAMPLES / "patch_b", capsys)

    assert code == 0  # compare never blocks, it only shows the difference
    assert out.out.splitlines()[0] == "patch_a is easier to change: LOW vs MEDIUM"
    assert data["a"]["summary"] == {"verdict": "PASSED", "risk": "LOW", "copies": 0, "edits": 1, "drifted": 0}
    assert data["b"]["summary"] == {"verdict": "BLOCKED", "risk": "MEDIUM", "copies": 3, "edits": 3, "drifted": 0}
    assert all(loc in out.out for loc in ("dispatch.py:4", "dispatch.py:5", "dispatch.py:6"))  # every copy, one per line


def test_same_input_gives_the_same_compare_json(tmp_path, capsys):
    first = _compare(tmp_path / "1", EXAMPLES / "patch_a", EXAMPLES / "patch_b", capsys)[2]
    second = _compare(tmp_path / "2", EXAMPLES / "patch_a", EXAMPLES / "patch_b", capsys)[2]
    assert first == second


def test_missing_path_is_not_checked(tmp_path, capsys):
    assert main(["compare", str(EXAMPLES / "patch_a"), str(tmp_path / "nope"), "--out", str(tmp_path)]) == 2
    assert "NOT CHECKED" in capsys.readouterr().err


def test_equal_sides_say_no_difference(tmp_path, capsys):
    code, out, _ = _compare(tmp_path, EXAMPLES / "patch_b", EXAMPLES / "patch_b", capsys)
    assert code == 0
    assert out.out.splitlines()[0] == "no difference: both MEDIUM, 3 edits per rule change"


def test_full_paths_only_when_folder_names_clash():
    old = Path("old/patch")
    new = Path("new/patch")
    assert names_for(old, new) == (str(old), str(new))
    assert names_for(Path("x/patch_a"), Path("y/patch_b")) == ("patch_a", "patch_b")


def test_case_12_in_javascript_from_the_slides(tmp_path, capsys):
    code, out, data = _compare(tmp_path, EXAMPLES / "patch_a_js", EXAMPLES / "patch_b_js", capsys)

    assert code == 0
    assert out.out.splitlines()[0] == "patch_a_js is easier to change: LOW vs MEDIUM"
    assert data["b"]["summary"]["copies"] == 3


def test_javascript_drift_example_is_high(tmp_path, capsys):
    assert main(["check", str(EXAMPLES / "drift_js"), "--no-cache", "--out", str(tmp_path)]) == 1
    assert "[RD002 · HIGH]" in capsys.readouterr().out
