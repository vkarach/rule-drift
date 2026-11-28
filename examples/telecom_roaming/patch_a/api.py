"""Partner REST API entry point (Patch A)."""

from models import Account
from policy import can_activate_roaming


def api_activate(req: Account) -> bool:
    return can_activate_roaming(req)
