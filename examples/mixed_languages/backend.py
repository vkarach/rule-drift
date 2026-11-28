"""Backend copies the coupon rule twice. Copies are compared within one language only."""


def coupon_valid(coupon):
    return coupon.active and not coupon.expired and coupon.uses_left > 0


def apply_coupon(cart, coupon):
    if coupon.active and not coupon.expired and coupon.uses_left > 0:
        cart.apply(coupon)
