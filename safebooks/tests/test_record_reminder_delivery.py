from datetime import date, datetime
from io import StringIO
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.db import DatabaseError
from django.test import TestCase
from django.urls import reverse

from safebooks.models import (
    BookkeeperAccount, BookkeeperAuditLog, BookkeeperNotification, Client,
    ClientRecordReminder, FinancialRecord, FinancialRecordLine, Period,
)
from safebooks.services.bookkeeper_notification_service import delete_notification, list_notifications
from safebooks.services.record_reminder_delivery_service import generate_record_reminders
from safebooks.services.record_reminder_service import get_record_reminder_schedules
from safebooks.services.record_reminder_settings_service import (
    update_reminder_preferences,
)
from safebooks.tests.session_helpers import bind_authenticated_session
from safebooks.views import SESSION_BOOKKEEPER_ID_KEY


class RecordReminderDeliveryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = BookkeeperAccount.objects.create(
            full_name="Synthetic Reminder Owner", username="reminder_owner",
            email="reminder-owner@example.test", password_hash="unused",
            status=BookkeeperAccount.STATUS_APPROVED,
        )
        cls.other = BookkeeperAccount.objects.create(
            full_name="Synthetic Other Owner", username="reminder_other",
            email="reminder-other@example.test", password_hash="unused",
            status=BookkeeperAccount.STATUS_APPROVED,
        )
        cls.ledger = Client.objects.create(
            bookkeeper=cls.owner, client_name="Harbor Retail", location="Panabo City",
            tin_number="000000000101",
        )
        cls.foreign = Client.objects.create(
            bookkeeper=cls.other, client_name="Foreign Retail", location="Tagum",
            tin_number="000000000102",
        )
        cls.record(cls.ledger, date(2027, 1, 15))

    @staticmethod
    def record(client, record_date):
        period, _ = Period.objects.get_or_create(client=client, year=record_date.year, month=record_date.month)
        record = FinancialRecord.objects.create(
            bookkeeper=client.bookkeeper, client=client, period=period, entry_date=record_date,
        )
        FinancialRecordLine.objects.create(record=record, type_code="Sales", description="Sales", coverage_frequency="monthly", amount=0)
        return record

    def generate(self, day, *, force=True):
        moment = datetime(2027, 2, day, 8, tzinfo=ZoneInfo("Asia/Manila"))
        with patch("safebooks.services.record_reminder_delivery_service.timezone.now", return_value=moment):
            return generate_record_reminders(self.owner.pk, force=force)

    def login(self, account=None):
        session = self.client.session
        session[SESSION_BOOKKEEPER_ID_KEY] = (account or self.owner).pk
        bind_authenticated_session(session)
        session.save()

    def get_notice(self):
        return BookkeeperNotification.objects.get(bookkeeper=self.owner, event=BookkeeperNotification.RECORD_REMINDER)

    def test_upcoming_and_due_stage_each_generated_once_even_after_deletion(self):
        self.assertEqual(self.generate(9), 0)
        self.assertEqual(self.generate(10), 1)
        self.assertEqual(self.generate(11), 0)
        notice = self.get_notice()
        self.assertEqual(notice.reminder_expected_date, date(2027, 2, 15))
        self.assertEqual(notice.reminder_period, date(2027, 2, 1))
        self.assertTrue(delete_notification(self.owner, notice.pk))
        self.assertEqual(list_notifications(self.owner)["unread_count"], 0)
        notice.refresh_from_db()
        self.assertIsNotNone(notice.dismissed_at)
        self.assertEqual(self.generate(12), 0)
        self.assertEqual(self.generate(15), 1)
        self.assertEqual(self.generate(15), 0)
        active = list_notifications(self.owner)
        self.assertEqual(active["unread_count"], 1)
        self.assertEqual(len(active["notices"]), 1)
        self.assertEqual(BookkeeperNotification.objects.filter(bookkeeper=self.owner).count(), 2)

    def test_matching_record_suppresses_follow_up(self):
        self.assertEqual(self.generate(10), 1)
        self.record(self.ledger, date(2027, 2, 12))
        self.assertEqual(self.generate(15), 0)

    def test_rechecks_after_client_lock_if_entry_saved_during_scan(self):
        def scan(*args, **kwargs):
            result = get_record_reminder_schedules(*args, **kwargs)
            if kwargs.get("client_id") is None:
                self.record(self.ledger, date(2027, 2, 15))
            return result

        with patch("safebooks.services.record_reminder_delivery_service.get_record_reminder_schedules", side_effect=scan):
            self.assertEqual(self.generate(15), 0)
        self.assertFalse(BookkeeperNotification.objects.exists())

    def test_checks_are_throttled_and_released_on_failure(self):
        self.assertEqual(self.generate(10, force=False), 1)
        with patch("safebooks.services.record_reminder_delivery_service.get_record_reminder_schedules") as calculation:
            self.assertEqual(self.generate(10, force=False), 0)
            calculation.assert_not_called()
        with patch("safebooks.services.record_reminder_delivery_service.get_record_reminder_schedules", side_effect=DatabaseError):
            with self.assertRaises(DatabaseError):
                self.generate(11)
        self.owner.refresh_from_db()
        self.assertIsNone(self.owner.record_reminder_last_checked_at)

    def test_global_preference_changes_lead_window_and_stops_delivery(self):
        result = update_reminder_preferences(self.owner, {"enabled": True, "lead_days": 3})
        self.assertTrue(result["ok"])
        self.assertEqual(self.generate(10), 0)
        self.assertEqual(self.generate(12), 1)
        update_reminder_preferences(self.owner, {"enabled": False, "lead_days": 3})
        self.assertEqual(self.generate(15), 0)
        self.assertEqual(BookkeeperAuditLog.objects.filter(action_type=BookkeeperAuditLog.ACTION_RECORD_REMINDERS_CHANGED).count(), 2)

    def test_closed_and_suspended_accounts_stop_future_delivery(self):
        self.assertEqual(self.generate(10), 1)
        Client.objects.filter(pk=self.ledger.pk).update(remarks=Client.REMARK_CLOSED)
        self.assertEqual(self.generate(15), 0)
        Client.objects.filter(pk=self.ledger.pk).update(remarks=Client.REMARK_ACTIVE)
        BookkeeperAccount.objects.filter(pk=self.owner.pk).update(status=BookkeeperAccount.STATUS_SUSPENDED)
        self.assertEqual(self.generate(15), 0)

    def test_notification_open_targets_exact_client_month_and_year_and_is_private(self):
        self.generate(10)
        notice = self.get_notice()
        self.login(self.other)
        self.assertEqual(self.client.post(reverse("bookkeeper_notification_open", args=[notice.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("api_bookkeeper_notification_delete", args=[notice.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("api_bookkeeper_notifications")).json()["notices"], [])
        self.login()
        url = reverse("financial_records_client") + f"?client_id={self.ledger.pk}&month=2&year=2027"
        item, = self.client.get(reverse("api_bookkeeper_notifications")).json()["notices"]
        self.assertEqual(item["url"], url)
        self.assertIn("February 2027", item["message"])
        opened = self.client.post(item["open_url"])
        self.assertEqual(opened.status_code, 303)
        self.assertEqual(opened["Location"], url)
        self.assertEqual(self.client.get(reverse("api_bookkeeper_notifications")).json()["unread_count"], 0)

    def test_closed_client_notification_opens_directory_safely(self):
        self.generate(10)
        Client.objects.filter(pk=self.ledger.pk).update(remarks=Client.REMARK_CLOSED)
        item, = list_notifications(self.owner)["notices"]
        self.assertEqual(item["url"], reverse("financial_records"))

    def test_reminder_copy_identifies_frequency_client_period_and_expected_date(self):
        self.generate(10)
        self.generate(15)
        for frequency, expected in (("quarterly", date(2027, 3, 31)), ("annually", date(2027, 4, 15))):
            BookkeeperNotification.objects.create(
                bookkeeper=self.owner, event=BookkeeperNotification.RECORD_REMINDER,
                reminder_client=self.ledger, reminder_frequency=frequency,
                reminder_period=expected.replace(day=1), reminder_expected_date=expected,
                reminder_stage="upcoming",
            )
        messages = {item["message"] for item in list_notifications(self.owner)["notices"]}
        self.assertEqual(messages, {
            "Monthly record reminder\nHarbor Retail · February 2027\nExpected recording date: Feb 15, 2027",
            "Monthly record follow-up\nHarbor Retail · February 2027\nExpected recording date: Feb 15, 2027",
            "Quarterly record reminder\nHarbor Retail · Q1 2027 (Jan–Mar)\nExpected recording date: Mar 31, 2027",
            "Annual record reminder\nHarbor Retail · April 2027\nExpected recording date: Apr 15, 2027",
        })

    def test_older_notifications_remain_reachable(self):
        BookkeeperNotification.objects.bulk_create([
            BookkeeperNotification(bookkeeper=self.owner, event=BookkeeperNotification.DEACTIVATION_DECLINED, source_id=index)
            for index in range(1, 28)
        ])
        self.login()
        url = reverse("api_bookkeeper_notifications")
        page = self.client.get(url).json()
        self.assertEqual(len(page["notices"]), 25)
        self.assertEqual(page["unread_count"], 27)
        older = self.client.get(url, {"before": page["next_before"]}).json()
        self.assertEqual(len(older["notices"]), 2)
        self.assertIsNone(older["next_before"])
        self.assertEqual(older["latest_id"], page["latest_id"])
        self.assertEqual(older["unread_count"], 27)
        self.assertEqual(self.client.get(url, {"before": "invalid"}).status_code, 400)

    def test_global_preference_endpoint_and_audit_are_atomic(self):
        self.login()
        route = reverse("api_settings_record_reminders")
        data = {"enabled": False, "lead_days": 7}
        with patch("safebooks.services.record_reminder_settings_service.record_bookkeeper_audit", side_effect=DatabaseError):
            response = self.client.post(route, data, content_type="application/json")
        self.assertEqual(response.status_code, 503)
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.record_reminders_enabled)
        self.assertEqual(self.client.post(route, {"enabled": "false", "lead_days": 7}, content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post(route, data, content_type="application/json").json(), {"ok": True, **data})
        self.assertEqual(self.client.get(route).json(), {"ok": True, **data})

    def test_retired_client_overrides_do_not_pause_or_shift_automatic_reminders(self):
        monthly = ClientRecordReminder.objects.create(
            client=self.ledger, frequency="monthly", mode="off",
        )
        ClientRecordReminder.objects.create(
            client=self.ledger, frequency="quarterly", mode="custom", day=31,
        )
        schedule, = get_record_reminder_schedules(self.owner, reference_date=date(2027, 2, 10))
        self.assertEqual(schedule.frequency, "monthly")
        self.assertEqual(schedule.expected_date, date(2027, 2, 15))
        self.assertEqual(schedule.notification_stage, "upcoming")
        monthly.mode, monthly.day = "custom", 27
        monthly.save(update_fields=["mode", "day"])
        self.assertEqual(get_record_reminder_schedules(self.owner, reference_date=date(2027, 2, 10)), [schedule])
        self.assertEqual(ClientRecordReminder.objects.count(), 2)
        self.assertEqual(self.generate(10), 1)
        self.assertEqual(self.get_notice().reminder_expected_date, date(2027, 2, 15))

    def test_client_details_has_record_status_and_settings_is_the_only_reminder_control(self):
        self.login()
        response = self.client.get(reverse("client_details", args=[self.ledger.pk]))
        self.assertContains(response, "Record Schedule Status")
        self.assertNotContains(response, "data-client-reminder-panel")
        self.assertNotContains(response, "Save Reminder Schedules")
        self.assertNotContains(response, "record_reminder_settings.js")
        settings = self.client.get(reverse("settings"))
        self.assertContains(settings, "Financial Record Reminders")
        self.assertContains(settings, "Save Reminder Settings")
        self.assertNotContains(settings, "Adjust individual schedules in Client Details")
        old_url = f"/api/clients/{self.ledger.pk}/record-reminders/"
        self.assertEqual(self.client.get(old_url).status_code, 404)
        self.assertEqual(self.client.post(old_url, {}, content_type="application/json").status_code, 404)

    def test_foreground_check_requires_authentication_and_is_post_only(self):
        route = reverse("api_bookkeeper_reminder_check")
        self.assertEqual(self.client.get(route).status_code, 405)
        self.assertEqual(self.client.post(route).status_code, 401)
        self.login()
        with patch("safebooks.views.generate_record_reminders", return_value=2) as generate:
            self.assertEqual(self.client.post(route).json(), {"ok": True, "created": 2})
        generate.assert_called_once_with(self.owner.pk)

    def test_scheduled_command_can_run_without_browser_and_is_idempotent(self):
        moment = datetime(2027, 2, 10, 8, tzinfo=ZoneInfo("Asia/Manila"))
        output = StringIO()
        with patch("safebooks.services.record_reminder_delivery_service.timezone.now", return_value=moment):
            call_command("generate_record_reminders", bookkeeper_id=self.owner.pk, stdout=output)
            call_command("generate_record_reminders", bookkeeper_id=self.owner.pk, stdout=output)
        self.assertIn("Created 1 reminders.", output.getvalue())
        self.assertIn("Created 0 reminders.", output.getvalue())
        self.assertEqual(BookkeeperNotification.objects.filter(bookkeeper=self.owner).count(), 1)
