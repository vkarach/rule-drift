// Every channel reuses the shared rule.

const { canApproveLoan } = require("./policy");

const channels = {
  branch: canApproveLoan,
  online: canApproveLoan,
  partner: (request) => canApproveLoan(request.applicant),
};

function approveOnline(applicant) {
  if (!canApproveLoan(applicant)) {
    return false;
  }
  return true;
}

module.exports = { channels, approveOnline };
