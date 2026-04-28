import logging
import re

logger = logging.getLogger(__name__)

STANDUP_KEYWORDS = [
    "standup", "stand-up", "stand up", "daily scrum", "dsu", "daily sync",
]

# 1:1 variants the auto-classifier should recognise in meeting subjects.
# Order-independent; the check runs after STANDUP_KEYWORDS so a "standup 1:1"
# (rare) still routes to the standup pipeline.
ONEONONE_KEYWORDS = (
    "1:1", "1-on-1", "1 on 1", "one-on-one", "one on one", "oneonone",
)


def classify_meeting_type(subject: str) -> str:
    """Classify a meeting subject into one of 'standup' | 'oneonone' | 'meeting'.

    Routing precedence: standup > oneonone > meeting. Standups win because
    a "daily standup 1:1" is vanishingly rare but an ambiguous subject like
    "Standup + 1:1 catch-up" should still go through the standup pipeline.
    """
    subject_lower = subject.lower()
    if any(kw in subject_lower for kw in STANDUP_KEYWORDS):
        return "standup"
    if any(kw in subject_lower for kw in ONEONONE_KEYWORDS):
        return "oneonone"
    return "meeting"


def strip_vtt(content: str) -> str:
    """Strip VTT formatting to plain text, keeping speaker labels.

    Handles Teams .vtt files which have timestamps, sequence numbers,
    and WEBVTT headers.
    """
    lines = []
    for line in content.split("\n"):
        line = line.strip()
        # Skip VTT headers, timestamps, sequence numbers, and blank lines
        if not line:
            continue
        if line == "WEBVTT":
            continue
        if re.match(r"^\d+$", line):
            continue
        if re.match(r"^\d{2}:\d{2}:\d{2}", line):
            continue
        if line.startswith("NOTE "):
            continue
        if line.startswith("STYLE"):
            continue
        # Keep speaker lines and content
        lines.append(line)
    return "\n".join(lines)


def is_vtt(content: str) -> bool:
    """Check if content looks like a VTT file."""
    stripped = content.strip()
    return stripped.startswith("WEBVTT") or bool(
        re.search(r"\d{2}:\d{2}:\d{2}\.\d{3}\s*-->", stripped[:500])
    )


def process_upload(upload_id: int) -> None:
    """Process an uploaded transcript through the appropriate service.

    Routing:
    - ``meeting_type == "standup"`` → standups pipeline.
    - ``meeting_type == "oneonone"`` → meetings pipeline with kind="oneonone".
    - anything else → meetings pipeline with kind="general".
    """
    from meetings.models import Meeting

    from .models import TranscriptUpload

    upload = TranscriptUpload.objects.get(pk=upload_id)
    transcript_text = upload.content_text or upload.content_raw
    date_str = upload.meeting_date.isoformat()

    try:
        if upload.meeting_type == "standup":
            from standups.services import process_standup
            standup = process_standup(transcript_text, date_str)
            upload.processed_standup = standup
        else:
            from meetings.services import process_transcript
            kind = (
                Meeting.KIND_ONEONONE
                if upload.meeting_type == "oneonone"
                else Meeting.KIND_GENERAL
            )
            meeting = process_transcript(
                transcript_text, date_str, upload.subject, kind=kind
            )
            upload.processed_meeting = meeting

        upload.status = "processed"
        upload.save()
    except Exception:
        upload.status = "failed"
        upload.save()
        raise
