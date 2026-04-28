import asyncio
import logging
from datetime import date

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify

from core.claude_client import ClaudeNotConfiguredError, get_claude_client
from core.jira_client import JiraNotConfiguredError, get_jira_client
from core.responses import inline_error, inline_success, inline_warning

from .forms import StandupUploadForm
from .models import Standup, StandupNote, StandupUpdate
from .services import create_pending_standup
from .tasks import process_standup_task

# --- action imports for analysis ---
from django.conf import settings

logger = logging.getLogger(__name__)

MAX_UPLOAD_SIZE = 10 * 1024 * 1024  # 10MB


def standup_list(request):
    from django.db.models import Count
    standups = (
        Standup.objects
        .annotate(updates_count=Count("updates"))
        .order_by("-date", "-created_at")
    )
    paginator = Paginator(standups, 20)
    page_number = request.GET.get("page", 1)
    page_obj = paginator.get_page(page_number)
    return render(
        request,
        "standups/list.html",
        {"standups": page_obj, "page_obj": page_obj, "today": date.today().isoformat()},
    )


def upload(request):
    if request.method == "GET":
        return redirect("transcripts:pull")

    if request.method == "POST":
        form = StandupUploadForm(request.POST, request.FILES)
        if form.is_valid():
            # Check file size before reading
            if request.FILES.get("transcript_file"):
                if request.FILES["transcript_file"].size > MAX_UPLOAD_SIZE:
                    messages.error(request, "Whoa, that's too big for Pace to carry! Max 10MB.")
                    return redirect("standups:upload")

            transcript = form.cleaned_data.get("transcript_text", "").strip()
            if not transcript and form.cleaned_data.get("transcript_file"):
                transcript = (
                    form.cleaned_data["transcript_file"].read().decode("utf-8", errors="replace")
                )

            standup_date = form.cleaned_data["date"].isoformat()

            if not settings.ANTHROPIC_API_KEY:
                messages.warning(
                    request,
                    "Pace needs his API collar — set ANTHROPIC_API_KEY in webapp/.env",
                )
                return redirect("standups:upload")

            standup = create_pending_standup(transcript, standup_date)
            process_standup_task.enqueue(standup_id=standup.pk)
            return redirect("standups:detail_by_id", pk=standup.pk)
    else:
        form = StandupUploadForm()

    return render(request, "standups/upload.html", {"form": form})


def standup_detail(request, slug):
    standup = get_object_or_404(Standup, slug=slug)
    return _render_standup_detail(request, standup)


def standup_detail_by_id(request, pk):
    """Detail page accessible by pk. Used while the standup is still pending
    (the slug gets rewritten after processing)."""
    standup = get_object_or_404(Standup, pk=pk)
    return _render_standup_detail(request, standup)


def standup_detail_fragment(request, pk):
    """HTMX fragment that polls while a standup is still pending.
    Terminal states render without hx-trigger so polling stops."""
    from .services import build_standup_detail_context
    standup = get_object_or_404(Standup, pk=pk)
    context = build_standup_detail_context(standup)
    return render(request, "standups/partials/detail_body.html", context)


def _render_standup_detail(request, standup):
    from .services import build_standup_detail_context
    return render(request, "standups/detail.html", build_standup_detail_context(standup))


def delete_standup(request, slug):
    """Delete a standup session."""
    if request.method != "POST":
        return HttpResponse(status=405)

    standup = get_object_or_404(Standup, slug=slug)
    standup_date = standup.date
    standup.delete()
    messages.success(request, f"Pace buried the standup for {standup_date}.")
    return redirect("standups:list")


# -------------------------------------------------------------------
# Interactive standup runner
# -------------------------------------------------------------------


def start_standup(request):
    """Create a new standup session and redirect to the run page."""
    if request.method != "POST":
        return redirect("standups:list")

    standup_date = request.POST.get("date", date.today().isoformat())

    slug = slugify(f"{standup_date}-standup")[:200]
    base_slug = slug
    counter = 1
    while Standup.objects.filter(slug=slug).exists():
        slug = f"{base_slug}-{counter}"[:200]
        counter += 1

    # Interactive standups have no transcript to process — mark them "processed"
    # so detail views treat them as terminal.
    standup = Standup.objects.create(
        date=standup_date, slug=slug, status=Standup.STATUS_PROCESSED,
    )
    return redirect("standups:run_standup", pk=standup.pk)


