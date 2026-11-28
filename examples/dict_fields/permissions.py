"""Permission flags returned in dictionaries repeat the same rule as a standalone function."""


def can_delete(user, post):
    return user.active and (user.is_admin or post.author_id == user.id)


def post_permissions(user, post):
    return {
        "delete": user.active and (user.is_admin or post.author_id == user.id),
        "comment": user.active and not post.locked,
    }


def api_permissions(viewer, item):
    allowed = viewer.active and (viewer.is_admin or item.author_id == viewer.id)
    return {"delete": allowed}
