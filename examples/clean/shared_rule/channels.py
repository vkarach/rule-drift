"""Every channel calls the shared rule instead of repeating it."""

from policy import can_refund


def web_refund(order):
    if not can_refund(order):
        return "refund rejected"
    return "refund accepted"


def support_refund(ticket):
    return can_refund(ticket.order)


handlers = {
    "web": can_refund,
    "mobile": can_refund,
    "support": lambda ticket: can_refund(ticket.order),
}
