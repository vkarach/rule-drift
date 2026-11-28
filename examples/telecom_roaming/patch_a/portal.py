"""Self-care web portal entry point (Patch A)."""

from models import Account
from policy import can_activate_roaming


def portal_activate(account: Account) -> bool:
    return can_activate_roaming(account)
