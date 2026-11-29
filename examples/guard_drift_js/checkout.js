// Checkout rule as guards and as an arrow function; the API copy forgot the stock check.

function webCheckout(cart) {
  if (!cart.items.length) {
    return false;
  }
  if (cart.locked) {
    return false;
  }
  if (!cart.inStock) {
    return false;
  }
  return true;
}

function apiCheckout(cart) {
  if (!cart.items.length || cart.locked) {
    throw new Error("checkout refused");
  }
  return true;
}

const mobileCheckout = (cart) => cart.items.length && !cart.locked && cart.inStock;

module.exports = { webCheckout, apiCheckout, mobileCheckout };
