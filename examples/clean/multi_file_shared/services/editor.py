from rules import can_edit


def save(user, document, text):
    if not can_edit(user, document):
        raise PermissionError("cannot edit")
    document.text = text
