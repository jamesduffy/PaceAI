import json
import logging
from datetime import date

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from jira_integration.models import TeamMember

from .models import Retro
from .services import create_pending_retro, retro_to_action_items
from .tasks import analyze_retro_task

logger = logging.getLogger(__name__)


def _active_team_member_names() -> list[str]:
    """Return the active roster's names, ordered by the model's default
    ordering (alphabetical). Kept as a small helper so both the retros
    and 1:1 views can share a consistent roster source. Uses a flat
    values_list so we don't pay for full model instantiation — these
    forms only ever render the name."""
    return list(
        TeamMember.objects.filter(active=True).values_list("name", flat=True)
    )


def retro_list(request):
    """Paginated list of retros. Read-only — no filters for MVP."""
    retros = Retro.objects.all()
    paginator = Paginator(retros, 20)
    page_number = request.GET.get("page", 1)
    page_obj = paginator.get_page(page_number)
    return render(
        request,
        "retros/list.html",
        {"retros": page_obj, "page_obj": page_obj},
    )


def retro_generate(request):
    """GET: render the form. POST: create a pending Retro + enqueue the task.

    The redirect target is the pk-based detail page (same pattern as meetings/
    reviews). Under ``ImmediateBackend`` the task has already run by the time
    the browser gets the redirect, so the detail renders finished content on
    first load; under a real backend the detail page polls its fragment.
    """
    if request.method == "POST":
        return _handle_retro_post(request)

    return render(
        request,
        "retros/generate.html",
        {
            "default_date": date.today().isoformat(),
            "kind_choices": Retro.KIND_CHOICES,
            "team_members": _active_team_member_names(),
        },
    )


def _handle_retro_post(request):
    """POST handler — extracted so the GET branch stays scannable."""
    raw_date = (request.POST.get("date") or "").strip()
    try:
        retro_date = date.fromisoformat(raw_date) if raw_date else date.today()
    except ValueError:
        messages.warning(request, "Pace couldn't read that date — using today instead.")
        retro_date = date.today()

    kind = (request.POST.get("kind") or Retro.KIND_SPRINT).strip()
    title = (request.POST.get("title") or "").strip()
    # Participants come from two inputs: a roster checkbox list (stable names
    # from TeamMember) plus a freeform "others" text field. We concatenate
    # them with commas and hand off to ``create_pending_retro`` — its
    # ``_parse_participants`` already handles trimming, deduping, and the
    # comma/newline mixed-separators case, so this stays a one-liner.
    roster_names = request.POST.getlist("team_member_names")
    freeform = (request.POST.get("participants") or "").strip()
    participants_raw = ", ".join(
        [name for name in roster_names if name.strip()] + ([freeform] if freeform else [])
    )
    raw_transcript = (request.POST.get("raw_transcript") or "").strip()
    discussion_notes = (request.POST.get("discussion_notes") or "").strip()

    if not raw_transcript and not discussion_notes:
        messages.warning(
            request,
            "Pace needs something to chew on — paste a transcript or jot some bullets.",
        )
        return redirect("retros:generate")

    if not settings.ANTHROPIC_API_KEY:
        messages.warning(
            request,
            "Pace needs his API collar — set ANTHROPIC_API_KEY in webapp/.env",
        )
        return redirect("retros:generate")

    retro = create_pending_retro(
        retro_date=retro_date,
        kind=kind,
        participants=participants_raw,
        raw_transcript=raw_transcript,
        discussion_notes=discussion_notes,
        title=title,
    )
    analyze_retro_task.enqueue(retro_id=retro.pk)
    return redirect("retros:detail", pk=retro.pk)


def retro_detail(request, pk):
    """Shell page — includes the detail_body partial which renders either the
    terminal content or the polling loader depending on ``retro.is_terminal``.
    """
    retro = get_object_or_404(Retro, pk=pk)
    return render(request, "retros/detail.html", {"retro": retro})


def retro_detail_fragment(request, pk):
    """HTMX fragment polled while the retro is still being analyzed."""
    retro = get_object_or_404(Retro, pk=pk)
    return render(request, "retros/partials/detail_body.html", {"retro": retro})


def retro_promote_action_items(request, pk):
    """POST-only: copy retro action item payload entries into ActionItem rows.

    The retro's analysis task already promotes action items automatically the
    first time a retro completes successfully — this manual button exists for
    re-running the promotion (e.g. if items were deleted from the tracker, or
    if the user updated the retro payload). Each call creates fresh
    ``ActionItem`` rows; we don't dedupe because the source retro is recorded
    in the notes field, so duplicates are easy to spot and clean up.
    """
    if request.method != "POST":
        return HttpResponse(status=405)

    retro = get_object_or_404(Retro, pk=pk)
    created = retro_to_action_items(retro)
    count = len(created)

    if count:
        msg = f"Pace promoted {count} action item{'s' if count != 1 else ''} to the tracker."
        toast_type = "success"
    else:
        msg = "Pace didn't find any action items to promote."
        toast_type = "info"

    if request.headers.get("HX-Request"):
        response = HttpResponse(status=204)
        response["HX-Trigger"] = json.dumps(
            {"showToast": {"message": msg, "type": toast_type}}
        )
        return response

    messages.success(request, msg) if count else messages.info(request, msg)
    return redirect("retros:detail", pk=retro.pk)


def retro_delete(request, pk):
    """POST-only delete. GET returns 405 so a mis-click via URL bar can't
    destroy data."""
    if request.method != "POST":
        return HttpResponse(status=405)

    retro = get_object_or_404(Retro, pk=pk)
    retro_date = retro.date
    retro.delete()
    messages.success(request, f"Pace buried the retro from {retro_date}.")
    return redirect("retros:list")
