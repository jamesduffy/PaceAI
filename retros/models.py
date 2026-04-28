from django.db import models

from core.models import StatusTrackedModel


class Retro(StatusTrackedModel):
    """A retrospective artifact — captures what went well, what didn't, and
    concrete next steps for a sprint, incident, quarter, or ad-hoc debrief.

    The row is created in ``pending`` state by the generate view and filled
    in by ``retros.tasks.analyze_retro_task`` which calls
    ``ClaudeClient.analyze_retro`` to turn the raw transcript / discussion
    notes into structured themes + action items.
    """

    KIND_SPRINT = "sprint"
    KIND_INCIDENT = "incident"
    KIND_QUARTERLY = "quarterly"
    KIND_ADHOC = "adhoc"
    KIND_CHOICES = [
        (KIND_SPRINT, "Sprint"),
        (KIND_INCIDENT, "Incident"),
        (KIND_QUARTERLY, "Quarterly"),
        (KIND_ADHOC, "Ad-hoc"),
    ]

    title = models.CharField(max_length=300, blank=True)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default=KIND_SPRINT)
    date = models.DateField()

    # Participants: list of names from the form (comma-separated on input).
    participants = models.JSONField(default=list, blank=True)

    # One of these two is expected to be set by the user. The task builder
    # picks the richer input when both are present.
    raw_transcript = models.TextField(blank=True)
    discussion_notes = models.TextField(blank=True)

    # Parsed output from Claude. All optional so a pending/failed row still
    # renders without defaults scattered across the templates.
    went_well = models.JSONField(default=list, blank=True)
    didnt_go_well = models.JSONField(default=list, blank=True)
    themes = models.JSONField(default=list, blank=True)
    # Each entry: {"action": str, "owner": str, "due_date_hint": str}
    action_items_payload = models.JSONField(default=list, blank=True)
    summary_markdown = models.TextField(blank=True)

    # Optional Jira linkage — set if/when the retro gets posted as a comment
    # on a sprint epic or retro ticket. Free-form key so we don't have to
    # validate against Jira at save time.
    posted_to_jira_key = models.CharField(max_length=20, blank=True)

    # Multi-user prep — nullable now so tests + single-user dev don't need
    # an auth.User row. The orchestrator will wire auth in later.
    user = models.ForeignKey(
        "auth.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="retros",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self) -> str:
        return f"Retro {self.date} ({self.kind})"

    @property
    def action_items_count(self) -> int:
        return len(self.action_items_payload or [])

    @property
    def went_well_count(self) -> int:
        return len(self.went_well or [])

    @property
    def didnt_go_well_count(self) -> int:
        return len(self.didnt_go_well or [])
