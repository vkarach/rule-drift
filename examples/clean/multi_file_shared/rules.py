"""The access rule lives in one module."""


def can_edit(user, document):
    return user.active and (user.is_admin or document.owner_id == user.id)
