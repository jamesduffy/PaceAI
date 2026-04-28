"""Natural-language date parsing for LLM-emitted due-date hints.

Claude frequently emits ``due_date`` strings that are *hints* — "today",
"tomorrow", "end of week", a weekday name, or a relative phrase — rather
than strict ISO dates. Passing them straight into a ``DateField`` blows
up with a ValidationError.

``parse_due_date_hint`` returns a ``(date | None, leftover_hint)`` tuple so
callers can persist the hint in a free-text field when we couldn't resolve
it to a real date.
"""
from __future__ import annotations

from datetime import date as date_type, timedelta

_EMPTY_TOKENS = {"", "none", "null", "n/a", "na", "tbd", "tbc", "undefined"}

_WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}


def parse_due_date_hint(
    raw: str | None,
    *,
    today: date_type | None = None,
) -> tuple[date_type | None, str]:
    """Parse a due-date hint into a concrete date when possible.

    Returns ``(date, "")`` when the string resolves to a real date, or
    ``(None, hint)`` when it's empty / unparseable — the caller can surface
    the leftover hint somewhere visible (e.g. an ActionItem's notes field)
    so the user still sees what Claude suggested.

    The ``today`` argument is injectable for deterministic tests.
    """
    if raw is None:
        return (None, "")
    text = str(raw).strip()
    if not text:
        return (None, "")
    lowered = text.lower()
    if lowered in _EMPTY_TOKENS:
        return (None, "")

    anchor = today or date_type.today()

    # ISO date wins — the cheapest + most common form Claude emits.
    try:
        return (date_type.fromisoformat(text), "")
    except (ValueError, TypeError):
        pass

    # Relative day words.
    if lowered in ("today", "eod", "end of day"):
        return (anchor, "")
    if lowered in ("tomorrow", "tmrw"):
        return (anchor + timedelta(days=1), "")
    if lowered == "yesterday":
        return (anchor - timedelta(days=1), "")

    # Week-based phrases — "this week" lands on the upcoming Friday (or today
    # if we're already past Friday), "next week" jumps a full week forward.
    if lowered in ("this week", "end of week", "eow"):
        # Monday=0 ... Friday=4. Days until Friday (clamped to ≥0).
        days_to_friday = max(0, 4 - anchor.weekday())
        return (anchor + timedelta(days=days_to_friday), "")
    if lowered == "next week":
        return (anchor + timedelta(days=7), "")
    if lowered in ("end of month", "eom"):
        # Last day of the current month — walk forward to the 28th then probe.
        first_next = (anchor.replace(day=28) + timedelta(days=4)).replace(day=1)
        return (first_next - timedelta(days=1), "")

    # Weekday names — treat as the next occurrence (always in the future; if
    # the user means "last Monday" they should have written a date).
    if lowered in _WEEKDAYS:
        target = _WEEKDAYS[lowered]
        delta = (target - anchor.weekday()) % 7
        if delta == 0:
            delta = 7
        return (anchor + timedelta(days=delta), "")

    # Couldn't parse — return the original hint so the caller can preserve it.
    return (None, text)