def run_standup(request, pk):
    """Interactive standup page - shows sprint issues grouped by team member."""
    from .services import build_standup_run_context
    standup = get_object_or_404(Standup, pk=pk)

    ctx = {"team_data": [], "sprint_name": ""}
    try:
        ctx = build_standup_run_context(standup)
    except JiraNotConfiguredError:
        messages.warning(
            request,
            "Pace needs his Jira collar — configure it in Settings!",
        )
    except Exception:
        logger.exception("Failed to load sprint data for standup")
        messages.error(request, "Pace couldn't round up the sprint. Check your Jira connection.")

    notes = list(standup.notes.all())
    return render(
        request,
        "standups/run.html",
        {"standup": standup, "notes": notes, **ctx},
    )


def post_standup_comment(request, pk, issue_key):
    """HTMX endpoint: post a standup update comment to a Jira issue."""
    if request.method != "POST":
        return HttpResponse(status=405)

    standup = get_object_or_404(Standup, pk=pk)
    comment_text = request.POST.get("comment", "").strip()
    person_name = request.POST.get("person_name", "")

    if not comment_text:
        return inline_error("Comment cannot be empty.", status=400)

    formatted_comment = f"Standup Update \u2014 {standup.date}\n\n{comment_text}"

    try:
        jira = get_jira_client()
        asyncio.run(jira.add_comment(issue_key, formatted_comment))

        StandupUpdate.objects.create(
            standup=standup,
            person_name=person_name,
            ticket_keys=[issue_key],
            proposed_comment=comment_text,
            jira_comment_status="posted",
        )

        return inline_success(f"Comment posted to {issue_key}")
    except Exception:
        logger.exception("Failed to post comment to %s", issue_key)
        return inline_error(f"Failed to post comment to {issue_key}. Try again.")


def get_issue_transitions(request, pk, issue_key):
    """HTMX endpoint: return available transitions for an issue as a form."""
    standup = get_object_or_404(Standup, pk=pk)

    try:
        jira = get_jira_client()
        transitions = asyncio.run(jira.get_transitions(issue_key))
        return render(
            request,
            "standups/partials/transitions.html",
            {
                "transitions": transitions,
                "issue_key": issue_key,
                "standup_pk": standup.pk,
            },
        )
    except Exception:
        logger.exception("Failed to get transitions for %s", issue_key)
        return inline_error("Failed to load transitions.")


def transition_standup_issue(request, pk, issue_key):
    """HTMX endpoint: transition a Jira issue to a new status."""
    if request.method != "POST":
        return HttpResponse(status=405)

    get_object_or_404(Standup, pk=pk)
    transition_id = request.POST.get("transition_id", "")
    transition_name = request.POST.get("transition_name", "")

    if not transition_id:
        return inline_warning("Select a status first.", status=400)

    try:
        jira = get_jira_client()
        asyncio.run(jira.transition_issue(issue_key, transition_id))
        return HttpResponse(
            f'<span class="pill pill-sm pill-done">{transition_name}</span>'
        )
    except Exception:
        logger.exception("Failed to transition %s", issue_key)
        return inline_error(f"Failed to transition {issue_key}.")


def finish_standup(request, pk):
    """Finalize the standup - generate markdown summary and redirect to detail."""
    if request.method != "POST":
        return HttpResponse(status=405)

    standup = get_object_or_404(Standup, pk=pk)
    updates = standup.updates.all()

    if not updates.exists():
        messages.warning(request, "Pace didn't catch any updates — everyone was quiet!")
        return redirect("standups:run_standup", pk=pk)

    # Build attendees list and markdown summary
    attendees = sorted(
        updates.values_list("person_name", flat=True).distinct()
    )
    standup.attendees = attendees

    lines = [f"# Standup \u2014 {standup.date}", ""]
    lines.append(f"**Attendees:** {', '.join(attendees)}")
    lines.append("")
    lines.append("## Updates")
    lines.append("")

    by_person = {}
    for update in updates:
        by_person.setdefault(update.person_name, []).append(update)

    for person in sorted(by_person):
        lines.append(f"### {person}")
        for u in by_person[person]:
            for key in u.ticket_keys:
                lines.append(f"- **{key}**: {u.proposed_comment}")
        lines.append("")

    # Append any free-form notes captured during the standup.
    if standup.notes.exists():
        lines.append("## Discussion & Non-Sprint Notes")
        lines.append("")
        category_labels = dict(StandupNote.CATEGORY_CHOICES)
        for note in standup.notes.all():
            label = category_labels.get(note.category, note.category)
            who = f" — raised by {note.person_name}" if note.person_name else ""
            outcome = ""
            if note.promoted_jira_key:
                outcome = f" (→ {note.promoted_jira_key})"
            elif note.promoted_action_item_id:
                outcome = " (→ action item)"
            lines.append(f"- **[{label}]** {note.text}{who}{outcome}")
        lines.append("")

    standup.notes_markdown = "\n".join(lines)
    standup.completed = True

    # Generate AI summary (best-effort, don't block on failure)
    from .services import generate_standup_summary
    try:
        standup.summary = generate_standup_summary(standup, by_person)
    except Exception:
        logger.exception("Failed to generate AI summary for standup %s", standup.pk)

    standup.save()

    messages.success(
        request,
        f"Good boy, Pace! Rounded up {updates.count()} update(s) from {len(attendees)} team member(s).",
    )
    return redirect("standups:detail", slug=standup.slug)


