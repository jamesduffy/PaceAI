"""Business logic for the retros app.

The heavy lifting (calling Claude) lives in the task body; everything here
is pure-ish glue — creating pending rows, shaping the Claude input, and
persisting the Claude output back onto the row.
"""
from __future__ import annotations

import logging
from datetime import date as date_type

from django.db import transaction

from .models import Retro

logger = logging.getLogger(__name__)


def _parse_participants(raw: str) -> list[str]:
    """Split a comma/newline-separated participants string into clean names."""
    if not raw:
        return []
    # Accept comma OR newline separators so pasting from a meeting invite
    # works without reformatting.
    parts: list[str] = []
    for chunk in raw.replace("\n", ",").split(","):
        name = chunk.strip()
        if name:
            parts.append(name)
    # Deduplicate while preserving order.
    seen: set[str] = set()
    unique: list[str] = []
    for name in parts:
        if name not in seen:
            seen.add(name)
            unique.append(name)
    return unique


def create_pending_retro(
    *,
    retro_date: date_type,
    kind: str,
    participants: list[str] | str,
    raw_transcript: str = "",
    discussion_notes: str = "",
    title: str = "",
    user=None,
) -> Retro:
    """Create a Retro row in ``pending`` state, ready for the task to pick up.

    ``participants`` accepts either a pre-split list or a raw string from the
    form — it's normalised before saving so downstream code only ever sees a
    list of trimmed names.
    """
    if isinstance(participants, str):
        participants = _parse_participants(participants)
    if kind not in {c[0] for c in Retro.KIND_CHOICES}:
        kind = Retro.KIND_SPRINT

    return Retro.objects.create(
        title=title.strip(),
        kind=kind,
        date=retro_date,
        participants=participants or [],
        raw_transcript=raw_transcript or "",
        discussion_notes=discussion_notes or "",
        user=user,
        status=Retro.STATUS_PENDING,
    )


def build_retro_context(retro: Retro) -> dict:
    """Assemble the dict handed to ``ClaudeClient.analyze_retro``.

    Prefers ``raw_transcript`` when set (it's usually richer); otherwise
    falls back to the manually-typed ``discussion_notes``. The caller's
    prompt expects a single ``transcript_or_notes`` string regardless of
    which source it came from so prompts don't have to branch.
    """
    transcript_or_notes = (retro.raw_transcript or retro.discussion_notes or "").strip()
    return {
        "kind": retro.kind,
        "date": retro.date.isoformat() if retro.date else "",
        "title": retro.title,
        "participants": list(retro.participants or []),
        "transcript_or_notes": transcript_or_notes,
        # Sprint context is optional for now — future work will wire Jira
        # sprint progress / velocity here for richer sprint retros.
        "sprint_context": {},
    }


def persist_retro_analysis(retro: Retro, result: dict | None) -> Retro:
    """Write the parsed Claude result onto the Retro row and save.

    We accept ``None`` / empty dict defensively so a partial failure at the
    parsing layer leaves the row in a consistent state (``track_status`` will
    still mark it failed and set ``error_message`` upstream).
    """
    result = result or {}

    def _listify(value) -> list:
        return list(value) if isinstance(value, list) else []

    retro.went_well = _listify(result.get("went_well"))
    retro.didnt_go_well = _listify(result.get("didnt_go_well"))
    retro.themes = _listify(result.get("themes"))
    retro.action_items_payload = _listify(result.get("action_items"))
    retro.summary_markdown = (result.get("summary_markdown") or "").strip()

    with transaction.atomic():
        retro.save(
            update_fields=[
                "went_well",
                "didnt_go_well",
                "themes",
                "action_items_payload",
                "summary_markdown",
                "updated_at",
            ]
        )
    return retro


def retro_to_action_items(retro: Retro):
    """Convert ``action_items_payload`` entries into persistent ``ActionItem`` rows.

    Returns the list of created items (empty if none). Each payload entry is
    expected to have keys: ``action``, ``owner``, ``due_date_hint``. We store
    the hint in the ``notes`` field because retros don't always produce
    parseable ISO dates — leaving the raw hint gives the user context to fix
    it manually on the Action Items page.

    We link the source via ``source_retro_id`` stored in notes as a tag (the
    ActionItem model doesn't currently have a retro FK; adding one is a
    broader migration that would bleed out of this app's scope).
    """
    from meetings.models import ActionItem

    created = []
    for entry in retro.action_items_payload or []:
        if not isinstance(entry, dict):
            continue
        action = (entry.get("action") or "").strip()
        if not action:
            continue
        owner = (entry.get("owner") or "").strip()
        hint = (entry.get("due_date_hint") or "").strip()
        notes = f"From retro {retro.pk} ({retro.date})."
        if hint:
            notes = f"{notes} Due hint: {hint}"
        try:
            item = ActionItem.objects.create(
                action=action[:500],
                owner=owner[:200],
                status="open",
                notes=notes[:1000],
            )
            created.append(item)
        except Exception:
            # Don't let a bad payload entry kill the whole sync.
            logger.exception("Failed to create ActionItem from retro %s payload entry", retro.pk)
    return created
