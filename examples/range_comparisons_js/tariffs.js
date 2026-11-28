// Two rules share every term except one comparison on the same field.
// RuleDrift reports the pair as RD002 ("comparison differs").

const isAdult = (person) => person.age >= 18 && person.verified;
const isChild = (person) => person.age < 12 && person.verified;

module.exports = { isAdult, isChild };
