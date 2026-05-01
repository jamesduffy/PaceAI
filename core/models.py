from django.db import models


class StatusTrackedModel(models.Model):
    """Abstract base for rows that are populated by a background task.

    The task body transitions through `pending` → `processing` → `processed`
    (or `failed`). Views render a pending shell while status is not terminal,
    then swap in content once the row is ready.
    """

    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_PROCESSED = "processed"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_PROCESSED, "Processed"),
        (STATUS_FAILED, "Failed"),
    ]
    TERMINAL_STATUSES = {STATUS_PROCESSED, STATUS_FAILED}

    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True
    )
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        abstract = True

    @property
    def is_terminal(self) -> bool:
        return self.status in self.TERMINAL_STATUSES


class TeamConfig(models.Model):
    """Team-specific configuration. Singleton — only one row exists."""

    # --- Jira Workflow ---
    workflow_statuses = models.JSONField(
        default=list,
        help_text='Ordered workflow statuses, e.g. ["To Do", "Blocked", "In Progress", "In Review", "Done"]',
    )
    done_statuses = models.JSONField(
        default=list,
        help_text='Statuses that count as "completed", e.g. ["Done"]',
    )
    closed_statuses = models.JSONField(
        default=list,
        help_text='Statuses excluded from backlog, e.g. ["Done", "Canceled", "Cancelled"]',
    )

    # --- Service/Platform Values ---
    service_values = models.JSONField(
        default=list,
        help_text='Allowed service field values, e.g. ["Azure", "Datadog", "Github"]',
    )

    # --- Story Points ---
    point_scale = models.JSONField(
        default=list,
        help_text='Point scale, e.g. [1, 2, 3, 5, 8, 13]',
    )
    point_warning_threshold = models.IntegerField(default=8)
    point_blocker_threshold = models.IntegerField(default=13)

    # --- Sprint & Capacity ---
    sprint_duration_days = models.IntegerField(default=10)
    default_capacity = models.IntegerField(default=8)
    ktlo_cap_percent = models.IntegerField(default=30)
    target_points_min = models.IntegerField(default=2)
    target_points_max = models.IntegerField(default=5)

    # --- Work Classification ---
    unplanned_label = models.CharField(max_length=50, default="unplanned")

    # --- Issue Types ---
    story_issue_type = models.CharField(max_length=50, default="Story")
    epic_issue_type = models.CharField(max_length=50, default="Epic")

    # --- AI Budget ---
    monthly_ai_budget_usd = models.FloatField(
        default=50.0,
        help_text=(
            "Hard cap on Claude API spend per calendar month (USD). "
            "Set to 0 to disable all AI calls except health checks."
        ),
    )

    class Meta:
        verbose_name = "Team Configuration"

    def __str__(self):
        return "Team Configuration"

    # In-process cache for async safety (ORM can't be called from async context)
    _cached = None

    @classmethod
    def get(cls):
        """Get or create the singleton config with sensible defaults.

        Caches the result in memory so it can be safely read from async
        contexts without hitting the ORM. Call TeamConfig.clear_cache()
        after saving changes.
        """
        if cls._cached is not None:
            return cls._cached
        try:
            obj, created = cls.objects.get_or_create(pk=1)
            if created:
                obj.workflow_statuses = ["To Do", "In Progress", "In Review", "Done"]
                obj.done_statuses = ["Done"]
                obj.closed_statuses = ["Done", "Canceled", "Cancelled"]
                obj.service_values = [
                    "Azure",
                    "Datadog",
                    "Github",
                    "Github Actions",
                    "Github Copilot",
                    "Kubernetes",
                    "Port.io",
                    "Rootly",
                    "Terraform",
                ]
                obj.point_scale = [1, 2, 3, 5, 8, 13]
                obj.save()
            cls._cached = obj
            return obj
        except Exception:
            # If DB isn't ready (migrations not run), return a default instance
            return cls()

    def safe_workflow_statuses(self):
        return self.workflow_statuses or ["To Do", "Blocked", "In Progress", "In Review", "Done"]

    def safe_done_statuses(self):
        return self.done_statuses or ["Done"]

    def safe_closed_statuses(self):
        return self.closed_statuses or ["Done", "Canceled", "Cancelled"]

    @classmethod
    def clear_cache(cls):
        """Clear the in-memory cache. Call after saving config changes."""
        cls._cached = None


