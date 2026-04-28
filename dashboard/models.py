from django.db import models

from core.models import StatusTrackedModel


class DashboardInsight(StatusTrackedModel):
    """A Claude-generated dashboard insight rollup. Produced on demand when
    the user clicks 'Fetch Insights' on the dashboard, persisted so the
    dashboard can show the latest one automatically on next page load."""

    sprint_snapshot = models.JSONField(default=dict, blank=True)
    action_item_snapshot = models.JSONField(default=dict, blank=True)
    insights_markdown = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        get_latest_by = "created_at"

    def __str__(self):
        return f"DashboardInsight {self.pk} ({self.status})"
