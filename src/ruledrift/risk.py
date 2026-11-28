from .model import RISK_ORDER, Finding, Risk

RULE_RISK: dict[str, Risk] = {"RD001": "MEDIUM", "RD002": "HIGH", "RD003": "MEDIUM"}


def for_rule(rule: str) -> Risk:
    return RULE_RISK[rule]


def overall(findings: list[Finding], introduced_only: bool = False) -> Risk:
    active = [f.risk for f in findings if not f.ignored and (f.introduced_by_patch or not introduced_only)]
    return max(active, key=RISK_ORDER.__getitem__, default="LOW")


def exit_code(risk: Risk, fail_on: str) -> int:
    return 1 if RISK_ORDER[risk] >= RISK_ORDER[fail_on] else 0
