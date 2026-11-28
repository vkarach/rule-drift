"""Regression CI suite — passes 100% on BOTH Patch A and Patch B."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from api import api_activate
from batch import batch_activate
from models import Account
from portal import portal_activate

CHANNELS = [portal_activate, api_activate, batch_activate]


@pytest.mark.parametrize("check", CHANNELS)
def test_accepts_eligible_subscriber(check):
    acc = Account(active=True, fraud_flag=False, tenure_days=60, region="SK", kyc_verified=True)
    assert check(acc) is True


@pytest.mark.parametrize("check", CHANNELS)
def test_rejects_inactive_or_fraudulent(check):
    inactive = Account(active=False, fraud_flag=False, tenure_days=60, region="SK", kyc_verified=True)
    fraud = Account(active=True, fraud_flag=True, tenure_days=60, region="SK", kyc_verified=True)
    assert check(inactive) is False
    assert check(fraud) is False


@pytest.mark.parametrize("check", CHANNELS)
def test_rejects_short_tenure_or_unsupported_region(check):
    too_new = Account(active=True, fraud_flag=False, tenure_days=10, region="SK", kyc_verified=True)
    outside_eu = Account(active=True, fraud_flag=False, tenure_days=60, region="US", kyc_verified=True)
    assert check(too_new) is False
    assert check(outside_eu) is False
