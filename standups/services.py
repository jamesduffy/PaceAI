import asyncio
import logging
import re
from uuid import uuid4

from core.claude_client import get_claude_client
from core.jira_client import get_jira_client
from core.utils import unique_slug

from .models import Standup, StandupUpdate

logger = logging.getLogger(__name__)


def _unique_slug(base: str, ignore_pk: int | None = None) -> str:
    return unique_slug(Standup, base or "standup", ignore_pk=ignore_pk)


def create_pending_standup(transcript: str, standup_date: str) -> Standup:
    """Create a pending Standup stub for the background task to fill in."""
    return Standup.objects.create(
        date=standup_date,
        slug=f"pending-{uuid4().hex[:10]}",
        raw_transcript=transcript,
        status=Standup.STATUS_PENDING,
    )


def _render_standup_markdown(data: dict, standup_date: str) -> str:
    """Render structured standup data into readable markdown."""
    lines = []
    lines.append(f"# Standup — {standup_date}")
    lines.append("")
    attendees = data.get("attendees", [])
    lines.append(f"**Attendees:** {', '.join(attendees)}")
    lines.append("")

    updates = data.get("updates", [])
    if updates:
        lines.append("## Team Updates")
        lines.append("")
        for u in updates:
            lines.append(f"### {u.get('person_name', 'Unknown')}")
            if u.get("done"):
                lines.append(f"- **Done:** {u['done']}")
            if u.get("today"):
                lines.append(f"- **Today:** {u['today']}")
            blockers = u.get("blockers", "")
            lines.append(f"- **Blockers:** {blockers or 'None'}")
            tickets = u.get("ticket_keys", [])
            if tickets:
                lines.append(f"- **Tickets:** {', '.join(tickets)}")
            lines.append("")

    blockers = data.get("blockers", [])
    if blockers:
        lines.append("## Blockers & Risks")
        lines.append("")
        for b in blockers:
            desc = b.get("description", "")
            owner = b.get("owner", "")
            ticket = b.get("ticket_key", "")
            parts = [desc]
            if owner:
                parts.append(f"*Owner: {owner}*")
            if ticket:
                parts.append(f"*Ticket: {ticket}*")
            lines.append(f"- {' — '.join(parts)}")
        lines.append("")

    callouts = data.get("key_callouts", [])
    if callouts:
        lines.append("## Key Callouts")
        lines.append("")
        for c in callouts:
            lines.append(f"- {c}")
        lines.append("")

    return "\n".join(lines)


def process_standup(
    transcript: str, standup_date: str, standup: Standup | None = None
) -> Standup:
    """Process a standup transcript through Claude.

    If `standup` is provided, update it in place (the task will have created
    the pending stub). Otherwise create a new Standup.
    """
    client = get_claude_client()
    data = client.process_standup_transcript(transcript, standup_date)

    notes_md = _render_standup_markdown(data, standup_date)

    if standup is None:
        standup = Standup(date=standup_date, raw_transcript=transcript)

    standup.slug = _unique_slug(f"{standup_date}-standup", ignore_pk=standup.pk)
    standup.attendees = data.get("attendees", [])
    standup.notes_markdown = notes_md
    standup.blockers = data.get("blockers", [])
    standup.save()

    # Clear any stub updates from a previous pending state
    standup.updates.all().delete()

    for u in data.get("updates", []):
        StandupUpdate.objects.create(
            standup=standup,
            person_name=u.get("person_name", ""),
            done=u.get("done", ""),
            today=u.get("today", ""),
            blockers=u.get("blockers", ""),
            ticket_keys=u.get("ticket_keys", []),
            jira_comment_status="pending",
        )

    for comment in data.get("proposed_jira_comments", []):
        person = comment.get("source_person", "")
        update = standup.updates.filter(person_name__icontains=person).first()
        if update:
            update.proposed_comment = (
                f"**Standup Update — {standup_date}**\n\n"
                f"{person}: {comment.get('comment', '')}"
            )
            update.jira_comment_status = "proposed"
            update.save()

    return standup


_TICKET_KEY_RE = re.compile(r'^[A-Z]+-\d+$')


