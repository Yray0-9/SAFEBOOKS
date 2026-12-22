from django.urls import reverse
from django.utils import timezone

from safebooks.models import AdminAccount, AdminNotification


INBOX_LIMIT = 25
NOTICE_CONTENT = {
    AdminNotification.DEACTIVATION_REQUESTED: (
        "Deactivation request received\nA bookkeeper requested account deactivation.", "admin_bookkeepers",
    ),
    AdminNotification.PROOF_SUBMITTED: (
        "Verification proof submitted\nA bookkeeper submitted proof for review.", "admin_approvals",
    ),
}


def record_admin_notification(event, source_key):
    admin_ids = AdminAccount.objects.filter(is_active=True).values_list("pk", flat=True)
    AdminNotification.objects.bulk_create([
        AdminNotification(admin_id=admin_id, event=event, source_key=str(source_key))
        for admin_id in admin_ids
    ], ignore_conflicts=True)


def list_notifications(admin):
    inbox = AdminNotification.objects.filter(admin=admin)
    notices = []
    for notice in inbox.order_by("-id")[:INBOX_LIMIT]:
        message, route = NOTICE_CONTENT[notice.event]
        notices.append({
            "id": notice.pk,
            "message": message,
            "url": reverse(route),
            "read_url": reverse("api_admin_notification_read", args=[notice.pk]),
            "open_url": reverse("admin_notification_open", args=[notice.pk]),
            "delete_url": reverse("api_admin_notification_delete", args=[notice.pk]),
            "created_at": notice.created_at.isoformat(),
            "unread": notice.read_at is None,
        })
    return {
        "ok": True,
        "notices": notices,
        "unread_count": inbox.filter(read_at__isnull=True).count(),
    }


def mark_notifications_read(admin, notification_id=None):
    inbox = AdminNotification.objects.filter(admin=admin)
    if notification_id is not None:
        inbox = inbox.filter(pk=notification_id)
        if not inbox.exists():
            return False
    inbox.filter(read_at__isnull=True).update(read_at=timezone.now())
    return True


def open_notification(admin, notification_id):
    inbox = AdminNotification.objects.filter(admin=admin, pk=notification_id)
    event = inbox.values_list("event", flat=True).first()
    if event is None:
        return None
    inbox.filter(read_at__isnull=True).update(read_at=timezone.now())
    return reverse(NOTICE_CONTENT[event][1])


def delete_notification(admin, notification_id):
    deleted, _ = AdminNotification.objects.filter(admin=admin, pk=notification_id).delete()
    return deleted > 0
