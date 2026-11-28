"""The same login rule in De Morgan form, reordered and with renamed variables."""


def can_login(user):
    return user.active and not user.banned and user.email_verified


def api_can_login(account):
    return not (account.banned or not account.active) and account.email_verified


def sso_can_login(u):
    return u.email_verified and not (not u.active or u.banned)
