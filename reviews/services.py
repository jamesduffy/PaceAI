import logging
from datetime import date, timedelta

from django.utils import timezone

from core.claude_client import get_claude_client
from core.jira_client import get_jira_client
from core.task_utils import run_async
from dashboard.services import get_sprint_progress
from meetings.models import ActionItem, Meeting
from standups.models import Standup

from .models import WeeklyReview

logger = logging.getLogger(__name__)


async def _check_jira_status(action_items):
    """Check Jira ticket status for action items with linked tickets."""
    jira = get_jira_client()
    status_updates = []

    ticket_keys = [
        item.jira_ticket_key
        for item in action_items
        if item.jira_ticket_key
    ]

    for key in ticket_keys:
        try:
            issue = await jira.get_issue(key, fields=["status", "summary"])
            status = issue.get("fields", {}).get("status", {}).get("name", "")
            status_updates.append({"key": key, "status": status})
        except Exception:
            logger.warning(f"Failed to fetch Jira status for {key}")

    return status_updates


def create_pending_review(period_start: date, period_end: date) -> WeeklyReview:
    """Create a stub WeeklyReview that the background task fills in."""
    return WeeklyReview.objects.create(
        review_date=timezone.now().date(),
        period_start=period_start,
        period_end=period_end,
        status=WeeklyReview.STATUS_PENDING,
    )


def generate_weekly_review(
    period_start: date | None = None,
    period_end: date | None = None,
    review: WeeklyReview | None = None,
) -> WeeklyReview:
    """Generate a weekly review by cross-referencing action items with Jira.

    If `review` is provided, update that row in place; otherwise create a new one.
    """
    today = timezone.now().date()
    if review is not None:
        period_start = period_start or review.period_start
        period_end = period_end or review.period_end
    if not period_end:
        period_end = today
    if not period_start:
        period_start = period_end - timedelta(days=7)

    # Gather action items
    open_items = ActionItem.objects.filter(status="open").select_related(
        "source_meeting", "source_standup"
    )
    completed_items = ActionItem.objects.filter(
        status="completed",
        completed_date__gte=period_start,
        completed_date__lte=period_end,
    )

    # Identify overdue
    overdue = [item for item in open_items if item.is_overdue]

    # Identify TBD items older than 7 days
    tbd_stale = [
        item
        for item in open_items
        if not item.due_date
        and item.created_at.date() < today - timedelta(days=7)
    ]

    # No-owner items
    no_owner = [item for item in open_items if not item.owner]

    # Recent meetings and standups
    meetings = Meeting.objects.filter(
        date__gte=period_start, date__lte=period_end
    )
    standups = Standup.objects.filter(
        date__gte=period_start, date__lte=period_end
    )

    # Build report markdown
    lines = []
    lines.append(f"# Weekly Review — {period_start} to {period_end}")
    lines.append("")

    # Overdue
    if overdue:
        lines.append("## Overdue")
        lines.append("")
        lines.append("| Action | Owner | Due Date | Jira | Days Overdue |")
        lines.append("|--------|-------|----------|------|-------------|")
        for item in overdue:
            days = (today - item.due_date).days
            source = item.source_meeting.title if item.source_meeting else "—"
            lines.append(
                f"| {item.action[:60]} | {item.owner or 'TBD'} | {item.due_date} | "
                f"{item.jira_ticket_key or '—'} | {days} |"
            )
        lines.append("")

    # Open (not yet due)
    not_overdue = [
        item
        for item in open_items
        if not item.is_overdue and item not in tbd_stale
    ]
    if not_overdue:
        lines.append("## Open (Not Yet Due)")
        lines.append("")
        lines.append("| Action | Owner | Due Date | Jira |")
        lines.append("|--------|-------|----------|------|")
        for item in not_overdue:
            lines.append(
                f"| {item.action[:60]} | {item.owner or 'TBD'} | "
                f"{item.due_date or 'TBD'} | {item.jira_ticket_key or '—'} |"
            )
        lines.append("")

    # Needs attention
    if tbd_stale or no_owner:
        lines.append("## Needs Attention")
        lines.append("")
        for item in tbd_stale:
            age = (today - item.created_at.date()).days
            lines.append(
                f"- **TBD for {age} days:** {item.action[:60]} "
                f"(Owner: {item.owner or 'unassigned'})"
            )
        for item in no_owner:
            if item not in tbd_stale:
                lines.append(f"- **No owner:** {item.action[:60]}")
        lines.append("")

    # Completed this period
    if completed_items:
        lines.append("## Completed This Period")
        lines.append("")
        lines.append("| Action | Owner | Completed | Jira |")
        lines.append("|--------|-------|-----------|------|")
        for item in completed_items:
            lines.append(
                f"| {item.action[:60]} | {item.owner} | "
                f"{item.completed_date} | {item.jira_ticket_key or '—'} |"
            )
        lines.append("")

    # Meetings & standups this period
    if meetings or standups:
        lines.append("## Meetings & Standups This Period")
        lines.append("")
        lines.append("| Date | Type | Title |")
        lines.append("|------|------|-------|")
        for m in meetings:
            lines.append(f"| {m.date} | Meeting | {m.title} |")
        for s in standups:
            lines.append(f"| {s.date} | Standup | Standup |")
        lines.append("")

    # Generate AI recommendations
    review_data = {
        "period": f"{period_start} to {period_end}",
        "overdue_count": len(overdue),
        "overdue_items": [
            {"action": i.action, "owner": i.owner, "due_date": str(i.due_date), "days_overdue": (today - i.due_date).days}
            for i in overdue
        ],
        "open_count": open_items.count(),
        "stale_tbd_count": len(tbd_stale),
        "no_owner_count": len(no_owner),
        "completed_count": completed_items.count(),
        "meetings_count": meetings.count(),
        "standups_count": standups.count(),
    }

    try:
        claude = get_claude_client()
        recommendations = claude.generate_review_recommendations(review_data)
        lines.append("## Recommendations")
        lines.append("")
        lines.append(recommendations)
        lines.append("")
    except Exception:
        logger.exception("Failed to generate AI recommendations")
        lines.append("## Recommendations")
        lines.append("")
        lines.append("*AI recommendations unavailable — check API key.*")
        lines.append("")

    report_md = "\n".join(lines)

    if review is None:
        review = WeeklyReview(review_date=today)
    review.period_start = period_start
    review.period_end = period_end
    review.report_markdown = report_md
    review.overdue_count = len(overdue)
    review.open_count = open_items.count()
    review.completed_count = completed_items.count()
    review.save()

    return review


