// Disjoint numeric ranges are different rules, not drifted copies.
// Known false positive: RuleDrift currently reports this pair as RD002.

const isAdult = (person) => person.age >= 18 && person.verified;
const isChild = (person) => person.age < 12 && person.verified;

module.exports = { isAdult, isChild };
