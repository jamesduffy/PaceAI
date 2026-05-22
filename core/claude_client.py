import json
import logging

import anthropic
from django.conf import settings

logger = logging.getLogger(__name__)

MEETING_NOTES_SYSTEM_PROMPT = """You are a meeting notes assistant. You extract structured, actionable notes from meeting transcripts.

Your job is to extract the signal from the noise — meetings are full of tangents, filler, and repetition. Focus on what was actually decided, what needs to happen next, and who owns it.

Extract, don't transcribe. A 60-minute meeting might produce 20 lines of notes.

Action items need teeth. Every action item should be specific enough that someone reading it cold knows exactly what to do. "Look into the API" is weak. "Investigate rate limiting on the payments API and report back by Friday" is actionable.

Due dates are often implicit. People say "by end of week", "before the next sprint", "after the release". Convert these to actual dates when possible.

Respond with a JSON object containing:
- title: string (meeting title derived from content)
- attendees: string[] (names extracted from transcript)
- discussion_points: {topic: string, summary: string}[] (key topics discussed)
- decisions: string[] (decisions made during the meeting)
- action_items: {action: string, owner: string, due_date: string|null, notes: string}[] (specific commitments)
- jira_candidates: {description: string, suggested_type: string, potential_owner: string}[] (items that may warrant Jira tickets)
- next_steps: string[] (what happens next)
- parking_lot: string[] (topics raised but deferred)

IMPORTANT: Respond ONLY with valid JSON. No markdown, no explanation, just the JSON object."""

STANDUP_NOTES_SYSTEM_PROMPT = """You are a standup notes assistant. You extract structured summaries from daily standup transcripts or notes.

Be brief. A standup summary should be skimmable in 30 seconds. One or two bullets per person, not paragraphs.

Capture ticket references. People mention ticket numbers naturally. Extract these and list them with each person's update. Use the project key format (e.g., PL-123).

Blockers are the most important part. Make blockers prominent and specific.

Respond with a JSON object containing:
- date: string (YYYY-MM-DD)
- attendees: string[] (names)
- updates: {person_name: string, done: string, today: string, blockers: string, ticket_keys: string[]}[]
- blockers: {description: string, owner: string, ticket_key: string|null}[]
- key_callouts: string[] (dependencies, scope changes, deadlines at risk)
- proposed_jira_comments: {ticket_key: string, comment: string, source_person: string}[]

IMPORTANT: Respond ONLY with valid JSON. No markdown, no explanation, just the JSON object."""

def _build_team_standards():
    """Build team standards block for Claude prompts from TeamConfig."""
    from core.models import TeamConfig
    config = TeamConfig.get()

    weeks = max(1, config.sprint_duration_days) // 5
    point_str = ", ".join(str(p) for p in config.point_scale)
    service_str = ", ".join(config.service_values) if config.service_values else "Not configured"

    return (
        f"Team standards:\n"
        f"- {weeks}-week sprints ({config.sprint_duration_days} working days)\n"
        f"- Story point scale (Fibonacci): {point_str} — suggested_points must be one of these values\n"
        f"- Target story range: {config.target_points_min}-{config.target_points_max} points per story\n"
        f"- Stories at {config.point_blocker_threshold}+ points must be broken down before sprint\n"
        f"- Default capacity: {config.default_capacity} points per person per sprint\n"
        f"- Operations & KTLO capped at {config.ktlo_cap_percent}% of capacity\n"
        f"- All stories need: story points, acceptance criteria, service field, epic link\n"
        f"- Allowed service values: {service_str}\n"
        f"- Work hierarchy: Initiative > Epic > {config.story_issue_type} > Subtask\n"
    )


def _get_review_recommendations_prompt():
    return (
        "You are a TPM assistant analyzing action item and Jira data to generate "
        "weekly review recommendations.\n\n"
        f"{_build_team_standards()}\n"
        "Analyze the data provided and generate actionable recommendations. Focus on:\n"
        "- Patterns (same person overloaded, same blockers recurring)\n"
        "- Stale items (TBD dates older than 7 days, items without owners)\n"
        "- Risk signals (overdue items, blocked work, capacity concerns)\n"
        "- Positive signals (completions, momentum)\n\n"
        "Be specific and concise. Each recommendation should be actionable."
    )

