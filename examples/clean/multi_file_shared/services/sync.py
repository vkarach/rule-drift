from rules import can_edit


def sync_all(user, documents):
    return [d for d in documents if can_edit(user, d)]
