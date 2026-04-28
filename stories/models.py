from django.db import models

from core.models import StatusTrackedModel


class StoryAudit(StatusTrackedModel):
    """Persisted result of an audit/backlog/draft run.

    Each audit page creates one of these when the user clicks "Audit",
    "Review Backlog", or "Draft with Pace". The background task populates
    `result_json` while transitioning status.
    """

    KIND_CHOICES = [
        ("audit", "Story audit"),
        ("backlog", "Backlog review"),
        ("draft", "Draft story"),
    ]

    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    scope = models.CharField(max_length=50, blank=True)
    scope_value = models.CharField(max_length=200, blank=True)
    input_payload = models.JSONField(default=dict, blank=True)
    result_json = models.JSONField(default=dict, blank=True)
    # For kind="draft": set when the user accepts the AI draft and creates
    # a real Jira issue. Serves as a receipt linking this draft to the issue.
    created_issue_key = models.CharField(max_length=20, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        label = self.get_kind_display()
        scope = f" — {self.scope}:{self.scope_value}" if self.scope else ""
        return f"{label}{scope} ({self.created_at:%Y-%m-%d %H:%M})"
