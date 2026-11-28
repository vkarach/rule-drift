"""Every example folder gives the verdict it is written for.

examples/<name>        code with a problem: BLOCKED, with the rule named here
examples/clean/<name>  correct code: PASSED, every folder is picked up automatically
LIMITATIONS            examples the tool does not catch yet: the test pins that they PASS
"""
import json
from pathlib import Path

import pytest

from ruledrift.cli import main

EXAMPLES = Path(__file__).parent.parent / "examples"
CLEAN = EXAMPLES / "clean"

BLOCKED = {
    "patch_b": "RD001",
    "patch_b_js": "RD001",
    "drift": "RD002",
    "drift_js": "RD002",
    "registration": "RD001",
    "telecom_roaming/patch_b": "RD002",
    "guard_copies": "RD001",
    "de_morgan": "RD001",
    "boundary_drift": "RD002",
    "boundary_drift_js": "RD002",
    "guard_drift_js": "RD002",
    "comprehension_copies": "RD001",
    "action_branches": "RD002",
    "dict_fields": "RD001",
    "ternary_copies": "RD001",
    "null_checks": "RD001",
    "class_methods": "RD001",
    "multi_file_drift": "RD002",
    "mixed_languages": "RD001",
    "range_comparisons": "RD002",
    "range_comparisons_js": "RD002",
    "opposite_conditions": "RD002",
}
PASSED = ["patch_a", "patch_a_js", "telecom_roaming/patch_a"]
LIMITATIONS = {
    "switch_copies_js": "a reject guard inside a switch case is not matched with a flat copy",
}


def _check(folder: Path, out: Path) -> tuple[int, dict]:
    code = main(["check", str(folder), "--out", str(out), "--no-cache"])
    return code, json.loads((out / "report.json").read_text(encoding="utf-8"))


def _active(report: dict) -> list[dict]:
    return [finding for finding in report["findings"] if not finding["ignored"]]


@pytest.mark.parametrize("name", sorted(BLOCKED))
def test_problem_example_is_blocked(name, tmp_path):
    code, report = _check(EXAMPLES / name, tmp_path)
    assert code == 1
    assert BLOCKED[name] in {finding["rule"] for finding in report["findings"]}


@pytest.mark.parametrize("name", PASSED)
def test_good_example_passes(name, tmp_path):
    code, report = _check(EXAMPLES / name, tmp_path)
    assert (code, _active(report)) == (0, [])


@pytest.mark.parametrize("name", sorted(p.name for p in CLEAN.iterdir() if p.is_dir()))
def test_clean_example_passes(name, tmp_path):
    code, report = _check(CLEAN / name, tmp_path)
    assert code == 0, [f["difference"] or f["rule"] for f in report["findings"]]
    assert _active(report) == []


@pytest.mark.parametrize("name", sorted(LIMITATIONS))
def test_known_limitation_is_not_reported(name, tmp_path):
    code, report = _check(EXAMPLES / name, tmp_path)
    assert (code, _active(report)) == (0, []), f"now detected, move {name} to BLOCKED"


def test_every_example_folder_is_listed():
    folders = {p.name for p in EXAMPLES.iterdir() if p.is_dir()} - {"clean", "telecom_roaming"}
    listed = {name for name in [*BLOCKED, *PASSED, *LIMITATIONS] if "/" not in name}
    assert folders == listed