# -------------------------------------------------------------------
# Standup notes (generic, non-ticket discussion items)
# -------------------------------------------------------------------


def _render_note_row(request, standup, note):
    """Render a single note row partial. Used by several HTMX handlers."""
    return render(
        request,
        "standups/partials/note_row.html",
        {"standup": standup, "note": note},
    )


def add_standup_note(request, pk):
    """HTMX endpoint: capture a free-form note during a standup.

    Appends a new ``StandupNote`` row and returns the rendered partial so
    the caller can ``beforeend`` swap it into the notes list.
    """
    if request.method != "POST":
        return HttpResponse(status=405)

    standup = get_object_or_404(Standup, pk=pk)
    text = request.POST.get("text", "").strip()
    if not text:
        return inline_warning("Pace needs something to jot down.", status=400)

    category = request.POST.get("category", StandupNote.CATEGORY_DISCUSSION)
    valid_categories = {c for c, _ in StandupNote.CATEGORY_CHOICES}
    if category not in valid_categories:
        category = StandupNote.CATEGORY_DISCUSSION

    note = StandupNote.objects.create(
        standup=standup,
        text=text,
        category=category,
        person_name=request.POST.get("person_name", "").strip(),
    )

    response = _render_note_row(request, standup, note)
    response["HX-Trigger"] = (
        '{"showToast": {"message": "Pace jotted that down.", "type": "success"}}'
    )
    return response


def delete_standup_note(request, pk, note_pk):
    """HTMX endpoint: remove a standup note. Returns empty 200 for outerHTML swap."""
    if request.method != "POST":
        return HttpResponse(status=405)

    standup = get_object_or_404(Standup, pk=pk)
    note = get_object_or_404(StandupNote, pk=note_pk, standup=standup)
    note.delete()
    return HttpResponse("")


def promote_note_to_action(request, pk, note_pk):
    """HTMX endpoint: convert a note into a ``meetings.ActionItem``.

    Links the note to the new action item and re-renders the row showing
    the promoted state.
    """
    if request.method != "POST":
        return HttpResponse(status=405)

    from meetings.models import ActionItem

    standup = get_object_or_404(Standup, pk=pk)
    note = get_object_or_404(StandupNote, pk=note_pk, standup=standup)

    if note.promoted_action_item_id is None:
        action_item = ActionItem.objects.create(
            action=note.text,
            owner=note.person_name,
            source_standup=standup,
            status="open",
        )
        note.promoted_action_item = action_item
        note.save(update_fields=["promoted_action_item"])

    return _render_note_row(request, standup, note)


# -------------------------------------------------------------------
# Transcript upload + AI analysis
# -------------------------------------------------------------------


def upload_transcript(request, slug):
    """Save a transcript to an existing standup (POST with text or file)."""
    standup = get_object_or_404(Standup, slug=slug)

    if request.method != "POST":
        return redirect("standups:detail", slug=slug)

    # Check file size before reading
    if request.FILES.get("transcript_file"):
        if request.FILES["transcript_file"].size > MAX_UPLOAD_SIZE:
            messages.error(request, "Whoa, that's too big for Pace to carry! Max 10MB.")
            return redirect("standups:detail", slug=slug)

    transcript = request.POST.get("transcript_text", "").strip()
    if not transcript and request.FILES.get("transcript_file"):
        transcript = request.FILES["transcript_file"].read().decode("utf-8")

    if not transcript:
        messages.warning(request, "Pace needs something to sniff! Add a transcript.")
        return redirect("standups:detail", slug=slug)

    standup.raw_transcript = transcript
    standup.save()
    messages.success(request, "Pace has the transcript. Click 'Sniff for Missed Updates' to review.")
    return redirect("standups:detail", slug=slug)


