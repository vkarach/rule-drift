// Patch B after "every order needs a shipping label": the check reached portal and api, not batch.

const checks = {
  portal: o => o.ready && !o.hold && o.label,
  api:    o => o.ready && !o.hold && o.label,
  batch:  o => o.ready && !o.hold,
};

module.exports = { checks };
