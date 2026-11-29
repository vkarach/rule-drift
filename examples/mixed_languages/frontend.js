// The frontend has the same rule once; it is not matched with the Python copies.

const couponValid = (coupon) => coupon.active && !coupon.expired && coupon.usesLeft > 0;

module.exports = { couponValid };
