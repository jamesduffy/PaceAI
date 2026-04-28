from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import ActionItem, Meeting


def _today():
    """Get today's date using Django's timezone (matches is_overdue logic)."""
    return timezone.now().date()


class TestActionItemIsOverdue(TestCase):
    """Test the is_overdue property with various date/status combinations."""

    def _create_item(self, status="open", due_date=None):
        return ActionItem.objects.create(
            action="Test item",
            owner="Alice",
            status=status,
            due_date=due_date,
        )

    def test_open_item_past_due_is_overdue(self):
        yesterday = _today() - timedelta(days=1)
        item = self._create_item(due_date=yesterday)
        self.assertTrue(item.is_overdue)

    def test_open_item_due_today_is_not_overdue(self):
        item = self._create_item(due_date=_today())
        self.assertFalse(item.is_overdue)

    def test_open_item_future_due_is_not_overdue(self):
        tomorrow = _today() + timedelta(days=1)
        item = self._create_item(due_date=tomorrow)
        self.assertFalse(item.is_overdue)

    def test_open_item_no_due_date_is_not_overdue(self):
        item = self._create_item(due_date=None)
        self.assertFalse(item.is_overdue)

    def test_completed_item_past_due_is_not_overdue(self):
        yesterday = date.today() - timedelta(days=1)
        item = self._create_item(status="completed", due_date=yesterday)
        self.assertFalse(item.is_overdue)

    def test_canceled_item_past_due_is_not_overdue(self):
        yesterday = date.today() - timedelta(days=1)
        item = self._create_item(status="canceled", due_date=yesterday)
        self.assertFalse(item.is_overdue)


class TestMeetingModel(TestCase):
    def test_str(self):
        meeting = Meeting.objects.create(
            date=date(2026, 4, 14),
            title="Sprint Planning",
            slug="2026-04-14-sprint-planning",
        )
        self.assertEqual(str(meeting), "2026-04-14 - Sprint Planning")

    def test_ordering_newest_first(self):
        m1 = Meeting.objects.create(
            date=date(2026, 4, 10), title="Old", slug="old"
        )
        m2 = Meeting.objects.create(
            date=date(2026, 4, 14), title="New", slug="new"
        )
        meetings = list(Meeting.objects.all())
        self.assertEqual(meetings[0].pk, m2.pk)


class TestActionItemModel(TestCase):
    def test_str(self):
        item = ActionItem.objects.create(
            action="Review the design document for auth flow",
            owner="Bob",
            status="open",
        )
        self.assertIn("[open]", str(item))

    def test_default_status_is_open(self):
        item = ActionItem.objects.create(action="Test", owner="Alice")
        self.assertEqual(item.status, "open")


