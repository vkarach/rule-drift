"""Each payment type has its own case: equal-string tests on different values never overlap."""


def is_card_payment(payment):
    return payment.method == "card" and payment.amount > 0


def is_bank_payment(payment):
    return payment.method == "bank" and payment.amount > 0


def is_cash_payment(payment):
    return payment.method == "cash" and payment.amount > 0
