from django.tasks import task


@task()
def process_upload_task(upload_id: int) -> int:
    """Kick off processing of an uploaded transcript.

    Dispatches to meetings.tasks.process_transcript_task or
    standups.tasks.process_standup_task based on the upload's meeting_type.
    Creates the corresponding pending Meeting or Standup stub first, links
    it to the TranscriptUpload, then enqueues the right downstream task.

    ``meeting_type == "oneonone"`` routes through the meetings pipeline but
    tags the Meeting row as ``Meeting.KIND_ONEONONE`` so the UI can show the
    1:1 badge and filter accordingly.
    """
    from meetings.models import Meeting
    from meetings.services import create_pending_meeting
    from meetings.tasks import process_transcript_task
    from standups.services import create_pending_standup
    from standups.tasks import process_standup_task

    from .models import TranscriptUpload

    upload = TranscriptUpload.objects.get(pk=upload_id)
    transcript_text = upload.content_text or upload.content_raw
    date_str = upload.meeting_date.isoformat()

    if upload.meeting_type == "standup":
        standup = create_pending_standup(transcript_text, date_str)
        upload.processed_standup = standup
        upload.status = "processed"
        upload.save(update_fields=["processed_standup", "status"])
        process_standup_task.enqueue(standup_id=standup.pk)
        return standup.pk

    kind = (
        Meeting.KIND_ONEONONE
        if upload.meeting_type == "oneonone"
        else Meeting.KIND_GENERAL
    )
    meeting = create_pending_meeting(
        transcript_text, date_str, upload.subject, kind=kind
    )
    upload.processed_meeting = meeting
    upload.status = "processed"
    upload.save(update_fields=["processed_meeting", "status"])
    process_transcript_task.enqueue(meeting_id=meeting.pk)
    return meeting.pk
