"""Nightly billing batch entry point (Patch A)."""

from models import Account
from policy import can_activate_roaming


def batch_activate(sub: Account) -> bool:
    return can_activate_roaming(sub)
