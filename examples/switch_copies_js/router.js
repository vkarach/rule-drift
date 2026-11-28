// The email check inside a switch is copied into a standalone helper.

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
