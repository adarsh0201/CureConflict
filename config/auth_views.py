"""
Westphalia integrated Django authentication views (UI-A2).

Uses Django's built-in `LoginView` and `LogoutView` with:
- CSRF protection and standard session authentication.
- Django's built-in safe redirect validation (`url_has_allowed_host_and_scheme`)
  for explicit `?next=...` destinations.
- Server-side role-aware default post-login routing:
  * Authorized reviewers, adjudicators, and admins -> `/conflict-corridor/#review`
    (never auto-routed to `/admin/` simply for having a reviewer account, and
    `is_staff=False` reviewers authenticate cleanly).
  * Ordinary authenticated users (no review privileges) -> `/explore/`.
"""
from __future__ import annotations

from django.contrib.auth.views import LoginView, LogoutView

from conflict_corridor.investigation_views import _resolve_review_identity


class WestphaliaLoginView(LoginView):
    template_name = "registration/login.html"
    redirect_authenticated_user = True

    def get_default_redirect_url(self) -> str:
        role, _username = _resolve_review_identity(self.request)
        if role in {"admin", "adjudicator", "reviewer"}:
            return "/conflict-corridor/#review"
        return "/explore/"


class WestphaliaLogoutView(LogoutView):
    next_page = "/"
