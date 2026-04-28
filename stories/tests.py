from unittest.mock import AsyncMock, MagicMock, patch

from django.test import TestCase, Client, override_settings
from django.urls import reverse

from .services import BLOCKER, SUGGESTION, WARNING, check_story_quality


class TestCheckStoryQuality(TestCase):
    """Tests for the pure-logic story quality checker."""

    def _make_issue(self, **overrides):
        """Build a baseline issue dict that passes all checks."""
        data = {
            "issue_key": "PL-100",
            "summary": "Implement new feature",
            "status": "To Do",
            "story_points": 3,
            "assignee": "Alice",
            "epic_key": "PL-50",
            "service_field": "Terraform",
            "description": "A description of the feature.",
            "acceptance_criteria": "Given X, When Y, Then Z",
        }
        data.update(overrides)
        return data

    def test_clean_story_passes(self):
        """A fully populated story should have zero findings."""
        findings = check_story_quality(self._make_issue())
        self.assertEqual(findings, [])

    # ----- Story Points -----

    def test_no_points_is_blocker(self):
        findings = check_story_quality(self._make_issue(story_points=None))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], BLOCKER)
        self.assertEqual(findings[0]["check"], "Story Points")
        self.assertEqual(findings[0]["fix_type"], "set_points")

    def test_zero_points_is_blocker(self):
        findings = check_story_quality(self._make_issue(story_points=0))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], BLOCKER)

    def test_13_points_is_blocker(self):
        findings = check_story_quality(self._make_issue(story_points=13))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], BLOCKER)
        self.assertIn("broken down", findings[0]["message"])

    def test_8_points_is_warning(self):
        findings = check_story_quality(self._make_issue(story_points=8))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], WARNING)
        self.assertIn("breaking down", findings[0]["message"])

    def test_5_points_passes(self):
        findings = check_story_quality(self._make_issue(story_points=5))
        self.assertEqual(findings, [])

    # ----- Acceptance Criteria -----

    def test_no_ac_and_no_ac_in_description_is_blocker(self):
        findings = check_story_quality(
            self._make_issue(acceptance_criteria="", description="Just a description")
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], BLOCKER)
        self.assertEqual(findings[0]["check"], "Acceptance Criteria")

    def test_ac_in_dedicated_field_passes(self):
        findings = check_story_quality(
            self._make_issue(acceptance_criteria="Given X, When Y, Then Z")
        )
        self.assertEqual(findings, [])

    def test_ac_markers_in_description_is_warning(self):
        findings = check_story_quality(
            self._make_issue(
                acceptance_criteria="",
                description="## Acceptance Criteria\n- [ ] Verify login",
            )
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], WARNING)
        self.assertEqual(findings[0]["check"], "Acceptance Criteria")
        self.assertEqual(findings[0]["fix_type"], "migrate_ac")

    def test_gwt_in_description_is_warning(self):
        findings = check_story_quality(
            self._make_issue(
                acceptance_criteria="",
                description="Given a user exists When they log in Then they see dashboard",
            )
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["fix_type"], "migrate_ac")
        self.assertEqual(findings[0]["severity"], WARNING)

    def test_checklist_in_description_is_warning(self):
        findings = check_story_quality(
            self._make_issue(
                acceptance_criteria="",
                description="Tasks:\n- [ ] Do this\n- [ ] Do that",
            )
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["fix_type"], "migrate_ac")

    def test_quoted_single_gwt_verb_stays_blocker(self):
        """A description that only mentions 'Given' once in prose shouldn't
        trip the migrate warning — it should still be BLOCKER."""
        findings = check_story_quality(
            self._make_issue(
                acceptance_criteria="",
                description="We might use something like `Given an empty board`.",
            )
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], BLOCKER)
        self.assertEqual(findings[0]["fix_type"], "draft_ac")

    def test_ac_in_field_ignores_description_markers(self):
        """Custom field populated → no AC finding even if description has markers."""
        findings = check_story_quality(
            self._make_issue(
                acceptance_criteria="1. Something real",
                description="## Acceptance Criteria\n- [ ] Stale text",
            )
        )
        self.assertEqual(findings, [])

    # ----- Service Field -----

    def test_no_service_is_warning(self):
        findings = check_story_quality(self._make_issue(service_field=""))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], WARNING)
        self.assertEqual(findings[0]["check"], "Service Field")

    # ----- Epic Link -----

    def test_no_epic_is_warning(self):
        findings = check_story_quality(self._make_issue(epic_key=""))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], WARNING)
        self.assertEqual(findings[0]["check"], "Epic Link")

    # ----- Summary -----

    def test_lowercase_summary_is_suggestion(self):
        findings = check_story_quality(
            self._make_issue(summary="fix the login bug")
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], SUGGESTION)
        self.assertEqual(findings[0]["check"], "Summary")

    def test_capitalized_summary_passes(self):
        findings = check_story_quality(self._make_issue(summary="Fix the login bug"))
        self.assertEqual(findings, [])

    # ----- Description -----

    def test_empty_description_is_warning(self):
        findings = check_story_quality(self._make_issue(description=""))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], WARNING)
        self.assertEqual(findings[0]["check"], "Description")

    def test_whitespace_description_is_warning(self):
        findings = check_story_quality(self._make_issue(description="   "))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], WARNING)

    # ----- Multiple findings -----

    def test_multiple_issues(self):
        """A story missing everything should produce 6 findings."""
        findings = check_story_quality(
            self._make_issue(
                story_points=None,
                acceptance_criteria="",
                service_field="",
                epic_key="",
                description="",
                summary="fix thing",
            )
        )
        checks = {f["check"] for f in findings}
        self.assertIn("Story Points", checks)
        self.assertIn("Acceptance Criteria", checks)
        self.assertIn("Service Field", checks)
        self.assertIn("Epic Link", checks)
        self.assertIn("Description", checks)
        self.assertIn("Summary", checks)
        self.assertEqual(len(findings), 6)


