import logging

from django.tasks import task

from core.task_utils import run_async, track_status

logger = logging.getLogger(__name__)


@task()
def generate_weekly_review_task(review_id: int) -> int:
    from .models import WeeklyReview
    from .services import generate_weekly_review

    review = WeeklyReview.objects.get(pk=review_id)
    with track_status(review):
        generate_weekly_review(review.period_start, review.period_end, review=review)
    return review.pk


@task()
def generate_exec_summary_task(summary_id: int) -> int:
    """Build an ExecSummary: gathers sprint + velocity + action-item context
    and asks Opus for a 5-bullet exec-ready rollup."""
    from core.claude_client import get_claude_client

    from .models import ExecSummary
    from .services import build_exec_summary_context, render_exec_summary_markdown

    summary = ExecSummary.objects.get(pk=summary_id)
    with track_status(summary):
        context = build_exec_summary_context(summary.period_start, summary.period_end)
        stats = context.pop("_stats")

        claude = get_claude_client()
        result = claude.generate_exec_summary(context)

        summary.result_json = result or {}
        summary.summary_markdown = render_exec_summary_markdown(
            summary.period_start, summary.period_end, result, stats
        )
        summary.save(update_fields=["result_json", "summary_markdown"])

    return summary.pk