def build_exec_summary_context(period_start, period_end) -> dict:
    """Assemble the dict handed to Claude for the exec summary prompt.

    Pure in the sense that it doesn't write anything — it just reads from
    the ORM + (best-effort) Jira and hands back a JSON-serialisable dict.
    Sprint progress is optional; if Jira is down the summary still renders
    with the action-item + meeting metrics.
    """
    sprint_data = {}
    try:
        sprint_data = run_async(get_sprint_progress()) or {}
    except Exception:
        logger.debug("Could not fetch sprint data for exec summary")

    open_items = ActionItem.objects.filter(status="open")
    overdue_items = [i for i in open_items if i.is_overdue]
    completed_items = ActionItem.objects.filter(
        status="completed",
        completed_date__gte=period_start,
        completed_date__lte=period_end,
    )

    meetings_count = Meeting.objects.filter(
        date__gte=period_start, date__lte=period_end,
    ).count()
    standups_count = Standup.objects.filter(
        date__gte=period_start, date__lte=period_end,
    ).count()

    return {
        "period": {
            "start": period_start.isoformat(),
            "end": period_end.isoformat(),
            "days": (period_end - period_start).days,
        },
        "sprint": sprint_data,
        "action_items": {
            "open": open_items.count(),
            "overdue": len(overdue_items),
            "overdue_sample": [
                {
                    "action": i.action[:120],
                    "owner": i.owner,
                    "days_overdue": (period_end - i.due_date).days if i.due_date else None,
                    "jira": i.jira_ticket_key or None,
                }
                for i in overdue_items[:6]
            ],
            "completed_this_period": completed_items.count(),
            "completed_sample": [
                {
                    "action": i.action[:120],
                    "owner": i.owner,
                    "jira": i.jira_ticket_key or None,
                }
                for i in completed_items[:5]
            ],
        },
        "meetings_in_period": meetings_count,
        "standups_in_period": standups_count,
        # Stats used by the markdown renderer to avoid recomputing:
        "_stats": {
            "overdue_count": len(overdue_items),
            "completed_count": completed_items.count(),
            "meetings_count": meetings_count,
            "standups_count": standups_count,
        },
    }


def render_exec_summary_markdown(period_start, period_end, result: dict, stats: dict) -> str:
    """Render a small markdown representation of an exec summary for
    copy-to-clipboard. Takes the Claude result JSON + the pre-computed
    stats dict from ``build_exec_summary_context``."""
    bullets = (result or {}).get("bullets", [])
    tagline = (result or {}).get("tagline", "")

    lines = [
        f"# Exec Summary — {period_start} to {period_end}",
        "",
    ]
    if tagline:
        lines.append(f"_{tagline}_")
        lines.append("")
    for b in bullets:
        cat = b.get("category", "")
        headline = b.get("headline", "")
        metric = b.get("metric", "")
        commentary = b.get("commentary", "")
        lines.append(f"- **{cat}: {headline}** — {metric}")
        if commentary:
            lines.append(f"  {commentary}")
    lines.append("")
    lines.append(
        f"_Meetings: {stats['meetings_count']} · Standups: {stats['standups_count']} · "
        f"Overdue: {stats['overdue_count']} · Completed: {stats['completed_count']}_"
    )
    return "\n".join(lines)
