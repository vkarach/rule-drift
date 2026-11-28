"""Subscriber account model for roaming activation checks."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Account:
    active: bool
    fraud_flag: bool
    tenure_days: int
    region: str
    kyc_verified: bool = True
