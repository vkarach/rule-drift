"""Similar conditions start different actions: these are separate rules, not drifted copies."""


def on_order_paid(order, mailer):
    if order.paid and order.customer.email_opt_in:
        mailer.send_receipt(order)


def on_order_shipped(order, sms):
    if order.paid and order.customer.sms_opt_in:
        sms.send_tracking(order)
