"""One shipping rule written three ways: guard clauses, a raise guard and a boolean return."""


def can_ship(order):
    if not order.paid:
        return False
    if order.blocked:
        return False
    return True


def ship_now(order, courier):
    if not order.paid or order.blocked:
        raise ValueError("order cannot be shipped")
    courier.pick_up(order)


def show_ship_button(order):
    return order.paid and not order.blocked
