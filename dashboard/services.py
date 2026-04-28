import asyncio
import logging
from datetime import datetime

from asgiref.sync import sync_to_async
from django.conf import settings as django_settings
from django.core.cache import cache
from django.db import connection

from core.claude_client import get_claude_client
from core.jira_client import get_jira_client

_cache_get = sync_to_async(cache.get)
_cache_set = sync_to_async(cache.set)

logger = logging.getLogger(__name__)

INSIGHTS_CACHE_KEY = "dashboard:insights"
INSIGHTS_CACHE_TTL = 3600  # 1 hour — click Refresh to regenerate

SPRINT_PROGRESS_CACHE_KEY = "dashboard:sprint_progress"
SPRINT_PROGRESS_TTL = 300  # 5 min


async def get_sprint_progress() -> dict | None:
    """Fetch active sprint data and compute points breakdown.

    Returns None if Jira is not configured or no active sprint found.
    Results are cached for 5 minutes to avoid redundant Jira API calls
    when multiple views need sprint data (e.g. dashboard index + insights).
    """
    cached = await _cache_get(SPRINT_PROGRESS_CACHE_KEY)
    if cached is not None:
        return cached

    jira = get_jira_client()
    boards = await jira.get_boards(jira.project_key)
    if not boards:
        return None

    sprints = await jira.get_sprints(boards[0]["id"], state="active")
    if not sprints:
        return None

    sprint = sprints[0]
    issues = await jira.get_sprint_issues(sprint["id"])

    from core.models import TeamConfig
    config = TeamConfig.get()
    todo_status = config.safe_workflow_statuses()[0]

    total_points = 0
    completed_points = 0
    in_progress_points = 0
    to_do_points = 0
    issue_count = len(issues)
    done_count = 0

    for issue in issues:
        data = jira.extract_issue_data(issue)
        pts = data.get("story_points") or 0
        status = data.get("status", "")
        total_points += pts

        if status in config.safe_done_statuses():
            completed_points += pts
            done_count += 1
        elif status != todo_status:
            in_progress_points += pts
        else:
            to_do_points += pts

    progress_percent = (
        round(completed_points / total_points * 100) if total_points else 0
    )

    # Compute days remaining
    days_remaining = None
    end_date_str = sprint.get("endDate", "")
    if end_date_str:
        try:
            end_date = datetime.fromisoformat(end_date_str.replace("Z", "+00:00"))
            now = datetime.now(end_date.tzinfo)
            days_remaining = max(0, (end_date - now).days)
        except (ValueError, TypeError):
            pass

    result = {
        "sprint_name": sprint.get("name", ""),
        "sprint_goal": sprint.get("goal", ""),
        "total_points": total_points,
        "completed_points": completed_points,
        "in_progress_points": in_progress_points,
        "to_do_points": to_do_points,
        "progress_percent": progress_percent,
        "issue_count": issue_count,
        "done_count": done_count,
        "days_remaining": days_remaining,
    }
    await _cache_set(SPRINT_PROGRESS_CACHE_KEY, result, SPRINT_PROGRESS_TTL)
    return result


def get_dashboard_insights(sprint_data: dict, action_item_data: dict) -> str:
    """Generate AI insights for the dashboard. Cached for 15 minutes."""
    cached = cache.get(INSIGHTS_CACHE_KEY)
    if cached is not None:
        return cached

    combined = {
        "sprint": sprint_data,
        "action_items": action_item_data,
    }

    claude = get_claude_client()
    insights = claude.generate_insights(combined)

    cache.set(INSIGHTS_CACHE_KEY, insights, INSIGHTS_CACHE_TTL)
    return insights


# -------------------------------------------------------------------
# Usage dashboard aggregations
# -------------------------------------------------------------------


def cost_of_rows(rows) -> float:
    """Sum `estimated_cost_usd` over an iterable of APIUsageLog rows."""
    return sum(r.estimated_cost_usd for r in rows)


