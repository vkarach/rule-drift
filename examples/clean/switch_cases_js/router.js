// Every case of a switch has its own guard; the cases never overlap.

function canRoute(message) {
  switch (message.channel) {
    case "email":
      if (!message.address || message.bounced) {
        return false;
      }
      return true;
    case "sms":
      if (!message.phone || message.optedOut) {
        return false;
      }
      return true;
    default:
      return false;
  }
}

module.exports = { canRoute };