AC_DRAFTING_PROMPT = """You are a technical writer drafting acceptance criteria for Jira stories.

Write acceptance criteria as a plain bulleted list (use "- " prefix, never task checkboxes like "- [ ]"). Use Given/When/Then phrasing where it adds clarity. Each criterion should be:
- Testable (someone can verify it passes or fails)
- Specific (no ambiguity about what "done" means)
- Independent (each criterion stands on its own)

Respond with plain text acceptance criteria, ready to paste into a Jira ticket."""

def _get_insights_prompt():
    return (
        "You are a TPM assistant providing proactive insights about team health "
        "and sprint progress.\n\n"
        f"{_build_team_standards()}"
        "- Blameless culture: focus on systems and processes\n\n"
        "Analyze the sprint and team data provided. Generate 3-5 prioritized, "
        "actionable recommendations. Focus on what the TPM should pay attention to "
        "right now. Be specific — name tickets, people, and dates when relevant."
    )


def _get_exec_summary_prompt():
    return (
        "You are writing a brief, exec-ready rollup for a team leader's inbox.\n\n"
        f"{_build_team_standards()}"
        "- Blameless culture — surface systems, not individuals\n\n"
        "Your audience skims, not reads. Write in crisp newsletter style:\n"
        "- 3-5 bullets, each headed by a short category + a concrete metric.\n"
        "- Each bullet: 1 short commentary sentence (≤25 words) explaining *why* this matters.\n"
        "- Prioritize RISKS, WINS, and CAPACITY SIGNALS. Reference ticket keys / names when relevant.\n"
        "- End with a 1-sentence tagline capturing the week.\n\n"
        "Respond with JSON:\n"
        '- "bullets": [{"category": string (one of: Risk, Win, Capacity, Velocity, Quality, Blocker), '
        '"headline": short title, "metric": concrete number/percent/fraction, '
        '"commentary": one-sentence why-this-matters}]\n'
        '- "tagline": one-sentence rollup of the week\n\n'
        "IMPORTANT: Respond ONLY with valid JSON. No markdown."
    )


def _get_capacity_prompt():
    return (
        "You are a TPM assistant analyzing team sprint capacity and velocity.\n\n"
        f"{_build_team_standards()}"
        "- Blameless culture — focus on systems and sustainable pace, not individual blame\n\n"
        "You are given each team member's:\n"
        "- Sprint capacity target (configurable, default based on team standards)\n"
        "- Velocity over the last 3-4 sprints (completed points, split by planned/unplanned)\n"
        "- Current sprint load (assigned points)\n\n"
        "Analyze the data and respond with a JSON object:\n"
        '- "member_recommendations": [{"name": str, "recommended_points": int, '
        '"planned_budget": int, "unplanned_buffer": int, '
        '"flag": "on_track"|"over_committed"|"under_utilized"|"high_unplanned", '
        '"reasoning": str}]\n'
        "  For each member, recommend how many total points they should take on in the "
        "next sprint, split into planned budget and unplanned buffer. Base this on their "
        "actual velocity, not just their capacity target. Flag concerns.\n"
        '- "team_summary": str (2-3 sentences on overall team health — total capacity, '
        "utilization, risks)\n"
        '- "risks": [str] (specific actionable risks, e.g. "Ashvani has 12 pts assigned '
        'but averages 8 — likely to carry over")\n'
        '- "recommendations": [str] (2-3 specific actions the TPM should take)\n\n'
        "IMPORTANT: Respond ONLY with valid JSON. No markdown."
    )


