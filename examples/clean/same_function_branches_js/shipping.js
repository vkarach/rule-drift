// Branches of one function look alike, but they are one decision, not copies of a rule.

function canShip(order) {
  if (order.international) {
    if (order.express && !order.customsForm) {
      return false;
    }
  } else {
    if (order.express && !order.address) {
      return false;
    }
  }
  return true;
}

module.exports = { canShip };
