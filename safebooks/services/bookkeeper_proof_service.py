from hashlib import sha256
import uuid

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from safebooks.models import AdminNotification, BookkeeperAccount, BookkeeperAuditLog, BookkeeperProof
from safebooks.services.admin_notification_service import record_admin_notification
from safebooks.services.privacy_notice_service import PRIVACY_NOTICE_VERSION, privacy_acceptance_error, privacy_receipt
from safebooks.validators.bookkeeper_proof_validator import validate_proof


def proof_metadata(proof, *, admin=False):
    if proof is None:
        return None
    route = "api_admin_bookkeeper_proof_download" if admin else "api_bookkeeper_proof_download"
    args = [proof.bookkeeper_id, proof.revision] if admin else [proof.revision]
    return {
        "revision": str(proof.revision), "document_type": proof.document_type,
        "document_name": proof.document_name or proof.get_document_type_display(),
        "size": proof.size, "submitted_at": proof.submitted_at.isoformat(),
        "download_url": reverse(route, args=args),
    }


def save_proof(account_id, upload, document_type, document_name, expected_revision, *, privacy_consent=None, privacy_notice_version=None):
    privacy_error = privacy_acceptance_error(privacy_consent, privacy_notice_version, document=True)
    if privacy_error:
        return {"ok": False, "message": privacy_error}, 400
    data, media_type, name = validate_proof(upload, document_type, document_name)
    with transaction.atomic():
        account = BookkeeperAccount.objects.select_for_update().get(pk=account_id)
        if account.status not in BookkeeperAccount.PROOF_SUBMISSION_STATUSES or not account.email_verified:
            return {"ok": False, "message": "Proof submission is available only while your verified account is awaiting verification."}, 403
        proof = BookkeeperProof.objects.filter(bookkeeper=account).first()
        current_revision = str(proof.revision) if proof else ""
        if str(expected_revision or "") != current_revision:
            return {"ok": False, "message": "Your submission changed. Reload this page before replacing it."}, 409
        if proof is None:
            proof = BookkeeperProof(bookkeeper=account)
        proof.revision = uuid.uuid4()
        proof.document_type, proof.document_name = document_type, name
        proof.content, proof.media_type, proof.size = data, media_type, len(data)
        proof.sha256 = sha256(data).hexdigest()
        proof.privacy_notice_version = PRIVACY_NOTICE_VERSION
        proof.privacy_consented_at = timezone.now()
        proof.save()
        receipt = privacy_receipt(proof.privacy_notice_version, proof.privacy_consented_at)
        if account.status == BookkeeperAccount.STATUS_REJECTED:
            account.status = BookkeeperAccount.STATUS_PENDING
            account.rejected_at = None
            account.rejection_reason = ""
            account.save(update_fields=["status", "rejected_at", "rejection_reason"])
        BookkeeperAuditLog.objects.create(
            bookkeeper=account, action_type="verification.proof_submitted", target_model="BookkeeperProof",
            target_id=proof.id, message="Submitted bookkeeping verification proof.",
            metadata={"revision": str(proof.revision), "sha256": proof.sha256, "privacy_consent": receipt},
        )
        record_admin_notification(AdminNotification.PROOF_SUBMITTED, proof.revision)
    return {"ok": True, "message": "Proof submitted for admin review.", "proof": proof_metadata(proof), "privacy_receipt": receipt}, 200
