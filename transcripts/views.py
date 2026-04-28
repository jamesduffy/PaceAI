import logging
from datetime import date

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from .models import TranscriptUpload
from .services import classify_meeting_type, is_vtt, strip_vtt

logger = logging.getLogger(__name__)

MAX_UPLOAD_SIZE = 10 * 1024 * 1024  # 10MB


def pull(request):
    """Transcript upload and management page."""
    from standups.models import Standup

    from django.db.models import Count
    uploads = TranscriptUpload.objects.all()[:50]
    recent_standups = (
        Standup.objects.filter(raw_transcript="")
        .annotate(updates_count=Count("updates"))
        .order_by("-date")[:10]
    )
    return render(
        request,
        "transcripts/pull.html",
        {
            "uploads": uploads,
            "today": date.today().isoformat(),
            "recent_standups": recent_standups,
        },
    )


def upload(request):
    """Handle transcript upload — file or paste."""
    if request.method != "POST":
        return HttpResponse(status=405)

    # Check file size before reading
    if request.FILES.get("transcript_file"):
        if request.FILES["transcript_file"].size > MAX_UPLOAD_SIZE:
            messages.error(request, "That's too big for Pace to carry! Max 10MB.")
            return redirect("transcripts:pull")

    # Get content from file or text
    content = request.POST.get("transcript_text", "").strip()
    if not content and request.FILES.get("transcript_file"):
        content = request.FILES["transcript_file"].read().decode("utf-8", errors="replace")

    MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5MB of text
    if len(content) > MAX_CONTENT_LENGTH:
        messages.error(request, "Pace's brain is full! That text is too long (~5MB max).")
        return redirect("transcripts:pull")

    if not content:
        messages.warning(request, "Pace needs something to sniff! Paste or upload a transcript.")
        return redirect("transcripts:pull")

    subject = request.POST.get("subject", "").strip() or "Untitled Meeting"
    meeting_date = request.POST.get("date", date.today().isoformat())
    meeting_type = request.POST.get("meeting_type", "")

    # Auto-detect type from subject if not specified
    if not meeting_type:
        meeting_type = classify_meeting_type(subject)

    # Strip VTT formatting if detected
    content_text = strip_vtt(content) if is_vtt(content) else content

    # Link to existing standup instead of creating a new upload
    existing_standup_id = request.POST.get("existing_standup_id", "")
    if existing_standup_id and meeting_type == "standup":
        from standups.models import Standup

        standup = Standup.objects.get(pk=int(existing_standup_id))
        standup.raw_transcript = content_text
        standup.save()
        messages.success(
            request,
            f"Pace linked the transcript to standup {standup.date}. "
            f"Head there to sniff for missed updates!",
        )
        return redirect("standups:detail", slug=standup.slug)

    upload_obj = TranscriptUpload.objects.create(
        subject=subject,
        meeting_date=meeting_date,
        content_raw=content,
        content_text=content_text,
        meeting_type=meeting_type,
        status="uploaded",
    )

    messages.success(
        request,
        f"Pace has the transcript! \"{subject}\" ({upload_obj.get_meeting_type_display()}). "
        f"Click Fetch Notes to let him work.",
    )
    return redirect("transcripts:pull")


def process_single(request, pk):
    """Enqueue processing of an uploaded transcript into a meeting or standup.

    Creates a pending Meeting/Standup stub synchronously (so we know where
    to redirect), then enqueues the Claude work. Under ImmediateBackend the
    Claude call happens inline before the redirect; under a real backend it
    runs in the background while the detail page polls.
    """
    from django.conf import settings as django_settings
    from .tasks import process_upload_task

    if request.method != "POST":
        return HttpResponse(status=405)

    upload_obj = get_object_or_404(TranscriptUpload, pk=pk)

    if upload_obj.status == "processed":
        if upload_obj.processed_meeting:
            return redirect("meetings:detail_by_id", pk=upload_obj.processed_meeting.pk)
        if upload_obj.processed_standup:
            return redirect("standups:detail_by_id", pk=upload_obj.processed_standup.pk)
        return redirect("transcripts:pull")

    if not django_settings.ANTHROPIC_API_KEY:
        messages.warning(
            request,
            "Pace needs his API collar — set ANTHROPIC_API_KEY in webapp/.env",
        )
        return redirect("transcripts:pull")

    # The dispatching task creates the pending row + enqueues the Claude work.
    # Under ImmediateBackend the full chain (dispatch + process) runs inline
    # so upload.processed_meeting/standup is set by the time we read it back.
    process_upload_task.enqueue(upload_id=upload_obj.pk)
    upload_obj.refresh_from_db()

    if upload_obj.processed_meeting:
        return redirect("meetings:detail_by_id", pk=upload_obj.processed_meeting.pk)
    if upload_obj.processed_standup:
        return redirect("standups:detail_by_id", pk=upload_obj.processed_standup.pk)

    return redirect("transcripts:pull")


def delete_upload(request, pk):
    """Delete an uploaded transcript."""
    if request.method != "POST":
        return HttpResponse(status=405)

    upload_obj = get_object_or_404(TranscriptUpload, pk=pk)
    upload_obj.delete()
    messages.success(request, "Transcript buried — it's gone!")
    return redirect("transcripts:pull")
