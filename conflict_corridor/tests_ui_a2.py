"""
WESTPHALIA — Phase UI-A2 Automated Test Suite:
- Global Westphalia branding, editorial wordmark, footer honesty, and zero-FOUC theme bootstrap.
- Responsive navbar role-based visibility (`Human Evaluation` gated by server-side permissions).
- Integrated Django LoginView / LogoutView (`/accounts/login/`, `/accounts/logout/`).
- CSRF enforcement on login and logout.
- `is_staff=False` reviewer authentication and role-aware post-login routing (never auto-sent to `/admin/`).
- Safe post-login `next` redirect validation (blocks external/protocol-relative open redirects).
- Strict Phase A11.1 security preservation (no public registration, no role escalation, spoofed
  `X-Review-Role` / `X-Reviewer-Id` headers ignored across both HTML nav and protected review APIs).
"""
from __future__ import annotations

import json
import re

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase


class WestphaliaUIA2Tests(TestCase):
    def setUp(self):
        self.reviewer_group, _ = Group.objects.get_or_create(name="reviewer")
        self.adjudicator_group, _ = Group.objects.get_or_create(name="adjudicator")

        # Reviewer with is_staff=False (critical UI-A1/UI-A2 requirement)
        self.reviewer_user = User.objects.create_user(
            username="wp_reviewer",
            password="ReviewerPass!2026",
        )
        self.reviewer_user.is_staff = False
        self.reviewer_user.save()
        self.reviewer_user.groups.add(self.reviewer_group)

        # Adjudicator with is_staff=False
        self.adjudicator_user = User.objects.create_user(
            username="wp_adjudicator",
            password="AdjudicatorPass!2026",
        )
        self.adjudicator_user.is_staff = False
        self.adjudicator_user.save()
        self.adjudicator_user.groups.add(self.adjudicator_group)

        # Admin / superuser
        self.admin_user = User.objects.create_superuser(
            username="wp_admin",
            email="admin@westphalia.local",
            password="AdminPass!2026",
        )

        # Ordinary authenticated user (no review privileges)
        self.ordinary_user = User.objects.create_user(
            username="wp_reader",
            password="ReaderPass!2026",
        )

    def test_01_global_westphalia_branding_shell_and_footer_honesty(self):
        for route in ("/", "/explore/", "/conflict-corridor/", "/accounts/login/"):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200, f"Expected 200 for {route}")
            html = resp.content.decode("utf-8")

            # Westphalia brand, tagline, early theme init, and shared CSS/JS assets
            self.assertIn("WESTPHALIA", html)
            self.assertIn("Understand Power. Explain Conflict.", html)
            self.assertIn('/static/css/westphalia-shell.css?v=2', html)
            self.assertIn('/static/js/westphalia-shell.js?v=1', html)
            self.assertIn('class="wp-nav-right"', html)
            self.assertIn('localStorage.getItem("westphalia_theme")', html)
            self.assertIn('name="color-scheme" content="light dark"', html)

            # Desktop + mobile 3-mode appearance selectors and mobile menu toggle
            self.assertIn('data-wp-theme-mode="light"', html)
            self.assertIn('data-wp-theme-mode="dark"', html)
            self.assertIn('data-wp-theme-mode="system"', html)
            self.assertIn('id="wp-menu-toggle"', html)
            self.assertIn('id="wp-mobile-menu"', html)

            # No legacy CureConflict brand strings in rendered HTML
            self.assertNotIn("CureConflict", html, f"Legacy branding leaked on {route}")

            # Footer honesty: no invented privacy/terms/legal links
            self.assertIn('<footer class="wp-footer">', html)
            self.assertNotIn("Privacy Policy", html)
            self.assertNotIn("Terms of Service", html)

    def test_02_explore_preserves_state_dossier_nav_tab_contracts(self):
        resp = self.client.get("/explore/")
        html = resp.content.decode("utf-8")
        self.assertIn('id="nav-tab-globe"', html)
        self.assertIn('data-view="globe"', html)
        self.assertIn('id="nav-tab-dossier"', html)
        self.assertIn('data-view="dossier"', html)
        self.assertIn('data-wp-proxy-target="nav-tab-globe"', html)
        self.assertIn('data-wp-proxy-target="nav-tab-dossier"', html)

    def test_03_human_evaluation_nav_visibility_follows_server_side_roles(self):
        # Anonymous -> no Human Evaluation nav item, even with spoofed headers
        anon_resp = self.client.get(
            "/",
            HTTP_X_REVIEW_ROLE="admin",
            HTTP_X_REVIEWER_ID="spoofed_admin",
        )
        self.assertNotIn('id="wp-nav-human-eval"', anon_resp.content.decode("utf-8"))

        # Ordinary authenticated user -> no Human Evaluation nav item, even with spoofed headers
        self.client.force_login(self.ordinary_user)
        ord_resp = self.client.get(
            "/",
            HTTP_X_REVIEW_ROLE="reviewer",
            HTTP_X_REVIEWER_ID="spoofed_reviewer",
        )
        ord_html = ord_resp.content.decode("utf-8")
        self.assertNotIn('id="wp-nav-human-eval"', ord_html)
        self.assertNotIn("wp-role-badge", ord_html)
        self.client.logout()

        # Authorized reviewer (is_staff=False) -> sees Human Evaluation + role badge
        self.client.force_login(self.reviewer_user)
        rev_html = self.client.get("/").content.decode("utf-8")
        self.assertIn('id="wp-nav-human-eval"', rev_html)
        self.assertIn(">reviewer<", rev_html)
        self.client.logout()

        # Authorized adjudicator -> sees Human Evaluation + role badge
        self.client.force_login(self.adjudicator_user)
        adj_html = self.client.get("/").content.decode("utf-8")
        self.assertIn('id="wp-nav-human-eval"', adj_html)
        self.assertIn(">adjudicator<", adj_html)
        self.client.logout()

    def test_04_non_staff_reviewer_login_routes_to_review_workspace_never_admin(self):
        self.assertFalse(self.reviewer_user.is_staff)
        resp = self.client.post(
            "/accounts/login/",
            {"username": "wp_reviewer", "password": "ReviewerPass!2026"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/conflict-corridor/#review")
        self.assertNotIn("/admin", resp["Location"])

        # Confirm login did not mutate is_staff or groups
        self.reviewer_user.refresh_from_db()
        self.assertFalse(self.reviewer_user.is_staff)
        self.assertEqual(
            list(self.reviewer_user.groups.values_list("name", flat=True)),
            ["reviewer"],
        )

    def test_05_ordinary_user_login_routes_to_explore_and_remains_denied_on_review_apis(self):
        resp = self.client.post(
            "/accounts/login/",
            {"username": "wp_reader", "password": "ReaderPass!2026"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/explore/")

        # Ordinary authenticated user still gets 403 on protected review endpoints
        ann_resp = self.client.post(
            "/api/conflict-corridor/review/annotate/",
            data=json.dumps({"investigation_id": "INV-NONE", "record_type": "CLAIM", "record_id": 1}),
            content_type="application/json",
            HTTP_X_REVIEW_ROLE="reviewer",
            HTTP_X_REVIEWER_ID="spoofed",
        )
        self.assertEqual(ann_resp.status_code, 403)

        adj_resp = self.client.post(
            "/api/conflict-corridor/review/adjudicate/",
            data=json.dumps({"investigation_id": "INV-NONE", "record_type": "CLAIM", "record_id": 1}),
            content_type="application/json",
            HTTP_X_REVIEW_ROLE="adjudicator",
        )
        self.assertEqual(adj_resp.status_code, 403)

        held_out_resp = self.client.get(
            "/api/conflict-corridor/review/queue/?split=HELD_OUT_TEST",
            HTTP_X_REVIEW_ROLE="admin",
        )
        self.assertEqual(held_out_resp.status_code, 403)

    def test_06_safe_post_login_redirect_blocks_open_redirects(self):
        # Safe internal next URL is honored
        ok_resp = self.client.post(
            "/accounts/login/",
            {
                "username": "wp_reviewer",
                "password": "ReviewerPass!2026",
                "next": "/explore/?view=dossier",
            },
        )
        self.assertEqual(ok_resp.status_code, 302)
        self.assertEqual(ok_resp["Location"], "/explore/?view=dossier")
        self.client.logout()

        # External and protocol-relative open redirects are rejected
        for malicious_next in ("https://evil.example/phish", "//evil.example/phish"):
            bad_resp = self.client.post(
                "/accounts/login/",
                {
                    "username": "wp_reviewer",
                    "password": "ReviewerPass!2026",
                    "next": malicious_next,
                },
            )
            self.assertEqual(bad_resp.status_code, 302)
            self.assertEqual(bad_resp["Location"], "/conflict-corridor/#review")
            self.client.logout()

    def test_07_csrf_protection_invalid_credentials_logout_and_no_public_registration(self):
        csrf_client = Client(enforce_csrf_checks=True)

        # Missing CSRF token on login POST -> 403 Forbidden
        no_csrf = csrf_client.post(
            "/accounts/login/",
            {"username": "wp_reviewer", "password": "ReviewerPass!2026"},
        )
        self.assertEqual(no_csrf.status_code, 403)

        # Fetch login page to obtain valid CSRF cookie + hidden token
        get_login = csrf_client.get("/accounts/login/")
        self.assertEqual(get_login.status_code, 200)
        match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', get_login.content.decode("utf-8"))
        self.assertIsNotNone(match)
        token = match.group(1)

        # Invalid password with valid CSRF -> 200 with clear validation alert
        bad_creds = csrf_client.post(
            "/accounts/login/",
            {
                "username": "wp_reviewer",
                "password": "WrongPassword!",
                "csrfmiddlewaretoken": token,
            },
        )
        self.assertEqual(bad_creds.status_code, 200)
        self.assertIn('role="alert"', bad_creds.content.decode("utf-8"))

        # Valid login with CSRF -> 302 to review workspace
        good_login = csrf_client.post(
            "/accounts/login/",
            {
                "username": "wp_reviewer",
                "password": "ReviewerPass!2026",
                "csrfmiddlewaretoken": token,
            },
        )
        self.assertEqual(good_login.status_code, 302)
        self.assertEqual(good_login["Location"], "/conflict-corridor/#review")

        # Logout with valid CSRF -> 302 to "/" and session cleared
        home_page = csrf_client.get("/")
        logout_match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', home_page.content.decode("utf-8"))
        self.assertIsNotNone(logout_match)
        logout_resp = csrf_client.post(
            "/accounts/logout/",
            {"csrfmiddlewaretoken": logout_match.group(1)},
        )
        self.assertEqual(logout_resp.status_code, 302)
        self.assertEqual(logout_resp["Location"], "/")

        # No public registration endpoints exist
        for reg_path in ("/accounts/register/", "/accounts/signup/"):
            self.assertEqual(self.client.get(reg_path).status_code, 404)
