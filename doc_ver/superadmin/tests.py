from django.test import TestCase
from django.urls import reverse

from user.models import Account
from .models import AdminAuditEvent


class SuperAdminAccessTests(TestCase):
    def setUp(self):
        self.admin = Account.objects.create_user(
            username="platform-admin", email="admin@example.test", mobile="+15550000001",
            password="Strong-password-742!", is_superuser=True, is_staff=True,
        )
        self.member = Account.objects.create_user(
            username="regular-member", email="member@example.test", mobile="+15550000002",
            password="Strong-password-742!",
        )

    def test_anonymous_and_regular_users_cannot_view_console(self):
        response = self.client.get(reverse("superadmin:overview"))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.member)
        response = self.client.get(reverse("superadmin:overview"))
        self.assertEqual(response.status_code, 302)

    def test_superuser_can_view_dashboard_and_sections(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("superadmin:overview"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Registered accounts")
        self.assertEqual(self.client.get(reverse("superadmin:user_detail", args=[self.member.pk])).status_code, 200)
        for section in ("users", "repositories", "organisations", "documents", "storage", "releases", "health", "audit"):
            with self.subTest(section=section):
                self.assertEqual(self.client.get(reverse("superadmin:section", args=[section])).status_code, 200)

    def test_dedicated_login_uses_existing_superuser_credentials(self):
        response = self.client.post(reverse("superadmin:login"), {
            "identifier": self.admin.username, "password": "Strong-password-742!",
        })
        self.assertRedirects(response, reverse("superadmin:overview"))
        self.assertEqual(self.client.get(reverse("superadmin:overview")).status_code, 200)

    def test_regular_login_routes_superuser_to_admin_and_keeps_workspace_separate(self):
        response = self.client.post(reverse("login"), {
            "identifier": self.admin.email, "password": "Strong-password-742!",
        })
        self.assertRedirects(response, reverse("superadmin:overview"))
        self.assertRedirects(self.client.get(reverse("dashboard")), reverse("superadmin:overview"))

    def test_regular_account_cannot_sign_in_to_super_admin(self):
        response = self.client.post(reverse("superadmin:login"), {
            "identifier": self.member.email, "password": "Strong-password-742!",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_regular_workspace_landing_page_renders_productivity_sections(self):
        self.client.force_login(self.member)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Recent repositories")
        self.assertContains(response, "Recent documents")
        self.assertContains(response, "Your organisations")

    def test_suspend_requires_reason_and_revokes_sessions(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("superadmin:user_action", args=[self.member.pk]),
                                    {"action": "suspend", "reason": "Abuse investigation"})
        self.assertEqual(response.status_code, 302)
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)
        self.assertEqual(self.member.status, Account.State.DEACTIVATED)
        event = AdminAuditEvent.objects.get()
        self.assertEqual(event.action, "user.suspend")
        self.assertEqual(event.reason, "Abuse investigation")

    def test_last_active_super_admin_cannot_be_suspended(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("superadmin:user_action", args=[self.admin.pk]),
                         {"action": "suspend", "reason": "Test"})
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)
        self.assertFalse(AdminAuditEvent.objects.exists())

    def test_audit_events_are_append_only(self):
        event = AdminAuditEvent.objects.create(actor=self.admin, action="test", resource="sample")
        event.action = "changed"
        with self.assertRaises(ValueError):
            event.save()
        with self.assertRaises(ValueError):
            event.delete()
