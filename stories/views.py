import asyncio
import logging

from django.conf import settings as django_settings
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.jira_client import JiraNotConfiguredError, get_jira_client

from .models import StoryAudit
from .services import (
    apply_acceptance_criteria,
    apply_description,
    apply_service,
    apply_story_points,
    create_jira_story,
    get_available_sprints,
    get_recent_epics,
    get_service_values,
)
from .tasks import (
    analyze_backlog_task,
    audit_stories_task,
    draft_story_task,
    regenerate_audit_recommendations_task,
)

logger = logging.getLogger(__name__)


def review(request):
    """Story quality audit form. On POST, creates a StoryAudit and redirects
    to the audit detail page (which polls for completion)."""
    if request.method == "POST":
        scope = request.POST.get("scope", "sprint")
        scope_value = request.POST.get("scope_value", "").strip()
        if scope == "sprint":
            scope_value = request.POST.get("sprint_id", "")

        audit = StoryAudit.objects.create(
            kind="audit", scope=scope, scope_value=scope_value,
            status=StoryAudit.STATUS_PENDING,
        )
        audit_stories_task.enqueue(audit_id=audit.pk)
        return redirect("stories:audit_detail", pk=audit.pk)

    # GET — shell renders instantly; the sprint dropdown is populated via
    # stories:sprint_options_fragment after page load.
    return render(
        request,
        "stories/review.html",
        {
            "sprints": None,  # loaded via fragment
            "selected_scope": "sprint",
            "selected_value": "",
        },
    )


def sprint_options_fragment(request):
    """Render <option> elements for the sprint dropdown on the audit form."""
    sprints = []
    try:
        sprints = asyncio.run(get_available_sprints())
    except JiraNotConfiguredError:
        pass
    except Exception:
        logger.exception("Failed to fetch sprints")
    return render(
        request,
        "stories/partials/sprint_options.html",
        {"sprints": sprints},
    )


def sprint_epic_options_fragment(request):
    """Render sprint + epic <option> groups for the create_story form."""
    sprints = []
    epics = []
    try:
        sprints = asyncio.run(get_available_sprints())
    except Exception:
        logger.debug("Could not fetch sprints for story creator")
    try:
        epics = asyncio.run(get_recent_epics())
    except Exception:
        logger.debug("Could not fetch epics for story creator")
    return render(
        request,
        "stories/partials/sprint_epic_options.html",
        {"sprints": sprints, "epics": epics},
    )


def sprint_planning(request):
    """Unified sprint planning surface. Aggregates three sections that each
    load their own HTMX fragment:
      1. Team workload (reuses jira_integration:team_workload_fragment)
      2. Latest backlog analysis (StoryAudit kind=backlog)
      3. Latest capacity insight (CapacityInsight)

    Button actions are wired to enqueue fresh runs of each analysis.
    """
    latest_backlog = (
        StoryAudit.objects
        .filter(kind="backlog", status=StoryAudit.STATUS_PROCESSED)
        .first()
    )
    latest_backlog_running = (
        StoryAudit.objects
        .filter(kind="backlog")
        .exclude(status=StoryAudit.STATUS_PROCESSED)
        .exclude(status=StoryAudit.STATUS_FAILED)
        .first()
    )
    from jira_integration.models import CapacityInsight
    latest_capacity = (
        CapacityInsight.objects
        .filter(status=CapacityInsight.STATUS_PROCESSED)
        .first()
    )

    return render(
        request,
        "stories/planning.html",
        {
            "latest_backlog": latest_backlog,
            "latest_backlog_running": latest_backlog_running,
            "latest_capacity": latest_capacity,
        },
    )


def audit_detail(request, pk):
    """Detail page for a StoryAudit. Shell renders the header; body partial
    shows a loader while pending/processing, results when processed."""
    audit = get_object_or_404(StoryAudit, pk=pk)
    return render(request, "stories/audit_detail.html", {"audit": audit})


