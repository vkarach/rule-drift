"""One copy of the age check lost its boundary: `>= 18` became `> 18`."""


def web_can_apply(applicant):
    return applicant.age >= 18 and applicant.income > 0 and not applicant.blacklisted


def mobile_can_apply(applicant):
    return applicant.age >= 18 and applicant.income > 0 and not applicant.blacklisted


def branch_can_apply(applicant):
    return applicant.age > 18 and applicant.income > 0 and not applicant.blacklisted
