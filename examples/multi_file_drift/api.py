"""Partner API entry point: has the new `kyc_verified` requirement."""


def api_open_account(request):
    if request.age < 18:
        return False
    if request.sanctioned:
        return False
    if not request.kyc_verified:
        return False
    return True
