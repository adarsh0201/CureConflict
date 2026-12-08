"""
Westphalia global template context processors (UI-A2).

Strictly derives authorization badges and navigation visibility from server-side
Django authentication via `_resolve_review_identity(request)`.
Never trusts client headers and never creates users or groups automatically.
"""
from __future__ import annotations

from conflict_corridor.investigation_views import _resolve_review_identity


def westphalia_nav_context(request) -> dict:
    role, _username = _resolve_review_identity(request)
    can_review = role in {"admin", "adjudicator", "reviewer"}
    return {
        "wp_can_access_human_review": can_review,
        "wp_review_role": role or "",
    }
