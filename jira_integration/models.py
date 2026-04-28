from django.db import models

from core.models import StatusTrackedModel


class AIReview(StatusTrackedModel):
    issue_key = models.CharField(max_length=20, db_index=True)
    review_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        get_latest_by = "created_at"

    def __str__(self):
        return f"AI Review: {self.issue_key} ({self.created_at:%Y-%m-%d %H:%M})"


class CapacityInsight(StatusTrackedModel):
    """Claude-generated capacity + velocity analysis for the team. Produced
    on demand from the team workload page; persisted so users can compare
    assessments across weeks."""

    member_context = models.JSONField(default=list, blank=True)
    analysis_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        get_latest_by = "created_at"

    def __str__(self):
        return f"CapacityInsight {self.pk} ({self.status})"


class TeamMember(models.Model):
    name = models.CharField(max_length=200)
    jira_account_id = models.CharField(max_length=100, blank=True)
    email = models.EmailField(blank=True)
    active = models.BooleanField(default=True)
    sprint_capacity = models.IntegerField(
        default=8,
        help_text="Target story points per sprint",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name
