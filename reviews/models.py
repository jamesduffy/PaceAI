from django.db import models

from core.models import StatusTrackedModel


class WeeklyReview(StatusTrackedModel):
    review_date = models.DateField()
    period_start = models.DateField()
    period_end = models.DateField()
    report_markdown = models.TextField(blank=True)
    overdue_count = models.IntegerField(default=0)
    open_count = models.IntegerField(default=0)
    completed_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-review_date"]

    def __str__(self):
        return f"Review: {self.period_start} to {self.period_end}"


class ExecSummary(StatusTrackedModel):
    """Short leadership-oriented rollup: ≤5 bullets, each metric-backed.
    Companion to WeeklyReview but intentionally terse and exec-readable."""

    period_start = models.DateField()
    period_end = models.DateField()
    summary_markdown = models.TextField(blank=True)
    # Structured JSON from Claude: {"bullets": [{"category","headline","metric","commentary"}], "tagline": "..."}
    result_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Executive summary"
        verbose_name_plural = "Executive summaries"

    def __str__(self):
        return f"Exec summary: {self.period_start} to {self.period_end}"
