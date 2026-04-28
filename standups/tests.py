from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import TestCase, Client, override_settings
from django.urls import reverse

from meetings.models import ActionItem

from .models import Standup, StandupNote, StandupUpdate


class TestStandupModel(TestCase):
    def test_str(self):
        standup = Standup.objects.create(date="2026-04-14", slug="2026-04-14-standup")
        self.assertIn("2026-04-14", str(standup))

    def test_ordering(self):
        s1 = Standup.objects.create(date="2026-04-10", slug="s1")
        s2 = Standup.objects.create(date="2026-04-14", slug="s2")
        standups = list(Standup.objects.all())
        self.assertEqual(standups[0].pk, s2.pk)


class TestStandupViews(TestCase):
    def setUp(self):
        self.client = Client()

    def test_list_page_loads(self):
        response = self.client.get(reverse("standups:list"))
        self.assertEqual(response.status_code, 200)

    def test_upload_page_redirects_to_transcripts(self):
        response = self.client.get(reverse("standups:upload"))
        self.assertEqual(response.status_code, 302)

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_upload_creates_pending_standup_and_enqueues_task(self):
        response = self.client.post(reverse("standups:upload"), {
            "date": "2026-04-14",
            "transcript_text": "Alice: Done X, doing Y",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Standup.objects.count(), 1)
        standup = Standup.objects.first()
        self.assertEqual(standup.status, Standup.STATUS_PENDING)
        self.assertTrue(standup.slug.startswith("pending-"))
        self.assertIn(f"/standups/id/{standup.pk}/", response["Location"])

    def test_detail_page_loads(self):
        standup = Standup.objects.create(
            date="2026-04-14", slug="test-standup",
            notes_markdown="# Test", completed=True,
            status=Standup.STATUS_PROCESSED,
        )
        response = self.client.get(reverse("standups:detail", kwargs={"slug": standup.slug}))
        self.assertEqual(response.status_code, 200)

    def test_delete_standup(self):
        standup = Standup.objects.create(date="2026-04-14", slug="del-test")
        response = self.client.post(reverse("standups:delete", kwargs={"slug": standup.slug}))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Standup.objects.count(), 0)

    def test_start_standup(self):
        response = self.client.post(reverse("standups:start_standup"), {
            "date": "2026-04-14",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Standup.objects.count(), 1)


@override_settings(
    JIRA_BASE_URL="https://test.atlassian.net",
    JIRA_API_TOKEN="test",
    JIRA_USER_EMAIL="test@test.com",
    JIRA_PROJECT_KEY="PL",
)
class TestStandupRunnerViews(TestCase):
    def setUp(self):
        self.client = Client()
        self.standup = Standup.objects.create(date="2026-04-14", slug="runner-test")
        from jira_integration.tests import _mock_jira
        self.mock_jira = _mock_jira()
        self.patcher = patch("standups.views.get_jira_client", return_value=self.mock_jira)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()

    def test_run_standup_loads(self):
        response = self.client.get(reverse("standups:run_standup", args=[self.standup.pk]))
        self.assertEqual(response.status_code, 200)

    def test_post_comment(self):
        response = self.client.post(
            reverse("standups:post_comment", args=[self.standup.pk, "PL-100"]),
            {"comment": "Working on it", "person_name": "Alice"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(StandupUpdate.objects.count(), 1)

    def test_post_comment_empty(self):
        response = self.client.post(
            reverse("standups:post_comment", args=[self.standup.pk, "PL-100"]),
            {"comment": "", "person_name": "Alice"},
        )
        self.assertEqual(response.status_code, 400)

    def test_get_transitions(self):
        response = self.client.get(
            reverse("standups:get_transitions", args=[self.standup.pk, "PL-100"]),
        )
        self.assertEqual(response.status_code, 200)

    def test_transition_issue(self):
        response = self.client.post(
            reverse("standups:transition_issue", args=[self.standup.pk, "PL-100"]),
            {"transition_id": "2", "transition_name": "In Progress"},
        )
        self.assertEqual(response.status_code, 200)

    def test_transition_issue_no_id(self):
        response = self.client.post(
            reverse("standups:transition_issue", args=[self.standup.pk, "PL-100"]),
            {"transition_id": "", "transition_name": ""},
        )
        self.assertEqual(response.status_code, 400)

    def test_finish_standup(self):
        StandupUpdate.objects.create(
            standup=self.standup, person_name="Alice",
            ticket_keys=["PL-100"], proposed_comment="Done X",
            jira_comment_status="posted",
        )
        response = self.client.post(
            reverse("standups:finish_standup", args=[self.standup.pk]),
        )
        self.assertEqual(response.status_code, 302)
        self.standup.refresh_from_db()
        self.assertTrue(self.standup.completed)

    def test_finish_standup_no_updates(self):
        response = self.client.post(
            reverse("standups:finish_standup", args=[self.standup.pk]),
        )
        self.assertEqual(response.status_code, 302)  # Redirects with warning

    def test_upload_transcript_to_standup(self):
        response = self.client.post(
            reverse("standups:upload_transcript", kwargs={"slug": self.standup.slug}),
            {"transcript_text": "Alice: Done X, doing Y"},
        )
        self.assertEqual(response.status_code, 302)
        self.standup.refresh_from_db()
        self.assertIn("Alice", self.standup.raw_transcript)


class TestStandupDetailView(TestCase):
    def setUp(self):
        self.client = Client()
        self.standup = Standup.objects.create(
            date="2026-04-14", slug="detail-view-test",
            notes_markdown="# Notes", summary="Test summary",
            completed=True,
            status=Standup.STATUS_PROCESSED,
        )
        StandupUpdate.objects.create(
            standup=self.standup, person_name="Alice",
            done="PL-100", today="PL-101", blockers="",
            ticket_keys=["PL-100"], proposed_comment="Done PL-100",
            jira_comment_status="proposed",
        )

    @override_settings(
        JIRA_BASE_URL="https://test.atlassian.net",
        JIRA_API_TOKEN="test",
        JIRA_USER_EMAIL="test@test.com",
    )
    @patch("standups.views.get_jira_client")
    def test_detail_with_jira_data(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        response = self.client.get(
            reverse("standups:detail", kwargs={"slug": self.standup.slug})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alice")

    def test_upload_transcript_to_detail(self):
        response = self.client.post(
            reverse("standups:upload_transcript", kwargs={"slug": self.standup.slug}),
            {"transcript_text": "Alice: Done X"},
        )
        self.assertEqual(response.status_code, 302)
        self.standup.refresh_from_db()
        self.assertEqual(self.standup.raw_transcript, "Alice: Done X")

    def test_upload_transcript_empty(self):
        response = self.client.post(
            reverse("standups:upload_transcript", kwargs={"slug": self.standup.slug}),
            {"transcript_text": ""},
        )
        self.assertEqual(response.status_code, 302)


class TestStandupAnalysis(TestCase):
    def setUp(self):
        self.client = Client()
        self.standup = Standup.objects.create(
            date="2026-04-14", slug="analysis-test",
            raw_transcript="Alice: Done X, doing Y",
        )
        StandupUpdate.objects.create(
            standup=self.standup, person_name="Alice",
            ticket_keys=["PL-100"], proposed_comment="Done X",
            jira_comment_status="posted",
        )

    @patch("standups.views.get_claude_client")
    def test_analyze_transcript(self, mock_claude_factory):
        from core.test_utils import MockClaudeClient
        import json
        mock_claude = MockClaudeClient()
        mock_claude._call = MagicMock(return_value=json.dumps({
            "missed_updates": [],
            "new_action_items": [],
            "blockers": [],
            "recommended_jira_comments": [],
            "summary": "Nothing missed",
        }))
        mock_claude._parse_json_response = MockClaudeClient()._parse_json_response
        mock_claude_factory.return_value = mock_claude

        response = self.client.get(
            reverse("standups:analyze_transcript", kwargs={"slug": self.standup.slug}),
        )
        self.assertEqual(response.status_code, 200)

    def test_analyze_transcript_no_transcript(self):
        self.standup.raw_transcript = ""
        self.standup.save()
        response = self.client.get(
            reverse("standups:analyze_transcript", kwargs={"slug": self.standup.slug}),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No transcript")


class TestProcessStandup(TestCase):
    @patch("standups.services.get_claude_client")
    def test_creates_standup_with_updates(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        mock_get_claude.return_value = MockClaudeClient()

        from standups.services import process_standup
        standup = process_standup("Alice: Done X, doing Y", "2026-04-14")

        self.assertIsNotNone(standup)
        self.assertEqual(str(standup.date), "2026-04-14")
        self.assertTrue(standup.slug)
        self.assertEqual(standup.updates.count(), 1)
        self.assertEqual(standup.updates.first().person_name, "Alice")

    @patch("standups.services.get_claude_client")
    def test_unique_slug(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        mock_get_claude.return_value = MockClaudeClient()

        from standups.services import process_standup
        s1 = process_standup("text", "2026-04-14")
        s2 = process_standup("text", "2026-04-14")
        self.assertNotEqual(s1.slug, s2.slug)

    @patch("standups.services.get_claude_client")
    def test_renders_markdown(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        mock_get_claude.return_value = MockClaudeClient()

        from standups.services import process_standup
        standup = process_standup("text", "2026-04-14")
        self.assertIn("Standup", standup.notes_markdown)

    @patch("standups.services.get_claude_client")
    def test_processes_proposed_comments(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        import json
        mock_claude = MockClaudeClient()
        mock_claude.standup_response = {
            "date": "2026-04-14",
            "attendees": ["Alice"],
            "updates": [
                {"person_name": "Alice", "done": "PL-123", "today": "PL-124",
                 "blockers": "", "ticket_keys": ["PL-123"]},
            ],
            "blockers": [],
            "key_callouts": [],
            "proposed_jira_comments": [
                {"ticket_key": "PL-123", "comment": "Completed PL-123", "source_person": "Alice"},
            ],
        }
        mock_get_claude.return_value = mock_claude

        from standups.services import process_standup
        standup = process_standup("text", "2026-04-14")
        update = standup.updates.first()
        self.assertEqual(update.jira_comment_status, "proposed")
        self.assertIn("Completed", update.proposed_comment)


class TestStandupDetailFragment(TestCase):
    """The fragment endpoint returns a body partial whose hx-trigger is
    present while status is non-terminal and absent once terminal."""

    def setUp(self):
        self.client = Client()

    def test_pending_renders_loader_with_polling(self):
        standup = Standup.objects.create(
            date="2026-04-14", slug="pending-sd",
            raw_transcript="raw", status=Standup.STATUS_PENDING,
        )
        response = self.client.get(
            reverse("standups:detail_fragment", kwargs={"pk": standup.pk})
        )
        body = response.content.decode()
        self.assertIn('id="standup-body"', body)
        self.assertIn("hx-trigger", body)

    def test_processed_renders_content_without_polling(self):
        standup = Standup.objects.create(
            date="2026-04-14", slug="done-sd",
            raw_transcript="raw", status=Standup.STATUS_PROCESSED,
            notes_markdown="## Alice done",
        )
        response = self.client.get(
            reverse("standups:detail_fragment", kwargs={"pk": standup.pk})
        )
        body = response.content.decode()
        self.assertIn('id="standup-body"', body)
        self.assertNotIn("hx-trigger", body)

    def test_failed_renders_error_without_polling(self):
        standup = Standup.objects.create(
            date="2026-04-14", slug="fail-sd",
            raw_transcript="raw", status=Standup.STATUS_FAILED,
            error_message="Pace tripped",
        )
        response = self.client.get(
            reverse("standups:detail_fragment", kwargs={"pk": standup.pk})
        )
        body = response.content.decode()
        self.assertNotIn("hx-trigger", body)
        self.assertIn("Pace tripped", body)


class TestStandupNotes(TestCase):
    """Coverage for the free-form standup notes feature — add, delete,
    promote-to-action, promote-to-story stamping, and markdown inclusion."""

    def setUp(self):
        self.client = Client()
        self.standup = Standup.objects.create(
            date="2026-04-14", slug="notes-test",
            status=Standup.STATUS_PROCESSED,
        )

    def test_add_note_creates_row_and_renders_partial(self):
        response = self.client.post(
            reverse("standups:add_note", args=[self.standup.pk]),
            {
                "text": "Cross-cutting concern: CI flaky on main",
                "person_name": "Alice",
                "category": "blocker",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(StandupNote.objects.count(), 1)
        note = StandupNote.objects.first()
        self.assertEqual(note.text, "Cross-cutting concern: CI flaky on main")
        self.assertEqual(note.person_name, "Alice")
        self.assertEqual(note.category, "blocker")
        self.assertContains(response, "CI flaky on main")
        # Toast trigger should be set so the UI confirms capture.
        self.assertIn("HX-Trigger", response.headers)

    def test_add_note_defaults_to_discussion_for_unknown_category(self):
        response = self.client.post(
            reverse("standups:add_note", args=[self.standup.pk]),
            {"text": "Generic thing", "category": "bogus"},
        )
        self.assertEqual(response.status_code, 200)
        note = StandupNote.objects.first()
        self.assertEqual(note.category, StandupNote.CATEGORY_DISCUSSION)

    def test_add_note_with_blank_text_returns_400_warning(self):
        response = self.client.post(
            reverse("standups:add_note", args=[self.standup.pk]),
            {"text": "   ", "category": "discussion"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(StandupNote.objects.count(), 0)
        self.assertContains(response, "Pace needs something", status_code=400)

    def test_add_note_rejects_get(self):
        response = self.client.get(
            reverse("standups:add_note", args=[self.standup.pk]),
        )
        self.assertEqual(response.status_code, 405)

    def test_delete_note_removes_row_and_returns_empty_body(self):
        note = StandupNote.objects.create(standup=self.standup, text="Kill me")
        response = self.client.post(
            reverse("standups:delete_note", args=[self.standup.pk, note.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")
        self.assertFalse(StandupNote.objects.filter(pk=note.pk).exists())

    def test_delete_note_404_for_wrong_standup(self):
        other = Standup.objects.create(date="2026-04-15", slug="other")
        note = StandupNote.objects.create(standup=other, text="Elsewhere")
        response = self.client.post(
            reverse("standups:delete_note", args=[self.standup.pk, note.pk]),
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(StandupNote.objects.filter(pk=note.pk).exists())

    def test_promote_to_action_creates_action_item_and_stamps_note(self):
        note = StandupNote.objects.create(
            standup=self.standup,
            text="Follow up on vendor SLA response",
            person_name="Bob",
            category="ktlo",
        )
        response = self.client.post(
            reverse(
                "standups:promote_note_to_action",
                args=[self.standup.pk, note.pk],
            ),
        )
        self.assertEqual(response.status_code, 200)

        self.assertEqual(ActionItem.objects.count(), 1)
        action = ActionItem.objects.first()
        self.assertEqual(action.action, "Follow up on vendor SLA response")
        self.assertEqual(action.owner, "Bob")
        self.assertEqual(action.source_standup_id, self.standup.pk)
        self.assertEqual(action.status, "open")

        note.refresh_from_db()
        self.assertEqual(note.promoted_action_item_id, action.pk)
        # Re-rendered row should reflect the promoted state (no promote button).
        self.assertContains(response, "Action item")

    def test_promote_to_action_is_idempotent(self):
        note = StandupNote.objects.create(standup=self.standup, text="Thing")
        self.client.post(
            reverse(
                "standups:promote_note_to_action",
                args=[self.standup.pk, note.pk],
            ),
        )
        self.client.post(
            reverse(
                "standups:promote_note_to_action",
                args=[self.standup.pk, note.pk],
            ),
        )
        self.assertEqual(ActionItem.objects.count(), 1)

    def test_run_standup_lists_existing_notes(self):
        StandupNote.objects.create(
            standup=self.standup, text="Alpha", category="discussion",
        )
        StandupNote.objects.create(
            standup=self.standup, text="Beta", category="blocker",
        )
        # run_standup tries to reach Jira — mock the service import to a no-op.
        with patch(
            "standups.services.build_standup_run_context",
            return_value={"team_data": [], "sprint_name": ""},
        ):
            response = self.client.get(
                reverse("standups:run_standup", args=[self.standup.pk]),
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alpha")
        self.assertContains(response, "Beta")


class TestCreateStoryStandupNoteStamp(TestCase):
    """Posting to stories:create_story with source_standup_note_id should
    stamp the originating StandupNote with the new Jira key."""

    def setUp(self):
        self.client = Client()
        self.standup = Standup.objects.create(
            date="2026-04-14", slug="stamp-test",
            status=Standup.STATUS_PROCESSED,
        )
        self.note = StandupNote.objects.create(
            standup=self.standup,
            text="Build a shared review action",
            category="story_idea",
        )

    @patch("stories.views.create_jira_story")
    def test_create_story_stamps_promoted_jira_key(self, mock_create):
        async def fake_create(**kwargs):
            return {"key": "PL-999"}
        mock_create.side_effect = fake_create

        response = self.client.post(
            reverse("stories:create_story"),
            {
                "summary": "Shared review action",
                "description": "We need it.",
                "acceptance_criteria": "It works.",
                "story_points": "3",
                "service": "GitHub",
                "epic_key": "",
                "sprint_id": "",
                "source_standup_note_id": str(self.note.pk),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.note.refresh_from_db()
        self.assertEqual(self.note.promoted_jira_key, "PL-999")

    @patch("stories.views.create_jira_story")
    def test_create_story_without_source_note_leaves_notes_alone(self, mock_create):
        async def fake_create(**kwargs):
            return {"key": "PL-1000"}
        mock_create.side_effect = fake_create

        response = self.client.post(
            reverse("stories:create_story"),
            {
                "summary": "Something else",
                "description": "desc",
                "acceptance_criteria": "ac",
                "story_points": "3",
                "service": "GitHub",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.note.refresh_from_db()
        self.assertEqual(self.note.promoted_jira_key, "")

    @patch("stories.views.create_jira_story")
    def test_create_story_ignores_invalid_source_note_id(self, mock_create):
        """Garbage in the hidden field must not break the main flow."""
        async def fake_create(**kwargs):
            return {"key": "PL-1001"}
        mock_create.side_effect = fake_create

        response = self.client.post(
            reverse("stories:create_story"),
            {
                "summary": "Something",
                "description": "desc",
                "acceptance_criteria": "ac",
                "story_points": "3",
                "service": "GitHub",
                "source_standup_note_id": "not-a-number",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.note.refresh_from_db()
        self.assertEqual(self.note.promoted_jira_key, "")


class TestFinishStandupIncludesNotes(TestCase):
    """`finish_standup` should fold any StandupNotes into the generated
    markdown under a Discussion section."""

    def setUp(self):
        self.client = Client()
        self.standup = Standup.objects.create(
            date="2026-04-14", slug="finish-notes-test",
            status=Standup.STATUS_PROCESSED,
        )
        StandupUpdate.objects.create(
            standup=self.standup, person_name="Alice",
            ticket_keys=["PL-100"], proposed_comment="Done X",
            jira_comment_status="posted",
        )

    @patch("standups.views.logger")
    @patch("standups.services.generate_standup_summary", return_value="")
    def test_finish_standup_includes_notes_in_markdown(self, *_):
        StandupNote.objects.create(
            standup=self.standup,
            text="Flaky CI on main",
            person_name="Alice",
            category="blocker",
        )
        promoted = ActionItem.objects.create(
            action="Reach out to vendor", owner="Bob", status="open",
        )
        StandupNote.objects.create(
            standup=self.standup,
            text="Reach out to vendor",
            person_name="Bob",
            category="ktlo",
            promoted_action_item=promoted,
        )
        StandupNote.objects.create(
            standup=self.standup,
            text="Shared review GH action",
            category="story_idea",
            promoted_jira_key="PL-999",
        )

        response = self.client.post(
            reverse("standups:finish_standup", args=[self.standup.pk]),
        )
        self.assertEqual(response.status_code, 302)

        self.standup.refresh_from_db()
        md = self.standup.notes_markdown
        self.assertIn("## Discussion & Non-Sprint Notes", md)
        self.assertIn("Flaky CI on main", md)
        self.assertIn("raised by Alice", md)
        self.assertIn("[Blocker]", md)
        self.assertIn("[KTLO / Ops]", md)
        self.assertIn("(→ action item)", md)
        self.assertIn("[Story idea]", md)
        self.assertIn("(→ PL-999)", md)

    @patch("standups.services.generate_standup_summary", return_value="")
    def test_finish_standup_omits_discussion_section_when_no_notes(self, *_):
        response = self.client.post(
            reverse("standups:finish_standup", args=[self.standup.pk]),
        )
        self.assertEqual(response.status_code, 302)
        self.standup.refresh_from_db()
        self.assertNotIn("Discussion & Non-Sprint Notes", self.standup.notes_markdown)


class TestRenderStandupMarkdown(TestCase):
    def test_renders_all_sections(self):
        from standups.services import _render_standup_markdown
        data = {
            "attendees": ["Alice", "Bob"],
            "updates": [
                {"person_name": "Alice", "done": "X", "today": "Y", "blockers": "", "ticket_keys": ["PL-1"]},
            ],
            "blockers": [{"description": "Blocked on API", "owner": "Alice", "ticket_key": "PL-2"}],
            "key_callouts": ["Sprint ends Friday"],
        }
        result = _render_standup_markdown(data, "2026-04-14")
        self.assertIn("Alice", result)
        self.assertIn("Blocked on API", result)
        self.assertIn("Sprint ends Friday", result)
