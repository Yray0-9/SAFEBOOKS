import json

from django.contrib.auth.hashers import check_password
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from safebooks.models import BookkeeperAccount
from safebooks.services.privacy_notice_service import PRIVACY_NOTICE_VERSION
from safebooks.views import SESSION_BOOKKEEPER_ID_KEY, SESSION_GOOGLE_SIGNUP_PROFILE_KEY
from safebooks.tests.session_helpers import bind_authenticated_session


class PendingVerificationUiTests(TestCase):
    def sign_in(self, *, verified=True, status=BookkeeperAccount.STATUS_PENDING, google=False):
        account = BookkeeperAccount.objects.create(
            full_name="Pending Test", username="proof_ui", email="proof-ui@example.test",
            password_hash="synthetic-unused", status=status, email_verified=verified,
            google_sub="synthetic-google-proof" if google else None,
        )
        session = self.client.session
        session[SESSION_BOOKKEEPER_ID_KEY] = account.id
        bind_authenticated_session(session)
        session.save()
        return account

    def test_pending_page_offers_proof_submission_without_changing_account_on_get(self):
        account = self.sign_in()
        before = BookkeeperAccount.objects.get(pk=account.pk).__dict__.copy()
        response = self.client.get(reverse("pending_approval"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Proof of bookkeeping")
        self.assertContains(response, "Business Permit")
        self.assertContains(response, "TESDA Certificate")
        self.assertContains(response, "Take Photo")
        self.assertContains(response, "Choose File")
        self.assertContains(response, 'id="verificationCameraVideo"')
        self.assertContains(response, "Capture Photo")
        self.assertContains(response, "You receive the approval or rejection decision.")
        self.assertContains(response, 'id="verificationPrivacyConsent"')
        self.assertContains(response, f'data-notice-version="{PRIVACY_NOTICE_VERSION}"')
        self.assertContains(response, reverse("privacy_notice") + "#verification-documents")
        self.assertRegex(response.content.decode(), r'id="verificationPrivacyConsent"[^>]*\brequired')
        self.assertContains(response, "No document has been uploaded.")
        self.assertRegex(response.content.decode(), r'id="verificationSubmitProof"[^>]*\bdisabled')
        self.assertContains(response, 'data-pending-logout', count=3)
        after = BookkeeperAccount.objects.get(pk=account.pk).__dict__.copy()
        before.pop('_state')
        after.pop('_state')
        self.assertEqual(before, after)
        self.assertEqual(self.client.get(reverse("dashboard")).url, reverse("pending_approval"))

    def test_google_pending_account_uses_the_same_page(self):
        self.sign_in(google=True)
        response = self.client.get(reverse("pending_approval"))
        self.assertContains(response, 'id="verificationProofFile"')
        self.assertContains(response, 'id="verificationPrivacyConsent"')
        self.assertEqual(self.client.get(reverse("privacy_notice")).status_code, 200)

    def test_unverified_account_still_requires_email_verification(self):
        self.sign_in(verified=False)
        self.assertRedirects(self.client.get(reverse("pending_approval")), reverse("verify_email"), fetch_redirect_response=False)

    def test_approved_account_still_returns_to_workspace(self):
        self.sign_in(status=BookkeeperAccount.STATUS_APPROVED)
        self.assertRedirects(self.client.get(reverse("pending_approval")), reverse("dashboard"), fetch_redirect_response=False)


class PrivacyNoticeUiTests(TestCase):
    def test_notice_is_public_and_linked_from_registration_and_login(self):
        notice_url = reverse("privacy_notice")
        response = self.client.get(notice_url)
        self.assertContains(response, "Data Privacy Notice")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertContains(response, PRIVACY_NOTICE_VERSION)
        self.assertContains(response, "Bookkeepers Guild of Panabo City Inc")
        self.assertContains(response, 'id="verification-documents"')
        for page in ("home", "login", "signup"):
            with self.subTest(page=page):
                self.assertContains(self.client.get(reverse(page)), f'href="{notice_url}"')
        signup_response = self.client.get(reverse("signup"))
        self.assertIn("no-store", signup_response["Cache-Control"])
        signup = signup_response.content.decode()
        self.assertRegex(signup, r'id="signupPrivacyAcknowledged"[^>]*\brequired')
        self.assertIn(f'data-notice-version="{PRIVACY_NOTICE_VERSION}"', signup)
        self.assertNotRegex(signup, r'id="signupPrivacyAcknowledged"[^>]*\bchecked')
        self.assertNotContains(self.client.get(reverse("login")), 'id="signupPrivacyAcknowledged"')

    def test_google_signup_completion_shows_the_same_acknowledgement(self):
        session = self.client.session
        session[SESSION_GOOGLE_SIGNUP_PROFILE_KEY] = {
            "google_sub": "synthetic-privacy-google", "email": "privacy-google@example.test", "full_name": "Privacy Test",
        }
        session.save()
        response = self.client.get(reverse("signup"))
        self.assertContains(response, reverse("api_google_complete_signup"))
        self.assertContains(response, 'id="signupPrivacyAcknowledged"')
        self.assertContains(response, reverse("privacy_notice"))
        self.assertEqual(BookkeeperAccount.objects.count(), 0)


class AuthApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_server_feedback_uses_the_same_login_alert_as_ajax(self):
        response = self.client.get(reverse("login"), {
            "auth_message": "Previous sign-in was rejected.", "auth_level": "error",
        })
        self.assertContains(response, 'id="loginFeedback"', count=1)
        self.assertRegex(response.content.decode(), r'id="loginFeedback" role="alert">Previous sign-in was rejected\.</div>')

    def test_register_then_login_success_sets_session(self):
        register_payload = {
            "full_name": "Login Success User",
            "email": "login-success@example.com",
            "username": "login_success",
            "password": "SafeBooks#123",
            "confirm_password": "SafeBooks#123",
            "privacy_acknowledged": True,
            "privacy_notice_version": PRIVACY_NOTICE_VERSION,
            "privacy_acknowledged_at": "2000-01-01T00:00:00Z",
        }

        before_registration = timezone.now()
        register_response = self.client.post(
            reverse("api_register"),
            data=json.dumps(register_payload),
            content_type="application/json",
        )
        self.assertEqual(register_response.status_code, 201)
        account = BookkeeperAccount.objects.get(username="login_success")
        self.assertFalse(account.client_details_password_required)
        self.assertEqual(account.privacy_notice_version, PRIVACY_NOTICE_VERSION)
        self.assertIsNotNone(account.privacy_acknowledged_at)
        self.assertLessEqual(before_registration, account.privacy_acknowledged_at)
        self.assertLessEqual(account.privacy_acknowledged_at, timezone.now())
        self.assertEqual(register_response.json()["privacy_receipt"], {
            "notice_version": PRIVACY_NOTICE_VERSION,
            "accepted_at": account.privacy_acknowledged_at.isoformat(),
        })
        self.assertNotIn("privacy_receipt", register_response.json()["user"])

        login_response = self.client.post(
            reverse("api_login"),
            data=json.dumps({
                "identifier": "login_success",
                "password": "SafeBooks#123",
            }),
            content_type="application/json",
        )

        self.assertEqual(login_response.status_code, 200)
        payload = login_response.json()
        self.assertTrue(payload.get("ok"))

        session = self.client.session
        self.assertIsNotNone(session.get(SESSION_BOOKKEEPER_ID_KEY))

    def test_registration_requires_explicit_current_notice_acknowledgement(self):
        payload = {
            "full_name": "Privacy Applicant", "email": "privacy-applicant@example.test",
            "username": "privacy_applicant", "password": "SafeBooks#123", "confirm_password": "SafeBooks#123",
        }
        for consent_data in ({}, {"privacy_acknowledged": False, "privacy_notice_version": PRIVACY_NOTICE_VERSION},
                             {"privacy_acknowledged": "false", "privacy_notice_version": PRIVACY_NOTICE_VERSION},
                             {"privacy_acknowledged": 1, "privacy_notice_version": PRIVACY_NOTICE_VERSION},
                             {"privacy_acknowledged": True, "privacy_notice_version": "old-notice"},
                             {"privacy_acknowledged": True}):
            with self.subTest(consent_data=consent_data):
                response = self.client.post(reverse("api_register"), {**payload, **consent_data}, content_type="application/json")
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.json()["ok"])
                self.assertFalse(BookkeeperAccount.objects.filter(username="privacy_applicant").exists())
                self.assertNotIn(SESSION_BOOKKEEPER_ID_KEY, self.client.session)

    def test_login_invalid_credentials_returns_200_payload(self):
        account = BookkeeperAccount.objects.create(
            full_name="Invalid Login User",
            email="invalid-login@example.com",
            username="invalid_login",
            password_hash="pbkdf2_sha256$1000000$Y2mA0abcX8HnY1$hI3Y8J2wN8g7zXkQ9hP2Y6n2Q4S6D8w8rQ7fY3k8m2Q=",
        )
        account.password_hash = account.password_hash  # Keep explicit setup readable.
        account.save(update_fields=["password_hash"])

        response = self.client.post(
            reverse("api_login"),
            data=json.dumps({
                "identifier": "invalid_login",
                "password": "WrongPassword#123",
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload.get("ok"))
        self.assertEqual(payload.get("message"), "Incorrect password. Please try again.")
        self.assertEqual(payload.get("field"), "password")
        self.assertEqual(payload.get("error_code"), "invalid_credentials")

    def test_login_legacy_plaintext_password_hash_is_upgraded(self):
        account = BookkeeperAccount.objects.create(
            full_name="Legacy User",
            email="legacy-user@example.com",
            username="legacy_user",
            password_hash="LegacyPass#123",
        )

        response = self.client.post(
            reverse("api_login"),
            data=json.dumps({
                "identifier": "legacy_user",
                "password": "LegacyPass#123",
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload.get("ok"))

        account.refresh_from_db()
        self.assertNotEqual(account.password_hash, "LegacyPass#123")
        self.assertTrue(check_password("LegacyPass#123", account.password_hash))

    def test_login_unknown_account_points_to_identifier(self):
        response = self.client.post(
            reverse("api_login"),
            data=json.dumps({
                "identifier": "not_existing_user",
                "password": "AnyPassword#123",
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload.get("ok"))
        self.assertEqual(payload.get("message"), "No account found with that email or username.")
        self.assertEqual(payload.get("field"), "identifier")
        self.assertEqual(payload.get("error_code"), "invalid_credentials")

    def test_login_page_preserves_validation_and_password_controls(self):
        response = self.client.get(reverse("login"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "authentication/login.html")
        self.assertContains(response, 'novalidate data-auth-login-form')
        self.assertContains(response, 'id="loginFeedback" role="alert"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, 'autocomplete="username" required')
        self.assertContains(response, 'autocomplete="current-password" required')
        self.assertContains(response, 'data-password-toggle-target="login_password"')
        self.assertContains(response, "Please enter your password.")
        self.assertContains(response, "Please enter your email or username.")
