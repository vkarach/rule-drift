"""The same branch condition decides one action in two places; one copy misses `not order.cancelled`."""


def after_payment(order, mailer):
    if order.paid and order.customer.email_opt_in and not order.cancelled:
        mailer.send_receipt(order)


def nightly_resend(order, mailer):
    if order.paid and order.customer.email_opt_in and not order.cancelled:
        mailer.send_receipt(order)


def admin_resend(order, mailer):
    if order.paid and order.customer.email_opt_in:
        mailer.send_receipt(order)