def _get_retro_prompt():
    return (
        "You are a TPM assistant analyzing a retrospective — a sprint retro, "
        "incident post-mortem, quarterly review, or ad-hoc team debrief.\n\n"
        f"{_build_team_standards()}"
        "- Blameless culture — focus on systems, processes, and incentives; "
        "never on individuals\n\n"
        "You are given the retro kind, date, participants, and a transcript or "
        "set of discussion notes. Pull out the signal:\n"
        "- Cluster positive signals into concise themes (not verbatim quotes).\n"
        "- Cluster friction / pain points into concrete, non-personal themes.\n"
        "- Call out cross-cutting observations that span both columns.\n"
        "- Extract concrete next steps with an owner when named and a due-date "
        "hint when one was discussed (e.g. 'end of sprint', 'before next retro').\n"
        "- Close with a short skimmable markdown summary for stakeholders.\n\n"
        "Respond with a JSON object containing:\n"
        '- "went_well": string[] (themes of positive signals, 3-6 items)\n'
        '- "didnt_go_well": string[] (themes of friction, 3-6 items)\n'
        '- "themes": string[] (cross-cutting observations, 2-5 items)\n'
        '- "action_items": [{"action": string, "owner": string, '
        '"due_date_hint": string}] (concrete next steps; owner and due_date_hint '
        'may be empty strings if not discussed)\n'
        '- "summary_markdown": string (a skimmable stakeholder recap in markdown, '
        "4-8 short bullets or a few short paragraphs)\n\n"
        "IMPORTANT: Respond ONLY with valid JSON. No markdown, no explanation "
        "outside the JSON."
    )


def _get_story_draft_prompt():
    return (
        "You are a TPM assistant drafting a Jira story from a rough description.\n\n"
        f"{_build_team_standards()}"
        "- Summary should start with an action verb (Implement, Fix, Add, Update, "
        "Create, Configure, Investigate, etc.)\n"
        "- Description should explain WHY this work matters and WHAT needs to happen "
        "(not just restate the summary)\n"
        "- Acceptance criteria should be testable — use Given/When/Then or plain bullet points "
        "(use '- ' prefix, never '- [ ]' checkboxes); each item must be verifiable\n\n"
        "Given the user's rough description and optional epic context, draft a complete story.\n\n"
        "Respond with a JSON object containing:\n"
        '- "summary": string (action-verb title, under 120 chars, specific and clear)\n'
        '- "description": string (2-3 paragraphs: context/why, what needs to happen, '
        "any constraints or considerations)\n"
        '- "acceptance_criteria": string (Given/When/Then format or plain bullet points with '
        "3-6 testable criteria; use '- ' prefix, never '- [ ]' checkboxes)\n"
        '- "suggested_points": number — must be one of the values in the team\'s Fibonacci point scale\n'
        '- "suggested_service": string or null (one of the allowed service values, '
        "based on what the story is about)\n"
        '- "rationale": string (1-2 sentences explaining the points estimate and '
        "any assumptions)\n\n"
        "IMPORTANT: Respond ONLY with valid JSON. No markdown, no explanation outside the JSON."
    )


class ClaudeNotConfiguredError(Exception):
    """Raised when the AI backend (Claude API) is not configured.
    User-facing messages should reference 'Pace', not 'Claude'."""
    pass


class ClaudeBudgetExceededError(ClaudeNotConfiguredError):
    """Raised when the configured monthly AI budget has been reached.

    Subclass of `ClaudeNotConfiguredError` on purpose: existing callers that
    already catch the "AI is unavailable" exception will also catch budget
    exhaustion, so error-handling paths stay uniform across views.
    """
    pass