def analyze_transcript(request, slug):
    """HTMX endpoint: Claude analyzes transcript vs existing standup updates."""
    standup = get_object_or_404(Standup, slug=slug)

    if not standup.raw_transcript:
        return HttpResponse(
            '<div class="panel p-4 text-sm text-pending" '
            'style="background: var(--pending-soft); border-color: rgba(212,168,74,0.3);">'
            "No transcript uploaded yet.</div>"
        )

    # Build context: what was already captured
    updates = standup.updates.all()
    captured = []
    for u in updates:
        captured.append(
            f"- {u.person_name}: [{', '.join(u.ticket_keys)}] {u.proposed_comment}"
        )
    captured_text = "\n".join(captured) if captured else "(no updates captured yet)"

    prompt = (
        f"Compare this standup transcript against what was already captured. "
        f"Identify anything missed or any additional recommended actions.\n\n"
        f"## Already Captured Updates\n{captured_text}\n\n"
        f"## Standup Transcript\n{standup.raw_transcript}\n\n"
        f"Respond in JSON with:\n"
        f'- "missed_updates": [{{"person": str, "ticket_key": str or null, "update": str}}] '
        f"(status updates mentioned in transcript but not captured)\n"
        f'- "new_action_items": [{{"action": str, "owner": str, "due_date": str or null}}] '
        f"(new tasks someone committed to)\n"
        f'- "blockers": [{{"description": str, "owner": str, "ticket_key": str or null}}] '
        f"(blockers mentioned in transcript)\n"
        f'- "recommended_jira_comments": [{{"ticket_key": str, "comment": str, "person": str}}] '
        f"(additional comments to post to Jira)\n"
        f'- "summary": str (1-2 sentence summary of what was missed)\n\n'
        f"If nothing was missed, set missed_updates, new_action_items, blockers, and "
        f"recommended_jira_comments to empty arrays and say so in the summary.\n\n"
        f"IMPORTANT: Respond ONLY with valid JSON. No markdown."
    )

    try:
        claude = get_claude_client()
        response = claude._call(
            "You are a TPM assistant analyzing standup transcripts to catch missed items.",
            prompt,
            claude.sonnet_model,
            feature="standup_transcript_analysis",
        )
        analysis = claude._parse_json_response(
            response,
            required_keys=[
                "missed_updates", "new_action_items", "blockers",
                "recommended_jira_comments", "summary",
            ],
        )

        return render(
            request,
            "standups/partials/analysis_results.html",
            {"analysis": analysis, "standup": standup},
        )
    except ClaudeNotConfiguredError:
        return HttpResponse(
            '<div class="panel p-4 text-sm text-pending" '
            'style="background: var(--pending-soft); border-color: rgba(212,168,74,0.3);">'
            "Pace is not configured. Set ANTHROPIC_API_KEY in webapp/.env</div>"
        )
    except Exception:
        logger.exception("Transcript analysis failed")
        return HttpResponse(
            '<div class="panel p-4 text-sm text-blocked" '
            'style="background: var(--blocked-soft); border-color: rgba(210,112,103,0.3);">'
            'Pace lost the scent analyzing that transcript. '
            'Try again, or check <a href="/tasks/" class="underline">Task Health</a> '
            'if this keeps happening.</div>'
        )


def apply_analysis_action(request, slug):
    """HTMX endpoint: apply a recommended action from the transcript analysis."""
    if request.method != "POST":
        return HttpResponse(status=405)

    standup = get_object_or_404(Standup, slug=slug)
    action_type = request.POST.get("action_type", "")
    ticket_key = request.POST.get("ticket_key", "")
    comment = request.POST.get("comment", "")
    person = request.POST.get("person", "")
    action_text = request.POST.get("action_text", "")
    owner = request.POST.get("owner", "")

    try:
        if action_type == "post_comment" and ticket_key and comment:
            jira = get_jira_client()
            formatted = f"Standup Update \u2014 {standup.date}\n\n{comment}"
            asyncio.run(jira.add_comment(ticket_key, formatted))

            StandupUpdate.objects.create(
                standup=standup,
                person_name=person,
                ticket_keys=[ticket_key],
                proposed_comment=comment,
                jira_comment_status="posted",
            )

            return inline_success(f"Posted to {ticket_key}")

        elif action_type == "create_action_item" and action_text:
            from core.date_utils import parse_due_date_hint
            from meetings.models import ActionItem

            due, hint = parse_due_date_hint(request.POST.get("due_date"))
            ActionItem.objects.create(
                action=action_text,
                owner=owner,
                due_date=due,
                notes=f"Due hint: {hint}" if hint else "",
                source_standup=standup,
                status="open",
            )

            return inline_success("Action item created")
        else:
            return HttpResponse("Missing parameters", status=400)

    except Exception:
        logger.exception("Failed to apply analysis action")
        return inline_error("Failed to apply action.")
