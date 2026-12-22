from safebooks.tests.session_helpers import bind_authenticated_session
from contextlib import aclosing
from datetime import timedelta
import re
from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.contrib.sessions.models import Session
from django.core import mail
from django.db import DatabaseError
from django.test import AsyncClient, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from safebooks.models import AdminAccount, AdminAuditLog, BookkeeperAccount, BookkeeperDeactivationRequest, BookkeeperNotification, Client
from safebooks.views import SESSION_ADMIN_ID_KEY, SESSION_ADMIN_LAST_ACTIVITY_AT_KEY, SESSION_BOOKKEEPER_ID_KEY


class AdminBookkeepersApiTests(TestCase):
    def _create_admin(self, suffix: str) -> AdminAccount:
        return AdminAccount.objects.create(
            full_name=f"Admin {suffix}",
            email=f"admin_bookkeeper_{suffix}@example.com",
            password_hash=make_password("AdminPass#123"),
            is_active=True,
        )

    def _login_admin(self, account: AdminAccount) -> None:
        session = self.client.session
        session[SESSION_ADMIN_ID_KEY] = account.id
        bind_authenticated_session(session)
        session.save()

    def _login_bookkeeper(self, account: BookkeeperAccount) -> None:
        session = self.client.session
        session[SESSION_BOOKKEEPER_ID_KEY] = account.id
        bind_authenticated_session(session)
        session.save()

    def _create_bookkeeper(self, suffix: str, status: str) -> BookkeeperAccount:
        return BookkeeperAccount.objects.create(
            full_name=f"Bookkeeper {suffix}",
            username=f"admin_bk_{suffix}",
            email=f"admin_bk_{suffix}@example.com",
            password_hash="not-used-in-test",
            status=status,
        )

    def _create_client(self, bookkeeper: BookkeeperAccount, suffix: str) -> Client:
        return Client.objects.create(
            bookkeeper=bookkeeper,
            client_name=f"Client {suffix}",
            tin_number=f"900-000-{suffix[-3:].zfill(3)}",
            trade_name=f"Trade {suffix}",
            location="Davao del Norte",
        )

    def test_admin_bookkeepers_requires_admin_authentication(self):
        response = self.client.get(
            reverse("api_admin_bookkeepers"),
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 401)
        self.assertFalse(response.json().get("ok"))

    def test_admin_bookkeepers_blocks_bookkeeper_session(self):
        bookkeeper = self._create_bookkeeper("blocked", BookkeeperAccount.STATUS_APPROVED)
        self._login_bookkeeper(bookkeeper)

        response = self.client.get(
            reverse("api_admin_bookkeepers"),
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(response.json().get("ok"))

    def test_admin_bookkeepers_list_includes_safe_summary_data(self):
        admin = self._create_admin("list")
        self._login_admin(admin)
        approved = self._create_bookkeeper("approved", BookkeeperAccount.STATUS_APPROVED)
        suspended = self._create_bookkeeper("suspended", BookkeeperAccount.STATUS_SUSPENDED)
        self._create_bookkeeper("pending", BookkeeperAccount.STATUS_PENDING)
        self._create_client(approved, "001")

        response = self.client.get(
            reverse("api_admin_bookkeepers"),
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload.get("ok"))
        ids = {row.get("id") for row in payload.get("bookkeepers", [])}
        self.assertEqual(ids, {approved.id, suspended.id})
        approved_payload = next(row for row in payload["bookkeepers"] if row["id"] == approved.id)
        self.assertEqual(approved_payload.get("client_count"), 1)
        self.assertIn("created_at", approved_payload)
        self.assertIn("last_login", approved_payload)

    def test_admin_bookkeepers_list_includes_pending_deactivation_request(self):
        admin = self._create_admin("list-request")
        self._login_admin(admin)
        account = self._create_bookkeeper("requesting", BookkeeperAccount.STATUS_APPROVED)
        request_obj = BookkeeperDeactivationRequest.objects.create(
            bookkeeper=account,
            reason="Retiring account.",
        )

        response = self.client.get(
            reverse("api_admin_bookkeepers"),
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["counts"].get("deactivation_requests"), 1)
        account_payload = next(row for row in payload["bookkeepers"] if row["id"] == account.id)
        self.assertEqual(account_payload["deactivation_request"]["id"], request_obj.id)
        self.assertEqual(account_payload["deactivation_request"]["reason"], "Retiring account.")

    def test_admin_bookkeepers_list_paginates_filtered_directory(self):
        admin = self._create_admin("pagination")
        self._login_admin(admin)
        for index in range(12):
            self._create_bookkeeper(f"page-{index:02d}", BookkeeperAccount.STATUS_APPROVED)
        self._create_bookkeeper("pending-hidden", BookkeeperAccount.STATUS_PENDING)

        response = self.client.get(
            reverse("api_admin_bookkeepers"),
            {"page": 2, "page_size": 5, "sort": "alpha"},
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["bookkeepers"]), 5)
        self.assertEqual(payload["counts"]["total"], 12)
        self.assertEqual(payload["pagination"], {
            "page": 2,
            "page_size": 5,
            "total_pages": 3,
            "total_count": 12,
            "start_index": 6,
            "end_index": 10,
            "has_previous": True,
            "has_next": True,
        })

    def test_admin_bookkeepers_pagination_uses_filtered_total_and_clamps_page(self):
        admin = self._create_admin("pagination-filter")
        self._login_admin(admin)
        for index in range(3):
            self._create_bookkeeper(f"rejected-{index}", BookkeeperAccount.STATUS_REJECTED)
        for index in range(4):
            self._create_bookkeeper(f"approved-{index}", BookkeeperAccount.STATUS_APPROVED)

        response = self.client.get(
            reverse("api_admin_bookkeepers"),
            {"status": "rejected", "page": 99, "page_size": 2},
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["bookkeepers"]), 1)
        self.assertTrue(all(row["status"] == BookkeeperAccount.STATUS_REJECTED for row in payload["bookkeepers"]))
        self.assertEqual(payload["pagination"]["page"], 2)
        self.assertEqual(payload["pagination"]["total_pages"], 2)
        self.assertEqual(payload["pagination"]["total_count"], 3)
        self.assertEqual(payload["counts"]["rejected"], 3)

    def test_admin_bookkeepers_page_uses_rejected_status_wording(self):
        admin = self._create_admin("status-wording")
        self._login_admin(admin)

        response = self.client.get(reverse("admin_bookkeepers"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-bookkeeper-status="rejected">Rejected</button>')
        self.assertContains(response, '<span>Rejected</span>')
        self.assertNotContains(response, 'data-bookkeeper-status="inactive">Inactive</button>')

    def test_deactivate_requires_admin_password_without_bad_request(self):
        admin = self._create_admin("deactivate-password")
        self._login_admin(admin)
        account = self._create_bookkeeper("needs-password", BookkeeperAccount.STATUS_APPROVED)

        response = self.client.post(
            reverse("api_admin_bookkeepers_deactivate", args=[account.id]),
            data={},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload.get("ok"))
        self.assertEqual(payload.get("message"), "Admin password is required.")
        account.refresh_from_db()
        self.assertEqual(account.status, BookkeeperAccount.STATUS_APPROVED)

    def test_deactivate_with_password_creates_audit_log(self):
        admin = self._create_admin("deactivate")
        self._login_admin(admin)
        account = self._create_bookkeeper("active", BookkeeperAccount.STATUS_APPROVED)
        self._create_client(account, "002")

        response = self.client.post(
            reverse("api_admin_bookkeepers_deactivate", args=[account.id]),
            data={"admin_password": "AdminPass#123"},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload.get("ok"))
        account.refresh_from_db()
        self.assertEqual(account.status, BookkeeperAccount.STATUS_SUSPENDED)
        audit_log = AdminAuditLog.objects.get(
            action_type=AdminAuditLog.ACTION_BOOKKEEPER_DEACTIVATED,
            target_id=account.id,
        )
        self.assertEqual(audit_log.admin_id, admin.id)
        self.assertEqual(audit_log.metadata.get("client_count"), 1)

    def test_approve_deactivation_request_deactivates_and_marks_request_reviewed(self):
        admin = self._create_admin("approve-deactivation-request")
        self._login_admin(admin)
        account = self._create_bookkeeper("request-active", BookkeeperAccount.STATUS_APPROVED)
        request_obj = BookkeeperDeactivationRequest.objects.create(
            bookkeeper=account,
            reason="Closing the bookkeeping practice.",
        )

        response = self.client.post(
            reverse("api_admin_bookkeepers_deactivate", args=[account.id]),
            data={
                "admin_password": "AdminPass#123",
                "deactivation_request_id": request_obj.id,
            },
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json().get("ok"))
        account.refresh_from_db()
        request_obj.refresh_from_db()
        self.assertEqual(account.status, BookkeeperAccount.STATUS_SUSPENDED)
        self.assertEqual(request_obj.status, BookkeeperDeactivationRequest.STATUS_APPROVED)
        self.assertEqual(request_obj.reviewed_by_admin_id, admin.id)
        audit_log = AdminAuditLog.objects.get(
            action_type=AdminAuditLog.ACTION_BOOKKEEPER_DEACTIVATED,
            target_id=account.id,
        )
        self.assertEqual(audit_log.metadata.get("decision_note"), "Closing the bookkeeping practice.")
        self.assertNotIn("admin_password", audit_log.metadata)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        SAFEBOOKS_APPROVAL_DECISION_EMAILS_ENABLED=True,
    )
    def test_approval_revokes_workspace_and_explains_signout_on_both_transports(self):
        account = self._create_bookkeeper("signout-owner", BookkeeperAccount.STATUS_APPROVED)
        request_obj = BookkeeperDeactivationRequest.objects.create(bookkeeper=account)
        self._login_bookkeeper(account)
        live_browser = AsyncClient()
        live_browser.cookies = self.client.cookies.copy()
        self.client.cookies.clear()
        self._login_bookkeeper(account)
        fallback_browser = self.client_class()
        fallback_browser.cookies = self.client.cookies.copy()
        old_session_key = fallback_browser.cookies[settings.SESSION_COOKIE_NAME].value
        self.client.cookies.clear()
        self._login_admin(self._create_admin("approve-signout"))
        admin_browser = AsyncClient()
        admin_browser.cookies = self.client.cookies.copy()

        async def walkthrough():
            stream = await live_browser.get(reverse("api_bookkeeper_notification_stream"))
            async with aclosing(stream.streaming_content) as events:
                self.assertIn(b"retry:", await anext(events))
                self.assertIn(b"inbox-changed", await anext(events))
                approved = await admin_browser.post(
                    reverse("api_admin_bookkeepers_deactivate", args=[account.pk]),
                    {"admin_password": "AdminPass#123", "deactivation_request_id": request_obj.pk},
                    content_type="application/json",
                )
                self.assertEqual(approved.status_code, 200)
                self.assertIn(b'"reason": "deactivation_approved"', await anext(events))
                self.assertIsNone(await anext(events, None))

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            with patch("safebooks.services.bookkeeper_notification_service.STREAM_INTERVAL", 0):
                async_to_sync(walkthrough)()
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [account.email])
        self.assertIn("deactivation request was approved", mail.outbox[0].subject)

        denied = fallback_browser.get(reverse("api_bookkeeper_notifications"))
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(denied.json()["session_end_reason"], "deactivation_approved")
        self.assertNotIn("notices", denied.json())
        self.assertFalse(Session.objects.filter(session_key=old_session_key).exists())
        self.assertEqual(fallback_browser.get(reverse("dashboard")).status_code, 302)
        self.assertContains(fallback_browser.get(reverse("login")), "Your account deactivation request was approved.")
        self.assertNotContains(fallback_browser.get(reverse("login")), "Your account deactivation request was approved.")
        anonymous = self.client_class().get(reverse("api_bookkeeper_notifications"))
        self.assertNotIn("session_end_reason", anonymous.json())

    def test_decline_deactivation_request_keeps_account_active(self):
        admin = self._create_admin("decline-deactivation-request")
        self._login_admin(admin)
        account = self._create_bookkeeper("decline-active", BookkeeperAccount.STATUS_APPROVED)
        request_obj = BookkeeperDeactivationRequest.objects.create(bookkeeper=account)
        sync_url = reverse("api_admin_bookkeepers_sync")
        self.assertEqual(self.client.get(sync_url).json()["counts"]["deactivation_requests"], 1)

        response = self.client.post(
            reverse("api_admin_bookkeepers_deactivation_request_decline", args=[request_obj.id]),
            data={
                "admin_password": "AdminPass#123",
                "admin_note": "Keep active for now.",
            },
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json().get("ok"))
        account.refresh_from_db()
        request_obj.refresh_from_db()
        self.assertEqual(account.status, BookkeeperAccount.STATUS_APPROVED)
        self.assertEqual(request_obj.status, BookkeeperDeactivationRequest.STATUS_REJECTED)
        self.assertEqual(request_obj.reviewed_by_admin_id, admin.id)
        self.assertTrue(
            AdminAuditLog.objects.filter(
                action_type=AdminAuditLog.ACTION_BOOKKEEPER_DEACTIVATION_DECLINED,
                target_id=account.id,
            ).exists()
        )
        audit_log = AdminAuditLog.objects.get(
            action_type=AdminAuditLog.ACTION_BOOKKEEPER_DEACTIVATION_DECLINED,
            target_id=account.id,
        )
        self.assertEqual(audit_log.metadata.get("decision_note"), "Keep active for now.")
        self.assertNotIn("admin_password", audit_log.metadata)

        repeated = self.client.post(
            reverse("api_admin_bookkeepers_deactivation_request_decline", args=[request_obj.pk]),
            data={"admin_password": "AdminPass#123"},
            content_type="application/json",
        )
        self.assertGreaterEqual(repeated.status_code, 400)
        notice = BookkeeperNotification.objects.get(bookkeeper=account)
        self.assertEqual(notice.source_id, request_obj.pk)
        self.assertEqual(notice.event, BookkeeperNotification.DEACTIVATION_DECLINED)
        updated = self.client.get(sync_url).json()
        self.assertEqual(updated["counts"]["deactivation_requests"], 0)
        self.assertEqual(updated["counts"]["active"], 1)
        self.assertIsNone(updated["bookkeepers"][0]["deactivation_request"])

        self.client.cookies.clear()
        self._login_bookkeeper(account)
        self.assertEqual(self.client.get(sync_url).status_code, 403)
        status = self.client.get(reverse("api_settings_deactivation_request"))
        self.assertEqual(status.headers["Cache-Control"], "no-store")
        self.assertIsNone(status.json()["pending_request"])
        self.assertEqual(status.json()["latest_request"]["status"], BookkeeperDeactivationRequest.STATUS_REJECTED)

    def test_directory_sync_preserves_filters_cards_and_admin_idle_activity(self):
        sync_url = reverse("api_admin_bookkeepers_sync")
        self.assertEqual(self.client.get(sync_url).status_code, 401)
        self._login_admin(self._create_admin("directory-sync"))
        account = self._create_bookkeeper("sync-visible", BookkeeperAccount.STATUS_APPROVED)
        self._create_bookkeeper("sync-excluded", BookkeeperAccount.STATUS_SUSPENDED)
        pending = BookkeeperDeactivationRequest.objects.create(bookkeeper=account)

        # A passive read must not advance the last-interaction timestamp.
        session = self.client.session
        last_activity = int((timezone.now() - timedelta(seconds=65)).timestamp())
        session[SESSION_ADMIN_LAST_ACTIVITY_AT_KEY] = last_activity
        session.save()
        response = self.client.get(sync_url, {"status": "approved", "search": "sync-visible", "page_size": 5})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        payload = response.json()
        self.assertEqual([item["id"] for item in payload["bookkeepers"]], [account.pk])
        self.assertEqual(payload["bookkeepers"][0]["deactivation_request"]["id"], pending.pk)
        self.assertEqual(payload["counts"]["deactivation_requests"], 1)
        self.assertEqual(payload["counts"]["deactivated"], 1)
        self.assertEqual(self.client.session[SESSION_ADMIN_LAST_ACTIVITY_AT_KEY], last_activity)

    def test_notification_inbox_and_read_actions_are_private_and_persist(self):
        owner = self._create_bookkeeper("notice-owner", BookkeeperAccount.STATUS_APPROVED)
        other = self._create_bookkeeper("notice-other", BookkeeperAccount.STATUS_APPROVED)
        first, second, foreign = BookkeeperNotification.objects.bulk_create([
            BookkeeperNotification(bookkeeper=recipient, event=BookkeeperNotification.DEACTIVATION_DECLINED, source_id=source_id)
            for recipient, source_id in [(owner, 1), (owner, 2), (other, 3)]
        ])
        inbox_url = reverse("api_bookkeeper_notifications")
        self.assertEqual(self.client.get(inbox_url).status_code, 401)
        self._login_admin(self._create_admin("notification-access"))
        self.assertEqual(self.client.get(inbox_url).status_code, 403)
        self.client.logout()
        self._login_bookkeeper(owner)

        response = self.client.get(inbox_url)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(response.json()["unread_count"], 2)
        self.assertEqual([notice["id"] for notice in response.json()["notices"]], [second.pk, first.pk])
        self.assertEqual(response.json()["notices"][0]["url"], reverse("settings"))
        self.assertEqual(response.json()["notices"][0]["message"],
                         "Deactivation request declined\nYour account remains active.")
        self.assertEqual(self.client.post(reverse("api_bookkeeper_notification_read", args=[foreign.pk])).status_code, 404)
        read_url = reverse("api_bookkeeper_notification_read", args=[first.pk])
        self.assertEqual(self.client.get(read_url).status_code, 405)
        self.assertEqual(self.client.post(read_url).status_code, 200)
        self.assertEqual(self.client.get(inbox_url).json()["unread_count"], 1)
        self.assertEqual(self.client.post(reverse("api_bookkeeper_notifications_read_all")).status_code, 200)
        self.assertEqual(self.client.get(inbox_url).json()["unread_count"], 0)
        foreign.refresh_from_db()
        self.assertIsNone(foreign.read_at)

    def test_open_notification_marks_read_before_redirect_with_workspace_csrf(self):
        owner = self._create_bookkeeper("notice-opener", BookkeeperAccount.STATUS_APPROVED)
        self._login_bookkeeper(owner)
        browser = self.client_class(enforce_csrf_checks=True)
        browser.cookies = self.client.cookies.copy()
        inbox = reverse("api_bookkeeper_notifications")
        for source_id, page in enumerate(("dashboard", "clients", "reports"), start=1):
            with self.subTest(page=page):
                notice = BookkeeperNotification.objects.create(
                    bookkeeper=owner, event=BookkeeperNotification.DEACTIVATION_DECLINED, source_id=source_id,
                )
                workspace = browser.get(reverse(page))
                self.assertEqual(workspace.status_code, 200)
                token = re.search(rb'data-csrf-token="([A-Za-z0-9]+)"', workspace.content).group(1).decode()
                open_url = browser.get(inbox).json()["notices"][0]["open_url"]
                self.assertEqual(browser.get(open_url).status_code, 405)
                self.assertEqual(browser.post(open_url).status_code, 403)
                response = browser.post(open_url, {"csrfmiddlewaretoken": token, "next": "https://example.com/"})
                self.assertEqual(response.status_code, 303)
                self.assertEqual(response.headers["Location"], reverse("settings"))
                notice.refresh_from_db()
                self.assertIsNotNone(notice.read_at)
                self.assertEqual(browser.get(response.headers["Location"]).status_code, 200)
                payload = browser.get(inbox).json()
                self.assertEqual(payload["unread_count"], 0)
                self.assertFalse(payload["notices"][0]["unread"])

    def test_delete_notification_only_removes_owned_notice_and_updates_count(self):
        owner = self._create_bookkeeper("notice-deleter", BookkeeperAccount.STATUS_APPROVED)
        other = self._create_bookkeeper("notice-protected", BookkeeperAccount.STATUS_APPROVED)
        owned = BookkeeperNotification.objects.create(
            bookkeeper=owner, event=BookkeeperNotification.DEACTIVATION_DECLINED, source_id=1,
        )
        foreign = BookkeeperNotification.objects.create(
            bookkeeper=other, event=BookkeeperNotification.DEACTIVATION_DECLINED, source_id=2,
        )
        self._login_bookkeeper(owner)
        inbox_url = reverse("api_bookkeeper_notifications")
        delete_url = self.client.get(inbox_url).json()["notices"][0]["delete_url"]
        self.assertEqual(self.client.get(delete_url).status_code, 405)
        self.assertEqual(self.client.post(reverse("bookkeeper_notification_open", args=[foreign.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("api_bookkeeper_notification_delete", args=[foreign.pk])).status_code, 404)
        self.assertEqual(self.client.post(delete_url).status_code, 200)
        self.assertFalse(BookkeeperNotification.objects.filter(pk=owned.pk).exists())
        self.assertTrue(BookkeeperNotification.objects.filter(pk=foreign.pk, read_at__isnull=True).exists())
        self.assertEqual(self.client.get(inbox_url).json()["unread_count"], 0)
        self.assertEqual(self.client.get(inbox_url).json()["notices"], [])

    def test_decline_rolls_back_if_notice_cannot_be_saved(self):
        admin = self._create_admin("notice-failure")
        self._login_admin(admin)
        account = self._create_bookkeeper("notice-failure", BookkeeperAccount.STATUS_APPROVED)
        request_obj = BookkeeperDeactivationRequest.objects.create(bookkeeper=account)
        with patch("safebooks.services.admin_bookkeepers_service.record_deactivation_declined", side_effect=DatabaseError):
            response = self.client.post(
                reverse("api_admin_bookkeepers_deactivation_request_decline", args=[request_obj.pk]),
                data={"admin_password": "AdminPass#123"},
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 503)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, BookkeeperDeactivationRequest.STATUS_PENDING)
        self.assertFalse(AdminAuditLog.objects.filter(
            action_type=AdminAuditLog.ACTION_BOOKKEEPER_DEACTIVATION_DECLINED, target_id=account.pk,
        ).exists())
        self.assertFalse(BookkeeperNotification.objects.filter(bookkeeper=account).exists())

    def test_notification_stream_updates_open_inbox_and_stops_when_session_is_revoked(self):
        owner = self._create_bookkeeper("live-owner", BookkeeperAccount.STATUS_APPROVED)
        old_notice = BookkeeperNotification.objects.create(
            bookkeeper=owner, event=BookkeeperNotification.DEACTIVATION_DECLINED,
            source_id=100, read_at=timezone.now(),
        )
        other = self._create_bookkeeper("live-other", BookkeeperAccount.STATUS_APPROVED)
        admin = self._create_admin("live-decline")
        request_obj = BookkeeperDeactivationRequest.objects.create(bookkeeper=owner)
        self._login_bookkeeper(owner)
        stream_url = reverse("api_bookkeeper_notification_stream")
        self.assertEqual(self.client.get(stream_url).status_code, 501)

        bookkeeper_browser = AsyncClient()
        bookkeeper_browser.cookies = self.client.cookies.copy()
        session_key = bookkeeper_browser.cookies[settings.SESSION_COOKIE_NAME].value
        self.client.cookies.clear()
        self._login_admin(admin)
        admin_browser = AsyncClient()
        admin_browser.cookies = self.client.cookies.copy()

        async def walkthrough():
            self.assertEqual((await AsyncClient().get(stream_url)).status_code, 401)
            self.assertEqual((await admin_browser.get(stream_url)).status_code, 403)
            response = await bookkeeper_browser.get(stream_url)
            self.assertEqual(response.headers["Content-Type"], "text/event-stream")
            self.assertIn("no-store", response.headers["Cache-Control"])
            async with aclosing(response.streaming_content) as events:
                self.assertIn(b"retry:", await anext(events))
                self.assertIn(b"inbox-changed", await anext(events))
                await BookkeeperNotification.objects.acreate(
                    bookkeeper=other, event=BookkeeperNotification.DEACTIVATION_DECLINED, source_id=100,
                )
                self.assertIn(b"heartbeat", await anext(events))
                declined = await admin_browser.post(
                    reverse("api_admin_bookkeepers_deactivation_request_decline", args=[request_obj.pk]),
                    data={"admin_password": "AdminPass#123"},
                    content_type="application/json",
                )
                self.assertEqual(declined.status_code, 200)
                self.assertIn(b"inbox-changed", await anext(events))
                inbox = await bookkeeper_browser.get(reverse("api_bookkeeper_notifications"))
                self.assertEqual(inbox.json()["unread_count"], 1)
                removed = await bookkeeper_browser.post(reverse("api_bookkeeper_notification_delete", args=[old_notice.pk]))
                self.assertEqual(removed.status_code, 200)
                self.assertIn(b"inbox-changed", await anext(events))

                reconnect = await bookkeeper_browser.get(stream_url)
                async with aclosing(reconnect.streaming_content) as reconnected:
                    self.assertIn(b"retry:", await anext(reconnected))
                    self.assertIn(b"inbox-changed", await anext(reconnected))

                await Session.objects.filter(session_key=session_key).adelete()
                self.assertIn(b"session-ended", await anext(events))
                self.assertIsNone(await anext(events, None))

        with patch("safebooks.services.bookkeeper_notification_service.STREAM_INTERVAL", 0):
            async_to_sync(walkthrough)()

    def test_reactivate_with_password_creates_audit_log(self):
        admin = self._create_admin("reactivate")
        self._login_admin(admin)
        account = self._create_bookkeeper("suspended", BookkeeperAccount.STATUS_SUSPENDED)

        response = self.client.post(
            reverse("api_admin_bookkeepers_reactivate", args=[account.id]),
            data={"admin_password": "AdminPass#123"},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload.get("ok"))
        account.refresh_from_db()
        self.assertEqual(account.status, BookkeeperAccount.STATUS_APPROVED)
        self.assertTrue(
            AdminAuditLog.objects.filter(
                action_type=AdminAuditLog.ACTION_BOOKKEEPER_REACTIVATED,
                target_id=account.id,
            ).exists()
        )

    def test_repeated_deactivation_returns_stale_without_duplicate_audit(self):
        admin = self._create_admin("repeat-deactivate")
        self._login_admin(admin)
        account = self._create_bookkeeper("repeat-deactivate", BookkeeperAccount.STATUS_APPROVED)
        request_data = {"admin_password": "AdminPass#123"}

        first_response = self.client.post(
            reverse("api_admin_bookkeepers_deactivate", args=[account.id]),
            data=request_data,
            content_type="application/json",
        )
        second_response = self.client.post(
            reverse("api_admin_bookkeepers_deactivate", args=[account.id]),
            data=request_data,
            content_type="application/json",
        )

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 409)
        self.assertEqual(second_response.json().get("code"), "stale_decision")
        self.assertTrue(second_response.json().get("refresh_required"))
        self.assertEqual(
            AdminAuditLog.objects.filter(
                action_type=AdminAuditLog.ACTION_BOOKKEEPER_DEACTIVATED,
                target_id=account.id,
            ).count(),
            1,
        )

    def test_repeated_deactivation_decline_returns_stale_without_duplicate_audit(self):
        admin = self._create_admin("repeat-decline")
        self._login_admin(admin)
        account = self._create_bookkeeper("repeat-decline", BookkeeperAccount.STATUS_APPROVED)
        request_obj = BookkeeperDeactivationRequest.objects.create(bookkeeper=account)
        request_data = {
            "admin_password": "AdminPass#123",
            "admin_note": "Keep this account active.",
        }

        first_response = self.client.post(
            reverse("api_admin_bookkeepers_deactivation_request_decline", args=[request_obj.id]),
            data=request_data,
            content_type="application/json",
        )
        second_response = self.client.post(
            reverse("api_admin_bookkeepers_deactivation_request_decline", args=[request_obj.id]),
            data=request_data,
            content_type="application/json",
        )

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 409)
        self.assertEqual(second_response.json().get("code"), "stale_decision")
        self.assertEqual(
            AdminAuditLog.objects.filter(
                action_type=AdminAuditLog.ACTION_BOOKKEEPER_DEACTIVATION_DECLINED,
                target_id=account.id,
            ).count(),
            1,
        )

    def test_repeated_reactivation_returns_stale_without_duplicate_audit(self):
        admin = self._create_admin("repeat-reactivate")
        self._login_admin(admin)
        account = self._create_bookkeeper("repeat-reactivate", BookkeeperAccount.STATUS_SUSPENDED)
        request_data = {"admin_password": "AdminPass#123"}

        first_response = self.client.post(
            reverse("api_admin_bookkeepers_reactivate", args=[account.id]),
            data=request_data,
            content_type="application/json",
        )
        second_response = self.client.post(
            reverse("api_admin_bookkeepers_reactivate", args=[account.id]),
            data=request_data,
            content_type="application/json",
        )

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 409)
        self.assertEqual(second_response.json().get("code"), "stale_decision")
        self.assertEqual(
            AdminAuditLog.objects.filter(
                action_type=AdminAuditLog.ACTION_BOOKKEEPER_REACTIVATED,
                target_id=account.id,
            ).count(),
            1,
        )

    def test_delete_is_blocked_when_bookkeeper_owns_clients(self):
        admin = self._create_admin("delete-block")
        self._login_admin(admin)
        account = self._create_bookkeeper("owns-clients", BookkeeperAccount.STATUS_SUSPENDED)
        self._create_client(account, "003")

        response = self.client.post(
            reverse("api_admin_bookkeepers_delete", args=[account.id]),
            data={"admin_password": "AdminPass#123"},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        payload = response.json()
        self.assertFalse(payload.get("ok"))
        self.assertIn("still owns clients", payload.get("message", ""))
        self.assertTrue(BookkeeperAccount.objects.filter(id=account.id).exists())

    def test_delete_zero_client_bookkeeper_requires_password_and_audits(self):
        admin = self._create_admin("delete-zero")
        self._login_admin(admin)
        account = self._create_bookkeeper("zero-client", BookkeeperAccount.STATUS_SUSPENDED)

        response = self.client.post(
            reverse("api_admin_bookkeepers_delete", args=[account.id]),
            data={"admin_password": "AdminPass#123"},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json().get("ok"))
        self.assertFalse(BookkeeperAccount.objects.filter(id=account.id).exists())
        self.assertTrue(
            AdminAuditLog.objects.filter(
                action_type=AdminAuditLog.ACTION_BOOKKEEPER_DELETED,
                target_id=account.id,
            ).exists()
        )
