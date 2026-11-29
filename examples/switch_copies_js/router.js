// The email check inside a switch is copied into a standalone helper.
//
// The case rejects with a guard and then returns true, so it accepts exactly when the
// channel is "email" and the guard does not fire: the same rule as the flat copy below.

function canRoute(message) {
  switch (message.channel) {
    case "email":
      if (!message.address || message.bounced) {
        return false;
      }
      return true;
    case "sms":
      return Boolean(message.phone);
    default:
      return false;
  }
}

const canSendEmail = (message) =>
  message.channel === "email" && message.address && !message.bounced;

module.exports = { canRoute, canSendEmail };