class APIUsageLog(models.Model):
    """Tracks Claude API calls for cost monitoring."""
    feature = models.CharField(max_length=100, db_index=True)
    model_used = models.CharField(max_length=100, db_index=True)
    input_tokens = models.IntegerField(default=0)
    output_tokens = models.IntegerField(default=0)
    cache_creation_tokens = models.IntegerField(default=0)
    cache_read_tokens = models.IntegerField(default=0)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        return f"{self.feature} ({self.model_used}) at {self.timestamp}"

    # --- Pricing, per the Anthropic Claude API (USD per million tokens) ---
    # Uncached input is the base rate; cache-creation is +25%, cache-read is 10% of base.
    # Output is a separate higher rate. These are the public list prices for Claude
    # Sonnet and Opus — adjust if the published pricing changes.
    PRICING = {
        "sonnet": {"input": 3.0, "output": 15.0, "cache_write": 3.75, "cache_read": 0.30},
        "opus":   {"input": 15.0, "output": 75.0, "cache_write": 18.75, "cache_read": 1.50},
    }

    @property
    def model_tier(self) -> str:
        m = (self.model_used or "").lower()
        if "opus" in m:
            return "opus"
        return "sonnet"

    @property
    def estimated_cost_usd(self) -> float:
        """Rough cost estimate from captured token counts and published pricing."""
        rates = self.PRICING.get(self.model_tier, self.PRICING["sonnet"])
        return (
            self.input_tokens * rates["input"] / 1_000_000
            + self.output_tokens * rates["output"] / 1_000_000
            + self.cache_creation_tokens * rates["cache_write"] / 1_000_000
            + self.cache_read_tokens * rates["cache_read"] / 1_000_000
        )

    @classmethod
    def get_current_month_spend(cls) -> float:
        """Sum estimated cost in USD for all calls in the current calendar month.

        The window starts at 00:00 on the first of the current month in the
        active timezone and runs up to "now". Cost is the same Python-side
        formula as `estimated_cost_usd` — we reuse it rather than duplicating
        the per-model pricing arithmetic in SQL.
        """
        from django.utils import timezone
        now = timezone.now()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        rows = cls.objects.filter(timestamp__gte=month_start).only(
            "model_used",
            "input_tokens",
            "output_tokens",
            "cache_creation_tokens",
            "cache_read_tokens",
        )
        return sum(r.estimated_cost_usd for r in rows)


class UserPreferences(models.Model):
    """User preferences (singleton for now -- no auth yet)."""
    timezone = models.CharField(max_length=50, default="America/New_York")
    items_per_page = models.IntegerField(default=20)
    default_view = models.CharField(max_length=50, default="dashboard", choices=[
        ("dashboard", "Dashboard"),
        ("action_items", "Action Items"),
        ("sprint_board", "Sprint Board"),
    ])
    density = models.CharField(
        max_length=16,
        choices=[("comfortable", "Comfortable"), ("compact", "Compact")],
        default="comfortable",
    )

    class Meta:
        verbose_name = "User Preferences"

    # In-process cache. The context processor reads this on every request;
    # avoid a DB hit per request by memoising. Call clear_cache() after save.
    _cached = None

    @classmethod
    def get(cls):
        if cls._cached is not None:
            return cls._cached
        try:
            obj, _ = cls.objects.get_or_create(pk=1)
            cls._cached = obj
            return obj
        except Exception:
            # DB not ready (migrations not run yet) — hand back defaults
            # so templates/context_processor don't blow up.
            return cls()

    @classmethod
    def clear_cache(cls):
        """Clear the in-memory cache. Call after saving preference changes."""
        cls._cached = None