@override_settings(
    JIRA_BASE_URL="https://test.atlassian.net",
    JIRA_API_TOKEN="test",
    JIRA_USER_EMAIL="test@test.com",
    JIRA_PROJECT_KEY="PL",
)
class TestStoriesViews(TestCase):
    def setUp(self):
        self.client = Client()

    def test_review_page_loads(self):
        response = self.client.get(reverse("stories:review"))
        self.assertEqual(response.status_code, 200)

    def test_backlog_review_page_loads(self):
        response = self.client.get(reverse("stories:backlog_review"))
        self.assertEqual(response.status_code, 200)

    @patch("stories.views.get_jira_client")
    def test_create_story_page_loads(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()
        response = self.client.get(reverse("stories:create_story"))
        self.assertEqual(response.status_code, 200)

    @patch("stories.views.create_jira_story", new_callable=AsyncMock)
    def test_create_story_submit(self, mock_create):
        mock_create.return_value = {"key": "PL-200", "id": "999"}

        response = self.client.post(reverse("stories:create_story"), {
            "summary": "Test story",
            "description": "Test description",
            "acceptance_criteria": "1. Test",
            "story_points": "3",
            "service": "Github",
            "epic_key": "PL-50",
            "sprint_id": "",
        })
        self.assertEqual(response.status_code, 302)

    @override_settings(ANTHROPIC_API_KEY="test-key")
    @patch("core.claude_client.get_claude_client")
    def test_draft_story_runs_under_immediate_backend(self, mock_claude_factory):
        """ImmediateBackend runs the draft task inline, so the response already
        contains the rendered form."""
        from core.test_utils import MockClaudeClient
        mock_claude = MockClaudeClient()
        mock_claude.draft_story = MagicMock(return_value={
            "summary": "Test drafted story",
            "description": "AI description",
            "acceptance_criteria": "1. First\n2. Second",
            "suggested_points": 3,
            "suggested_service": "Github",
            "rationale": "Simple task",
        })
        mock_claude_factory.return_value = mock_claude

        response = self.client.post(reverse("stories:draft_story"), {
            "rough_description": "I need a test story",
            "epic_key": "",
            "sprint_id": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test drafted story")

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_draft_story_under_dummy_backend_shows_loader(self):
        """DummyBackend doesn't run the task; the response is the polling wrapper."""
        response = self.client.post(reverse("stories:draft_story"), {
            "rough_description": "I need a test story",
            "epic_key": "",
            "sprint_id": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pace is drafting")
        self.assertContains(response, "hx-trigger")

    @patch("stories.views.get_jira_client")
    def test_backlog_action_move_to_todo(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        response = self.client.post(reverse("stories:backlog_action"), {
            "action": "move_to_todo",
            "issue_key": "PL-100",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "moved to To Do")

    @patch("stories.views.get_jira_client")
    @patch("stories.views.get_available_sprints", new_callable=AsyncMock)
    def test_backlog_action_move_to_sprint(self, mock_sprints, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()
        mock_sprints.return_value = [{"id": 100, "name": "Sprint 1", "state": "active", "start": "", "end": ""}]

        response = self.client.post(reverse("stories:backlog_action"), {
            "action": "move_to_sprint",
            "issue_key": "PL-100",
            "sprint_name": "Sprint 1",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "added to Sprint 1")

    @patch("stories.views.get_jira_client")
    def test_backlog_action_close_issue(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        response = self.client.post(reverse("stories:backlog_action"), {
            "action": "close_issue",
            "issue_key": "PL-100",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "closed")

    def test_backlog_action_unknown(self):
        response = self.client.post(reverse("stories:backlog_action"), {
            "action": "invalid",
        })
        self.assertEqual(response.status_code, 400)

    @override_settings(
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_review_post_creates_pending_audit(self):
        from .models import StoryAudit
        response = self.client.post(reverse("stories:review"), {
            "scope": "backlog",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(StoryAudit.objects.count(), 1)
        audit = StoryAudit.objects.first()
        self.assertEqual(audit.kind, "audit")
        self.assertEqual(audit.scope, "backlog")
        self.assertEqual(audit.status, StoryAudit.STATUS_PENDING)
        self.assertIn(f"/stories/audit/{audit.pk}/", response["Location"])

    def test_sprint_planning_page_loads(self):
        """Planning page shell renders even with no audits/insights yet."""
        response = self.client.get(reverse("stories:sprint_planning"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sprint Planning")
        self.assertContains(response, "Team workload")

    def test_sprint_planning_shows_latest_backlog_summary(self):
        """If a processed backlog StoryAudit exists, the summary is surfaced."""
        from .models import StoryAudit
        StoryAudit.objects.create(
            kind="backlog",
            status=StoryAudit.STATUS_PROCESSED,
            result_json={
                "total": 42,
                "ready": 20,
                "needs_work": 22,
                "status_issue_count": 3,
                "ai_analysis": {"summary": "Backlog is trending better."},
            },
        )
        response = self.client.get(reverse("stories:sprint_planning"))
        self.assertContains(response, "42")
        self.assertContains(response, "Backlog is trending better")

    @override_settings(
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_backlog_review_post_creates_pending_audit(self):
        from .models import StoryAudit
        response = self.client.post(reverse("stories:backlog_review"))
        self.assertEqual(response.status_code, 302)
        audit = StoryAudit.objects.first()
        self.assertEqual(audit.kind, "backlog")
        self.assertEqual(audit.status, StoryAudit.STATUS_PENDING)

    @patch("stories.views.apply_story_points", new_callable=AsyncMock)
    def test_apply_fix_set_points(self, mock_apply):
        response = self.client.post(reverse("stories:apply_fix"), {
            "issue_key": "PL-100",
            "fix_type": "set_points",
            "value": "5",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "5 points")

    @patch("stories.views.apply_service", new_callable=AsyncMock)
    def test_apply_fix_set_service(self, mock_apply):
        response = self.client.post(reverse("stories:apply_fix"), {
            "issue_key": "PL-100",
            "fix_type": "set_service",
            "value": "Github",
        })
        self.assertEqual(response.status_code, 200)

    @patch("stories.views.apply_acceptance_criteria", new_callable=AsyncMock)
    def test_apply_fix_draft_ac(self, mock_apply):
        response = self.client.post(reverse("stories:apply_fix"), {
            "issue_key": "PL-100",
            "fix_type": "draft_ac",
            "value": "1. Test criterion",
        })
        self.assertEqual(response.status_code, 200)

    @patch("stories.views.apply_acceptance_criteria", new_callable=AsyncMock)
    def test_apply_fix_migrate_ac_writes_to_custom_field(self, mock_apply):
        response = self.client.post(reverse("stories:apply_fix"), {
            "issue_key": "PL-100",
            "fix_type": "migrate_ac",
            "value": "1. Migrated criterion\n2. Another",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Moved AC to dedicated field")
        # apply_acceptance_criteria is the sole write path — same helper
        # used by draft_ac. Description is deliberately not touched.
        mock_apply.assert_called_once()
        args, _ = mock_apply.call_args
        self.assertEqual(args[0], "PL-100")
        self.assertIn("Migrated criterion", args[1])

    def test_apply_fix_migrate_ac_rejects_empty_value(self):
        response = self.client.post(reverse("stories:apply_fix"), {
            "issue_key": "PL-100",
            "fix_type": "migrate_ac",
            "value": "   ",
        })
        self.assertEqual(response.status_code, 400)

    def test_apply_fix_unknown_type(self):
        response = self.client.post(reverse("stories:apply_fix"), {
            "issue_key": "PL-100",
            "fix_type": "invalid",
            "value": "x",
        })
        self.assertEqual(response.status_code, 400)

    @patch("stories.views.apply_description", new_callable=AsyncMock)
    def test_apply_fix_draft_description(self, mock_apply):
        response = self.client.post(reverse("stories:apply_fix"), {
            "issue_key": "PL-100",
            "fix_type": "draft_description",
            "value": "New description",
        })
        self.assertEqual(response.status_code, 200)

    def test_create_story_no_summary_redirects(self):
        response = self.client.post(reverse("stories:create_story"), {
            "summary": "",
            "description": "test",
        })
        self.assertEqual(response.status_code, 302)

    def test_draft_story_empty_description(self):
        response = self.client.post(reverse("stories:draft_story"), {
            "rough_description": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "enter a description")


class TestGenerateRecommendations(TestCase):
    @patch("stories.services.get_claude_client")
    def test_merges_recommendations(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        import json
        mock_claude = MockClaudeClient()
        mock_claude._call = MagicMock(return_value=json.dumps([
            {"key": "PL-1", "suggested_points": 3, "suggested_ac": "AC text",
             "suggested_description": None, "suggested_service": "Github",
             "recommendation": "Add points and AC"},
        ]))
        mock_get_claude.return_value = mock_claude

        from stories.services import generate_recommendations
        stories = [
            {"issue_key": "PL-1", "summary": "Test", "findings": [{"check": "Story Points"}],
             "suggested_points": None, "suggested_ac": None, "suggested_description": None,
             "suggested_service": None, "recommendation": ""},
        ]
        result = generate_recommendations(stories)
        self.assertEqual(result[0]["suggested_points"], 3)
        self.assertEqual(result[0]["suggested_service"], "Github")

    def test_no_work_needed_returns_unchanged(self):
        from stories.services import generate_recommendations
        stories = [{"issue_key": "PL-1", "findings": []}]
        result = generate_recommendations(stories)
        self.assertEqual(result, stories)

    @patch("stories.services.get_claude_client", side_effect=Exception("not configured"))
    def test_handles_claude_error(self, _):
        from stories.services import generate_recommendations
        stories = [{"issue_key": "PL-1", "findings": [{"check": "X"}]}]
        # Should not raise, just return stories unchanged
        from core.claude_client import ClaudeNotConfiguredError
        with patch("stories.services.get_claude_client", side_effect=ClaudeNotConfiguredError("no key")):
            result = generate_recommendations(stories)
        self.assertEqual(result, stories)


class TestAuditStories(TestCase):
    @patch("stories.services.get_jira_client")
    @patch("stories.services.get_claude_client")
    def test_audit_backlog_scope(self, mock_claude_factory, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        from core.test_utils import MockClaudeClient
        mock_jira_factory.return_value = _mock_jira()
        mock_claude = MockClaudeClient()
        mock_claude._call = MagicMock(return_value="[]")
        mock_claude_factory.return_value = mock_claude

        import asyncio
        from stories.services import audit_stories
        result = asyncio.run(audit_stories("backlog"))
        self.assertEqual(result["scope"], "Backlog")
        self.assertGreater(result["total"], 0)

    @patch("stories.services.get_jira_client")
    @patch("stories.services.get_claude_client")
    def test_audit_sprint_scope(self, mock_claude_factory, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        from core.test_utils import MockClaudeClient
        mock_jira_factory.return_value = _mock_jira()
        mock_claude = MockClaudeClient()
        mock_claude._call = MagicMock(return_value="[]")
        mock_claude_factory.return_value = mock_claude

        import asyncio
        from stories.services import audit_stories
        result = asyncio.run(audit_stories("sprint", "100"))
        self.assertIn("Sprint", result["scope"])

    @patch("stories.services.get_jira_client")
    @patch("stories.services.get_claude_client")
    def test_audit_epic_scope(self, mock_claude_factory, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        from core.test_utils import MockClaudeClient
        mock_jira_factory.return_value = _mock_jira()
        mock_claude = MockClaudeClient()
        mock_claude._call = MagicMock(return_value="[]")
        mock_claude_factory.return_value = mock_claude

        import asyncio
        from stories.services import audit_stories
        result = asyncio.run(audit_stories("epic", "PL-50"))
        self.assertIn("Epic", result["scope"])

    @patch("stories.services.get_jira_client")
    @patch("stories.services.get_claude_client")
    def test_audit_jql_scope(self, mock_claude_factory, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        from core.test_utils import MockClaudeClient
        mock_jira_factory.return_value = _mock_jira()
        mock_claude = MockClaudeClient()
        mock_claude._call = MagicMock(return_value="[]")
        mock_claude_factory.return_value = mock_claude

        import asyncio
        from stories.services import audit_stories
        result = asyncio.run(audit_stories("jql", "project = PL"))
        self.assertIn("JQL", result["scope"])

    @patch("stories.services.get_jira_client")
    @patch("stories.services.get_claude_client")
    def test_audit_default_scope(self, mock_claude_factory, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        from core.test_utils import MockClaudeClient
        mock_jira_factory.return_value = _mock_jira()
        mock_claude = MockClaudeClient()
        mock_claude._call = MagicMock(return_value="[]")
        mock_claude_factory.return_value = mock_claude

        import asyncio
        from stories.services import audit_stories
        result = asyncio.run(audit_stories("", ""))
        self.assertEqual(result["scope"], "Active Sprints")


class TestGetAvailableSprints(TestCase):
    @patch("stories.services.get_jira_client")
    def test_returns_sprints(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        import asyncio
        from stories.services import get_available_sprints
        sprints = asyncio.run(get_available_sprints())
        self.assertIsInstance(sprints, list)

    @patch("stories.services.get_jira_client")
    def test_returns_empty_if_no_boards(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        jira = _mock_jira()
        jira.get_boards = AsyncMock(return_value=[])
        mock_jira_factory.return_value = jira

        import asyncio
        from stories.services import get_available_sprints
        sprints = asyncio.run(get_available_sprints())
        self.assertEqual(sprints, [])


class TestGetRecentEpics(TestCase):
    @patch("stories.services.get_jira_client")
    def test_returns_epics(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        jira = _mock_jira()
        jira.search_jql = AsyncMock(return_value=[{
            "key": "PL-50",
            "fields": {"summary": "Epic 1", "status": {"name": "In Progress"}},
        }])
        mock_jira_factory.return_value = jira

        import asyncio
        from stories.services import get_recent_epics
        epics = asyncio.run(get_recent_epics())
        self.assertEqual(len(epics), 1)
        self.assertEqual(epics[0]["key"], "PL-50")


class TestCreateJiraStory(TestCase):
    @patch("stories.services.get_jira_client")
    def test_creates_story_with_all_fields(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        import asyncio
        from stories.services import create_jira_story
        result = asyncio.run(create_jira_story(
            summary="Test", description="Desc", acceptance_criteria="AC",
            story_points=3, service="Github", epic_key="PL-50", sprint_id=100,
        ))
        self.assertEqual(result["key"], "PL-200")

    @patch("stories.services.get_jira_client")
    def test_creates_story_minimal(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        import asyncio
        from stories.services import create_jira_story
        result = asyncio.run(create_jira_story(
            summary="Test", description="", acceptance_criteria="",
            story_points=None, service="", epic_key="", sprint_id=None,
        ))
        self.assertEqual(result["key"], "PL-200")


class TestAnalyzeBacklog(TestCase):
    @patch("stories.services.get_jira_client")
    @patch("stories.services.get_claude_client")
    def test_analyze_backlog_returns_results(self, mock_claude_factory, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        from core.test_utils import MockClaudeClient
        import json

        mock_jira = _mock_jira()
        mock_jira_factory.return_value = mock_jira

        mock_claude = MockClaudeClient()
        mock_claude._call = MagicMock(return_value=json.dumps({
            "status_issues": [],
            "high_priority": [],
            "duplicates_or_combine": [],
            "stale_or_irrelevant": [],
            "sprint_recommendations": [],
            "summary": "Backlog is healthy",
        }))
        mock_claude_factory.return_value = mock_claude

        import asyncio
        from stories.services import analyze_backlog
        result = asyncio.run(analyze_backlog())
        self.assertIn("total", result)
        self.assertIn("ai_analysis", result)
        self.assertIsNotNone(result["ai_analysis"])
        self.assertEqual(result["ai_analysis"]["summary"], "Backlog is healthy")

    @patch("stories.services.get_jira_client")
    @patch("stories.services.get_claude_client")
    def test_analyze_backlog_without_sprint_context(self, mock_claude_factory, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        from core.test_utils import MockClaudeClient
        import json

        mock_jira_factory.return_value = _mock_jira()
        mock_claude = MockClaudeClient()
        mock_claude._call = MagicMock(return_value=json.dumps({
            "status_issues": [], "high_priority": [], "duplicates_or_combine": [],
            "stale_or_irrelevant": [], "sprint_recommendations": [], "summary": "OK",
        }))
        mock_claude_factory.return_value = mock_claude

        import asyncio
        from stories.services import analyze_backlog
        result = asyncio.run(analyze_backlog(sprint_context=False))
        self.assertIn("total", result)


class TestApplyServiceFunctions(TestCase):
    @patch("stories.services.get_jira_client")
    def test_apply_story_points(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        import asyncio
        from stories.services import apply_story_points
        asyncio.run(apply_story_points("PL-100", 5))

    @patch("stories.services.get_jira_client")
    def test_apply_description(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        import asyncio
        from stories.services import apply_description
        asyncio.run(apply_description("PL-100", "New description"))

    @patch("stories.services.get_jira_client")
    def test_apply_acceptance_criteria(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        import asyncio
        from stories.services import apply_acceptance_criteria
        asyncio.run(apply_acceptance_criteria("PL-100", "1. Test"))

    @patch("stories.services.get_jira_client")
    def test_apply_service(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        import asyncio
        from stories.services import apply_service
        asyncio.run(apply_service("PL-100", "Github"))


class TestTextToAdf(TestCase):
    def test_converts_text(self):
        from stories.services import _text_to_adf
        result = _text_to_adf("Line 1\nLine 2\n\nLine 4")
        self.assertEqual(result["type"], "doc")
        self.assertEqual(result["version"], 1)
        self.assertEqual(len(result["content"]), 4)


class TestStoryFragmentContracts(TestCase):
    """Contract tests for audit_detail_fragment + draft_story_fragment —
    root id present, hx-trigger only while non-terminal."""

    def setUp(self):
        from django.test import Client
        self.client = Client()

    def _make_audit(self, kind, status, **extra):
        from .models import StoryAudit
        return StoryAudit.objects.create(
            kind=kind, scope="sprint", status=status, **extra,
        )

    def test_audit_fragment_pending_has_polling(self):
        audit = self._make_audit("audit", "pending")
        from django.urls import reverse
        response = self.client.get(
            reverse("stories:audit_detail_fragment", kwargs={"pk": audit.pk})
        )
        body = response.content.decode()
        self.assertIn('id="audit-body"', body)
        self.assertIn("hx-trigger", body)

    def test_audit_fragment_processed_no_polling(self):
        audit = self._make_audit(
            "audit", "processed",
            result_json={"total": 0, "ready": 0, "needs_work": 0, "stories": [], "check_summary": {}, "scope": "sprint"},
        )
        from django.urls import reverse
        response = self.client.get(
            reverse("stories:audit_detail_fragment", kwargs={"pk": audit.pk})
        )
        body = response.content.decode()
        self.assertIn('id="audit-body"', body)
        self.assertNotIn("hx-trigger", body)

    def test_audit_fragment_failed_no_polling(self):
        audit = self._make_audit("audit", "failed", error_message="nope")
        from django.urls import reverse
        response = self.client.get(
            reverse("stories:audit_detail_fragment", kwargs={"pk": audit.pk})
        )
        body = response.content.decode()
        self.assertNotIn("hx-trigger", body)
        self.assertIn("nope", body)

    def test_draft_fragment_pending_has_polling(self):
        audit = self._make_audit("draft", "pending")
        from django.urls import reverse
        response = self.client.get(
            reverse("stories:draft_story_fragment", kwargs={"pk": audit.pk})
        )
        body = response.content.decode()
        self.assertIn(f'id="draft-wrapper-{audit.pk}"', body)
        self.assertIn("hx-trigger", body)

    def test_draft_fragment_processed_no_polling(self):
        audit = self._make_audit(
            "draft", "processed",
            result_json={"draft": {"summary": "S", "description": "D"}, "selected_epic": "", "selected_sprint": ""},
        )
        from django.urls import reverse
        response = self.client.get(
            reverse("stories:draft_story_fragment", kwargs={"pk": audit.pk})
        )
        body = response.content.decode()
        self.assertIn(f'id="draft-wrapper-{audit.pk}"', body)
        self.assertNotIn("hx-trigger", body)