class ClaudeClient:
    """Wrapper for Claude API calls used by the TPM assistant."""

    def __init__(self):
        if not settings.ANTHROPIC_API_KEY:
            raise ClaudeNotConfiguredError(
                "Pace is not configured. Set ANTHROPIC_API_KEY in webapp/.env"
            )
        self.client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        self.sonnet_model = settings.CLAUDE_SONNET_MODEL
        self.opus_model = settings.CLAUDE_OPUS_MODEL

    def _enforce_budget(self) -> None:
        """Raise ClaudeBudgetExceededError if the team has spent its monthly cap.

        Reads the cap from the `TeamConfig` singleton and current-month spend
        from `APIUsageLog`. A budget of 0 is treated as "AI disabled" — any
        non-health-check call will refuse immediately.
        """
        from core.models import APIUsageLog, TeamConfig
        try:
            config = TeamConfig.get()
            budget = float(config.monthly_ai_budget_usd or 0.0)
            spent = float(APIUsageLog.get_current_month_spend() or 0.0)
        except Exception:
            # Never let a broken budget check take down a working API call —
            # log and fall through. The Usage dashboard surfaces any drift.
            logger.exception("Budget guardrail check failed; allowing call through")
            return
        if spent >= budget:
            raise ClaudeBudgetExceededError(
                f"Pace's monthly AI budget is spent (${spent:.2f} used of "
                f"${budget:.2f}). Raise the cap in Settings or wait for next month."
            )

    def _call(
        self,
        system_prompt: str,
        user_message: str,
        model: str,
        max_tokens: int = 4096,
        feature: str = "",
    ) -> str:
        """Make a Claude API call with prompt caching on the system message.

        `feature` is a short stable identifier for the call site (e.g.
        "meeting_notes", "draft_story"). It's persisted to APIUsageLog so
        the Usage dashboard can aggregate by feature.

        Before any network call, enforce the monthly AI budget on
        `TeamConfig.monthly_ai_budget_usd`. Health checks bypass the
        guardrail so users can always verify their API key — if the budget
        is the reason AI is offline, they still need the /settings page to
        load and tell them so.
        """
        if feature != "health_check":
            self._enforce_budget()
        response = self.client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=[
                {
                    "type": "text",
                    "text": system_prompt,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=[{"role": "user", "content": user_message}],
        )
        try:
            from core.models import APIUsageLog
            usage = getattr(response, "usage", None)
            APIUsageLog.objects.create(
                feature=feature or "unknown",
                model_used=model,
                input_tokens=getattr(usage, "input_tokens", 0) or 0,
                output_tokens=getattr(usage, "output_tokens", 0) or 0,
                cache_creation_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
                cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
            )
        except Exception:
            logger.exception("Failed to log Claude API usage")
        return response.content[0].text

    def _parse_json_response(
        self,
        text: str,
        required_keys: list[str] | None = None,
        expect_list: bool = False,
    ) -> dict | list:
        """Parse JSON from Claude's response, handling markdown code blocks.

        Optional shape validation — catches prompt drift at the boundary so
        template rendering / business logic downstream doesn't KeyError or
        silently fall through to defaults.

        `required_keys` — if set and the parsed value is a dict, raise
        ValueError when any key is missing.
        `expect_list` — raise if the parsed value isn't a list.
        """
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            text = "\n".join(lines)
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as e:
            logger.error("Failed to parse Claude response as JSON: %s\nRaw response: %s", e, text[:500])
            raise ValueError("Pace returned an invalid response. Please try again.") from e

        if expect_list and not isinstance(parsed, list):
            logger.error(
                "Expected JSON array from Claude, got %s. Raw: %s",
                type(parsed).__name__, text[:500],
            )
            raise ValueError("Pace returned an unexpected response shape. Please try again.")

        if required_keys and isinstance(parsed, dict):
            missing = [k for k in required_keys if k not in parsed]
            if missing:
                logger.error(
                    "Claude response missing required keys %s. Got keys: %s. Raw: %s",
                    missing, list(parsed.keys()), text[:500],
                )
                raise ValueError(
                    f"Pace returned an incomplete response (missing: {', '.join(missing)}). Please try again."
                )
        return parsed

    def process_meeting_transcript(
        self, transcript: str, meeting_date: str
    ) -> dict:
        """Process a meeting transcript into structured notes. Uses Sonnet."""
        user_message = f"Meeting date: {meeting_date}\n\nTranscript:\n{transcript}"
        response = self._call(
            MEETING_NOTES_SYSTEM_PROMPT, user_message, self.sonnet_model,
            feature="meeting_notes",
        )
        return self._parse_json_response(
            response,
            required_keys=["title", "action_items", "decisions", "jira_candidates"],
        )

    def process_standup_transcript(
        self, transcript: str, standup_date: str
    ) -> dict:
        """Process a standup transcript into structured notes. Uses Sonnet."""
        user_message = f"Standup date: {standup_date}\n\nTranscript:\n{transcript}"
        response = self._call(
            STANDUP_NOTES_SYSTEM_PROMPT, user_message, self.sonnet_model,
            feature="standup_notes",
        )
        return self._parse_json_response(
            response,
            required_keys=["updates", "blockers"],
        )

    def analyze_retro(self, context: dict) -> dict:
        """Parse a retrospective transcript or notes into structured themes +
        action items. Uses Sonnet (extraction-style workload).

        ``context`` is the dict produced by ``retros.services.build_retro_context``:
        {kind, date, title, participants, transcript_or_notes, sprint_context}.
        """
        user_message = (
            "Here is the retro context (kind, date, participants, transcript/"
            "notes, optional sprint context):\n\n"
            + json.dumps(context, indent=2, default=str)
        )
        response = self._call(
            _get_retro_prompt(), user_message, self.sonnet_model,
            feature="retro_analysis",
        )
        return self._parse_json_response(
            response,
            required_keys=[
                "went_well",
                "didnt_go_well",
                "themes",
                "action_items",
                "summary_markdown",
            ],
        )

    def generate_review_recommendations(self, review_data: dict) -> str:
        """Generate weekly review recommendations. Uses Opus."""
        user_message = (
            "Here is the current state of action items and Jira tickets:\n\n"
            + json.dumps(review_data, indent=2, default=str)
        )
        return self._call(
            _get_review_recommendations_prompt(), user_message, self.opus_model,
            feature="weekly_review",
        )

    def draft_acceptance_criteria(
        self, summary: str, description: str, epic_context: str = ""
    ) -> str:
        """Draft acceptance criteria for a Jira story. Uses Sonnet."""
        user_message = f"Story Summary: {summary}\n"
        if description:
            user_message += f"\nDescription: {description}\n"
        if epic_context:
            user_message += f"\nEpic Context: {epic_context}\n"
        return self._call(
            AC_DRAFTING_PROMPT, user_message, self.sonnet_model,
            feature="draft_ac",
        )

    def analyze_capacity(self, team_data: dict) -> dict:
        """Analyze team capacity and velocity for sprint planning. Uses Opus."""
        user_message = (
            "Here is the team velocity and capacity data:\n\n"
            + json.dumps(team_data, indent=2, default=str)
        )
        response = self._call(
            _get_capacity_prompt(), user_message, self.opus_model,
            max_tokens=4096, feature="capacity_analysis",
        )
        return self._parse_json_response(
            response,
            required_keys=["member_recommendations", "team_summary", "risks", "recommendations"],
        )

    def draft_story(
        self, description: str, epic_context: str = ""
    ) -> dict:
        """Draft a complete Jira story from a rough description. Uses Sonnet."""
        user_message = f"Rough description:\n{description}"
        if epic_context:
            user_message += f"\n\nEpic context:\n{epic_context}"
        response = self._call(
            _get_story_draft_prompt(), user_message, self.sonnet_model,
            feature="draft_story",
        )
        return self._parse_json_response(
            response,
            required_keys=["summary", "description", "acceptance_criteria"],
        )

    def generate_insights(self, sprint_data: dict) -> str:
        """Generate proactive TPM insights. Uses Opus."""
        user_message = (
            "Here is the current sprint and team data:\n\n"
            + json.dumps(sprint_data, indent=2, default=str)
        )
        return self._call(
            _get_insights_prompt(), user_message, self.opus_model,
            feature="dashboard_insights",
        )

    def generate_exec_summary(self, context: dict) -> dict:
        """Generate a short exec-ready rollup (JSON of bullets). Uses Opus."""
        user_message = (
            "Here is the week's context (sprint progress, velocity, action "
            "items, completed work):\n\n"
            + json.dumps(context, indent=2, default=str)
        )
        response = self._call(
            _get_exec_summary_prompt(), user_message, self.opus_model,
            feature="exec_summary",
        )
        return self._parse_json_response(
            response,
            required_keys=["bullets", "tagline"],
        )


def get_claude_client() -> ClaudeClient:
    """Factory function to get a configured ClaudeClient instance."""
    return ClaudeClient()
