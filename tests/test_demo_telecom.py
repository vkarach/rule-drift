"""End-to-end verification of the Telecom Roaming realistic demo project."""

import json
import subprocess
import sys
from pathlib import Path

from ruledrift.cli import main

TELECOM = Path(__file__).parent.parent / "examples" / "telecom_roaming"


def test_both_telecom_patches_pass_green_ci():
    for patch in ("patch_a", "patch_b"):
        res = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "tests/test_roaming.py"],
            cwd=TELECOM / patch,
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"{patch} CI failed:\n{res.stdout}\n{res.stderr}"


def test_ruledrift_separates_telecom_patch_a_low_from_patch_b_high_drift(tmp_path):
    out_a = tmp_path / "a"
    out_b = tmp_path / "b"

    code_a = main(["check", str(TELECOM / "patch_a"), "--out", str(out_a), "--no-cache"])
    code_b = main(["check", str(TELECOM / "patch_b"), "--out", str(out_b), "--no-cache"])

    rep_a = json.loads((out_a / "report.json").read_text(encoding="utf-8"))
    rep_b = json.loads((out_b / "report.json").read_text(encoding="utf-8"))

    assert code_a == 0
    assert rep_a["risk"] == "LOW"
    assert rep_a["findings"] == []

    assert code_b == 1
    assert rep_b["risk"] == "HIGH"
    assert len(rep_b["findings"]) == 1
    finding = rep_b["findings"][0]
    assert finding["rule"] == "RD002"
    assert finding["edits_required"] == 3
    all_diffs = " ".join(finding["difference"])
    assert "tenure_days = 30" in all_diffs or "tenure_days == 30" in all_diffs
    assert "'DE'" in all_diffs
