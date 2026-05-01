import logging

from django.tasks import task

from core.task_utils import run_async, track_status

logger = logging.getLogger(__name__)


@task()
def audit_stories_task(audit_id: int) -> int:
    from .models import StoryAudit
    from .services import audit_stories

    audit = StoryAudit.objects.get(pk=audit_id)
    with track_status(audit):
        from .services import generate_recommendations
        data = run_async(audit_stories(audit.scope, audit.scope_value))
        # generate_recommendations calls Claude+ORM — must run sync, outside run_async
        data["stories"] = generate_recommendations(data["stories"])
        audit.result_json = data
        audit.save(update_fields=["result_json"])
    return audit.pk


@task()
def regenerate_audit_recommendations_task(audit_id: int) -> int:
    """Re-run just the Claude recommendation step on an existing audit's
    stories. Used when Claude's first pass failed (e.g. token truncation)
    and we don't want to redo the full Jira fetch.
    """
    from .models import StoryAudit
    from .services import generate_recommendations

    audit = StoryAudit.objects.get(pk=audit_id)
    with track_status(audit):
        stories = (audit.result_json or {}).get("stories", [])
        if stories:
            updated = generate_recommendations(stories)
            audit.result_json["stories"] = updated
            audit.save(update_fields=["result_json"])
    return audit.pk


@task()
def analyze_backlog_task(audit_id: int) -> int:
    from .models import StoryAudit
    from .services import analyze_backlog

    audit = StoryAudit.objects.get(pk=audit_id)
    sprint_context = audit.input_payload.get("sprint_context", True)
    with track_status(audit):
        results = run_async(analyze_backlog(sprint_context=sprint_context))
        audit.result_json = results
        audit.save(update_fields=["result_json"])
    return audit.pk


@task()
def draft_story_task(audit_id: int) -> int:
    from core.claude_client import get_claude_client
    from core.jira_client import get_jira_client

    from .models import StoryAudit

    audit = StoryAudit.objects.get(pk=audit_id)
    rough_description = audit.input_payload.get("rough_description", "")
    epic_key = audit.input_payload.get("epic_key", "")
    sprint_id = audit.input_payload.get("sprint_id", "")

    with track_status(audit):
        epic_context = ""
        if epic_key:
            try:
                jira = get_jira_client()

                async def _fetch():
                    return await jira.get_issue(
                        epic_key, fields=["summary", "description"]
                    )

                raw = run_async(_fetch())
                fields = raw.get("fields", {})
                epic_summary = fields.get("summary", "")
                epic_desc = jira._extract_text_from_adf(fields.get("description", {}))
                epic_context = f"Epic: {epic_key} — {epic_summary}\n{epic_desc[:500]}"
            except Exception:
                logger.debug("Could not fetch epic context for %s", epic_key)

        claude = get_claude_client()
        draft = claude.draft_story(rough_description, epic_context)
        audit.result_json = {
            "draft": draft,
            "selected_epic": epic_key,
            "selected_sprint": sprint_id,
        }
        audit.save(update_fields=["result_json"])

    return audit.pk
