import logging
from uuid import uuid4

from core.claude_client import MEETING_NOTES_SYSTEM_PROMPT, get_claude_client
from core.utils import unique_slug

from .models import ActionItem, Meeting

logger = logging.getLogger(__name__)


def _unique_slug(base: str, ignore_pk: int | None = None) -> str:
    return unique_slug(Meeting, base, ignore_pk=ignore_pk)


def create_pending_meeting(
    transcript: str,
    meeting_date: str,
    title: str = "",
    kind: str = Meeting.KIND_GENERAL,
) -> Meeting:
    """Create a pending Meeting stub to hand off to the background task.

    ``kind`` is a lightweight tag (``Meeting.KIND_GENERAL`` / ``KIND_ONEONONE``)
    that lets the transcripts pipeline classify a subject as a 1:1 without a
    separate app. It survives onto the final Meeting row since
    ``process_transcript`` operates on the same instance.
    """
    provisional_title = title or "Processing..."
    stub_slug = f"pending-{uuid4().hex[:10]}"
    return Meeting.objects.create(
        date=meeting_date,
        title=provisional_title,
        kind=kind,
        slug=stub_slug,
        raw_transcript=transcript,
        source_type="paste",
        status=Meeting.STATUS_PENDING,
    )


def _render_notes_markdown(data: dict, meeting_date: str) -> str:
    """Render structured meeting data into readable markdown."""
    lines = []
    title = data.get("title", "Untitled Meeting")
    attendees = data.get("attendees", [])

    lines.append(f"# {title}")
    lines.append("")
    lines.append(f"**Date:** {meeting_date}")
    lines.append(f"**Attendees:** {', '.join(attendees)}")
    lines.append("")

    # Discussion points
    discussion_points = data.get("discussion_points", [])
    if discussion_points:
        lines.append("## Key Discussion Points")
        lines.append("")
        for point in discussion_points:
            topic = point.get("topic", "")
            summary = point.get("summary", "")
            lines.append(f"### {topic}")
            lines.append(f"- {summary}")
            lines.append("")

    # Decisions
    decisions = data.get("decisions", [])
    if decisions:
        lines.append("## Decisions Made")
        lines.append("")
        for d in decisions:
            lines.append(f"- {d}")
        lines.append("")

    # Action items
    action_items = data.get("action_items", [])
    if action_items:
        lines.append("## Action Items")
        lines.append("")
        lines.append("| Action | Owner | Due Date | Notes |")
        lines.append("|--------|-------|----------|-------|")
        for item in action_items:
            action = item.get("action", "")
            owner = item.get("owner", "TBD")
            due = item.get("due_date") or "TBD"
            notes = item.get("notes", "")
            lines.append(f"| {action} | {owner} | {due} | {notes} |")
        lines.append("")

    # Jira candidates
    jira_candidates = data.get("jira_candidates", [])
    if jira_candidates:
        lines.append("## Jira Candidates")
        lines.append("")
        for c in jira_candidates:
            desc = c.get("description", "")
            stype = c.get("suggested_type", "story")
            owner = c.get("potential_owner", "")
            lines.append(
                f"- [ ] {desc} — *suggested type: {stype}, potential owner: {owner}*"
            )
        lines.append("")

    # Next steps
    next_steps = data.get("next_steps", [])
    if next_steps:
        lines.append("## Next Steps")
        lines.append("")
        for s in next_steps:
            lines.append(f"- {s}")
        lines.append("")

    # Parking lot
    parking_lot = data.get("parking_lot", [])
    if parking_lot:
        lines.append("## Parking Lot")
        lines.append("")
        for p in parking_lot:
            lines.append(f"- {p}")
        lines.append("")

    return "\n".join(lines)