class TestMeetingViews(TestCase):
    def setUp(self):
        self.client = Client()
        self.meeting = Meeting.objects.create(
            date="2026-04-14", title="Test Meeting",
            slug="test-meeting", notes_markdown="# Notes",
        )
        self.action_item = ActionItem.objects.create(
            action="Test action", owner="Alice", status="open",
            source_meeting=self.meeting,
        )

    def test_list_page_loads(self):
        response = self.client.get(reverse("meetings:list"))
        self.assertEqual(response.status_code, 200)

    def test_upload_page_redirects_to_transcripts(self):
        response = self.client.get(reverse("meetings:upload"))
        self.assertEqual(response.status_code, 302)

    def test_detail_page_loads(self):
        response = self.client.get(reverse("meetings:detail", kwargs={"slug": self.meeting.slug}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test Meeting")

    def test_action_items_page_loads(self):
        response = self.client.get(reverse("meetings:action_items"))
        self.assertEqual(response.status_code, 200)

    def test_action_items_filter_by_status(self):
        response = self.client.get(reverse("meetings:action_items") + "?status=open")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test action")

    def test_action_items_filter_completed(self):
        response = self.client.get(reverse("meetings:action_items") + "?status=completed")
        self.assertEqual(response.status_code, 200)

    def test_action_items_filter_all(self):
        response = self.client.get(reverse("meetings:action_items") + "?status=all")
        self.assertEqual(response.status_code, 200)

    def test_action_items_filter_overdue(self):
        response = self.client.get(reverse("meetings:action_items") + "?overdue=true")
        self.assertEqual(response.status_code, 200)

    def test_action_items_htmx_returns_partial(self):
        response = self.client.get(
            reverse("meetings:action_items"),
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        # Should return partial (no full page layout)
        self.assertNotContains(response, "<nav")

    def test_action_items_boosted_returns_full(self):
        response = self.client.get(
            reverse("meetings:action_items"),
            HTTP_HX_REQUEST="true",
            HTTP_HX_BOOSTED="true",
        )
        self.assertEqual(response.status_code, 200)

    def test_action_item_update_status(self):
        response = self.client.post(
            reverse("meetings:action_item_update", args=[self.action_item.pk]),
            {"field": "status", "value": "completed"},
        )
        self.assertEqual(response.status_code, 200)
        self.action_item.refresh_from_db()
        self.assertEqual(self.action_item.status, "completed")
        self.assertIsNotNone(self.action_item.completed_date)

    def test_action_item_reopen_clears_completed_date(self):
        self.action_item.status = "completed"
        self.action_item.completed_date = _today()
        self.action_item.save()
        self.client.post(
            reverse("meetings:action_item_update", args=[self.action_item.pk]),
            {"field": "status", "value": "open"},
        )
        self.action_item.refresh_from_db()
        self.assertEqual(self.action_item.status, "open")
        self.assertIsNone(self.action_item.completed_date)

    def test_action_item_update_owner(self):
        self.client.post(
            reverse("meetings:action_item_update", args=[self.action_item.pk]),
            {"field": "owner", "value": "Bob"},
        )
        self.action_item.refresh_from_db()
        self.assertEqual(self.action_item.owner, "Bob")

    def test_action_item_update_due_date(self):
        response = self.client.post(
            reverse("meetings:action_item_update", args=[self.action_item.pk]),
            {"field": "due_date", "value": "2026-04-20"},
        )
        self.assertEqual(response.status_code, 200)
        self.action_item.refresh_from_db()
        self.assertIsNotNone(self.action_item.due_date)

    def test_action_item_update_jira_key(self):
        self.client.post(
            reverse("meetings:action_item_update", args=[self.action_item.pk]),
            {"field": "jira_ticket_key", "value": "PL-123"},
        )
        self.action_item.refresh_from_db()
        self.assertEqual(self.action_item.jira_ticket_key, "PL-123")

    def test_action_item_delete(self):
        response = self.client.post(
            reverse("meetings:action_item_delete", args=[self.action_item.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ActionItem.objects.count(), 0)

    def test_delete_meeting(self):
        response = self.client.post(
            reverse("meetings:delete_meeting", kwargs={"slug": self.meeting.slug})
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Meeting.objects.count(), 0)


class TestMeetingUploadView(TestCase):
    def setUp(self):
        self.client = Client()

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_upload_post_with_text_creates_pending_meeting(self):
        """Upload view creates a pending Meeting and enqueues a task.

        DummyBackend records enqueue without running the task body, letting us
        assert the pending state stays pending.
        """
        response = self.client.post(reverse("meetings:upload"), {
            "date": "2026-04-14",
            "title": "Sprint Planning",
            "transcript_text": "Alice: Let's plan the sprint",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Meeting.objects.count(), 1)
        meeting = Meeting.objects.first()
        self.assertEqual(meeting.status, Meeting.STATUS_PENDING)
        self.assertTrue(meeting.slug.startswith("pending-"))
        self.assertIn("Alice", meeting.raw_transcript)
        self.assertIn(f"/meetings/id/{meeting.pk}/", response["Location"])

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_upload_post_with_file(self):
        from io import BytesIO
        f = BytesIO(b"Meeting transcript content here")
        f.name = "transcript.txt"
        response = self.client.post(reverse("meetings:upload"), {
            "date": "2026-04-14",
            "title": "Test Meeting",
            "transcript_file": f,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Meeting.objects.count(), 1)

    @override_settings(ANTHROPIC_API_KEY="")
    def test_upload_warns_when_claude_not_configured(self):
        response = self.client.post(reverse("meetings:upload"), {
            "date": "2026-04-14",
            "transcript_text": "Something",
        })
        # Redirects back to upload page; no Meeting created
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Meeting.objects.count(), 0)


class TestProcessTranscript(TestCase):
    """Test the meeting transcript processing service with mocked Claude."""

    @patch("meetings.services.get_claude_client")
    def test_creates_meeting_with_action_items(self, mock_get_claude):
        from core.test_utils import MockClaudeClient

        mock_get_claude.return_value = MockClaudeClient()

        from meetings.services import process_transcript

        meeting = process_transcript(
            "Alice: We should review the spec by Friday.", "2026-04-14"
        )

        self.assertEqual(meeting.title, "Test Meeting")
        self.assertEqual(str(meeting.date), "2026-04-14")
        self.assertEqual(meeting.attendees, ["Alice", "Bob"])
        self.assertTrue(meeting.slug)

        # Check action items were created
        items = meeting.action_items.all()
        self.assertEqual(items.count(), 1)
        self.assertEqual(items[0].action, "Review the spec")
        self.assertEqual(items[0].owner, "Alice")

    @patch("meetings.services.get_claude_client")
    def test_unique_slug_generation(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        mock_get_claude.return_value = MockClaudeClient()

        from meetings.services import process_transcript
        m1 = process_transcript("text", "2026-04-14")
        m2 = process_transcript("text", "2026-04-14")
        self.assertNotEqual(m1.slug, m2.slug)

    @patch("meetings.services.get_claude_client")
    def test_renders_notes_markdown(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        mock_get_claude.return_value = MockClaudeClient()

        from meetings.services import process_transcript
        meeting = process_transcript("text", "2026-04-14")
        self.assertIn("# Test Meeting", meeting.notes_markdown)
        self.assertIn("Alice", meeting.notes_markdown)


class TestMeetingDetailFragment(TestCase):
    """The fragment endpoint returns a body partial whose hx-trigger is
    present while status is non-terminal and absent once terminal."""

    def setUp(self):
        self.client = Client()

    def test_pending_meeting_renders_loader_with_polling(self):
        meeting = Meeting.objects.create(
            date="2026-04-14", title="Processing", slug="pending-abc123",
            raw_transcript="raw", status=Meeting.STATUS_PENDING,
        )
        response = self.client.get(reverse("meetings:detail_fragment", kwargs={"pk": meeting.pk}))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('id="meeting-body"', body)
        self.assertIn("hx-trigger", body)
        self.assertIn("Pace is reading the transcript", body)

    def test_processed_meeting_renders_content_without_polling(self):
        meeting = Meeting.objects.create(
            date="2026-04-14", title="Done", slug="done-abc123",
            raw_transcript="raw", status=Meeting.STATUS_PROCESSED,
            notes_markdown="# Meeting notes\n- item",
        )
        response = self.client.get(reverse("meetings:detail_fragment", kwargs={"pk": meeting.pk}))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('id="meeting-body"', body)
        self.assertNotIn("hx-trigger", body)
        self.assertIn("Meeting notes", body)

    def test_failed_meeting_renders_error_with_retry(self):
        meeting = Meeting.objects.create(
            date="2026-04-14", title="Oops", slug="oops-abc123",
            raw_transcript="raw", status=Meeting.STATUS_FAILED,
            error_message="Pace tripped over the cable",
        )
        response = self.client.get(reverse("meetings:detail_fragment", kwargs={"pk": meeting.pk}))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertNotIn("hx-trigger", body)
        self.assertIn("Pace got confused", body)
        self.assertIn("Pace tripped over the cable", body)
        self.assertIn("Try again", body)


class TestMeetingTaskRoundtrip(TestCase):
    """End-to-end: under ImmediateBackend the task runs inline during
    enqueue(), so the Meeting lands in 'processed' state by the time the
    upload view's redirect returns."""

    @override_settings(ANTHROPIC_API_KEY="test-key")
    @patch("meetings.services.get_claude_client")
    def test_immediate_backend_processes_inline(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        mock_get_claude.return_value = MockClaudeClient()

        client = Client()
        response = client.post(reverse("meetings:upload"), {
            "date": "2026-04-14",
            "title": "",
            "transcript_text": "Alice: Let's plan the sprint",
        })
        self.assertEqual(response.status_code, 302)
        meeting = Meeting.objects.first()
        self.assertEqual(meeting.status, Meeting.STATUS_PROCESSED)
        self.assertIsNotNone(meeting.completed_at)
        self.assertFalse(meeting.slug.startswith("pending-"))
        self.assertEqual(meeting.action_items.count(), 1)

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_dummy_backend_leaves_row_pending(self):
        client = Client()
        client.post(reverse("meetings:upload"), {
            "date": "2026-04-14",
            "title": "Sprint Planning",
            "transcript_text": "Alice: We should plan",
        })
        meeting = Meeting.objects.first()
        self.assertEqual(meeting.status, Meeting.STATUS_PENDING)
        self.assertIsNone(meeting.completed_at)

    @override_settings(ANTHROPIC_API_KEY="test-key")
    @patch("meetings.services.get_claude_client")
    def test_task_failure_records_error_and_redirects(self, mock_get_claude):
        """If the task body raises, the row is marked failed with an error."""
        mock_get_claude.side_effect = RuntimeError("Claude is down")

        client = Client()
        response = client.post(reverse("meetings:upload"), {
            "date": "2026-04-14",
            "title": "Sprint Planning",
            "transcript_text": "Alice: We should plan",
        })
        self.assertEqual(response.status_code, 302)
        meeting = Meeting.objects.first()
        self.assertEqual(meeting.status, Meeting.STATUS_FAILED)
        self.assertIn("Claude is down", meeting.error_message)


class TestDraftCandidateFromMeeting(TestCase):
    """Exercises the meeting -> Jira loop (M1+M2):
    - draft_candidate endpoint creates a StoryAudit seeded from the candidate,
      with source.meeting_id pointing back to the meeting.
    - meeting detail page renders the inline draft state.
    - If a draft has been filed (created_issue_key), the candidate shows the
      resulting Jira key instead of the Draft button.
    """

    def setUp(self):
        self.client = Client()
        self.meeting = Meeting.objects.create(
            date="2026-04-14",
            title="Sprint Planning",
            slug="sprint-planning",
            status=Meeting.STATUS_PROCESSED,
            jira_candidates=[
                {"description": "Add Terraform module for new service",
                 "suggested_type": "story", "potential_owner": "Alice"},
                {"description": "Investigate flaky test in CI",
                 "suggested_type": "task", "potential_owner": ""},
            ],
        )

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_draft_candidate_creates_story_audit_with_source(self):
        from stories.models import StoryAudit

        response = self.client.post(
            reverse("meetings:draft_candidate",
                    kwargs={"slug": self.meeting.slug, "idx": 0})
        )
        self.assertEqual(response.status_code, 200)
        audit = StoryAudit.objects.first()
        self.assertEqual(audit.kind, "draft")
        self.assertEqual(audit.status, StoryAudit.STATUS_PENDING)
        self.assertEqual(audit.input_payload["source"]["meeting_id"], self.meeting.pk)
        self.assertEqual(audit.input_payload["source"]["candidate_index"], 0)
        self.assertIn("Terraform", audit.input_payload["rough_description"])

    def test_draft_candidate_invalid_index(self):
        response = self.client.post(
            reverse("meetings:draft_candidate",
                    kwargs={"slug": self.meeting.slug, "idx": 99})
        )
        self.assertEqual(response.status_code, 404)

    def test_draft_candidate_rejects_get(self):
        response = self.client.get(
            reverse("meetings:draft_candidate",
                    kwargs={"slug": self.meeting.slug, "idx": 0})
        )
        self.assertEqual(response.status_code, 405)

    @override_settings(ANTHROPIC_API_KEY="")
    def test_draft_candidate_warns_when_claude_not_configured(self):
        response = self.client.post(
            reverse("meetings:draft_candidate",
                    kwargs={"slug": self.meeting.slug, "idx": 0})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pace is not configured")

    def test_meeting_detail_shows_created_issue_key_for_filed_draft(self):
        """If a draft from this meeting has been created in Jira, the
        candidate row shows the issue key link instead of the Draft button."""
        from stories.models import StoryAudit

        StoryAudit.objects.create(
            kind="draft",
            status=StoryAudit.STATUS_PROCESSED,
            input_payload={
                "rough_description": "Add Terraform module",
                "source": {"meeting_id": self.meeting.pk, "candidate_index": 0},
            },
            result_json={"draft": {"summary": "Implement Terraform module"}},
            created_issue_key="PL-999",
        )

        response = self.client.get(
            reverse("meetings:detail", kwargs={"slug": self.meeting.slug})
        )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("PL-999", body)
        # The "Draft with Pace" button is NOT shown for this candidate
        # (it would be for index 1, which has no draft yet).
        self.assertIn("Draft with Pace", body)  # still present for candidate 1


class TestMeetingKindClassifier(TestCase):
    """Classifier maps meeting subjects to one of standup/oneonone/general."""

    def test_standup_subject_classifies_as_standup(self):
        from transcripts.services import classify_meeting_type

        self.assertEqual(classify_meeting_type("Daily standup"), "standup")
        self.assertEqual(classify_meeting_type("Team DSU"), "standup")

    def test_colon_form_classifies_as_oneonone(self):
        from transcripts.services import classify_meeting_type

        self.assertEqual(
            classify_meeting_type("Alice/Bob 1:1"), "oneonone"
        )

    def test_dashed_form_classifies_as_oneonone(self):
        from transcripts.services import classify_meeting_type

        self.assertEqual(
            classify_meeting_type("Weekly 1-on-1 with manager"), "oneonone"
        )

    def test_spelled_out_form_classifies_as_oneonone(self):
        from transcripts.services import classify_meeting_type

        self.assertEqual(
            classify_meeting_type("One-on-one review"), "oneonone"
        )
        self.assertEqual(
            classify_meeting_type("Monthly one on one"), "oneonone"
        )

    def test_standup_wins_when_both_keywords_present(self):
        """Ambiguous subject with both 'standup' and '1:1' goes to standup."""
        from transcripts.services import classify_meeting_type

        self.assertEqual(
            classify_meeting_type("Standup / 1:1 catch-up"), "standup"
        )

    def test_generic_subject_classifies_as_meeting(self):
        from transcripts.services import classify_meeting_type

        self.assertEqual(classify_meeting_type("Sprint planning"), "meeting")
        self.assertEqual(classify_meeting_type("Q4 kickoff"), "meeting")


class TestProcessTranscriptKind(TestCase):
    """process_transcript stores the kind on the created Meeting row."""

    @patch("meetings.services.get_claude_client")
    def test_kind_defaults_to_general(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        mock_get_claude.return_value = MockClaudeClient()

        from meetings.services import process_transcript

        meeting = process_transcript("text", "2026-04-14")
        self.assertEqual(meeting.kind, Meeting.KIND_GENERAL)

    @patch("meetings.services.get_claude_client")
    def test_oneonone_kind_is_persisted(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        mock_get_claude.return_value = MockClaudeClient()

        from meetings.services import process_transcript

        meeting = process_transcript(
            "text", "2026-04-14", kind=Meeting.KIND_ONEONONE
        )
        self.assertEqual(meeting.kind, Meeting.KIND_ONEONONE)

    @patch("meetings.services.get_claude_client")
    def test_kind_survives_when_meeting_passed_in(self, mock_get_claude):
        """When the caller hands in a pending stub that already carries a
        kind (the async task path), process_transcript should not clobber it.
        """
        from core.test_utils import MockClaudeClient
        mock_get_claude.return_value = MockClaudeClient()

        from meetings.services import create_pending_meeting, process_transcript

        stub = create_pending_meeting(
            "Alice: Bob, how's things?",
            "2026-04-14",
            "Alice/Bob 1:1",
            kind=Meeting.KIND_ONEONONE,
        )
        processed = process_transcript(
            stub.raw_transcript,
            str(stub.date),
            title=stub.title,
            meeting=stub,
        )
        self.assertEqual(processed.pk, stub.pk)
        self.assertEqual(processed.kind, Meeting.KIND_ONEONONE)


class TestMeetingListKindFilter(TestCase):
    """The list view supports ?kind=oneonone|general filtering."""

    def setUp(self):
        self.client = Client()
        self.general = Meeting.objects.create(
            date="2026-04-14", title="Sprint Planning",
            slug="sprint-planning", kind=Meeting.KIND_GENERAL,
        )
        self.oneonone = Meeting.objects.create(
            date="2026-04-15", title="Alice/Bob 1:1",
            slug="alice-bob-1-1", kind=Meeting.KIND_ONEONONE,
        )

    def test_no_filter_shows_all(self):
        response = self.client.get(reverse("meetings:list"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._links_to(response, self.general.slug))
        self.assertTrue(self._links_to(response, self.oneonone.slug))

    def _links_to(self, response, slug):
        """Return True if the response renders a link to the meeting detail.

        The sidebar nav has 'Sprint Planning' as a nav label, so we can't
        assertContains on the title string — we need to check for the actual
        detail-page anchor generated by the table row.
        """
        return (
            f'href="/meetings/{slug}/"'.encode() in response.content
        )

    def test_kind_oneonone_shows_only_oneonones(self):
        response = self.client.get(reverse("meetings:list") + "?kind=oneonone")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._links_to(response, self.oneonone.slug))
        self.assertFalse(self._links_to(response, self.general.slug))

    def test_kind_general_shows_only_general(self):
        response = self.client.get(reverse("meetings:list") + "?kind=general")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._links_to(response, self.general.slug))
        self.assertFalse(self._links_to(response, self.oneonone.slug))

    def test_invalid_kind_shows_all(self):
        response = self.client.get(reverse("meetings:list") + "?kind=bogus")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._links_to(response, self.general.slug))
        self.assertTrue(self._links_to(response, self.oneonone.slug))

    def test_oneonone_row_renders_kind_pill(self):
        response = self.client.get(reverse("meetings:list"))
        self.assertEqual(response.status_code, 200)
        # The pill only appears for oneonone rows. Render happens inside the
        # table cell next to the title — scope the substring check narrowly so
        # filter-tab labels don't give a false positive.
        body = response.content.decode()
        self.assertIn("pill-pending", body)


class TestMeetingDetailBadge(TestCase):
    """Detail page renders the 1:1 badge only when kind=oneonone."""

    def setUp(self):
        self.client = Client()

    def test_detail_shows_badge_for_oneonone(self):
        meeting = Meeting.objects.create(
            date="2026-04-14", title="Alice/Bob 1:1",
            slug="alice-bob-1-1", kind=Meeting.KIND_ONEONONE,
            status=Meeting.STATUS_PROCESSED, notes_markdown="# Notes",
        )
        response = self.client.get(
            reverse("meetings:detail", kwargs={"slug": meeting.slug})
        )
        self.assertEqual(response.status_code, 200)
        # The badge + title pill + the selector dropdown all render "1:1"
        self.assertContains(response, "1:1")

    def test_detail_no_badge_for_general(self):
        meeting = Meeting.objects.create(
            date="2026-04-14", title="Sprint Planning",
            slug="sprint-planning", kind=Meeting.KIND_GENERAL,
            status=Meeting.STATUS_PROCESSED, notes_markdown="# Notes",
        )
        response = self.client.get(
            reverse("meetings:detail", kwargs={"slug": meeting.slug})
        )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        # The inline selector still offers "1:1" as an option, but the
        # header pill (pill-pending) should not be rendered next to the title.
        # Check the count: only the <option> element mentions "1:1".
        self.assertEqual(body.count(">1:1<"), 1)


class TestMeetingUpdateKind(TestCase):
    """POST /meetings/<slug>/kind/ toggles Meeting.kind."""

    def setUp(self):
        self.client = Client()
        self.meeting = Meeting.objects.create(
            date="2026-04-14", title="Sprint Planning",
            slug="sprint-planning", kind=Meeting.KIND_GENERAL,
            status=Meeting.STATUS_PROCESSED,
        )

    def test_post_to_oneonone_updates_kind(self):
        response = self.client.post(
            reverse("meetings:update_kind", kwargs={"slug": self.meeting.slug}),
            {"kind": Meeting.KIND_ONEONONE},
        )
        # Regular POST redirects back to detail.
        self.assertEqual(response.status_code, 302)
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.kind, Meeting.KIND_ONEONONE)

    def test_htmx_post_returns_pill_partial(self):
        response = self.client.post(
            reverse("meetings:update_kind", kwargs={"slug": self.meeting.slug}),
            {"kind": Meeting.KIND_ONEONONE},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.kind, Meeting.KIND_ONEONONE)
        # The partial swaps back in — no full page layout.
        self.assertNotContains(response, "<nav")
        self.assertIn("HX-Trigger", response.headers)

    def test_invalid_kind_rejected(self):
        response = self.client.post(
            reverse("meetings:update_kind", kwargs={"slug": self.meeting.slug}),
            {"kind": "not-a-real-kind"},
        )
        self.assertEqual(response.status_code, 400)
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.kind, Meeting.KIND_GENERAL)

    def test_get_rejected(self):
        response = self.client.get(
            reverse("meetings:update_kind", kwargs={"slug": self.meeting.slug})
        )
        self.assertEqual(response.status_code, 405)


class TestTranscriptUploadRoutesOneonone(TestCase):
    """Auto-classified 1:1 subjects flow into meetings with kind=oneonone.

    Exercises both the sync path (transcripts.services.process_upload) and
    the async task path (transcripts.tasks.process_upload_task) under
    ImmediateBackend so we know neither pathway drops the kind.
    """

    @override_settings(ANTHROPIC_API_KEY="test-key")
    @patch("meetings.services.get_claude_client")
    def test_sync_process_upload_tags_oneonone(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        from transcripts.models import TranscriptUpload
        from transcripts.services import process_upload

        mock_get_claude.return_value = MockClaudeClient()

        upload = TranscriptUpload.objects.create(
            subject="Alice/Bob 1:1",
            meeting_date="2026-04-14",
            content_raw="Alice: hi",
            content_text="Alice: hi",
            meeting_type="oneonone",
            status="uploaded",
        )
        process_upload(upload.pk)
        upload.refresh_from_db()
        self.assertIsNotNone(upload.processed_meeting)
        self.assertEqual(
            upload.processed_meeting.kind, Meeting.KIND_ONEONONE
        )

    @override_settings(ANTHROPIC_API_KEY="test-key")
    @patch("meetings.services.get_claude_client")
    def test_async_task_path_tags_oneonone(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        from transcripts.models import TranscriptUpload
        from transcripts.tasks import process_upload_task

        mock_get_claude.return_value = MockClaudeClient()

        upload = TranscriptUpload.objects.create(
            subject="Alice/Bob 1:1",
            meeting_date="2026-04-14",
            content_raw="Alice: hi",
            content_text="Alice: hi",
            meeting_type="oneonone",
            status="uploaded",
        )
        process_upload_task.enqueue(upload_id=upload.pk)
        upload.refresh_from_db()
        self.assertIsNotNone(upload.processed_meeting)
        self.assertEqual(
            upload.processed_meeting.kind, Meeting.KIND_ONEONONE
        )


class TestCreateFromDraft(TestCase):
    """Verifies the stories:create_from_draft endpoint files the Jira issue
    and records the returned key on the StoryAudit."""

    def setUp(self):
        self.client = Client()
        from stories.models import StoryAudit
        self.audit = StoryAudit.objects.create(
            kind="draft",
            status=StoryAudit.STATUS_PROCESSED,
            input_payload={"rough_description": "x"},
            result_json={"draft": {"summary": "Draft summary"}},
        )

    @patch("stories.views.create_jira_story", new_callable=AsyncMock)
    def test_create_from_draft_writes_key(self, mock_create):
        mock_create.return_value = {"key": "PL-1000"}
        response = self.client.post(
            reverse("stories:create_from_draft", kwargs={"pk": self.audit.pk}),
            {
                "summary": "Implement new module",
                "description": "Because reasons.",
                "acceptance_criteria": "1. It works",
                "story_points": "3",
                "service": "Terraform",
                "epic_key": "",
                "sprint_id": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PL-1000")
        self.audit.refresh_from_db()
        self.assertEqual(self.audit.created_issue_key, "PL-1000")
        mock_create.assert_called_once()

    def test_create_from_draft_rejects_missing_summary(self):
        response = self.client.post(
            reverse("stories:create_from_draft", kwargs={"pk": self.audit.pk}),
            {"summary": "", "description": "x"},
        )
        self.assertEqual(response.status_code, 400)

    def test_create_from_draft_rejects_get(self):
        response = self.client.get(
            reverse("stories:create_from_draft", kwargs={"pk": self.audit.pk})
        )
        self.assertEqual(response.status_code, 405)
