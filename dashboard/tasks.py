import logging

from django.tasks import task

from core.task_utils import run_async, track_status

logger = logging.getLogger(__name__)


@task()
def generate_dashboard_insights_task(insight_id: int) -> int:
    """Build an insights rollup for the dashboard. Gathers the latest sprint
    progress + action item state, asks Claude, and writes the result to
    `DashboardInsight.insights_markdown`."""
    from .models import DashboardInsight
    from .services import get_dashboard_insights, get_sprint_progress
    from meetings.models import ActionItem

    insight = DashboardInsight.objects.get(pk=insight_id)
    with track_status(insight):
        sprint_data = {}
        try:
            sprint_data = run_async(get_sprint_progress()) or {}
        except Exception:
            logger.debug("Could not fetch sprint progress for insights")

        open_items = ActionItem.objects.filter(status="open")
        overdue_items = [i for i in open_items if i.is_overdue]
        action_item_data = {
            "open_count": open_items.count(),
            "overdue_count": len(overdue_items),
            "overdue_items": [
                {
                    "action": i.action,
                    "owner": i.owner,
                    "due_date": str(i.due_date),
                    "jira_ticket": i.jira_ticket_key or "",
                }
                for i in overdue_items[:10]
            ],
        }

        insight.sprint_snapshot = sprint_data
        insight.action_item_snapshot = action_item_data
        insight.insights_markdown = get_dashboard_insights(sprint_data, action_item_data)
        insight.save(update_fields=[
            "sprint_snapshot", "action_item_snapshot", "insights_markdown",
        ])

    return insight.pk
