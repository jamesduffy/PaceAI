"""Centralized Jira custom-field IDs.

Different Jira instances expose different numeric IDs for conceptually
identical fields (story points, AC, epic link, service). Instead of
scattering hardcoded `customfield_*` strings across views and services,
callers read them from a single `FieldMap` driven by Django settings.

Adding a new custom field:
1. Add an `os.getenv` read in `config/settings/base.py`.
2. Add a slot here in `FieldMap` with the same default.
3. Use `field_map().<slot>` everywhere instead of the literal string.
"""
from dataclasses import dataclass

from django.conf import settings


@dataclass(frozen=True)
class FieldMap:
    """Jira custom-field IDs resolved from Django settings.

    Note: `story_points_alternate` / `story_points_common` exist because we
    fall back through a few common IDs when reading — the instance ID varies.
    On WRITE we always use `story_points` (the canonical one for this tenant).
    """
    story_points: str          # primary ID — used on write
    story_points_common: str   # public fallback — read-only
    story_points_alt: str      # secondary fallback — read-only
    acceptance_criteria: str
    epic_link: str
    service: str

    def search_fields(self) -> list[str]:
        """IDs to ask Jira for when doing a search — include read fallbacks."""
        return [
            self.story_points,
            self.story_points_common,
            self.story_points_alt,
            self.acceptance_criteria,
            self.epic_link,
            self.service,
        ]


def field_map() -> FieldMap:
    """Build a FieldMap from current Django settings. Cheap enough to call
    per-request — intentionally not cached so @override_settings in tests
    and live config reloads both work without explicit cache busting."""
    return FieldMap(
        story_points=settings.JIRA_STORY_POINTS_FIELD_ID or "customfield_11083",
        story_points_common=getattr(
            settings, "JIRA_STORY_POINTS_COMMON_FIELD_ID", "customfield_10016",
        ),
        story_points_alt=getattr(
            settings, "JIRA_STORY_POINTS_ALT_FIELD_ID", "customfield_10028",
        ),
        acceptance_criteria=settings.JIRA_AC_FIELD_ID or "customfield_13061",
        epic_link=getattr(settings, "JIRA_EPIC_LINK_FIELD_ID", "customfield_10014"),
        service=settings.JIRA_SERVICE_FIELD_ID or "customfield_11905",
    )
