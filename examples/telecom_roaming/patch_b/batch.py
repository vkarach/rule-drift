"""Nightly billing batch entry point (Patch B — De Morgan + missing 'DE' roaming country)."""

from models import Account


def batch_activate(sub: Account) -> bool:
    return (
        not (sub.fraud_flag or not sub.active)
        and sub.tenure_days >= 30
        and sub.region in ("SK", "CZ")
    )
