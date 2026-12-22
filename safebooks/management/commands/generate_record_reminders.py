from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from safebooks.services.record_reminder_delivery_service import eligible_accounts, generate_record_reminders
from safebooks.services.workload_limits import WorkloadLimitExceeded


class Command(BaseCommand):
    help = "Generate due financial record reminders for eligible bookkeepers."

    def add_arguments(self, parser):
        parser.add_argument("--bookkeeper-id", type=int, help="Limit the check to one bookkeeper.")

    def handle(self, *args, **options):
        accounts = eligible_accounts()
        if options["bookkeeper_id"] is not None:
            accounts = accounts.filter(pk=options["bookkeeper_id"])
        checked = created = failed = 0
        for account_id in accounts.order_by("pk").values_list("pk", flat=True).iterator(chunk_size=100):
            try:
                created += generate_record_reminders(account_id, force=True)
                checked += 1
            except (DatabaseError, WorkloadLimitExceeded):
                failed += 1
        self.stdout.write(f"Checked {checked} bookkeepers. Created {created} reminders.")
        if failed:
            raise CommandError(f"Reminder checks could not be completed for {failed} bookkeepers.")