def process_transcript(
    transcript: str,
    meeting_date: str,
    title: str = "",
    meeting: Meeting | None = None,
    kind: str = Meeting.KIND_GENERAL,
) -> Meeting:
    """Process a meeting transcript through Claude.

    If `meeting` is provided, update that row in place (expected when a task
    has already created the pending stub). Otherwise create a new Meeting.
    ``kind`` is only applied when creating a new row — if ``meeting`` was
    passed in, it already carries whatever kind the caller set on the stub
    (typically via ``create_pending_meeting``).
    Returns the Meeting object.
    """
    client = get_claude_client()
    data = client.process_meeting_transcript(transcript, meeting_date)

    meeting_title = title or data.get("title", "Untitled Meeting")
    notes_md = _render_notes_markdown(data, meeting_date)

    if meeting is None:
        meeting = Meeting(
            date=meeting_date,
            raw_transcript=transcript,
            source_type="paste",
            kind=kind,
        )

    meeting.title = meeting_title
    meeting.slug = _unique_slug(f"{meeting_date}-{meeting_title}", ignore_pk=meeting.pk)
    meeting.attendees = data.get("attendees", [])
    meeting.notes_markdown = notes_md
    meeting.decisions = data.get("decisions", [])
    meeting.jira_candidates = data.get("jira_candidates", [])
    meeting.save()

    # Clear any stub ActionItems from a previous pending state
    meeting.action_items.all().delete()

    for item in data.get("action_items", []):
        due = _parse_due_date(item.get("due_date"))
        ActionItem.objects.create(
            action=item.get("action", ""),
            owner=item.get("owner", ""),
            due_date=due,
            source_meeting=meeting,
            status="open",
            notes=item.get("notes", ""),
        )

    return meeting


def _parse_due_date(value):
    """Normalize the various 'due date' forms Claude might emit.

    Delegates to ``core.date_utils.parse_due_date_hint`` which handles ISO
    dates, "today"/"tomorrow"/weekday names, "end of week", etc. Returns
    only the date — callers that want the leftover hint should call the
    shared helper directly.
    """
    from core.date_utils import parse_due_date_hint
    due, _hint = parse_due_date_hint(value)
    return due


def reprocess_meeting(meeting: Meeting) -> Meeting:
    """Reprocess a meeting transcript through Claude, using previous notes as context.

    Updates the existing meeting in place — replaces notes, decisions, jira_candidates,
    and creates new action items (old ones are preserved but not duplicated).
    """
    if not meeting.raw_transcript:
        raise ValueError("No transcript to reprocess")

    client = get_claude_client()

    # Build enhanced prompt with previous context
    user_message = (
        f"Meeting date: {meeting.date}\n\n"
        f"## Previous Notes (from last processing)\n"
        f"The following notes were extracted from this transcript previously. "
        f"Use them as context — improve on them, catch anything that was missed, "
        f"and refine the action items. Don't just copy them; re-analyze the transcript fresh "
        f"but consider what was found before:\n\n"
        f"{meeting.notes_markdown}\n\n"
        f"## Transcript\n{meeting.raw_transcript}"
    )

    response = client._call(
        MEETING_NOTES_SYSTEM_PROMPT, user_message, client.sonnet_model,
        feature="meeting_reprocess",
    )
    data = client._parse_json_response(
        response,
        required_keys=["title", "action_items", "decisions", "jira_candidates"],
    )

    # Update meeting fields
    meeting.title = data.get("title", meeting.title)
    meeting.attendees = data.get("attendees", meeting.attendees)
    meeting.notes_markdown = _render_notes_markdown(data, str(meeting.date))
    meeting.decisions = data.get("decisions", [])
    meeting.jira_candidates = data.get("jira_candidates", [])
    meeting.save()

    # Create NEW action items (don't touch existing ones)
    existing_actions = set(
        meeting.action_items.values_list("action", flat=True)
    )
    for item in data.get("action_items", []):
        action_text = item.get("action", "")
        if action_text and action_text not in existing_actions:
            ActionItem.objects.create(
                action=action_text,
                owner=item.get("owner", ""),
                due_date=_parse_due_date(item.get("due_date")),
                source_meeting=meeting,
                status="open",
                notes=item.get("notes", ""),
            )

    return meeting
