from .model import RISK_ORDER, Finding, Risk


def overall(findings: list[Finding]) -> Risk:
    active = [f.risk for f in findings if not f.ignored]
    return max(active, key=RISK_ORDER.__getitem__, default="LOW")


def exit_code(risk: Risk, fail_on: str) -> int:
    return 1 if RISK_ORDER[risk] >= RISK_ORDER[fail_on] else 0