def audit_detail_fragment(request, pk):
    """Polling fragment for StoryAudit status."""
    from core.models import TeamConfig
    audit = get_object_or_404(StoryAudit, pk=pk)
    config = TeamConfig.get()
    return render(request, "stories/partials/audit_body.html", {
        "audit": audit,
        "point_scale": config.point_scale or [1, 2, 3, 5, 8, 13],
    })


def regenerate_audit_recommendations(request, pk):
    """Re-enqueue just the Claude recommendation step on an existing audit."""
    if request.method != "POST":
        return HttpResponse(status=405)
    audit = get_object_or_404(StoryAudit, pk=pk, kind="audit")
    audit.status = StoryAudit.STATUS_PROCESSING
    audit.save(update_fields=["status"])
    regenerate_audit_recommendations_task.enqueue(audit_id=audit.pk)
    return redirect("stories:audit_detail", pk=audit.pk)


def apply_fix(request):
    """HTMX endpoint to apply a recommended fix to a Jira issue."""
    from core.responses import inline_error, inline_success, inline_warning
    if request.method != "POST":
        return HttpResponse(status=405)

    issue_key = request.POST.get("issue_key", "")
    fix_type = request.POST.get("fix_type", "")
    value = request.POST.get("value", "")

    try:
        if fix_type == "set_points":
            points = int(value)
            from core.models import TeamConfig
            _config = TeamConfig.get()
            if _config.point_scale and points not in [int(p) for p in _config.point_scale]:
                scale_str = ", ".join(str(p) for p in _config.point_scale)
                return inline_error(f"Invalid points value — use Fibonacci scale: {scale_str}", status=400)
            try:
                asyncio.run(apply_story_points(issue_key, points))
            except Exception as e:
                body = getattr(getattr(e, "response", None), "text", "") or ""
                if "cannot be set" in body or "not on the appropriate screen" in body:
                    return inline_warning(
                        f"Pace can't set points on {issue_key} — "
                        "this issue type may not support story points. "
                        "Try editing in Jira directly."
                    )
                raise
            return inline_success(f"Set {issue_key} to {int(points)} points")

        if fix_type in ("draft_ac", "draft_description"):
            if fix_type == "draft_ac":
                asyncio.run(apply_acceptance_criteria(issue_key, value))
                label = "AC"
            else:
                asyncio.run(apply_description(issue_key, value))
                label = "description"
            return inline_success(f"Applied {label} to {issue_key}")

        if fix_type == "migrate_ac":
            text = (value or "").strip()
            if not text:
                return inline_error("AC text required", status=400)
            asyncio.run(apply_acceptance_criteria(issue_key, text))
            return inline_success(
                f"Moved AC to dedicated field on {issue_key}.",
                extra_html='<span class="text-gray-500">Description text was not modified.</span>',
            )

        if fix_type == "set_service":
            try:
                asyncio.run(apply_service(issue_key, value))
            except Exception as e:
                body = getattr(getattr(e, "response", None), "text", "") or ""
                if "cannot be set" in body or "not on the appropriate screen" in body:
                    return inline_warning(
                        f"Pace can't set the service field on {issue_key} — "
                        "it may not be on the appropriate Jira screen. "
                        "Try editing in Jira directly."
                    )
                raise
            return inline_success(f"Set {issue_key} service to {value}")

        return inline_error("Unknown fix type", status=400)
    except Exception:
        logger.exception(f"Failed to apply fix to {issue_key}")
        return inline_error(f"Failed to update {issue_key}")


