"""The discount condition is copied into conditional expressions."""


def cart_price(cart):
    return cart.total * 0.9 if cart.customer.member and cart.total >= 100 else cart.total


def invoice_price(invoice):
    return invoice.total * 0.9 if invoice.total >= 100 and invoice.customer.member else invoice.total
