"""A filter is written once and the helper is reused by every report."""


def is_overdue(invoice):
    return not invoice.paid and invoice.days_open > 30


def overdue(invoices):
    return [invoice for invoice in invoices if is_overdue(invoice)]


def overdue_total(invoices):
    return sum(invoice.amount for invoice in invoices if is_overdue(invoice))
