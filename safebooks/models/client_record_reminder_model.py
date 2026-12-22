from django.db import models

from .client_model import Client
from .financial_record_model import FinancialRecord


class ClientRecordReminder(models.Model):
    """Retained for the already-applied migration and historical preferences.

    Reminders now use automatic recorded-period schedules and account settings.
    """

    AUTOMATIC = "automatic"
    CUSTOM = "custom"
    OFF = "off"
    MODE_CHOICES = [(AUTOMATIC, "Automatic"), (CUSTOM, "Custom"), (OFF, "Off")]

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="record_reminder_settings")
    frequency = models.CharField(max_length=16, choices=FinancialRecord.FREQUENCY_CHOICES)
    mode = models.CharField(max_length=12, choices=MODE_CHOICES, default=AUTOMATIC)
    day = models.PositiveSmallIntegerField(null=True, blank=True)
    annual_month = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        db_table = "client_record_reminders"
        constraints = [
            models.UniqueConstraint(fields=["client", "frequency"], name="unique_client_reminder_frequency"),
            models.CheckConstraint(
                condition=(
                    models.Q(mode__in=["automatic", "off"], day__isnull=True, annual_month__isnull=True)
                    | (
                        models.Q(mode="custom", day__isnull=False, day__range=(1, 31))
                        & (
                            models.Q(frequency="annually", annual_month__isnull=False, annual_month__range=(1, 12))
                            | models.Q(frequency__in=["monthly", "quarterly"], annual_month__isnull=True)
                        )
                    )
                ),
                name="valid_client_reminder_schedule",
            ),
        ]
