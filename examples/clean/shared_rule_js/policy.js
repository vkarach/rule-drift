// One loan approval rule in JavaScript, defined once.

function canApproveLoan(applicant) {
  return applicant.income >= 3000 && !applicant.hasDebt && applicant.creditScore > 650;
}

module.exports = { canApproveLoan };
