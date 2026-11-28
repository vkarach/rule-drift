"""Web entry point: has the new `kyc_verified` requirement."""


def web_open_account(customer):
    return customer.age >= 18 and not customer.sanctioned and customer.kyc_verified
