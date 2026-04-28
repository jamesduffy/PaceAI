from django.db import models

from core.models import StatusTrackedModel


class Meeting(StatusTrackedModel):
    # Lightweight categorization so users can mark any meeting as a 1:1.
    # Replaces the bespoke oneonones app with a single tag on Meeting.
    KIND_GENERAL = "general"
    KIND_ONEONONE = "oneonone"
    KIND_CHOICES = [
        (KIND_GENERAL, "Meeting"),
        (KIND_ONEONONE, "1:1"),
    ]

    date = models.DateField()
    title = models.CharField(max_length=500)
    kind = models.CharField(
        max_length=20,
        choices=KIND_CHOICES,
        default=KIND_GENERAL,
    )
    slug = models.SlugField(max_length=200, unique=True)
    attendees = models.JSONField(default=list, blank=True)
    raw_transcript = models.TextField(blank=True)
    notes_markdown = models.TextField(blank=True)
    decisions = models.JSONField(default=list, blank=True)
    jira_candidates = models.JSONField(default=list, blank=True)
    source_type = models.CharField(
        max_length=20,
        choices=[
            ("transcript_file", "Transcript File"),
            ("paste", "Pasted Text"),
            ("manual", "Manual Entry"),
        ],
        default="paste",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "-created_at"]
        indexes = [
            models.Index(fields=["status", "-date"], name="meeting_status_date_idx"),
        ]

    def __str__(self):
        return f"{self.date} - {self.title}"


class ActionItem(models.Model):
    STATUS_CHOICES = [
        ("open", "Open"),
        ("completed", "Completed"),
        ("canceled", "Canceled"),
    ]

    action = models.TextField()
    owner = models.CharField(max_length=200, blank=True)
    due_date = models.DateField(null=True, blank=True)
    source_meeting = models.ForeignKey(
        Meeting,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="action_items",
    )
    source_standup = models.ForeignKey(
        "standups.Standup",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="action_items",
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="open")
    jira_ticket_key = models.CharField(max_length=20, blank=True)
    completed_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "due_date"], name="actionitem_status_due_idx"),
        ]

    def __str__(self):
        return f"[{self.status}] {self.action[:80]}"

    @property
    def is_overdue(self):
        if self.status != "open" or not self.due_date:
            return False
        from django.utils import timezone
        return self.due_date < timezone.now().date()
