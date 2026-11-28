"""Case 6: web and mobile repeat the same registration rule."""


def register_web(applicant):
    return applicant.email_verified and applicant.age >= 18 and applicant.status == "pending"


def register_mobile(candidate):
    return candidate.email_verified and candidate.age >= 18 and candidate.status == "pending"
