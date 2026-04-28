from datetime import date
from unittest.mock import patch

from django.test import TestCase, Client, override_settings
from django.urls import reverse

from .models import TranscriptUpload
from .services import classify_meeting_type, is_vtt, strip_vtt


class TestClassifyMeetingType(TestCase):
    def test_standup_keywords(self):
        self.assertEqual(classify_meeting_type("Daily Standup"), "standup")
        self.assertEqual(classify_meeting_type("morning stand-up"), "standup")
        self.assertEqual(classify_meeting_type("DSU sync"), "standup")
        self.assertEqual(classify_meeting_type("daily scrum"), "standup")
        self.assertEqual(classify_meeting_type("daily sync"), "standup")

    def test_meeting_default(self):
        self.assertEqual(classify_meeting_type("Sprint Planning"), "meeting")
        self.assertEqual(classify_meeting_type("Retro"), "meeting")
        self.assertEqual(classify_meeting_type(""), "meeting")


class TestStripVtt(TestCase):
    def test_strips_webvtt_header(self):
        vtt = "WEBVTT\n\n1\n00:00:01.000 --> 00:00:03.000\nHello world"
        result = strip_vtt(vtt)
        self.assertNotIn("WEBVTT", result)
        self.assertIn("Hello world", result)

    def test_strips_timestamps(self):
        vtt = "00:00:01.000 --> 00:00:03.000\nSpeaker: Hello"
        result = strip_vtt(vtt)
        self.assertNotIn("-->", result)
        self.assertIn("Speaker: Hello", result)

    def test_strips_sequence_numbers(self):
        vtt = "1\n00:00:01.000 --> 00:00:03.000\nText"
        result = strip_vtt(vtt)
        self.assertIn("Text", result)

    def test_strips_note_lines(self):
        result = strip_vtt("NOTE This is a note\nActual content")
        self.assertNotIn("NOTE", result)
        self.assertIn("Actual content", result)

    def test_strips_style_lines(self):
        result = strip_vtt("STYLE\nActual content")
        self.assertNotIn("STYLE", result)


class TestIsVtt(TestCase):
    def test_detects_webvtt_header(self):
        self.assertTrue(is_vtt("WEBVTT\n\nContent"))

    def test_detects_timestamp_pattern(self):
        self.assertTrue(is_vtt("1\n00:00:01.000 --> 00:00:03.000\nText"))

    def test_plain_text_is_not_vtt(self):
        self.assertFalse(is_vtt("Just some plain meeting notes"))

    def test_empty_is_not_vtt(self):
        self.assertFalse(is_vtt(""))