def build_standup_detail_context(standup: Standup) -> dict:
    """Compute the full detail context (including Jira enrichment when the
    standup is terminal). Pending standups get an empty context — the loader
    partial doesn't need the data yet.

    Pulled out of views.py so the detail page stays thin. The Jira fetch is
    best-effort; if it fails the template still renders with the ticket
    keys but no statuses / assignees.
    """
    if not standup.is_terminal:
        return {"standup": standup, "updates": [], "proposed_comments": [], "team_data": []}

    updates = standup.updates.all()
    proposed_comments = updates.filter(jira_comment_status="proposed")

    all_keys = set()
    for u in updates:
        if isinstance(u.ticket_keys, list):
            all_keys.update(u.ticket_keys)

    valid_keys = [k for k in all_keys if k and _TICKET_KEY_RE.match(k)]

    issue_lookup = {}
    if valid_keys:
        try:
            jira = get_jira_client()

            async def _fetch_issue_data():
                jql = f"key in ({','.join(valid_keys)})"
                return await jira.search_jql(jql, max_results=len(valid_keys))

            raw_issues = asyncio.run(_fetch_issue_data())
            for raw in raw_issues:
                data = jira.extract_issue_data(raw)
                issue_lookup[data["issue_key"]] = data
        except Exception:
            logger.debug("Could not fetch Jira data for standup detail, falling back")

    team_updates = {}
    for u in updates:
        if u.person_name not in team_updates:
            team_updates[u.person_name] = []
        for key in (u.ticket_keys or []):
            issue_data = issue_lookup.get(key)
            team_updates[u.person_name].append({
                "issue_key": key,
                "comment": u.proposed_comment,
                "status": u.jira_comment_status,
                "issue": issue_data,
            })

    team_data = [{"name": p, "stories": team_updates[p]} for p in sorted(team_updates)]

    return {
        "standup": standup,
        "updates": updates,
        "proposed_comments": proposed_comments,
        "team_data": team_data,
    }


async def _gather_active_sprint_issues(jira):
    """Fetch the active sprint + its issues in one event loop."""
    boards = await jira.get_boards(jira.project_key)
    if not boards:
        return None, None, []
    sprints = await jira.get_sprints(boards[0]["id"], state="active")
    if not sprints:
        return None, None, []
    sprint = sprints[0]
    issues = await jira.get_sprint_issues(sprint["id"])
    return sprint, sprint.get("name", ""), issues


def build_standup_run_context(standup: Standup) -> dict:
    """Fetch the active sprint's issues, group them by assignee, and compute
    points-by-status per person. Returns ``{team_data, sprint_name}``.

    Pure-ish: the Jira fetches happen once, then grouping/ordering is local.
    Any failure returns an empty context so the view can flash a message.
    """
    from core.models import TeamConfig

    jira = get_jira_client()
    sprint, sprint_name, issues = asyncio.run(_gather_active_sprint_issues(jira))
    if not sprint:
        return {"team_data": [], "sprint_name": ""}

    posted_issue_keys: set = set()
    for update in standup.updates.filter(jira_comment_status="posted"):
        if isinstance(update.ticket_keys, list):
            posted_issue_keys.update(update.ticket_keys)

    by_assignee: dict[str, list[dict]] = {}
    for issue in issues:
        data = jira.extract_issue_data(issue)
        assignee = data["assignee"] or "Unassigned"
        data["comment_posted"] = data["issue_key"] in posted_issue_keys
        by_assignee.setdefault(assignee, []).append(data)

    status_order = TeamConfig.get().workflow_statuses

    team_data = []
    for assignee in sorted(by_assignee):
        issues_list = by_assignee[assignee]
        points_by_status: dict[str, int] = {}
        for iss in issues_list:
            status = iss["status"]
            pts = iss.get("story_points") or 0
            points_by_status[status] = points_by_status.get(status, 0) + pts

        ordered_points = []
        for s in status_order:
            if s in points_by_status:
                ordered_points.append({"status": s, "points": points_by_status.pop(s)})
        for s, p in points_by_status.items():
            ordered_points.append({"status": s, "points": p})

        team_data.append({
            "name": assignee,
            "issues": issues_list,
            "points_by_status": ordered_points,
            "total_points": sum(sp["points"] for sp in ordered_points),
        })

    return {"team_data": team_data, "sprint_name": sprint_name}


def generate_standup_summary(standup: Standup, by_person: dict) -> str:
    """Ask Claude for a brief standup summary. Returns the summary text."""
    update_lines = []
    for person in sorted(by_person):
        for u in by_person[person]:
            tickets = ", ".join(u.ticket_keys) if u.ticket_keys else "no ticket"
            update_lines.append(f"- {person} ({tickets}): {u.proposed_comment}")
    updates_text = "\n".join(update_lines)

    prompt = (
        f"Summarize this standup from {standup.date} in 2-4 sentences. "
        f"Focus on: what the team is working on, any notable progress, and any risks or blockers.\n\n"
        f"Updates:\n{updates_text}\n\n"
        f"Write a concise plain-text summary. No markdown, no bullet points, no headers."
    )

    claude = get_claude_client()
    return claude._call(
        "You are a TPM assistant. Write concise standup summaries.",
        prompt,
        claude.sonnet_model,
        feature="standup_summary",
    )
