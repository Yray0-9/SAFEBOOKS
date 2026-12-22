import asyncio
import json
from calendar import month_abbr
from urllib.parse import urlencode

from django.db import DatabaseError
from django.db.models import Count, Max, Q
from django.urls import reverse
from django.utils import timezone

from safebooks.models import AdminAuditLog, BookkeeperAccount, BookkeeperNotification, Client
from safebooks.services.session_security_service import session_auth_hash_matches


INBOX_LIMIT = 25
STREAM_INTERVAL = 3
STREAM_CHECKS = 9
DEACTIVATION_APPROVED = "deactivation_approved"
DEACTIVATION_APPROVED_MESSAGE = "Your account deactivation request was approved. You have been signed out of SafeBooks."
NOTICE_CONTENT = {
    BookkeeperNotification.DEACTIVATION_DECLINED: (
        "Deactivation request declined\nYour account remains active.",
        "settings",
    ),
}


def record_deactivation_declined(request):
    BookkeeperNotification.objects.get_or_create(
        bookkeeper_id=request.bookkeeper_id,
        event=BookkeeperNotification.DEACTIVATION_DECLINED,
        source_id=request.pk,
    )


def _visible_inbox(bookkeeper_id):
    return BookkeeperNotification.objects.filter(bookkeeper_id=bookkeeper_id, dismissed_at__isnull=True)


def _notice_content(notice):
    if notice.event != BookkeeperNotification.RECORD_REMINDER:
        message, route = NOTICE_CONTENT[notice.event]
        return message, reverse(route)

    client = notice.reminder_client
    expected = notice.reminder_expected_date
    if not client or client.bookkeeper_id != notice.bookkeeper_id or not expected:
        return "Record reminder unavailable\nThe client linked to this reminder is no longer available.", reverse("financial_records")
    frequency = {"monthly": "Monthly", "quarterly": "Quarterly", "annually": "Annual"}.get(
        notice.reminder_frequency, "Financial",
    )
    period = expected.strftime("%B %Y")
    if notice.reminder_frequency == "quarterly":
        quarter = (expected.month - 1) // 3 + 1
        period = f"Q{quarter} {expected.year} ({month_abbr[quarter * 3 - 2]}–{month_abbr[quarter * 3]})"
    date_label = expected.strftime("%b %d, %Y").replace(" 0", " ")
    stage = "record follow-up" if notice.reminder_stage == "due" else "record reminder"
    message = (
        f"{frequency} {stage}\n"
        f"{client.client_name} · {period}\n"
        f"Expected recording date: {date_label}"
    )
    if client.remarks == Client.REMARK_CLOSED:
        return message, reverse("financial_records")
    target = urlencode({"client_id": client.pk, "month": expected.month, "year": expected.year})
    return message, f"{reverse('financial_records_client')}?{target}"


def _notice_rows(inbox):
    return inbox.select_related("reminder_client").only(
        "id", "bookkeeper_id", "event", "source_id", "created_at", "read_at",
        "reminder_client_id", "reminder_frequency", "reminder_expected_date", "reminder_stage",
        "reminder_client__id", "reminder_client__client_name", "reminder_client__bookkeeper_id",
        "reminder_client__remarks",
    )


def list_notifications(bookkeeper, *, before_id=None):
    inbox = _visible_inbox(bookkeeper.pk)
    page = inbox.filter(pk__lt=before_id) if before_id else inbox
    rows = list(_notice_rows(page).order_by("-id")[:INBOX_LIMIT + 1])
    notices = []
    for notice in rows[:INBOX_LIMIT]:
        message, url = _notice_content(notice)
        notices.append({
            "id": notice.pk,
            "message": message,
            "url": url,
            "event": notice.event,
            "read_url": reverse("api_bookkeeper_notification_read", args=[notice.pk]),
            "open_url": reverse("bookkeeper_notification_open", args=[notice.pk]),
            "delete_url": reverse("api_bookkeeper_notification_delete", args=[notice.pk]),
            "created_at": notice.created_at.isoformat(),
            "unread": notice.read_at is None,
        })
    return {
        "ok": True,
        "notices": notices,
        "unread_count": inbox.filter(read_at__isnull=True).count(),
        "next_before": rows[INBOX_LIMIT - 1].pk if len(rows) > INBOX_LIMIT else None,
        "latest_id": rows[0].pk if rows and not before_id else inbox.aggregate(latest=Max("pk"))["latest"],
    }


def mark_notifications_read(bookkeeper, notification_id=None):
    inbox = _visible_inbox(bookkeeper.pk)
    if notification_id is not None:
        inbox = inbox.filter(pk=notification_id)
        if not inbox.exists():
            return False
    inbox.filter(read_at__isnull=True).update(read_at=timezone.now())
    return True


def open_notification(bookkeeper, notification_id):
    inbox = _visible_inbox(bookkeeper.pk).filter(pk=notification_id)
    notice = _notice_rows(inbox).first()
    if notice is None:
        return None
    inbox.filter(read_at__isnull=True).update(read_at=timezone.now())
    return _notice_content(notice)[1]


def delete_notification(bookkeeper, notification_id):
    inbox = _visible_inbox(bookkeeper.pk).filter(pk=notification_id)
    if inbox.filter(event=BookkeeperNotification.RECORD_REMINDER).update(dismissed_at=timezone.now()):
        return True
    deleted, _ = inbox.exclude(event=BookkeeperNotification.RECORD_REMINDER).delete()
    return deleted > 0


def bookkeeper_session_end_reason(account, stored_proof):
    # A former session can learn why it ended only if its proof matches the
    # immediately preceding version and the current revocation was an approval.
    if (
        account is None or account.status != BookkeeperAccount.STATUS_SUSPENDED
        or account.session_version < 1
        or not session_auth_hash_matches(account, stored_proof, session_version=account.session_version - 1)
    ):
        return "session_ended"

    try:
        was_approved = AdminAuditLog.objects.filter(
            target_model="BookkeeperAccount",
            target_id=account.pk,
            action_type=AdminAuditLog.ACTION_BOOKKEEPER_DEACTIVATED,
            metadata__approval_session_version=account.session_version,
        ).exists()
    except DatabaseError:
        was_approved = False
    return DEACTIVATION_APPROVED if was_approved else "session_ended"


async def notification_updates(bookkeeper_id, session_end_reason):
    """Send change signals. The inbox endpoint remains the source of notice content."""
    inbox = _visible_inbox(bookkeeper_id)
    previous = None
    yield "retry: 2500\n\n"
    for check in range(STREAM_CHECKS):
        if check:
            await asyncio.sleep(STREAM_INTERVAL)
        try:
            reason = await session_end_reason()
            if reason:
                yield f"event: session-ended\ndata: {json.dumps({'reason': reason})}\n\n"
                return
            current = await inbox.aaggregate(
                latest_id=Max("pk"),
                total=Count("pk"),
                unread_count=Count("pk", filter=Q(read_at__isnull=True)),
            )
        except DatabaseError:
            return

        if current != previous:
            yield "event: inbox-changed\ndata: {}\n\n"
            previous = current
        else:
            yield ": heartbeat\n\n"
