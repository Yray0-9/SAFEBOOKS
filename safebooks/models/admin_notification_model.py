from django.db import models

from .admin_model import AdminAccount


class AdminNotification(models.Model):
    DEACTIVATION_REQUESTED = "deactivation_requested"
    PROOF_SUBMITTED = "proof_submitted"

    admin = models.ForeignKey(AdminAccount, on_delete=models.CASCADE)
    event = models.CharField(max_length=40, choices=[
        (DEACTIVATION_REQUESTED, "Deactivation request submitted"),
        (PROOF_SUBMITTED, "Bookkeeping proof submitted"),
    ])
    source_key = models.CharField(max_length=36)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["admin", "event", "source_key"], name="unique_admin_notification"),
        ]
        indexes = [
            models.Index(fields=["admin", "-id"], name="admin_inbox_recent"),
            models.Index(fields=["admin", "read_at"], name="admin_inbox_unread"),
        ]
