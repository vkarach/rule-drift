"""One-term checks are repeated everywhere and are below `min_terms`: nothing to extract."""


def is_active(user):
    return user.active


def show_badge(user):
    return user.active


def can_login(user):
    return user.active


def is_admin(user):
    return user.role == "admin"


def show_admin_menu(user):
    return user.role == "admin"
