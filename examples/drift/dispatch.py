"""Patch B after "every order needs a shipping label": the check reached portal and api, not batch."""


def portal_can_dispatch(order):
    return order.ready and not order.hold and order.label


def api_can_dispatch(request):
    return not request.hold and request.ready and request.label


def batch_can_dispatch(job):
    return job.ready and not job.hold
