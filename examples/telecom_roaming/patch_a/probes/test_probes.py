"""Stage 4 Change Experiment probes: tomorrow every channel must require `kyc_verified`."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import api_activate
from batch import batch_activate
from models import Account
from portal import portal_activate


def _assert_requires_kyc(fn) -> None:
    with_kyc = Account(active=True, fraud_flag=False, tenure_days=60, region="SK", kyc_verified=True)
    without_kyc = Account(active=True, fraud_flag=False, tenure_days=60, region="SK", kyc_verified=False)
    assert fn(with_kyc) is True
    assert fn(without_kyc) is False


def test_probe_portal() -> None:
    _assert_requires_kyc(portal_activate)


def test_probe_api() -> None:
    _assert_requires_kyc(api_activate)


def test_probe_batch() -> None:
    _assert_requires_kyc(batch_activate)