def backlog_action(request):
    """HTMX endpoint: apply a backlog review recommendation."""
    if request.method != "POST":
        return HttpResponse(status=405)

    action = request.POST.get("action", "")
    # Support single or multiple issue keys (for bulk actions)
    issue_keys = request.POST.getlist("issue_key")
    issue_key = issue_keys[0] if issue_keys else ""

    try:
        from core.models import TeamConfig
        config = TeamConfig.get()
        todo_names = {config.safe_workflow_statuses()[0].lower()}
        todo_names |= {"todo", "open", "backlog"}
        close_names = {s.lower() for s in config.safe_closed_statuses()} | {"resolve"}

        jira = get_jira_client()

        if action == "move_to_todo" and issue_key:
            transitions = asyncio.run(jira.get_transitions(issue_key))
            todo_transition = next(
                (t for t in transitions if t["name"].lower() in todo_names),
                None,
            )
            if todo_transition:
                asyncio.run(jira.transition_issue(issue_key, todo_transition["id"]))
                return HttpResponse(
                    f'<span class="inline-flex items-center gap-1 text-xs text-green-700">'
                    f'<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">'
                    f'<path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/>'
                    f'</svg> {issue_key} moved to To Do</span>'
                )
            return HttpResponse(
                f'<span class="text-xs text-yellow-600">No "To Do" transition available for {issue_key}</span>'
            )

        elif action == "move_to_sprint" and issue_keys:
            sprint_name = request.POST.get("sprint_name", "")
            sprints = asyncio.run(get_available_sprints())
            target = next((s for s in sprints if s["name"] == sprint_name), None)
            if not target:
                target = next((s for s in sprints if s["state"] == "active"), None)
            if target:
                asyncio.run(jira._post(
                    f"/rest/agile/1.0/sprint/{target['id']}/issue",
                    {"issues": issue_keys},
                ))
                count = len(issue_keys)
                label = issue_keys[0] if count == 1 else f"{count} stories"
                return HttpResponse(
                    f'<span class="inline-flex items-center gap-1 text-xs text-green-700">'
                    f'<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">'
                    f'<path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/>'
                    f'</svg> {label} added to {target["name"]}</span>'
                )
            return HttpResponse(
                f'<span class="text-xs text-yellow-600">No active sprint found</span>'
            )

        elif action == "close_issue" and issue_key:
            transitions = asyncio.run(jira.get_transitions(issue_key))
            close_transition = next(
                (t for t in transitions if t["name"].lower() in close_names),
                None,
            )
            if close_transition:
                asyncio.run(jira.transition_issue(issue_key, close_transition["id"]))
                return HttpResponse(
                    f'<span class="inline-flex items-center gap-1 text-xs text-done">'
                    f'<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">'
                    f'<path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/>'
                    f'</svg> {issue_key} closed</span>'
                )
            return HttpResponse(
                f'<span class="text-xs text-pending">No close transition available for {issue_key}</span>'
            )

        return HttpResponse('<span class="text-xs text-blocked">Unknown action</span>', status=400)

    except Exception:
        logger.exception(f"Backlog action failed: {action} on {issue_key}")
        return HttpResponse(
            f'<span class="text-xs text-red-600">Failed to {action} {issue_key}</span>',
            status=500,
        )


def backlog_review(request):
    """Pace-powered strategic backlog analysis. POST creates a StoryAudit and
    redirects to the audit detail page (polls for completion)."""
    if request.method == "POST":
        audit = StoryAudit.objects.create(
            kind="backlog",
            input_payload={"sprint_context": True},
            status=StoryAudit.STATUS_PENDING,
        )
        analyze_backlog_task.enqueue(audit_id=audit.pk)
        return redirect("stories:audit_detail", pk=audit.pk)

    return render(request, "stories/backlog_review.html", {"results": None})


# -------------------------------------------------------------------
# Story Creator
# -------------------------------------------------------------------


