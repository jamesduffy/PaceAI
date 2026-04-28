from django.tasks import task

from core.task_utils import track_status


@task()
def process_transcript_task(meeting_id: int) -> str:
    """Process a pending Meeting's transcript through Claude.

    Args must be JSON-serializable — we take the id and rehydrate the row here.
    Returns the final slug (informational; the caller watches `status`).
    """
    from .models import Meeting
    from .services import process_transcript

    meeting = Meeting.objects.get(pk=meeting_id)
    with track_status(meeting):
        process_transcript(
            meeting.raw_transcript,
            meeting.date.isoformat(),
            title=meeting.title if not meeting.title.startswith("Processing") else "",
            meeting=meeting,
        )
    return meeting.slug


@task()
def reprocess_meeting_task(meeting_id: int) -> str:
    """Re-run Claude over an existing Meeting's transcript, merging new action items."""
    from .models import Meeting
    from .services import reprocess_meeting

    meeting = Meeting.objects.get(pk=meeting_id)
    with track_status(meeting):
        reprocess_meeting(meeting)
    return meeting.slug
