// The email check inside a switch is copied into a standalone helper.
//
// Current limitation: a reject guard inside a switch case (or a nested if) is modeled
// together with its case, so RuleDrift does not match it with the flat copy below and
// the check PASSES. tests/test_examples.py pins this behavior.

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
