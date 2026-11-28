"""Self-care web portal entry point (Patch B — inlined rule)."""

from models import Account


def portal_activate(account: Account) -> bool:
    return (
        account.active
        and not account.fraud_flag
        and account.tenure_days >= 30
        and account.region in ("SK", "CZ", "DE")
    )
