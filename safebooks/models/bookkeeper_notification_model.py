from django.db import models

from .user_model import BookkeeperAccount


class BookkeeperNotification(models.Model):
    DEACTIVATION_DECLINED = "deactivation_declined"

    bookkeeper = models.ForeignKey(BookkeeperAccount, on_delete=models.CASCADE)
    event = models.CharField(max_length=40, choices=[
        (DEACTIVATION_DECLINED, "Deactivation request declined"),
    ])
    source_id = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["bookkeeper", "event", "source_id"],
                name="unique_bookkeeper_notification",
            ),
        ]
        indexes = [
            models.Index(fields=["bookkeeper", "-id"], name="bookkeeper_inbox_recent"),
            models.Index(fields=["bookkeeper", "read_at"], name="bookkeeper_inbox_unread"),
        ]
