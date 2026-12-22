"""Generate durable reminder notices without writing financial records."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from safebooks.models import BookkeeperAccount, BookkeeperNotification, Client
from safebooks.services.record_reminder_service import get_record_reminder_schedules


CHECK_INTERVAL = timedelta(minutes=5)


def eligible_accounts():
    return BookkeeperAccount.objects.filter(
        status=BookkeeperAccount.STATUS_APPROVED,
        email_verified=True,
        record_reminders_enabled=True,
    )


def generate_record_reminders(bookkeeper_id, *, force=False):
    """Run a scheduled or foreground catch-up check for one bookkeeper.

    The timestamp reserves bounded checks across tabs and workers. Database
    uniqueness, including dismissed notices, guarantees one delivery per stage.
    """
    now = timezone.now()
    today = timezone.localdate(now)
    account_scope = eligible_accounts().filter(pk=bookkeeper_id)
    reservation = account_scope
    if not force:
        reservation = reservation.filter(
            Q(record_reminder_last_checked_at__isnull=True)
            | Q(record_reminder_last_checked_at__lte=now - CHECK_INTERVAL)
            | Q(record_reminder_last_checked_at__date__lt=today)
        )
    if not reservation.update(record_reminder_last_checked_at=now):
        return 0

    created_count = 0
    try:
        account = account_scope.only("id", "record_reminder_lead_days").first()
        if account is None:
            return 0
        schedules = get_record_reminder_schedules(
            account, reference_date=today, lead_days=account.record_reminder_lead_days,
        )
        candidate_ids = sorted({item.client_id for item in schedules if item.notification_stage})
        for client_id in candidate_ids:
            # Financial writes take the same client lock. Recheck after obtaining
            # it so a just-saved entry cannot race a reminder for that period.
            with transaction.atomic():
                client = Client.objects.select_for_update().filter(
                    pk=client_id, bookkeeper_id=bookkeeper_id,
                ).exclude(remarks=Client.REMARK_CLOSED).only("id").first()
                if client is None:
                    continue
                account = account_scope.select_for_update().only("id", "record_reminder_lead_days").first()
                if account is None:
                    break
                for schedule in get_record_reminder_schedules(
                    account, reference_date=today, client_id=client_id,
                    lead_days=account.record_reminder_lead_days,
                ):
                    if not schedule.notification_stage:
                        continue
                    _, created = BookkeeperNotification.objects.get_or_create(
                        bookkeeper_id=bookkeeper_id,
                        event=BookkeeperNotification.RECORD_REMINDER,
                        reminder_client_id=client_id,
                        reminder_frequency=schedule.frequency,
                        reminder_period=schedule.expected_date.replace(day=1),
                        reminder_stage=schedule.notification_stage,
                        defaults={"reminder_expected_date": schedule.expected_date},
                    )
                    created_count += int(created)
    except Exception:
        # Release only this check's reservation. Any notices already committed
        # are safe to encounter again because their delivery keys are durable.
        account_scope.filter(record_reminder_last_checked_at=now).update(record_reminder_last_checked_at=None)
        raise
    return created_count
