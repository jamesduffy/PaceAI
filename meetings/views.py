import asyncio
import csv
import json
import logging

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from core.jira_client import JiraNotConfiguredError, get_jira_client

from .forms import TranscriptUploadForm
from .models import ActionItem, Meeting
from .services import create_pending_meeting
from .tasks import process_transcript_task, reprocess_meeting_task

logger = logging.getLogger(__name__)

MAX_UPLOAD_SIZE = 10 * 1024 * 1024  # 10MB


def meeting_list(request):
    from django.db.models import Count

    # Filter by kind: "oneonone" shows only 1:1s, "general" shows only regular
    # meetings, anything else (including missing) shows everything. The tab
    # UI in list.html exposes "all" / "general" / "oneonone".
    kind_filter = request.GET.get("kind", "").strip()
    valid_kinds = {choice[0] for choice in Meeting.KIND_CHOICES}

    meetings = Meeting.objects.annotate(action_items_count=Count("action_items"))
    if kind_filter in valid_kinds:
        meetings = meetings.filter(kind=kind_filter)
    meetings = meetings.order_by("-date", "-created_at")

    paginator = Paginator(meetings, 20)
    page_number = request.GET.get("page", 1)
    page_obj = paginator.get_page(page_number)
    return render(
        request,
        "meetings/list.html",
        {
            "meetings": page_obj,
            "page_obj": page_obj,
            "current_kind": kind_filter,
        },
    )


def upload(request):
    if request.method == "GET":
        return redirect("transcripts:pull")

    if request.method == "POST":
        form = TranscriptUploadForm(request.POST, request.FILES)
        if form.is_valid():
            # Check file size before reading
            if request.FILES.get("transcript_file"):
                if request.FILES["transcript_file"].size > MAX_UPLOAD_SIZE:
                    messages.error(request, "Whoa, that's too big for Pace to carry! Max 10MB.")
                    return redirect("meetings:upload")

            # Get transcript text from paste or file
            transcript = form.cleaned_data.get("transcript_text", "").strip()
            if not transcript and form.cleaned_data.get("transcript_file"):
                transcript = (
                    form.cleaned_data["transcript_file"].read().decode("utf-8", errors="replace")
                )

            title = form.cleaned_data.get("title", "")
            meeting_date = form.cleaned_data["date"].isoformat()

            if not settings.ANTHROPIC_API_KEY:
                messages.warning(
                    request,
                    "Pace needs his API collar — set ANTHROPIC_API_KEY in webapp/.env",
                )
                return redirect("meetings:upload")

            # Create stub row, enqueue the task, redirect to the id-based detail.
            # Under ImmediateBackend the task runs inline so the detail page renders
            # finished content on first load. Under a real backend the detail page
            # polls the fragment until status is terminal.
            meeting = create_pending_meeting(transcript, meeting_date, title)
            process_transcript_task.enqueue(meeting_id=meeting.pk)
            return redirect("meetings:detail_by_id", pk=meeting.pk)
    else:
        form = TranscriptUploadForm()

    return render(request, "meetings/upload.html", {"form": form})


def meeting_detail(request, slug):
    meeting = get_object_or_404(Meeting, slug=slug)
    return _render_meeting_detail(request, meeting)


def meeting_detail_by_id(request, pk):
    """Detail page accessible by pk. Used while the meeting is still pending
    (the slug gets rewritten after processing)."""
    meeting = get_object_or_404(Meeting, pk=pk)
    return _render_meeting_detail(request, meeting)


def _candidate_drafts_for_meeting(meeting):
    """Return {candidate_index: StoryAudit} of all drafts sourced from this meeting.

    Used to render "already drafted / already filed" state next to each
    jira_candidate. Picks the most recent draft per candidate index.
    """
    from stories.models import StoryAudit

    drafts = (
        StoryAudit.objects
        .filter(kind="draft", input_payload__source__meeting_id=meeting.pk)
        .order_by("-created_at")
    )
    by_index = {}
    for audit in drafts:
        idx = (audit.input_payload or {}).get("source", {}).get("candidate_index")
        if idx is None:
            continue
        # Newest wins (ordering is -created_at, so first seen is newest).
        by_index.setdefault(int(idx), audit)
    return by_index


def _render_meeting_detail(request, meeting):
    action_items = meeting.action_items.all()
    return render(
        request,
        "meetings/detail.html",
        {
            "meeting": meeting,
            "action_items": action_items,
            "candidate_drafts": _candidate_drafts_for_meeting(meeting),
        },
    )


def meeting_detail_fragment(request, pk):
    """HTMX fragment that lazy_load.html polls while a meeting is pending.
    Returns the inner body (<div id="meeting-body">) either as a loader (still
    pending/processing — keeps hx-trigger so polling continues) or as the
    rendered content (terminal state — no hx-trigger, polling stops).
    """
    meeting = get_object_or_404(Meeting, pk=pk)
    action_items = meeting.action_items.all()
    return render(
        request,
        "meetings/partials/detail_body.html",
        {
            "meeting": meeting,
            "action_items": action_items,
            "candidate_drafts": _candidate_drafts_for_meeting(meeting),
        },
    )


