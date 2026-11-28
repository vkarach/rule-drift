"""Single shared roaming activation policy (Patch A)."""

from models import Account


def can_activate_roaming(account: Account) -> bool:
    return (
        account.active
        and not account.fraud_flag
        and account.tenure_days >= 30
        and account.region in ("SK", "CZ", "DE")
    )
