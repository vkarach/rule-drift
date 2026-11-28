from pathlib import Path

from ruledrift.cli import main

EXAMPLES = Path(__file__).parent.parent / "examples"


def test_check_writes_report(tmp_path):
    assert main(["check", str(EXAMPLES / "patch_b"), "--out", str(tmp_path), "--no-cache"]) in (0, 1)
    assert (tmp_path / "report.json").exists()


def test_report_is_reproducible(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    main(["check", str(EXAMPLES / "patch_b"), "--out", str(a), "--no-cache"])
    main(["check", str(EXAMPLES / "patch_b"), "--out", str(b), "--no-cache"])
    assert (a / "report.json").read_bytes() == (b / "report.json").read_bytes()


def test_missing_path_is_tool_error(tmp_path):
    assert main(["check", str(tmp_path / "nope"), "--out", str(tmp_path)]) == 2