def reprocess_meeting_view(request, slug):
    """Reprocess a meeting transcript with Pace, using previous notes as context."""
    if request.method != "POST":
        return HttpResponse(status=405)

    meeting = get_object_or_404(Meeting, slug=slug)

    if not meeting.raw_transcript:
        messages.warning(request, "Pace needs a transcript to reprocess! This meeting has none.")
        return redirect("meetings:detail", slug=slug)

    if not settings.ANTHROPIC_API_KEY:
        messages.warning(request, "Pace needs his API collar — set ANTHROPIC_API_KEY in webapp/.env")
        return redirect("meetings:detail", slug=slug)

    meeting.status = Meeting.STATUS_PROCESSING
    meeting.save(update_fields=["status"])
    reprocess_meeting_task.enqueue(meeting_id=meeting.pk)
    return redirect("meetings:detail_by_id", pk=meeting.pk)


def action_items_list(request):
    """List all action items with filters."""
    items = ActionItem.objects.select_related("source_meeting", "source_standup")

    # Filters
    status = request.GET.get("status", "open")
    if status and status != "all":
        items = items.filter(status=status)

    owner = request.GET.get("owner", "")
    if owner:
        items = items.filter(owner__icontains=owner)

    overdue_only = request.GET.get("overdue") == "true"
    if overdue_only:
        from django.utils import timezone

        items = items.filter(
            status="open", due_date__lt=timezone.now().date()
        )

    # Get distinct owners for filter dropdown
    owners = (
        ActionItem.objects.exclude(owner="")
        .values_list("owner", flat=True)
        .distinct()
        .order_by("owner")
    )

    paginator = Paginator(items, 50)
    page_number = request.GET.get("page", 1)
    page_obj = paginator.get_page(page_number)

    # Build preserved query params string (exclude 'page' itself)
    preserved_parts = []
    for key in request.GET:
        if key != "page":
            preserved_parts.append(f"{key}={request.GET[key]}")
    preserved_params = "&".join(preserved_parts)

    context = {
        "items": page_obj,
        "page_obj": page_obj,
        "preserved_params": preserved_params,
        "owners": owners,
        "current_status": status,
        "current_owner": owner,
        "overdue_only": overdue_only,
    }

    # Return partial for HTMX requests (but not boosted navigation)
    is_htmx = request.headers.get("HX-Request")
    is_boosted = request.headers.get("HX-Boosted")
    if is_htmx and not is_boosted:
        return render(request, "partials/action_items_table.html", context)

    return render(request, "meetings/action_items.html", context)


def action_item_update(request, pk):
    """HTMX endpoint to update an action item inline."""
    item = get_object_or_404(ActionItem, pk=pk)

    if request.method == "POST":
        field = request.POST.get("field")
        value = request.POST.get("value", "")

        if field == "status":
            item.status = value
            if value == "completed":
                from django.utils import timezone

                item.completed_date = timezone.now().date()
            elif value == "open":
                item.completed_date = None
            item.save()
        elif field == "owner":
            item.owner = value
            item.save()
        elif field == "due_date":
            from datetime import date as date_type
            item.due_date = date_type.fromisoformat(value) if value else None
            item.save()
        elif field == "action":
            item.action = value
            item.save()
        elif field == "jira_ticket_key":
            item.jira_ticket_key = value
            item.save()

    # Return the updated row with a toast trigger so the user sees feedback
    response = render(
        request, "partials/action_item_row.html", {"item": item}
    )
    response["HX-Trigger"] = json.dumps({"showToast": {"message": "Fetched!", "type": "success"}})
    return response


def action_item_delete(request, pk):
    """HTMX endpoint: delete an action item."""
    if request.method != "POST":
        return HttpResponse(status=405)

    item = get_object_or_404(ActionItem, pk=pk)
    item.delete()
    # Return empty content so the row disappears
    return HttpResponse("")


def action_item_jira_search(request, pk):
    """HTMX endpoint: search Jira issues to link to an action item."""
    item = get_object_or_404(ActionItem, pk=pk)
    query = request.GET.get("q", "").strip()

    if len(query) < 2:
        return HttpResponse(
            '<p class="text-xs text-muted py-1">Type at least 2 characters to search.</p>'
        )

    try:
        jira = get_jira_client()
        project_key = settings.JIRA_PROJECT_KEY
        jql = (
            f'project = {project_key} AND summary ~ "{query}" '
            f"ORDER BY updated DESC"
        )
        raw_issues = asyncio.run(jira.search_jql(jql, max_results=5))
        results = [jira.extract_issue_data(i) for i in raw_issues]

        return render(
            request,
            "partials/action_item_jira_search.html",
            {"results": results, "item": item},
        )
    except JiraNotConfiguredError:
        return HttpResponse(
            '<p class="text-xs text-pending py-1">Jira not configured.</p>'
        )
    except Exception:
        logger.exception("Jira search failed for action item %s", pk)
        return HttpResponse(
            '<p class="text-xs text-blocked py-1">Search failed.</p>'
        )


