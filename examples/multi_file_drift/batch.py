"""Nightly batch: still the old rule, `kyc_verified` never reached it."""


def batch_open_account(row):
    return row.age >= 18 and not row.sanctioned
