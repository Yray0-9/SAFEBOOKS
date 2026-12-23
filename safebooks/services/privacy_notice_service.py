"""Version and explicit acceptance validation for the account privacy notice."""

# Update this version whenever the notice or the acceptance wording changes.
# The current notice is still a local draft pending the controller's review.
PRIVACY_NOTICE_VERSION = "draft-1"


def privacy_acceptance_error(accepted, notice_version, *, document=False):
    if accepted is not True and accepted != "true":
        if document:
            return "Consent to the processing of your verification document is required."
        return "Please acknowledge the Privacy Notice before creating your account."
    if not isinstance(notice_version, str) or notice_version != PRIVACY_NOTICE_VERSION:
        return "The Privacy Notice has changed or is missing. Reload this page and review it before continuing."
    return None


def privacy_receipt(notice_version, accepted_at):
    return {"notice_version": notice_version, "accepted_at": accepted_at.isoformat()}
