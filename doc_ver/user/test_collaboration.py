from datetime import timedelta
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, Client, override_settings
from django.utils import timezone
from . import collaboration as service, permissions, repositories
from .models import (Account, OrganizationMembership, Collaborator, TeamRepositoryPermission,
    BranchProtectionRule, MergeRequest, MergeApproval, RepositoryGraph, RepositoryInvitation)
from .tests import document


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class CollaborationTests(TestCase):
    def setUp(self):
        self.owner = Account.objects.create_user("owner", "owner@example.test", "password", mobile="+919111111111")
        self.member = Account.objects.create_user("member", "member@example.test", "password", mobile="+919111111112")
        self.other = Account.objects.create_user("other", "other@example.test", "password", mobile="+919111111113")
        self.org = service.save_organization(self.owner, dict(name="Docs", slug="docs", email="docs@example.test"))
        self.repo = repositories.save_repository(self.owner, dict(name="Reports", organization=self.org, description="", public=False))
        self.client.force_login(self.owner)

    def join(self, account=None, role="member"):
        return OrganizationMembership.objects.create(organization=self.org, account=account or self.member, role=role)

    def test_collaboration_page_has_grouped_organization_form_and_keeps_validation_input(self):
        response = self.client.get("/dashboard/collaboration/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Organisation identity")
        self.assertContains(response, "Contact details")
        self.assertContains(response, "Default access")
        response = self.client.post("/dashboard/collaboration/", {
            "action": "organization.save", "name": "My organisation", "slug": "owner",
            "email": "team@example.test", "website": "", "description": "A team space",
            "visibility": "private", "default_permission": "", "members_can_create": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "My organisation")
        self.assertContains(response, "Choose an organization slug distinct from all usernames.")

    def test_creation_and_private_default(self):
        self.assertEqual(permissions.organization_role(self.owner, self.org), "owner")
        self.join()
        self.assertEqual(permissions.effective_role(self.member, self.repo), "")
        self.assertFalse(repositories.visible(self.member).filter(pk=self.repo.pk).exists())
        self.assertEqual(self.owner.repositories.count(), 0)
        with self.assertRaises(ValidationError):
            service.save_organization(self.owner, dict(name="Conflict", slug="member", email="x@example.test"))

    def test_repository_archive_is_admin_only_and_read_only_until_restored(self):
        url = f"/repositories/{self.repo.pk}/archive-state/"
        response = self.client.post(url, {"archived": "1"})
        self.assertEqual(response.status_code, 302)
        self.repo.refresh_from_db()
        self.assertEqual(self.repo.status, "ARCHIVED")
        self.assertEqual(self.client.get(f"/repositories/{self.repo.pk}/").status_code, 200)
        with self.assertRaises(PermissionDenied):
            repositories.access(self.owner, self.repo.pk, "write")
        self.client.force_login(self.member)
        self.assertFalse(permissions.visible(self.member).filter(pk=self.repo.pk).exists())
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(url, {"archived": "0"}).status_code, 302)
        self.repo.refresh_from_db()
        self.assertEqual(self.repo.status, "ACTIVE")

    def test_invitation_identity_expiration_single_use_and_decline(self):
        invitation = service.invite(self.owner, "organization", self.org.pk, self.member.email, "member")
        self.assertEqual(permissions.organization_role(self.member, self.org), "")
        from django.http import Http404
        with self.assertRaises(Http404):
            service.invitation_action(self.other, "organization", invitation.token, "accept")
        service.invitation_action(self.member, "organization", invitation.token, "accept")
        with self.assertRaises(repositories.Conflict):
            service.invitation_action(self.member, "organization", invitation.token, "accept")
        invitation = service.invite(self.owner, "repository", self.repo.pk, self.other.email, "write")
        service.invitation_action(self.other, "repository", invitation.token, "decline")
        self.assertEqual(permissions.effective_role(self.other, self.repo), "")
        invitation = service.invite(self.owner, "repository", self.repo.pk, self.other.email, "write")
        invitation.expires = timezone.now() - timedelta(seconds=1)
        invitation.save()
        self.assertEqual(service.invitation_action(self.other, "repository", invitation.token, "accept").status, "expired")
        self.assertEqual(permissions.effective_role(self.other, self.repo), "")

    def test_team_and_direct_highest_role_and_revocation(self):
        self.join()
        team = service.save_team(self.owner, self.org.pk, dict(name="Writers", slug="writers"))
        service.team_member(self.owner, team.pk, self.member.pk)
        service.team_access(self.owner, self.repo.pk, team.pk, "read")
        invitation = service.invite(self.owner, "repository", self.repo.pk, self.member.username, "write")
        self.assertEqual(permissions.effective_role(self.member, self.repo), "read")
        service.invitation_action(self.member, "repository", invitation.token, "accept")
        service.team_member(self.owner, team.pk, self.member.pk, remove=True)
        self.assertEqual(permissions.effective_role(self.member, self.repo), "write")
        service.collaborator(self.owner, self.repo.pk, self.member.pk)
        self.assertFalse(repositories.visible(self.member).filter(pk=self.repo.pk).exists())

    def test_sole_owner_and_admin_escalation(self):
        self.join(role="admin")
        with self.assertRaises(ValidationError):
            service.change_member(self.owner, self.org.pk, self.owner.pk)
        with self.assertRaises(PermissionDenied):
            service.change_member(self.member, self.org.pk, self.owner.pk, "member")
        with self.assertRaises(PermissionDenied):
            service.invite(self.member, "organization", self.org.pk, self.other.email, "owner")
        service.transfer_organization(self.owner, self.org.pk, self.member.pk)
        self.assertEqual(permissions.organization_role(self.member, self.org), "owner")

    def test_internal_and_outside_isolation(self):
        self.join(role="outside")
        self.repo.visibility = "internal"
        self.repo.save()
        self.assertEqual(permissions.effective_role(self.member, self.repo), "")
        self.org.default_permission = "write"
        self.org.save()
        self.assertEqual(permissions.effective_role(self.member, self.repo), "")
        service.change_member(self.owner, self.org.pk, self.member.pk, "member")
        self.repo.refresh_from_db()
        self.assertEqual(permissions.effective_role(self.member, self.repo), "write")

    def test_cross_organization_team_is_rejected(self):
        other = service.save_organization(self.other, dict(name="Other", slug="other-org", email="otherorg@example.test"))
        team = service.save_team(self.other, other.pk, dict(name="Other", slug="other"))
        from django.http import Http404
        with self.assertRaises(Http404):
            service.team_access(self.owner, self.repo.pk, team.pk, "admin")

    def test_branch_rules_all_write_paths(self):
        BranchProtectionRule.objects.create(repository=self.repo, pattern="main")
        with self.assertRaises(PermissionDenied):
            repositories.commit(self.owner, self.repo.pk, "report.docx", document("Draft"), "draft")
        with self.assertRaises(PermissionDenied):
            permissions.check_branch(self.owner, self.repo, "main", "delete")
        self.join(role="admin")
        review = MergeRequest.objects.create(repository=self.repo, author=self.owner, source="draft", target="main", source_head="a", target_head="b")
        with self.assertRaises(PermissionDenied):
            permissions.check_branch(self.owner, self.repo, "main", "merge", review)
        MergeApproval.objects.create(request=review, account=self.member, source_head="a", target_head="b")
        permissions.check_branch(self.owner, self.repo, "main", "merge", review)
        service.change_member(self.owner, self.org.pk, self.member.pk)
        with self.assertRaises(PermissionDenied):
            permissions.check_branch(self.owner, self.repo, "main", "merge", review)

    def test_transfer_preserves_graph_and_versions_and_needs_acceptance(self):
        version = repositories.commit(self.owner, self.repo.pk, "report.docx", document("Draft"), "draft")
        graph = RepositoryGraph.objects.create(repository=self.repo, nodes={}, refs={})
        invitation = service.request_transfer(self.owner, self.repo.pk, self.member.username)
        self.repo.refresh_from_db()
        self.assertEqual(self.repo.organization_id, self.org.pk)
        service.invitation_action(self.member, "transfer", invitation.token, "accept")
        self.repo.refresh_from_db()
        self.assertEqual(self.repo.owner_id, self.member.pk)
        self.assertIsNone(self.repo.organization_id)
        self.assertEqual(repositories.repo_versions(self.repo).get().pk, version.pk)
        self.assertEqual(self.repo.repositorygraph.pk, graph.pk)

    def test_quotas(self):
        self.org.repository_limit = 1
        self.org.save()
        with self.assertRaises(ValidationError):
            repositories.save_repository(self.owner, dict(name="Second", organization=self.org))
        self.org.storage_limit = 1
        self.org.save()
        with self.assertRaises(ValidationError):
            repositories.commit(self.owner, self.repo.pk, "report.docx", document("Draft"), "draft")

    def test_api_auth_private_discovery_csrf_and_dashboard(self):
        for url in ("/dashboard/collaboration/", f"/organizations/{self.org.pk}/", f"/repositories/{self.repo.pk}/collaboration/", f"/repositories/{self.repo.pk}/settings/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get(f"/docs/Reports/").status_code, 200)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.owner)
        self.assertEqual(csrf.post("/api/collaboration/", {"action": "notification.read", "notification": 1}).status_code, 403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(f"/api/organizations/{self.org.pk}/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/repositories/{self.repo.pk}/access/").status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get("/api/collaboration/").status_code, 401)

    def test_desktop_revocation(self):
        from unittest.mock import patch
        Collaborator.objects.create(repository=self.repo, account=self.member, role="read")
        with patch("user.graph.bearer", return_value=self.member):
            self.assertEqual(self.client.get(f"/api/repositories/{self.repo.pk}/graph/").status_code, 200)
            service.collaborator(self.owner, self.repo.pk, self.member.pk)
            self.assertEqual(self.client.get(f"/api/repositories/{self.repo.pk}/graph/").status_code, 404)

    def test_namespace_collision_and_sole_owner_deactivation(self):
        from .accounts import suspend
        with self.assertRaises(ValidationError):
            Account.objects.create_user("DOCS", "collision@example.test", "password", mobile="+919111111114")
        self.member.username = "docs"
        with self.assertRaises(ValidationError):
            self.member.save()
        self.member.refresh_from_db()
        self.assertEqual(self.member.username, "member")
        with self.assertRaises(ValidationError):
            suspend(self.owner, False)

    def test_removed_inviter_cannot_grant_late_access(self):
        self.join(role="admin")
        invitation = service.invite(self.member, "repository", self.repo.pk, self.other.email, "admin")
        service.change_member(self.owner, self.org.pk, self.member.pk)
        with self.assertRaises(PermissionDenied):
            service.invitation_action(self.other, "repository", invitation.token, "accept")
        self.assertEqual(permissions.effective_role(self.other, self.repo), "")

    def test_maintainer_cannot_change_visibility_or_access(self):
        Collaborator.objects.create(repository=self.repo, account=self.member, role="maintain")
        repositories.save_repository(self.member, dict(name="Updated", description="updated", visibility="private"), self.repo.pk)
        with self.assertRaises(PermissionDenied):
            repositories.save_repository(self.member, dict(name="Updated", description="", visibility="public"), self.repo.pk)
        with self.assertRaises(PermissionDenied):
            service.invite(self.member, "repository", self.repo.pk, self.other.email, "read")

    def test_resend_rotates_token_cancel_and_member_quota(self):
        invitation = service.invite(self.owner, "organization", self.org.pk, self.member.email, "member")
        token = invitation.token
        renewed = service.invitation_action(self.owner, "organization", token, "resend")
        self.assertNotEqual(token, renewed.token)
        from django.http import Http404
        with self.assertRaises(Http404):
            service.invitation_action(self.member, "organization", token, "accept")
        self.org.member_limit = 1
        self.org.save()
        with self.assertRaises(ValidationError):
            service.invitation_action(self.member, "organization", renewed.token, "accept")
        service.invitation_action(self.owner, "organization", renewed.token, "cancel")
        with self.assertRaises(repositories.Conflict):
            service.invitation_action(self.member, "organization", renewed.token, "accept")

    def test_transfer_conflict_leaves_original_owner(self):
        repositories.save_repository(self.member, dict(name=self.repo.name))
        invitation = service.request_transfer(self.owner, self.repo.pk, self.member.username)
        with self.assertRaises(repositories.Conflict):
            service.invitation_action(self.member, "transfer", invitation.token, "accept")
        self.repo.refresh_from_db()
        self.assertEqual(self.repo.organization_id, self.org.pk)


    def test_organization_sections_and_outside_member_leave(self):
        for section in ("overview", "repositories", "members", "teams", "invitations", "activity", "settings"):
            self.assertEqual(self.client.get(f"/organizations/{self.org.pk}/{section}/").status_code, 200)
        self.join(role="outside")
        service.change_member(self.member, self.org.pk, self.member.pk)
        self.assertEqual(permissions.organization_role(self.member, self.org), "")
