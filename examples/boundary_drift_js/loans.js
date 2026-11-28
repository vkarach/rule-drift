// One copy of the age check lost its boundary: `>= 18` became `> 18`.

const rules = {
  web:    (a) => a.age >= 18 && a.income > 0 && !a.blacklisted,
  mobile: (a) => a.age >= 18 && a.income > 0 && !a.blacklisted,
  branch: (a) => a.age > 18 && a.income > 0 && !a.blacklisted,
};

module.exports = { rules };
