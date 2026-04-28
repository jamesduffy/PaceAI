from django.db import models


class TranscriptUpload(models.Model):
    """A transcript uploaded for processing."""

    TYPE_CHOICES = [
        ("meeting", "Meeting"),
        ("standup", "Standup"),
        ("oneonone", "1:1"),
    ]
    STATUS_CHOICES = [
        ("uploaded", "Uploaded"),
        ("processed", "Processed"),
        ("failed", "Failed"),
    ]

    subject = models.CharField(max_length=500)
    meeting_date = models.DateField()
    content_raw = models.TextField(help_text="Original uploaded content (VTT, text, etc.)")
    content_text = models.TextField(blank=True, help_text="Cleaned plain text for processing")
    meeting_type = models.CharField(max_length=10, choices=TYPE_CHOICES, default="meeting")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="uploaded")

    # Links to processed records
    processed_meeting = models.ForeignKey(
        "meetings.Meeting", null=True, blank=True, on_delete=models.SET_NULL
    )
    processed_standup = models.ForeignKey(
        "standups.Standup", null=True, blank=True, on_delete=models.SET_NULL
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-meeting_date", "-created_at"]

    def __str__(self):
        return f"{self.meeting_date} - {self.subject} ({self.get_status_display()})"
