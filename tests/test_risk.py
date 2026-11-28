import pytest

from ruledrift import risk
from ruledrift.model import Finding


def finding(level: str, **extra) -> Finding:
    return Finding(id=level, rule="RD001", risk=level, locations=(), **extra)


@pytest.mark.parametrize(("rule", "level"), [("RD001", "MEDIUM"), ("RD002", "HIGH"), ("RD003", "MEDIUM")])
def test_risk_follows_the_rule(rule, level):
    assert risk.for_rule(rule) == level


def test_no_findings_is_low():
    assert risk.overall([]) == "LOW"


def test_overall_risk_is_the_highest_one():
    assert risk.overall([finding("MEDIUM"), finding("HIGH"), finding("LOW")]) == "HIGH"


def test_ignored_findings_do_not_count():
    assert risk.overall([finding("HIGH", ignored=True), finding("MEDIUM")]) == "MEDIUM"


@pytest.mark.parametrize(
    ("level", "fail_on", "code"),
    [("LOW", "MEDIUM", 0), ("MEDIUM", "MEDIUM", 1), ("HIGH", "MEDIUM", 1), ("MEDIUM", "HIGH", 0), ("LOW", "LOW", 1)],
)
def test_exit_code_compares_with_the_threshold(level, fail_on, code):
    assert risk.exit_code(level, fail_on) == code
