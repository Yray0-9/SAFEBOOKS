from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from safebooks.models import (
    BookkeeperAccount, BookkeeperNotification, Client, FinancialRecord,
    FinancialRecordLine, Period,
)
from safebooks.services.record_reminder_service import get_record_reminder_schedules
from safebooks.services.workload_limits import WorkloadLimitExceeded


class RecordReminderServiceTests(TestCase):
    def setUp(self):
        self.owner = self.make_bookkeeper("owner")
        self.client_number = 0

    def make_bookkeeper(self, suffix, **fields):
        return BookkeeperAccount.objects.create(
            full_name=f"Bookkeeper {suffix}",
            username=f"reminder_{suffix}",
            email=f"reminder_{suffix}@example.test",
            password_hash="unused",
            status=fields.pop("status", BookkeeperAccount.STATUS_APPROVED),
            **fields,
        )

    def make_client(self, bookkeeper=None, **fields):
        self.client_number += 1
        return Client.objects.create(
            bookkeeper=bookkeeper or self.owner,
            client_name=f"Client {self.client_number}",
            tin_number=f"{self.client_number:012d}",
            location="Davao del Norte",
            **fields,
        )

    def record(self, client, record_date, lines, *, parent="monthly", bookkeeper=None, period=None):
        if period is None:
            period, _ = Period.objects.get_or_create(
                client=client, year=record_date.year, month=record_date.month,
            )
        record = FinancialRecord.objects.create(
            bookkeeper=bookkeeper or client.bookkeeper,
            client=client,
            period=period,
            entry_date=record_date,
            frequency=parent,
            notes="Synthetic record",
            total_amount=Decimal("0.00"),
        )
        for code, coverage in lines:
            FinancialRecordLine.objects.create(
                record=record, type_code=code, description="Annual/quarterly/monthly",
                coverage_frequency=coverage, amount=Decimal("0.00"),
            )
        return record

    def schedules(self, reference_date, client=None):
        return get_record_reminder_schedules(
            self.owner, reference_date=reference_date,
            client_id=client.pk if client else None,
        )

    def test_monthly_reference_date_and_five_day_reminder_window(self):
        client = self.make_client()
        self.record(client, date(2027, 1, 15), [("Sales", "monthly")])

        for today, stage in [
            (date(2027, 2, 9), None),
            (date(2027, 2, 10), "upcoming"),
            (date(2027, 2, 14), "upcoming"),
            (date(2027, 2, 15), "due"),
        ]:
            with self.subTest(today=today):
                schedule, = self.schedules(today)
                self.assertEqual(schedule.client_id, client.pk)
                self.assertEqual(schedule.previous_record_date, date(2027, 1, 15))
                self.assertEqual(schedule.expected_date, date(2027, 2, 15))
                self.assertEqual(schedule.reminder_date, date(2027, 2, 10))
                self.assertEqual(schedule.notification_stage, stage)

    def test_defaults_to_bookkeeping_local_date(self):
        client = self.make_client()
        self.record(client, date(2027, 1, 15), [("Sales", "monthly")])
        with patch("safebooks.services.record_reminder_service.timezone.localdate", return_value=date(2027, 2, 10)):
            schedule, = get_record_reminder_schedules(self.owner)
        self.assertEqual(schedule.notification_stage, "upcoming")

    def test_does_not_generate_backlog_after_expected_date_and_keeps_recurrence(self):
        client = self.make_client()
        self.record(client, date(2026, 1, 15), [("Sales", "monthly")])
        schedule, = self.schedules(date(2027, 2, 16))
        self.assertEqual(schedule.expected_date, date(2027, 3, 15))
        self.assertIsNone(schedule.notification_stage)

    def test_independent_mixed_coverage_and_fixed_tax_form_schedules(self):
        client = self.make_client()
        self.record(client, date(2026, 12, 30), [
            ("Sales", "monthly"), ("Expenses", "quarterly"),
            (" BIR Form 1701-Q ", None), ("BIR Form 1701", None),
        ])
        self.record(client, date(2027, 1, 15), [("Sales", "monthly")])
        schedules = {item.frequency: item for item in self.schedules(date(2027, 2, 10))}
        self.assertEqual(set(schedules), {"monthly", "quarterly", "annually"})
        self.assertEqual(schedules["monthly"].expected_date, date(2027, 2, 15))
        self.assertEqual(schedules["quarterly"].expected_date, date(2027, 3, 30))
        self.assertEqual(schedules["annually"].expected_date, date(2027, 12, 30))
        self.assertEqual(schedules["monthly"].notification_stage, "upcoming")
        self.assertIsNone(schedules["quarterly"].notification_stage)
        self.assertIsNone(schedules["annually"].notification_stage)

    def test_quarterly_only_and_annual_only_clients_do_not_get_monthly_reminders(self):
        quarter_client = self.make_client()
        annual_client = self.make_client()
        self.record(quarter_client, date(2026, 6, 30), [("BIR Form 2551Q", None)])
        self.record(annual_client, date(2026, 4, 15), [("BIR Form 1701", None)])
        quarter, annual = self.schedules(date(2026, 9, 25))
        self.assertEqual((quarter.client_id, quarter.frequency), (quarter_client.pk, "quarterly"))
        self.assertEqual(quarter.expected_date, date(2026, 9, 30))
        self.assertEqual(quarter.notification_stage, "upcoming")
        self.assertEqual((annual.client_id, annual.frequency), (annual_client.pk, "annually"))
        self.assertEqual(annual.expected_date, date(2027, 4, 15))
        self.assertEqual(annual.reminder_date, date(2027, 4, 10))

    def test_month_end_leap_year_and_year_boundary(self):
        client = self.make_client()
        self.record(client, date(2026, 12, 31), [("Sales", None)])
        january, = self.schedules(date(2027, 1, 26))
        self.assertEqual(january.expected_date, date(2027, 1, 31))
        february, = self.schedules(date(2027, 2, 23))
        self.assertEqual(february.expected_date, date(2027, 2, 28))
        leap_february, = self.schedules(date(2028, 2, 24))
        self.assertEqual(leap_february.expected_date, date(2028, 2, 29))

    def test_annual_date_clamps_when_next_year_is_not_a_leap_year(self):
        client = self.make_client()
        self.record(client, date(2028, 2, 29), [("BIR Form 1701", None)])
        schedule, = self.schedules(date(2029, 2, 23))
        self.assertEqual(schedule.expected_date, date(2029, 2, 28))
        self.assertEqual(schedule.reminder_date, date(2029, 2, 23))

    def test_reminder_can_start_in_the_previous_calendar_month(self):
        client = self.make_client()
        self.record(client, date(2026, 12, 1), [("Sales", "monthly")])
        schedule, = self.schedules(date(2026, 12, 27))
        self.assertEqual(schedule.expected_date, date(2027, 1, 1))
        self.assertEqual(schedule.reminder_date, date(2026, 12, 27))
        self.assertEqual(schedule.notification_stage, "upcoming")

    def test_preentered_target_counts_as_saved_without_becoming_future_anchor(self):
        client = self.make_client()
        self.record(client, date(2027, 1, 15), [("Sales", "monthly")])
        self.record(client, date(2027, 2, 27), [("Sales", "monthly")])
        schedule, = self.schedules(date(2027, 2, 10))
        self.assertEqual(schedule.previous_record_date, date(2027, 1, 15))
        self.assertEqual(schedule.expected_date, date(2027, 3, 15))
        self.assertIsNone(schedule.notification_stage)

    def test_completed_and_removed_records_recalculate_from_current_saved_data(self):
        client = self.make_client()
        self.record(client, date(2027, 1, 15), [("Sales", "monthly")])
        today = date(2027, 2, 15)
        due, = self.schedules(today)
        self.assertEqual(due.notification_stage, "due")

        saved = self.record(client, date(2027, 2, 12), [("Sales", "monthly")])
        next_schedule, = self.schedules(today)
        self.assertEqual(next_schedule.expected_date, date(2027, 3, 12))
        self.assertIsNone(next_schedule.notification_stage)
        saved.delete()
        self.assertEqual(self.schedules(today), [due])

    def test_month_with_only_quarterly_entry_completes_monthly_presence(self):
        client = self.make_client()
        self.record(client, date(2027, 2, 15), [("Sales", "monthly")])
        self.record(client, date(2027, 3, 10), [("BIR Form 1701Q", None)])
        # This latest tax record has a different day and must not move the
        # monthly schedule from the 15th to the 10th.
        schedules = {item.frequency: item for item in self.schedules(date(2027, 3, 10))}
        self.assertEqual(schedules["monthly"].expected_date, date(2027, 4, 15))
        self.assertEqual(schedules["quarterly"].expected_date, date(2027, 6, 10))

    def test_saved_matching_quarter_suppresses_quarter_reminder_but_monthly_does_not(self):
        client = self.make_client()
        self.record(client, date(2026, 12, 31), [("Expenses", "quarterly")])
        self.record(client, date(2027, 3, 25), [("Sales", "monthly")])
        schedules = {item.frequency: item for item in self.schedules(date(2027, 3, 26))}
        self.assertEqual(schedules["quarterly"].expected_date, date(2027, 3, 31))
        self.assertEqual(schedules["quarterly"].notification_stage, "upcoming")
        self.record(client, date(2027, 3, 30), [("Expenses", "quarterly")])
        schedules = {item.frequency: item for item in self.schedules(date(2027, 3, 26))}
        self.assertEqual(schedules["quarterly"].expected_date, date(2027, 6, 30))
        self.assertIsNone(schedules["quarterly"].notification_stage)

    def test_legacy_amounts_use_saved_parent_frequency_and_duplicate_lines_do_not_duplicate_schedules(self):
        client = self.make_client()
        self.record(client, date(2026, 9, 15), [
            ("Sales", None), ("Expenses", None), ("Expenses", None),
        ], parent="quarterly")
        self.record(client, date(2026, 9, 30), [("Sales", "quarterly")])
        schedule, = self.schedules(date(2026, 12, 25))
        self.assertEqual(schedule.frequency, "quarterly")
        self.assertEqual(schedule.previous_record_date, date(2026, 9, 30))
        self.assertEqual(schedule.expected_date, date(2026, 12, 30))

    def test_unconfirmed_custom_forms_and_ambiguous_anchors_do_not_create_schedules(self):
        unknown = self.make_client()
        off_quarter = self.make_client()
        ambiguous_annual = self.make_client()
        no_records = self.make_client()
        future_only = self.make_client()
        self.record(unknown, date(2026, 12, 15), [
            ("BIR Form 0605", None), ("BIR Form 1702Qv2099C", None),
            ("Other", None),
        ], parent="quarterly")
        self.record(off_quarter, date(2026, 10, 20), [("BIR Form 1701Q", None)])
        self.record(ambiguous_annual, date(2026, 4, 15), [("BIR Form 1701", None)])
        self.record(ambiguous_annual, date(2026, 12, 15), [("BIR Form 1702", None)])
        Period.objects.create(client=no_records, year=2026, month=12)
        self.record(future_only, date(2027, 2, 15), [("Sales", "monthly")])
        self.assertEqual(self.schedules(date(2027, 1, 10)), [])

    def test_scope_excludes_closed_clients_other_owners_and_ineligible_accounts(self):
        foreign_owner = self.make_bookkeeper("foreign")
        suspended = self.make_bookkeeper("suspended", status=BookkeeperAccount.STATUS_SUSPENDED)
        unverified = self.make_bookkeeper("unverified", email_verified=False)
        pending = self.make_bookkeeper("pending", status=BookkeeperAccount.STATUS_PENDING)
        eligible = self.make_client()
        closed = self.make_client(remarks=Client.REMARK_CLOSED)
        foreign = self.make_client(foreign_owner)
        clients = [eligible, closed, foreign, self.make_client(suspended),
                   self.make_client(unverified), self.make_client(pending)]
        for client in clients:
            self.record(client, date(2027, 1, 15), [("Sales", "monthly")])
        schedule, = self.schedules(date(2027, 2, 10))
        self.assertEqual(schedule.client_id, eligible.pk)
        self.assertEqual(self.schedules(date(2027, 2, 10), foreign), [])
        for account in (suspended, unverified, pending):
            self.assertEqual(get_record_reminder_schedules(account, reference_date=date(2027, 2, 10)), [])
        BookkeeperAccount.objects.filter(pk=self.owner.pk).update(status=BookkeeperAccount.STATUS_SUSPENDED)
        self.assertEqual(self.schedules(date(2027, 2, 10)), [])

    def test_invalid_cross_owner_records_and_inconsistent_period_dates_are_not_anchors(self):
        client = self.make_client()
        foreign_owner = self.make_bookkeeper("foreign")
        foreign_client = self.make_client(foreign_owner)
        self.record(client, date(2027, 1, 12), [("Sales", "monthly")], bookkeeper=foreign_owner)
        self.record(foreign_client, date(2027, 1, 12), [("Sales", "monthly")], bookkeeper=self.owner)
        foreign_period, _ = Period.objects.get_or_create(client=foreign_client, year=2027, month=1)
        self.record(client, date(2027, 1, 12), [("Sales", "monthly")], period=foreign_period)
        incorrect_period = Period.objects.create(client=client, year=2026, month=12)
        self.record(client, date(2027, 1, 12), [("Sales", "monthly")], period=incorrect_period)
        self.assertEqual(self.schedules(date(2027, 2, 10)), [])

    def test_calculation_stays_read_only_and_uses_bounded_batches(self):
        client = self.make_client()
        other_client = self.make_client()
        for ledger in (client, other_client):
            self.record(ledger, date(2027, 1, 15), [("Sales", "monthly"), ("Expenses", "monthly")])

        models = (FinancialRecord, FinancialRecordLine, Period, Client, BookkeeperNotification)
        previous = [list(model.objects.order_by("pk").values()) for model in models]
        with self.assertNumQueries(1):
            first = self.schedules(date(2027, 2, 10))
        self.assertEqual(len(first), 2)
        self.assertEqual(first, self.schedules(date(2027, 2, 10)))
        self.assertEqual(previous, [list(model.objects.order_by("pk").values()) for model in models])

    def test_exceeding_record_or_line_budget_raises_instead_of_returning_partial_schedules(self):
        client = self.make_client()
        self.record(client, date(2027, 1, 15), [("Sales", "monthly"), ("Expenses", "monthly")])
        self.record(client, date(2026, 12, 15), [("Sales", "monthly")])
        with patch("safebooks.services.record_reminder_service.MAX_RECORDS", 1):
            with self.assertRaises(WorkloadLimitExceeded):
                self.schedules(date(2027, 2, 10))
        with patch("safebooks.services.record_reminder_service.MAX_TRANSACTION_DETAILS", 2):
            with self.assertRaises(WorkloadLimitExceeded):
                self.schedules(date(2027, 2, 10))

    def test_never_suggests_an_unsupported_future_record_year(self):
        client = self.make_client()
        self.record(client, date(2100, 12, 15), [("Sales", "monthly")])
        self.assertEqual(self.schedules(date(2100, 12, 20)), [])
