"""Partner REST API entry point (Patch B — guard clauses + subtle `<= 30` boundary drift)."""

from models import Account


def api_activate(req: Account) -> bool:
    if not req.active:
        return False
    if req.fraud_flag:
        return False
    if req.tenure_days <= 30:
        return False
    if req.region not in ("SK", "CZ", "DE"):
        return False
    return True
