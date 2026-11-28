"""A null check plus a field test, copied with `is not None` in one place and a guard in another."""


def show_avatar(user):
    return user.profile is not None and user.profile.avatar_url and not user.hidden


def avatar_for_api(user):
    if user.profile is None:
        return False
    if not user.profile.avatar_url:
        return False
    if user.hidden:
        return False
    return True
