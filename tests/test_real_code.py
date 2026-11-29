"""Findings on real libraries stay what a person checked them to be (tools/real_code.py).

Synthetic tests are written from the same idea of code as the tool, so they cannot show how it
behaves on code nobody wrote for it. Here every finding on pinned third-party packages has a
hand-checked label in tests/golden/real_code.json:

- a finding without a label fails the test: read it and label it, so noise cannot creep in unseen
- precision may not fall below the measured level
- true findings may not get lost silently
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import real_code  # noqa: E402

# measured on this branch: 72.3% with the metrics group (coverage, crapper), 79.6% without it
MIN_PRECISION = 0.70
# true findings the labels know but the tool no longer reports (while loops, `return value`, ...)
MAX_MISSING_TRUE = 12  # one more once a value-returning function under an if no longer counts as a rule


def test_real_code_findings_match_their_labels():
    result = real_code.score()
    assert result["packages"], "no labelled package is installed"
    assert result["unlabelled"] == [], "new findings on real code: label them in tests/golden/real_code.json"
    assert result["precision"] >= MIN_PRECISION, result["labels"]
    assert result["blocking_precision"] >= MIN_PRECISION, result["blocking"]
    assert len(result["missing_true"]) <= MAX_MISSING_TRUE, result["missing_true"]
