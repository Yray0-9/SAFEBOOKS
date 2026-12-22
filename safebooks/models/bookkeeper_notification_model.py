from django.db import models

from .user_model import BookkeeperAccount


class BookkeeperNotification(models.Model):
    DEACTIVATION_DECLINED = "deactivation_declined"
    RECORD_REMINDER = "record_reminder"

    bookkeeper = models.ForeignKey(BookkeeperAccount, on_delete=models.CASCADE)
    event = models.CharField(max_length=40, choices=[
        (DEACTIVATION_DECLINED, "Deactivation request declined"),
        (RECORD_REMINDER, "Financial record reminder"),
    ])
    source_id = models.PositiveBigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    reminder_client = models.ForeignKey("safebooks.Client", null=True, blank=True, on_delete=models.SET_NULL)
    reminder_frequency = models.CharField(max_length=16, blank=True, default="")
    reminder_period = models.DateField(null=True, blank=True)
    reminder_expected_date = models.DateField(null=True, blank=True)
    reminder_stage = models.CharField(max_length=8, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["bookkeeper", "event", "source_id"],
                name="unique_bookkeeper_notification",
            ),
            models.UniqueConstraint(
                fields=["bookkeeper", "reminder_client", "reminder_frequency", "reminder_period", "reminder_stage"],
                condition=models.Q(event="record_reminder"),
                name="unique_bk_record_reminder_stage",
            ),
        ]
        indexes = [
            models.Index(fields=["bookkeeper", "-id"], name="bookkeeper_inbox_recent"),
            models.Index(fields=["bookkeeper", "read_at"], name="bookkeeper_inbox_unread"),
            models.Index(fields=["bookkeeper", "dismissed_at", "-id"], name="bk_visible_inbox_recent"),
        ]
