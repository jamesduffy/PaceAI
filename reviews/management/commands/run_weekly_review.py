"""Create + enqueue a WeeklyReview for the last N days.

Intended to be run on a schedule (e.g. Monday 06:00 via Docker cron):

    0 6 * * 1  cd /app && python manage.py run_weekly_review --days 7

Also generates an ExecSummary for the same window by default, so both
artifacts land together — use --no-exec to skip that.
"""
from datetime import date, timedelta

from django.core.management.base import BaseCommand

from reviews.models import ExecSummary
from reviews.services import create_pending_review
from reviews.tasks import (
    generate_exec_summary_task,
    generate_weekly_review_task,
)


class Command(BaseCommand):
    help = (
        "Create a pending WeeklyReview (and optionally an ExecSummary) for the "
        "last N days and enqueue the generation task(s). Meant for scheduled "
        "runs via cron or a scheduler."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--days", type=int, default=7,
            help="Look-back window in days. Defaults to 7.",
        )
        parser.add_argument(
            "--no-exec", action="store_true",
            help="Skip the ExecSummary generation and only create the WeeklyReview.",
        )

    def handle(self, *args, **options):
        days = options["days"]
        today = date.today()
        period_start = today - timedelta(days=days)
        period_end = today

        review = create_pending_review(period_start, period_end)
        generate_weekly_review_task.enqueue(review_id=review.pk)
        self.stdout.write(self.style.SUCCESS(
            f"Enqueued WeeklyReview pk={review.pk} "
            f"({period_start} → {period_end})"
        ))

        if not options["no_exec"]:
            summary = ExecSummary.objects.create(
                period_start=period_start,
                period_end=period_end,
                status=ExecSummary.STATUS_PENDING,
            )
            generate_exec_summary_task.enqueue(summary_id=summary.pk)
            self.stdout.write(self.style.SUCCESS(
                f"Enqueued ExecSummary pk={summary.pk}"
            ))
