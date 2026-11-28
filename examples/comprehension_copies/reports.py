"""The "overdue invoice" filter is repeated inside comprehensions instead of a helper."""


def overdue(invoices):
    return [inv for inv in invoices if not inv.paid and inv.days_open > 30]


def overdue_total(invoices):
    return sum(i.amount for i in invoices if i.days_open > 30 and not i.paid)


def overdue_ids(invoices):
    return {invoice.id for invoice in invoices if not invoice.paid and invoice.days_open > 30}