def delete_meeting(request, slug):
    """Delete a meeting and its action items."""
    if request.method != "POST":
        return HttpResponse(status=405)

    meeting = get_object_or_404(Meeting, slug=slug)
    title = meeting.title
    meeting.delete()
    messages.success(request, f'Pace buried the meeting "{title}".')
    return redirect("meetings:list")


def update_kind(request, slug):
    """Update a Meeting's kind tag (e.g. correct a mis-classified 1:1).

    Accepts a POST with ``kind`` in one of the ``Meeting.KIND_CHOICES`` values.
    Invalid kinds are rejected with 400. HTMX clients get a pill partial back;
    regular form submits fall back to a redirect to detail.
    """
    if request.method != "POST":
        return HttpResponse(status=405)

    meeting = get_object_or_404(Meeting, slug=slug)
    new_kind = request.POST.get("kind", "")
    valid_kinds = {choice[0] for choice in Meeting.KIND_CHOICES}
    if new_kind not in valid_kinds:
        return HttpResponse("Invalid kind", status=400)

    meeting.kind = new_kind
    meeting.save(update_fields=["kind", "updated_at"])

    is_htmx = request.headers.get("HX-Request") and not request.headers.get("HX-Boosted")
    if is_htmx:
        response = render(
            request,
            "meetings/partials/kind_selector.html",
            {"meeting": meeting},
        )
        response["HX-Trigger"] = json.dumps({
            "showToast": {"message": "Updated!", "type": "success"},
        })
        return response

    messages.success(request, "Meeting kind updated.")
    return redirect("meetings:detail", slug=meeting.slug)


def export_action_items_csv(request):
    """Export all action items as CSV."""
    items = ActionItem.objects.select_related("source_meeting", "source_standup").all()
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="action_items.csv"'
    writer = csv.writer(response)
    writer.writerow(["Action", "Owner", "Due Date", "Status", "Jira Ticket", "Source", "Created"])
    for item in items:
        source = ""
        if item.source_meeting:
            source = item.source_meeting.title
        elif item.source_standup:
            source = f"Standup {item.source_standup.date}"
        writer.writerow([
            item.action, item.owner, item.due_date or "", item.status,
            item.jira_ticket_key, source, item.created_at.strftime("%Y-%m-%d"),
        ])
    return response


def draft_candidate(request, slug, idx):
    """HTMX endpoint: draft a Jira story from a meeting's jira_candidates entry.

    Creates a StoryAudit(kind=draft) seeded with the candidate's description
    and a pointer back to the source meeting, then enqueues draft_story_task.
    Returns the draft wrapper which polls in-place until the draft is ready.
    """
    if request.method != "POST":
        return HttpResponse(status=405)

    meeting = get_object_or_404(Meeting, slug=slug)
    candidates = meeting.jira_candidates or []
    try:
        candidate = candidates[int(idx)]
    except (IndexError, ValueError, TypeError):
        return HttpResponse(
            '<div class="panel p-4 text-sm text-blocked" '
            'style="background: var(--blocked-soft); border-color: rgba(210,112,103,0.3);">'
            'Candidate not found.</div>',
            status=404,
        )

    if not settings.ANTHROPIC_API_KEY:
        return HttpResponse(
            '<div class="panel p-4 text-sm text-pending" '
            'style="background: var(--pending-soft); border-color: rgba(212,168,74,0.3);">'
            "Pace is not configured. Set ANTHROPIC_API_KEY in webapp/.env</div>"
        )

    from stories.models import StoryAudit
    from stories.tasks import draft_story_task
    from stories.views import _draft_wrapper_context

    audit = StoryAudit.objects.create(
        kind="draft",
        input_payload={
            "rough_description": candidate.get("description", ""),
            "epic_key": "",
            "sprint_id": "",
            "source": {
                "meeting_id": meeting.pk,
                "meeting_slug": meeting.slug,
                "candidate_index": int(idx),
            },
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


def export_meetings_csv(request):
    """Export all meetings as CSV."""
    from django.db.models import Count
    meetings = (
        Meeting.objects
        .annotate(action_items_count=Count("action_items"))
        .order_by("-date", "-created_at")
    )
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="meetings.csv"'
    writer = csv.writer(response)
    writer.writerow(["Date", "Title", "Attendees", "Action Items", "Source", "Created"])
    for meeting in meetings:
        attendees = ", ".join(meeting.attendees) if meeting.attendees else ""
        writer.writerow([
            meeting.date, meeting.title, attendees,
            meeting.action_items_count, meeting.get_source_type_display(),
            meeting.created_at.strftime("%Y-%m-%d"),
        ])
    return response