class TestTranscriptViews(TestCase):
    def setUp(self):
        self.client = Client()

    def test_pull_page_loads(self):
        response = self.client.get(reverse("transcripts:pull"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Transcripts")

    def test_upload_empty_redirects(self):
        response = self.client.post(reverse("transcripts:upload"), {
            "subject": "",
            "date": "2026-04-14",
            "transcript_text": "",
        })
        self.assertEqual(response.status_code, 302)

    def test_upload_creates_record(self):
        response = self.client.post(reverse("transcripts:upload"), {
            "subject": "Sprint Planning",
            "date": "2026-04-14",
            "transcript_text": "Alice: We should do X\nBob: Agreed",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(TranscriptUpload.objects.count(), 1)
        upload = TranscriptUpload.objects.first()
        self.assertEqual(upload.subject, "Sprint Planning")
        self.assertEqual(upload.meeting_type, "meeting")
        self.assertEqual(upload.status, "uploaded")

    def test_upload_autodetects_standup(self):
        self.client.post(reverse("transcripts:upload"), {
            "subject": "Daily Standup",
            "date": "2026-04-14",
            "transcript_text": "Alice: Done X, doing Y",
        })
        upload = TranscriptUpload.objects.first()
        self.assertEqual(upload.meeting_type, "standup")

    def test_upload_strips_vtt(self):
        self.client.post(reverse("transcripts:upload"), {
            "subject": "Test",
            "date": "2026-04-14",
            "transcript_text": "WEBVTT\n\n1\n00:00:01.000 --> 00:00:03.000\nHello world",
        })
        upload = TranscriptUpload.objects.first()
        self.assertNotIn("WEBVTT", upload.content_text)
        self.assertIn("Hello world", upload.content_text)

    def test_delete_upload(self):
        upload = TranscriptUpload.objects.create(
            subject="Test", meeting_date="2026-04-14",
            content_raw="text", status="uploaded",
        )
        response = self.client.post(reverse("transcripts:delete_upload", args=[upload.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(TranscriptUpload.objects.count(), 0)

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_process_single_enqueues_task_and_redirects(self):
        upload = TranscriptUpload.objects.create(
            subject="Test", meeting_date="2026-04-14",
            content_raw="text", content_text="text", meeting_type="meeting",
            status="uploaded",
        )
        response = self.client.post(reverse("transcripts:process_single", args=[upload.pk]))
        self.assertEqual(response.status_code, 302)
        # DummyBackend doesn't run the dispatch task body, so upload stays "uploaded"
        upload.refresh_from_db()
        self.assertEqual(upload.status, "uploaded")

    def test_process_already_processed(self):
        upload = TranscriptUpload.objects.create(
            subject="Test", meeting_date="2026-04-14",
            content_raw="text", status="processed",
        )
        response = self.client.post(reverse("transcripts:process_single", args=[upload.pk]))
        self.assertEqual(response.status_code, 302)

    def test_upload_with_file(self):
        from io import BytesIO
        f = BytesIO(b"WEBVTT\n\n1\n00:00:01.000 --> 00:00:03.000\nHello")
        f.name = "test.vtt"
        response = self.client.post(reverse("transcripts:upload"), {
            "subject": "File Upload",
            "date": "2026-04-14",
            "transcript_file": f,
        })
        self.assertEqual(response.status_code, 302)
        upload = TranscriptUpload.objects.first()
        self.assertIn("Hello", upload.content_text)

    def test_upload_with_explicit_type(self):
        self.client.post(reverse("transcripts:upload"), {
            "subject": "Sprint Planning",
            "date": "2026-04-14",
            "meeting_type": "standup",
            "transcript_text": "Alice: Done X",
        })
        upload = TranscriptUpload.objects.first()
        self.assertEqual(upload.meeting_type, "standup")


class TestProcessUploadService(TestCase):
    @patch("meetings.services.process_transcript")
    def test_process_meeting(self, mock_process):
        from meetings.models import Meeting
        meeting = Meeting.objects.create(
            date="2026-04-14", title="Test", slug="test-proc",
        )
        mock_process.return_value = meeting

        upload = TranscriptUpload.objects.create(
            subject="Test Meeting", meeting_date="2026-04-14",
            content_raw="text", content_text="text", meeting_type="meeting",
            status="uploaded",
        )
        from transcripts.services import process_upload
        process_upload(upload.pk)
        upload.refresh_from_db()
        self.assertEqual(upload.status, "processed")
        self.assertEqual(upload.processed_meeting, meeting)

    @patch("standups.services.process_standup")
    def test_process_standup(self, mock_process):
        from standups.models import Standup
        standup = Standup.objects.create(date="2026-04-14", slug="test-proc-su")
        mock_process.return_value = standup

        upload = TranscriptUpload.objects.create(
            subject="Daily Standup", meeting_date="2026-04-14",
            content_raw="text", content_text="text", meeting_type="standup",
            status="uploaded",
        )
        from transcripts.services import process_upload
        process_upload(upload.pk)
        upload.refresh_from_db()
        self.assertEqual(upload.status, "processed")
        self.assertEqual(upload.processed_standup, standup)

    @patch("meetings.services.process_transcript", side_effect=Exception("empty transcript"))
    def test_process_failure_marks_failed(self, mock_process):
        upload = TranscriptUpload.objects.create(
            subject="Test", meeting_date="2026-04-14",
            content_raw="text", content_text="text", meeting_type="meeting",
            status="uploaded",
        )
        from transcripts.services import process_upload
        with self.assertRaises(Exception):
            process_upload(upload.pk)
        upload.refresh_from_db()
        self.assertEqual(upload.status, "failed")