def aggregate_by(queryset, key_field: str) -> list[dict]:
    """Aggregate queryset by a field, returning list of dicts with count,
    tokens, and estimated cost. Sorted by cost descending.
    """
    buckets: dict = {}
    for row in queryset:
        key = getattr(row, key_field) or "unknown"
        b = buckets.setdefault(
            key,
            {
                "key": key, "count": 0, "input_tokens": 0, "output_tokens": 0,
                "cache_creation_tokens": 0, "cache_read_tokens": 0, "cost": 0.0,
            },
        )
        b["count"] += 1
        b["input_tokens"] += row.input_tokens
        b["output_tokens"] += row.output_tokens
        b["cache_creation_tokens"] += row.cache_creation_tokens
        b["cache_read_tokens"] += row.cache_read_tokens
        b["cost"] += row.estimated_cost_usd
    return sorted(buckets.values(), key=lambda b: b["cost"], reverse=True)


# -------------------------------------------------------------------
# Integration health probes (Settings page)
# -------------------------------------------------------------------


def mask_value(value: str) -> str:
    """Mask a secret for display (show first 6 + last 3 chars)."""
    if not value:
        return ""
    if len(value) <= 12:
        return value[:3] + "..." + value[-2:]
    return value[:6] + "..." + value[-3:]


def check_integration(name: str) -> dict:
    """Probe a single integration and return a status dict for the Settings page.

    Moved out of views.py so each probe is importable and unit-testable on its
    own.
    """
    if name == "claude":
        api_key = django_settings.ANTHROPIC_API_KEY
        if not api_key:
            return {
                "name": "Claude API", "status": "not_configured",
                "message": "ANTHROPIC_API_KEY not set in webapp/.env", "detail": "",
            }
        try:
            client = get_claude_client()
            client._call(
                "Respond with OK.", "Health check", client.sonnet_model,
                max_tokens=10, feature="health_check",
            )
            return {
                "name": "Claude API", "status": "ok",
                "message": f"Connected ({django_settings.CLAUDE_SONNET_MODEL})",
                "detail": mask_value(api_key),
            }
        except Exception as e:
            return {
                "name": "Claude API", "status": "error",
                "message": str(e)[:120], "detail": mask_value(api_key),
            }

    if name == "jira":
        base_url = django_settings.JIRA_BASE_URL
        if not base_url or not django_settings.JIRA_API_TOKEN:
            return {
                "name": "Jira", "status": "not_configured",
                "message": "JIRA_BASE_URL or JIRA_API_TOKEN not set", "detail": "",
            }
        try:
            jira = get_jira_client()
            boards = asyncio.run(jira.get_boards(jira.project_key))
            board_count = len(boards)
            return {
                "name": "Jira", "status": "ok",
                "message": f"Connected to {base_url} ({board_count} board{'s' if board_count != 1 else ''})",
                "detail": f"Project: {django_settings.JIRA_PROJECT_KEY}",
            }
        except Exception as e:
            return {
                "name": "Jira", "status": "error",
                "message": str(e)[:120], "detail": base_url,
            }

    if name == "azure":
        tenant = django_settings.AZURE_TENANT_ID
        client_id = django_settings.AZURE_CLIENT_ID
        if not tenant or not client_id:
            return {
                "name": "Microsoft Graph", "status": "not_configured",
                "message": "AZURE_TENANT_ID or AZURE_CLIENT_ID not set",
                "detail": "Required for Teams transcript pulling",
            }
        return {
            "name": "Microsoft Graph", "status": "ok",
            "message": "Credentials configured (auth requires device code flow)",
            "detail": f"Tenant: {mask_value(tenant)}",
        }

    if name == "database":
        try:
            connection.ensure_connection()
            return {
                "name": "Database", "status": "ok",
                "message": f"Connected ({connection.vendor})",
                "detail": str(django_settings.DATABASES["default"]["NAME"]),
            }
        except Exception as e:
            return {
                "name": "Database", "status": "error",
                "message": str(e)[:120], "detail": "",
            }

    if name == "cache":
        try:
            cache.set("_health_check", True, 5)
            result = cache.get("_health_check")
            if result:
                return {
                    "name": "Cache", "status": "ok",
                    "message": "Working (database backend)", "detail": "",
                }
            return {
                "name": "Cache", "status": "error",
                "message": "Cache set/get failed — run 'python manage.py createcachetable'",
                "detail": "",
            }
        except Exception as e:
            return {
                "name": "Cache", "status": "error",
                "message": str(e)[:120],
                "detail": "Run 'python manage.py createcachetable'",
            }

    return {"name": name, "status": "error", "message": "Unknown integration", "detail": ""}
