// Patch B from the slides, in JavaScript: the same dispatch rule is copied into every path.

const checks = {
  portal: o => o.ready && !o.hold,
  api:    o => o.ready && !o.hold,
  batch:  o => o.ready && !o.hold,
};

module.exports = { checks };
