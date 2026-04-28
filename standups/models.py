from django.core.exceptions import ValidationError
from django.db import models

from core.models import StatusTrackedModel


class Standup(StatusTrackedModel):
    date = models.DateField()
    slug = models.SlugField(max_length=200, unique=True)
    attendees = models.JSONField(default=list, blank=True)
    raw_transcript = models.TextField(blank=True)
    notes_markdown = models.TextField(blank=True)
    summary = models.TextField(blank=True)
    blockers = models.JSONField(default=list, blank=True)
    completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"Standup - {self.date}"


class StandupNote(models.Model):
    """A free-form note captured during a standup that isn't tied to a
    sprint ticket — cross-cutting blockers, KTLO items, new-story ideas,
    or general discussion. Notes can be promoted to a Jira story
    (via ``stories.create_story``) or to a local ``meetings.ActionItem``.
    """

    CATEGORY_DISCUSSION = "discussion"
    CATEGORY_STORY_IDEA = "story_idea"
    CATEGORY_KTLO = "ktlo"
    CATEGORY_BLOCKER = "blocker"
    CATEGORY_CHOICES = [
        (CATEGORY_DISCUSSION, "Discussion"),
        (CATEGORY_STORY_IDEA, "Story idea"),
        (CATEGORY_KTLO, "KTLO / Ops"),
        (CATEGORY_BLOCKER, "Blocker"),
    ]

    standup = models.ForeignKey(
        "Standup", on_delete=models.CASCADE, related_name="notes"
    )
    person_name = models.CharField(max_length=200, blank=True)
    text = models.TextField()
    category = models.CharField(
        max_length=20, choices=CATEGORY_CHOICES, default=CATEGORY_DISCUSSION
    )

    # Promotion tracking — both nullable because a note may stay untriaged.
    promoted_jira_key = models.CharField(max_length=30, blank=True)
    promoted_action_item = models.ForeignKey(
        "meetings.ActionItem",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"Note ({self.category}) on standup {self.standup_id}"


class StandupUpdate(models.Model):
    COMMENT_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("proposed", "Proposed"),
        ("posted", "Posted"),
        ("skipped", "Skipped"),
    ]

    standup = models.ForeignKey(
        Standup, on_delete=models.CASCADE, related_name="updates"
    )
    person_name = models.CharField(max_length=200)
    done = models.TextField(blank=True)
    today = models.TextField(blank=True)
    blockers = models.TextField(blank=True)
    ticket_keys = models.JSONField(default=list, blank=True)
    jira_comment_status = models.CharField(
        max_length=20, choices=COMMENT_STATUS_CHOICES, default="pending"
    )
    proposed_comment = models.TextField(blank=True)

    class Meta:
        ordering = ["person_name"]

    def clean(self):
        if self.ticket_keys:
            if not isinstance(self.ticket_keys, list):
                raise ValidationError({"ticket_keys": "Must be a list"})
            if not all(isinstance(k, str) for k in self.ticket_keys):
                raise ValidationError({"ticket_keys": "All items must be strings"})

    def __str__(self):
        return f"{self.person_name} - {self.standup.date}"
