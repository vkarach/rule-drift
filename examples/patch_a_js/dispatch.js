// Patch A from the slides, in JavaScript: the dispatch rule is defined once.

const canDispatch = o =>
  o.ready && !o.hold;

const checks = {
  portal: canDispatch,
  api:    canDispatch,
  batch:  canDispatch,
};

module.exports = { canDispatch, checks };
