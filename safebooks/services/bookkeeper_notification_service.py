import asyncio
import json

from django.db import DatabaseError
from django.db.models import Count, Max, Q
from django.urls import reverse
from django.utils import timezone

from safebooks.models import AdminAuditLog, BookkeeperAccount, BookkeeperNotification
from safebooks.services.session_security_service import session_auth_hash_matches


INBOX_LIMIT = 25
STREAM_INTERVAL = 3
STREAM_CHECKS = 9
DEACTIVATION_APPROVED = "deactivation_approved"
DEACTIVATION_APPROVED_MESSAGE = "Your account deactivation request was approved. You have been signed out of SafeBooks."
NOTICE_CONTENT = {
    BookkeeperNotification.DEACTIVATION_DECLINED: (
        "Your deactivation request was declined. Your account remains active.",
        "settings",
    ),
}


def record_deactivation_declined(request):
    BookkeeperNotification.objects.get_or_create(
        bookkeeper_id=request.bookkeeper_id,
        event=BookkeeperNotification.DEACTIVATION_DECLINED,
        source_id=request.pk,
    )


def list_notifications(bookkeeper):
    inbox = BookkeeperNotification.objects.filter(bookkeeper=bookkeeper)
    notices = []
    for notice in inbox.order_by("-id")[:INBOX_LIMIT]:
        message, route = NOTICE_CONTENT[notice.event]
        notices.append({
            "id": notice.pk,
            "message": message,
            "url": reverse(route),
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
    }


def mark_notifications_read(bookkeeper, notification_id=None):
    inbox = BookkeeperNotification.objects.filter(bookkeeper=bookkeeper)
    if notification_id is not None:
        inbox = inbox.filter(pk=notification_id)
        if not inbox.exists():
            return False
    inbox.filter(read_at__isnull=True).update(read_at=timezone.now())
    return True


def open_notification(bookkeeper, notification_id):
    inbox = BookkeeperNotification.objects.filter(bookkeeper=bookkeeper, pk=notification_id)
    event = inbox.values_list("event", flat=True).first()
    if event is None:
        return None
    inbox.filter(read_at__isnull=True).update(read_at=timezone.now())
    return reverse(NOTICE_CONTENT[event][1])


def delete_notification(bookkeeper, notification_id):
    deleted, _ = BookkeeperNotification.objects.filter(bookkeeper=bookkeeper, pk=notification_id).delete()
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
    inbox = BookkeeperNotification.objects.filter(bookkeeper_id=bookkeeper_id)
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