def create_story(request):
    """Story creator page — describe, draft with AI, review, submit."""
    if request.method == "POST":
        # Submit the story to Jira
        summary = request.POST.get("summary", "").strip()
        description = request.POST.get("description", "").strip()
        acceptance_criteria = request.POST.get("acceptance_criteria", "").strip()
        story_points = request.POST.get("story_points", "")
        service = request.POST.get("service", "")
        epic_key = request.POST.get("epic_key", "")
        sprint_id = request.POST.get("sprint_id", "")

        if not summary:
            messages.error(request, "Pace needs a summary to work with!")
            return redirect("stories:create_story")

        try:
            result = asyncio.run(create_jira_story(
                summary=summary,
                description=description,
                acceptance_criteria=acceptance_criteria,
                story_points=int(story_points) if story_points else None,
                service=service,
                epic_key=epic_key,
                sprint_id=int(sprint_id) if sprint_id else None,
            ))
            issue_key = result.get("key", "")

            # If the user came in from a standup note, stamp the note with the
            # resulting Jira key so the standup row can show the promotion.
            source_note_id = request.POST.get("source_standup_note_id", "")
            if source_note_id:
                try:
                    from standups.models import StandupNote
                    StandupNote.objects.filter(pk=int(source_note_id)).update(
                        promoted_jira_key=issue_key
                    )
                except (ValueError, TypeError):
                    # Bad id — don't block the main flow over a stamping hiccup.
                    logger.debug("Invalid source_standup_note_id on create_story")

            messages.success(request, f"Pace drafted {issue_key}! Go give it a look.")
            return redirect("jira_integration:issue_detail", key=issue_key)
        except JiraNotConfiguredError:
            messages.warning(request, "Pace needs his Jira collar — configure it in Settings!")
            return redirect("stories:create_story")
        except Exception:
            logger.exception("Failed to create story")
            messages.error(request, "Pace couldn't draft that one. Check the fields and try again!")
            return redirect("stories:create_story")

    # GET — shell renders instantly; the sprint + epic dropdowns load via
    # stories:sprint_epic_options_fragment after page load.
    prefill = request.GET.get("description", "")
    source_standup_note_id = request.GET.get("source_standup_note_id", "")

    return render(
        request,
        "stories/create.html",
        {
            "sprints": None,  # loaded via fragment
            "epics": None,
            "service_values": get_service_values(),
            "prefill_description": prefill,
            "source_standup_note_id": source_standup_note_id,
        },
    )


def draft_story(request):
    """HTMX endpoint: AI drafts a story from a rough description.

    Creates a StoryAudit stub and returns a polling wrapper. Under
    ImmediateBackend the task runs inline and the swap is instant.
    """
    if request.method != "POST":
        return HttpResponse(status=405)

    rough_description = request.POST.get("rough_description", "").strip()
    epic_key = request.POST.get("epic_key", "")
    sprint_id = request.POST.get("sprint_id", "")
    source_standup_note_id = request.POST.get("source_standup_note_id", "")

    if not rough_description:
        return HttpResponse(
            '<div class="p-4 bg-yellow-50 rounded-lg text-sm text-yellow-800">'
            "Please enter a description of what you need.</div>"
        )

    if not django_settings.ANTHROPIC_API_KEY:
        return HttpResponse(
            '<div class="p-4 bg-yellow-50 rounded-lg text-sm text-yellow-800">'
            "Pace is not configured. Set ANTHROPIC_API_KEY in webapp/.env</div>"
        )

    audit = StoryAudit.objects.create(
        kind="draft",
        input_payload={
            "rough_description": rough_description,
            "epic_key": epic_key,
            "sprint_id": sprint_id,
            "source_standup_note_id": source_standup_note_id,
        },
        status=StoryAudit.STATUS_PENDING,
    )
    draft_story_task.enqueue(audit_id=audit.pk)
    audit.refresh_from_db()
    return render(
        request,
        "stories/partials/draft_wrapper.html",
        _draft_wrapper_context(audit),
    )


def draft_story_fragment(request, pk):
    """Polling fragment for a draft_story task."""
    audit = get_object_or_404(StoryAudit, pk=pk, kind="draft")
    return render(
        request,
        "stories/partials/draft_wrapper.html",
        _draft_wrapper_context(audit),
    )


