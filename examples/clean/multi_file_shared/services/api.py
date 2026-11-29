from rules import can_edit


def patch_document(request):
    return {"allowed": can_edit(request.user, request.document)}
