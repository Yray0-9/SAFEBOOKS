from django.db import transaction

from safebooks.models import BookkeeperAccount, BookkeeperAuditLog
from safebooks.services.bookkeeper_audit_service import record_bookkeeper_audit


def _approved_accounts():
    return BookkeeperAccount.objects.filter(status=BookkeeperAccount.STATUS_APPROVED, email_verified=True)


def get_reminder_preferences(bookkeeper):
    account = _approved_accounts().only(
        "record_reminders_enabled", "record_reminder_lead_days",
    ).get(pk=bookkeeper.pk)
    return {"enabled": account.record_reminders_enabled, "lead_days": account.record_reminder_lead_days}


@transaction.atomic
def update_reminder_preferences(bookkeeper, payload):
    enabled, lead_days = payload.get("enabled"), payload.get("lead_days")
    if type(enabled) is not bool or type(lead_days) is not int or lead_days not in (3, 5, 7):
        return {"ok": False, "message": "Choose whether reminders are enabled and a lead time of 3, 5, or 7 days."}
    account = _approved_accounts().select_for_update().get(pk=bookkeeper.pk)
    if (account.record_reminders_enabled, account.record_reminder_lead_days) != (enabled, lead_days):
        account.record_reminders_enabled = enabled
        account.record_reminder_lead_days = lead_days
        account.record_reminder_last_checked_at = None
        account.save(update_fields=[
            "record_reminders_enabled", "record_reminder_lead_days", "record_reminder_last_checked_at",
        ])
        record_bookkeeper_audit(
            account, BookkeeperAuditLog.ACTION_RECORD_REMINDERS_CHANGED,
            f"Updated financial record reminders ({'on' if enabled else 'off'}, {lead_days} days in advance).",
            target_model="BookkeeperAccount", target_id=account.pk,
            metadata={"enabled": enabled, "lead_days": lead_days},
        )
    return {"ok": True, "enabled": enabled, "lead_days": lead_days}