def create_from_draft(request, pk):
    """HTMX endpoint: take a completed draft StoryAudit + the user's edits,
    create the Jira issue, and record the resulting key on the audit.

    Replaces the form in-place with a success receipt linking to the new issue.
    """
    if request.method != "POST":
        return HttpResponse(status=405)

    audit = get_object_or_404(StoryAudit, pk=pk, kind="draft")

    summary = request.POST.get("summary", "").strip()
    description = request.POST.get("description", "").strip()
    acceptance_criteria = request.POST.get("acceptance_criteria", "").strip()
    story_points = request.POST.get("story_points", "")
    service = request.POST.get("service", "")
    epic_key = request.POST.get("epic_key", "")
    sprint_id = request.POST.get("sprint_id", "")

    if not summary:
        return HttpResponse(
            '<div class="p-4 bg-yellow-50 rounded-lg text-sm text-yellow-800">'
            "Pace needs a summary to work with!</div>",
            status=400,
        )

    try:
        result = asyncio.run(create_jira_story(
            summary=summary,
            description=description,
            acceptance_criteria=acceptance_criteria,
            story_points=int(story_points) if story_points else None,
            service=service,
            epic_key=epic_key,
            sprint_id=int(sprint_id) if sprint_id else None,
        ))
    except JiraNotConfiguredError:
        return HttpResponse(
            '<div class="p-4 bg-yellow-50 rounded-lg text-sm text-yellow-800">'
            "Pace needs his Jira collar — configure it in Settings.</div>",
            status=400,
        )
    except Exception:
        logger.exception("Failed to create story from draft %s", pk)
        return HttpResponse(
            '<div class="p-4 bg-red-50 rounded-lg text-sm text-red-700">'
            "Pace couldn't file the ticket. Try again or create it manually.</div>",
            status=500,
        )

    issue_key = result.get("key", "")
    audit.created_issue_key = issue_key
    audit.save(update_fields=["created_issue_key"])

    # If the draft originated from a standup note, stamp it so the standup
    # row can show the promotion. Pull from POST first (hidden input wins if
    # the user tinkered) then fall back to what we stashed on the audit.
    source_note_id = (
        request.POST.get("source_standup_note_id", "").strip()
        or (audit.input_payload or {}).get("source_standup_note_id", "")
    )
    if source_note_id:
        try:
            from standups.models import StandupNote
            StandupNote.objects.filter(pk=int(source_note_id)).update(
                promoted_jira_key=issue_key
            )
        except (ValueError, TypeError):
            logger.debug("Invalid source_standup_note_id on create_from_draft")

    issue_url = reverse("jira_integration:issue_detail", kwargs={"key": issue_key})
    return HttpResponse(
        f'<div class="p-4 bg-green-50 border border-green-200 rounded-lg text-sm text-green-800">'
        f'<span class="inline-flex items-center gap-2">'
        f'<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">'
        f'<path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/>'
        f'</svg>'
        f'Created <a href="{issue_url}" class="font-semibold underline">{issue_key}</a>'
        f'</span></div>'
    )


def _draft_wrapper_context(audit):
    """Build context for the draft wrapper. Fetches sprint/epic dropdown data
    only when the audit is terminal (pending renders don't need it)."""
    ctx = {"audit": audit}
    if audit.is_terminal and audit.status == StoryAudit.STATUS_PROCESSED:
        try:
            ctx["draft_sprints"] = asyncio.run(get_available_sprints())
        except Exception:
            ctx["draft_sprints"] = []
        try:
            ctx["draft_epics"] = asyncio.run(get_recent_epics())
        except Exception:
            ctx["draft_epics"] = []
        ctx["draft_service_values"] = get_service_values()
        # Forward the originating standup note (if any) so the inner form
        # can keep it alive across the draft → create hop.
        ctx["source_standup_note_id"] = (
            (audit.input_payload or {}).get("source_standup_note_id", "")
        )
    return ctx
