from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from safebooks.models import AdminAccount, AdminNotification, BookkeeperAccount, BookkeeperDeactivationRequest
from safebooks.services.privacy_notice_service import PRIVACY_NOTICE_VERSION
from safebooks.tests.proof_helpers import proof_image
from safebooks.tests.session_helpers import bind_authenticated_session
from safebooks.views import (
    SESSION_ADMIN_AUTHENTICATED_AT_KEY,
    SESSION_ADMIN_ID_KEY,
    SESSION_ADMIN_LAST_ACTIVITY_AT_KEY,
    SESSION_BOOKKEEPER_ID_KEY,
)


class AdminNotificationTests(TestCase):
    def setUp(self):
        self.admin = AdminAccount.objects.create(full_name="Manager One", email="manager1@example.test")
        self.other = AdminAccount.objects.create(full_name="Manager Two", email="manager2@example.test")
        self.disabled = AdminAccount.objects.create(
            full_name="Former Manager", email="former@example.test", is_active=False,
        )
        self.bookkeeper = BookkeeperAccount.objects.create(
            full_name="Test Bookkeeper", username="notice_bookkeeper", email="notice@example.test",
            password_hash=make_password("test-password"), status="approved", email_verified=True,
        )
        self.login(self.client, self.bookkeeper)
        self.admin_client = Client()
        self.login(self.admin_client, self.admin)
        self.inbox = reverse("api_admin_notifications")

    def login(self, client, account):
        session = client.session
        session.clear()
        session_key = SESSION_ADMIN_ID_KEY if isinstance(account, AdminAccount) else SESSION_BOOKKEEPER_ID_KEY
        session[session_key] = account.pk
        bind_authenticated_session(session)
        session.save()

    def request_deactivation(self, password="test-password"):
        return self.client.post(reverse("api_settings_deactivation_request"), {
            "current_password": password, "reason": "Private reason",
        }, content_type="application/json")

    def upload_proof(self, revision=""):
        return self.client.post(reverse("api_bookkeeper_proof"), {
            "revision": revision,
            "document_type": "business_permit",
            "privacy_consent": "true", "privacy_notice_version": PRIVACY_NOTICE_VERSION,
            "document": SimpleUploadedFile("private.png", proof_image()),
        })

    def test_deactivation_retry_delivers_one_notice_per_active_admin(self):
        self.assertEqual(self.request_deactivation("incorrect").status_code, 400)
        self.assertFalse(AdminNotification.objects.exists())
        first = self.request_deactivation()
        repeated = self.request_deactivation()
        self.assertEqual(first.status_code, 201)
        self.assertEqual(repeated.json()["request"]["id"], first.json()["request"]["id"])
        self.assertCountEqual(
            AdminNotification.objects.values_list("admin_id", flat=True), [self.admin.pk, self.other.pk],
        )
        inbox = self.admin_client.get(self.inbox)
        self.assertIn("no-store", inbox["Cache-Control"])
        self.assertNotContains(inbox, "Private reason")
        self.assertEqual(inbox.json()["notices"][0]["url"], reverse("admin_bookkeepers"))
        self.assertEqual(inbox.json()["notices"][0]["message"],
                         "Deactivation request received\nA bookkeeper requested account deactivation.")
        self.assertContains(self.admin_client.get(reverse("admin_bookkeepers")), self.inbox)

    def test_proof_notifies_on_successful_revision_only(self):
        self.bookkeeper.status = "pending"
        self.bookkeeper.save(update_fields=["status"])
        first = self.upload_proof()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.upload_proof().status_code, 409)
        self.assertEqual(AdminNotification.objects.count(), 2)
        self.assertEqual(self.upload_proof(first.json()["proof"]["revision"]).status_code, 200)
        inbox = self.admin_client.get(self.inbox).json()
        self.assertEqual(inbox["unread_count"], 2)
        self.assertTrue(all(notice["url"] == reverse("admin_approvals") for notice in inbox["notices"]))
        self.assertTrue(all(notice["message"] == "Verification proof submitted\nA bookkeeper submitted proof for review."
                            for notice in inbox["notices"]))
        self.assertTrue(all("revision" not in notice for notice in inbox["notices"]))

    def test_open_read_and_delete_are_admin_scoped(self):
        self.assertEqual(self.request_deactivation().status_code, 201)
        self.assertEqual(Client().get(self.inbox).status_code, 401)
        self.assertEqual(self.client.get(self.inbox).status_code, 403)
        notice = self.admin_client.get(self.inbox).json()["notices"][0]
        self.assertEqual(self.client.post(notice["delete_url"]).status_code, 403)
        other_client = Client()
        self.login(other_client, self.other)
        for url_key in ("read_url", "open_url", "delete_url"):
            self.assertEqual(other_client.post(notice[url_key]).status_code, 404)
        opened = self.admin_client.post(notice["open_url"], {"next": "https://example.test"})
        self.assertEqual(opened.status_code, 303)
        self.assertEqual(opened["Location"], reverse("admin_bookkeepers"))
        inbox = self.admin_client.get(self.inbox).json()
        self.assertFalse(inbox["notices"][0]["unread"])
        self.assertEqual(inbox["unread_count"], 0)
        self.assertEqual(self.admin_client.post(notice["delete_url"]).status_code, 200)
        self.assertEqual(self.admin_client.get(self.inbox).json()["notices"], [])
        self.assertEqual(other_client.get(self.inbox).json()["unread_count"], 1)
        self.assertEqual(other_client.post(reverse("api_admin_notifications_read_all")).status_code, 200)
        self.assertEqual(other_client.get(self.inbox).json()["unread_count"], 0)

    def test_failed_notification_write_rolls_back_deactivation_request(self):
        with patch(
            "safebooks.services.deactivation_request_service.record_admin_notification",
            side_effect=DatabaseError("write failed"),
        ):
            response = self.request_deactivation()
        self.assertEqual(response.status_code, 503)
        self.assertNotContains(response, "write failed", status_code=503)
        self.assertFalse(BookkeeperDeactivationRequest.objects.exists())
        self.assertFalse(AdminNotification.objects.exists())

    def test_background_refresh_does_not_renew_admin_idle_timeout(self):
        last_activity = int(timezone.now().timestamp()) - 120
        session = self.admin_client.session
        session[SESSION_ADMIN_AUTHENTICATED_AT_KEY] = last_activity
        session[SESSION_ADMIN_LAST_ACTIVITY_AT_KEY] = last_activity
        session.save()

        with self.settings(SAFEBOOKS_ADMIN_SESSION_IDLE_TIMEOUT_SECONDS=180):
            self.assertEqual(self.admin_client.get(self.inbox).status_code, 200)
            self.assertEqual(self.admin_client.session[SESSION_ADMIN_LAST_ACTIVITY_AT_KEY], last_activity)
        with self.settings(SAFEBOOKS_ADMIN_SESSION_IDLE_TIMEOUT_SECONDS=60):
            self.assertEqual(self.admin_client.get(self.inbox).status_code, 401)
