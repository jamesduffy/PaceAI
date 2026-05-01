from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import TestCase, Client, override_settings
from django.urls import reverse

from .models import AIReview, TeamMember


def _mock_jira():
    """Create a mock JiraClient for testing views."""
    jira = MagicMock()
    jira.project_key = "PL"
    jira.service_field_id = "customfield_11905"
    jira.last_fetched = None

    # Boards
    jira.get_boards = AsyncMock(return_value=[{"id": 1, "name": "PL board"}])

    # Sprints
    jira.get_sprints = AsyncMock(return_value=[{
        "id": 100,
        "name": "Sprint 1",
        "state": "active",
        "goal": "Ship features",
        "startDate": "2026-04-01",
        "endDate": "2026-04-15",
    }])

    # Sprint issues
    _issue = {
        "key": "PL-100",
        "fields": {
            "summary": "Test issue",
            "status": {"name": "In Progress", "statusCategory": {"name": "In Progress"}},
            "issuetype": {"name": "Story"},
            "assignee": {"displayName": "Alice", "accountId": "abc123"},
            "reporter": {"displayName": "Bob", "accountId": "def456"},
            "priority": {"name": "Medium"},
            "description": None,
            "customfield_11083": 3,
            "customfield_10014": "",
            "customfield_13061": None,
            "customfield_11905": None,
            "sprint": {"name": "Sprint 1", "id": 100},
            "parent": None,
            "labels": [],
            "created": "2026-04-01T00:00:00",
            "updated": "2026-04-14T00:00:00",
        },
    }
    jira.get_active_sprint = AsyncMock(return_value={
        "id": 100,
        "name": "Sprint 1",
        "state": "active",
        "goal": "Ship features",
        "startDate": "2026-04-01",
        "endDate": "2026-04-15",
    })
    jira.get_sprint_issues = AsyncMock(return_value=[_issue])
    jira.search_jql = AsyncMock(return_value=[_issue])
    jira.search_jql_all = AsyncMock(return_value=[_issue])
    jira.get_issue = AsyncMock(return_value=_issue)
    jira.get_issue_full = AsyncMock(return_value=_issue)
    jira.get_comments = AsyncMock(return_value=[])
    jira.get_transitions = AsyncMock(return_value=[
        {"id": "1", "name": "To Do"},
        {"id": "2", "name": "In Progress"},
        {"id": "3", "name": "Done"},
    ])
    jira.transition_issue = AsyncMock()
    jira.update_issue = AsyncMock()
    jira.create_issue = AsyncMock(return_value={"key": "PL-200", "id": "999"})
    jira._post = AsyncMock(return_value={})
    jira.get_issues_in_epic = AsyncMock(return_value=[_issue])
    jira.add_comment = AsyncMock(return_value={})

    # extract_issue_data is a real method that processes dicts
    from core.jira_client import JiraClient
    real_jira = JiraClient.__new__(JiraClient)
    real_jira.service_field_id = "customfield_11905"
    jira.extract_issue_data = real_jira.extract_issue_data
    jira.extract_comments = real_jira.extract_comments
    jira.extract_attachments = real_jira.extract_attachments
    jira._extract_text_from_adf = real_jira._extract_text_from_adf

    return jira


@override_settings(
    JIRA_BASE_URL="https://test.atlassian.net",
    JIRA_API_TOKEN="test",
    JIRA_USER_EMAIL="test@test.com",
    JIRA_PROJECT_KEY="PL",
    JIRA_SERVICE_FIELD_ID="customfield_11905",
    JIRA_STORY_POINTS_FIELD_ID="customfield_11083",
    JIRA_AC_FIELD_ID="customfield_13061",
)
class TestJiraIntegrationViews(TestCase):
    def setUp(self):
        self.client = Client()
        self.patcher = patch("jira_integration.views.get_jira_client", return_value=_mock_jira())
        self.mock_jira = self.patcher.start()

    def tearDown(self):
        self.patcher.stop()

    def test_search_page_loads(self):
        response = self.client.get(reverse("jira_integration:search"))
        self.assertEqual(response.status_code, 200)

    def test_search_with_jql(self):
        response = self.client.get(reverse("jira_integration:search") + "?jql=project=PL")
        self.assertEqual(response.status_code, 200)

    def test_sprint_board_loads(self):
        response = self.client.get(reverse("jira_integration:sprint"))
        self.assertEqual(response.status_code, 200)

    def test_sprint_board_with_refresh(self):
        response = self.client.get(reverse("jira_integration:sprint") + "?refresh=1")
        self.assertEqual(response.status_code, 200)

    def test_issue_detail_loads(self):
        response = self.client.get(reverse("jira_integration:issue_detail", args=["PL-100"]))
        self.assertEqual(response.status_code, 200)

    def test_epic_list_loads(self):
        response = self.client.get(reverse("jira_integration:epic_list"))
        self.assertEqual(response.status_code, 200)

    def test_epic_list_with_refresh(self):
        response = self.client.get(reverse("jira_integration:epic_list") + "?refresh=1")
        self.assertEqual(response.status_code, 200)

    def test_epic_detail_loads(self):
        response = self.client.get(reverse("jira_integration:epic_detail", args=["PL-50"]))
        self.assertEqual(response.status_code, 200)

    def test_team_workload_no_members(self):
        response = self.client.get(reverse("jira_integration:team_workload"))
        self.assertEqual(response.status_code, 200)

    def test_team_workload_with_members(self):
        TeamMember.objects.create(name="Alice", jira_account_id="abc123", active=True)
        response = self.client.get(reverse("jira_integration:team_workload"))
        self.assertEqual(response.status_code, 200)

    def test_team_workload_with_refresh(self):
        TeamMember.objects.create(name="Alice", jira_account_id="abc123", active=True)
        response = self.client.get(reverse("jira_integration:team_workload") + "?refresh=1")
        self.assertEqual(response.status_code, 200)

    def test_team_members_page_loads(self):
        response = self.client.get(reverse("jira_integration:team_members"))
        self.assertEqual(response.status_code, 200)

    def test_team_member_add(self):
        response = self.client.post(reverse("jira_integration:team_member_add"), {
            "name": "Bob",
            "jira_account_id": "bob123",
            "email": "bob@test.com",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(TeamMember.objects.count(), 1)

    def test_team_member_edit(self):
        member = TeamMember.objects.create(name="Alice", jira_account_id="abc123")
        response = self.client.post(
            reverse("jira_integration:team_member_edit", args=[member.pk]),
            {"name": "Alice Smith", "jira_account_id": "abc123", "email": "", "active": "on"},
        )
        self.assertEqual(response.status_code, 302)
        member.refresh_from_db()
        self.assertEqual(member.name, "Alice Smith")

    def test_team_member_delete(self):
        member = TeamMember.objects.create(name="Alice", jira_account_id="abc123")
        response = self.client.post(
            reverse("jira_integration:team_member_delete", args=[member.pk]),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(TeamMember.objects.count(), 0)

    @override_settings(ANTHROPIC_API_KEY="test-key")
    @patch("core.claude_client.get_claude_client")
    def test_issue_ai_review(self, mock_claude_factory):
        from core.test_utils import MockClaudeClient
        mock_claude = MockClaudeClient()
        mock_claude._call = MagicMock(return_value='{"points_assessment": "Looks good", "suggested_points": null, "description_improvements": null, "suggested_ac": "1. Test", "suggested_service": null, "other_suggestions": []}')
        mock_claude._parse_json_response = MockClaudeClient()._parse_json_response
        mock_claude_factory.return_value = mock_claude
        response = self.client.post(reverse("jira_integration:issue_ai_review", args=["PL-100"]))
        self.assertEqual(response.status_code, 200)

    def test_issue_apply_ai_set_points(self):
        response = self.client.post(
            reverse("jira_integration:issue_apply_ai", args=["PL-100"]),
            {"fix_type": "set_points", "value": "5"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "5 points")

    def test_issue_apply_ai_set_description(self):
        response = self.client.post(
            reverse("jira_integration:issue_apply_ai", args=["PL-100"]),
            {"fix_type": "set_description", "value": "New desc"},
        )
        self.assertEqual(response.status_code, 200)

    def test_issue_apply_ai_set_description_with_return_section(self):
        response = self.client.post(
            reverse("jira_integration:issue_apply_ai", args=["PL-100"]),
            {"fix_type": "set_description", "value": "New desc", "return_section": "description"},
        )
        self.assertEqual(response.status_code, 200)

    def test_issue_apply_ai_set_ac(self):
        response = self.client.post(
            reverse("jira_integration:issue_apply_ai", args=["PL-100"]),
            {"fix_type": "set_ac", "value": "1. Test criterion"},
        )
        self.assertEqual(response.status_code, 200)

    def test_issue_apply_ai_set_ac_with_return_section(self):
        response = self.client.post(
            reverse("jira_integration:issue_apply_ai", args=["PL-100"]),
            {"fix_type": "set_ac", "value": "1. Test", "return_section": "ac"},
        )
        self.assertEqual(response.status_code, 200)

    def test_issue_apply_ai_unknown_type(self):
        response = self.client.post(
            reverse("jira_integration:issue_apply_ai", args=["PL-100"]),
            {"fix_type": "invalid", "value": "x"},
        )
        self.assertEqual(response.status_code, 400)

    def test_issue_update_field_points(self):
        response = self.client.post(
            reverse("jira_integration:issue_update", args=["PL-100"]),
            {"field": "story_points", "value": "5"},
        )
        self.assertEqual(response.status_code, 200)

    def test_issue_update_field_unknown(self):
        response = self.client.post(
            reverse("jira_integration:issue_update", args=["PL-100"]),
            {"field": "unknown_field", "value": "x"},
        )
        self.assertEqual(response.status_code, 400)

    def test_issue_update_field_assignee(self):
        response = self.client.post(
            reverse("jira_integration:issue_update", args=["PL-100"]),
            {"field": "assignee", "value": "abc123"},
        )
        self.assertEqual(response.status_code, 200)

    @override_settings(ANTHROPIC_API_KEY="test-key")
    @patch("jira_integration.services.fetch_velocity_data")
    def test_capacity_insights_no_velocity(self, mock_velocity):
        """With no closed sprints the task writes the 'no velocity' message into
        analysis_json.error; the wrapper surfaces it."""
        TeamMember.objects.create(name="Alice", jira_account_id="abc123", active=True)
        mock_velocity.return_value = ({"abc123": []}, None)
        response = self.client.post(reverse("jira_integration:capacity_insights"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No velocity history")

    @override_settings(ANTHROPIC_API_KEY="test-key")
    @patch("core.claude_client.get_claude_client")
    @patch("jira_integration.services.fetch_velocity_data")
    def test_capacity_insights_with_velocity(self, mock_velocity, mock_claude_factory):
        """With velocity data, the task calls Claude and persists the analysis."""
        from jira_integration.models import CapacityInsight

        TeamMember.objects.create(name="Alice", jira_account_id="abc123", active=True)
        mock_velocity.return_value = (
            {"abc123": [{"id": 1, "name": "Sprint 1", "completed": 8, "planned": 6, "unplanned": 2}]},
            None,
        )
        from core.test_utils import MockClaudeClient
        mock_claude = MockClaudeClient()
        mock_claude.analyze_capacity = MagicMock(return_value={
            "member_recommendations": [
                {"name": "Alice", "recommended_points": 8, "planned_budget": 6,
                 "unplanned_buffer": 2, "flag": "on_track", "reasoning": "Steady velocity"}
            ],
            "team_summary": "Team is healthy",
            "risks": [],
            "recommendations": ["Keep current pace"],
        })
        mock_claude_factory.return_value = mock_claude

        response = self.client.post(reverse("jira_integration:capacity_insights"))
        self.assertEqual(response.status_code, 200)
        insight = CapacityInsight.objects.first()
        self.assertEqual(insight.status, CapacityInsight.STATUS_PROCESSED)
        self.assertEqual(insight.analysis_json["team_summary"], "Team is healthy")

    def test_capacity_insights_warns_when_claude_not_configured(self):
        with override_settings(ANTHROPIC_API_KEY=""):
            response = self.client.post(reverse("jira_integration:capacity_insights"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pace is not configured")

    def test_team_member_search_jira(self):
        response = self.client.get(
            reverse("jira_integration:team_member_search_jira") + "?q=al",
        )
        self.assertEqual(response.status_code, 200)

    def test_team_member_search_jira_short_query(self):
        response = self.client.get(
            reverse("jira_integration:team_member_search_jira") + "?q=a",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "2 characters")

    def test_team_member_add_no_name(self):
        response = self.client.post(reverse("jira_integration:team_member_add"), {
            "name": "",
            "jira_account_id": "abc",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(TeamMember.objects.count(), 0)

    # --- Issue interactions (I1 + I2 + I4) ---

    def test_issue_post_comment_success(self):
        response = self.client.post(
            reverse("jira_integration:issue_post_comment", kwargs={"key": "PL-100"}),
            {"body": "This is a comment"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add a comment")  # refreshed panel
        # add_comment should be awaited with the right key + body
        jira = self.patcher.kwargs["return_value"] if hasattr(self.patcher, "kwargs") else None
        # Simpler: assert via our own mock reference
        self.mock_jira.return_value.add_comment.assert_called_once()
        args, _ = self.mock_jira.return_value.add_comment.call_args
        self.assertEqual(args[0], "PL-100")
        self.assertIn("This is a comment", args[1])

    def test_issue_post_comment_empty(self):
        response = self.client.post(
            reverse("jira_integration:issue_post_comment", kwargs={"key": "PL-100"}),
            {"body": "   "},
        )
        self.assertEqual(response.status_code, 400)

    def test_issue_post_comment_rejects_get(self):
        response = self.client.get(
            reverse("jira_integration:issue_post_comment", kwargs={"key": "PL-100"}),
        )
        self.assertEqual(response.status_code, 405)

    def test_issue_get_transitions_renders_dropdown(self):
        response = self.client.get(
            reverse("jira_integration:issue_get_transitions", kwargs={"key": "PL-100"}),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "In Progress")
        self.assertContains(response, "Done")

    def test_issue_transition_applies_change(self):
        response = self.client.post(
            reverse("jira_integration:issue_transition", kwargs={"key": "PL-100"}),
            {"transition_id": "3", "transition_name": "Done"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Done")
        self.mock_jira.return_value.transition_issue.assert_called_once()
        args, _ = self.mock_jira.return_value.transition_issue.call_args
        self.assertEqual(args[0], "PL-100")
        self.assertEqual(args[1], "3")

    def test_issue_transition_rejects_no_id(self):
        response = self.client.post(
            reverse("jira_integration:issue_transition", kwargs={"key": "PL-100"}),
            {"transition_id": ""},
        )
        self.assertEqual(response.status_code, 400)

    # --- Inline field edits (I3) ---

    def test_issue_update_service_field(self):
        response = self.client.post(
            reverse("jira_integration:issue_update", kwargs={"key": "PL-100"}),
            {"field": "service", "value": "Terraform"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Terraform")
        self.mock_jira.return_value.update_issue.assert_called_once()
        args, _ = self.mock_jira.return_value.update_issue.call_args
        self.assertEqual(args[0], "PL-100")
        self.assertEqual(args[1], {"customfield_11905": {"value": "Terraform"}})

    def test_issue_update_epic(self):
        response = self.client.post(
            reverse("jira_integration:issue_update", kwargs={"key": "PL-100"}),
            {"field": "epic_key", "value": "PL-999"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PL-999")
        args, _ = self.mock_jira.return_value.update_issue.call_args
        self.assertEqual(args[1], {"parent": {"key": "PL-999"}})

    def test_issue_update_assignee_with_display_name(self):
        response = self.client.post(
            reverse("jira_integration:issue_update", kwargs={"key": "PL-100"}),
            {
                "field": "assignee",
                "value": "acct-alice",
                "display_name": "Alice Example",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alice Example")
        args, _ = self.mock_jira.return_value.update_issue.call_args
        self.assertEqual(args[1], {"assignee": {"accountId": "acct-alice"}})


@override_settings(
    JIRA_SERVICE_FIELD_ID="customfield_11905",
    JIRA_STORY_POINTS_FIELD_ID="customfield_11083",
    JIRA_AC_FIELD_ID="customfield_13061",
)
class TestComputeEpicStats(TestCase):
    """Pure function — test the points-by-status math directly."""

    def _child(self, status_name, points):
        return {
            "key": "PL-1",
            "fields": {
                "summary": "x",
                "status": {"name": status_name, "statusCategory": {"name": status_name}},
                "issuetype": {"name": "Story"},
                "assignee": None, "reporter": None, "priority": None,
                "description": None,
                "customfield_11083": points,
                "customfield_10014": "", "customfield_13061": None, "customfield_11905": None,
                "sprint": None, "parent": None, "labels": [],
                "created": "2026-04-01", "updated": "2026-04-01",
            },
        }

    def test_empty_children(self):
        from .services import compute_epic_stats
        jira = _mock_jira()
        stats = compute_epic_stats(jira, [])
        self.assertEqual(stats["total_points"], 0)
        self.assertEqual(stats["progress_percent"], 0)
        self.assertEqual(stats["story_count"], 0)

    def test_mixed_statuses(self):
        from .services import compute_epic_stats
        jira = _mock_jira()
        children = [
            self._child("Done", 3),
            self._child("Done", 2),
            self._child("In Progress", 5),
            self._child("To Do", 8),
        ]
        stats = compute_epic_stats(jira, children)
        self.assertEqual(stats["total_points"], 18)
        self.assertEqual(stats["done_points"], 5)
        self.assertEqual(stats["in_progress_points"], 5)
        self.assertEqual(stats["todo_points"], 8)
        self.assertEqual(stats["done_count"], 2)
        self.assertEqual(stats["in_progress_count"], 1)
        self.assertEqual(stats["todo_count"], 1)
        self.assertEqual(stats["progress_percent"], 28)

    def test_all_done(self):
        from .services import compute_epic_stats
        jira = _mock_jira()
        stats = compute_epic_stats(jira, [self._child("Done", 5), self._child("Done", 3)])
        self.assertEqual(stats["progress_percent"], 100)


class TestComputeMemberWorkload(TestCase):
    """Per-member workload stats + forecast math. Pure — no Jira/ORM."""

    def _member(self, capacity=8):
        return TeamMember(name="Alice", jira_account_id="abc", sprint_capacity=capacity, active=True)

    def _issue(self, pts, status="To Do"):
        return {"story_points": pts, "status": status, "issue_key": "PL-1"}

    def test_empty_workload(self):
        from .services import compute_member_workload
        row = compute_member_workload(self._member(), {}, [])
        self.assertEqual(row["issue_count"], 0)
        self.assertEqual(row["points"], 0)
        self.assertFalse(row["over_committed"])
        self.assertIsNone(row["forecast"])

    def test_summary_and_in_progress(self):
        from .services import compute_member_workload
        projects = {
            "PL": [self._issue(3, "In Progress"), self._issue(2, "To Do")],
            "INFRA": [self._issue(1)],
        }
        row = compute_member_workload(self._member(capacity=8), projects, [])
        self.assertEqual(row["issue_count"], 3)
        self.assertEqual(row["points"], 6)
        self.assertEqual(row["in_progress"], 1)
        self.assertEqual(row["utilization"], 75)
        self.assertFalse(row["over_committed"])

    def test_over_committed(self):
        from .services import compute_member_workload
        projects = {"PL": [self._issue(10)]}
        row = compute_member_workload(self._member(capacity=8), projects, [])
        self.assertTrue(row["over_committed"])

    def test_forecast_flags(self):
        from .services import compute_member_workload
        member = self._member(capacity=8)
        # avg_velocity of 8, points of 8 -> ratio 1.0 -> on_track
        velocity = [{"completed": 8, "planned": 6, "unplanned": 2}]
        row = compute_member_workload(member, {"PL": [self._issue(8)]}, velocity)
        self.assertEqual(row["forecast"]["flag"], "on_track")

        # avg_velocity 2, points 10 -> ratio 0.2 -> over_committed
        row2 = compute_member_workload(
            member, {"PL": [self._issue(10)]},
            [{"completed": 2, "planned": 2, "unplanned": 0}],
        )
        self.assertEqual(row2["forecast"]["flag"], "over_committed")
        self.assertEqual(row2["forecast"]["carryover"], 8)


class TestGroupIssuesByStatus(TestCase):
    """Pure function — status slots + unknown bucket."""

    def test_groups_by_status(self):
        from .services import group_issues_by_status
        issues = [
            {"status": "To Do"},
            {"status": "In Progress"},
            {"status": "Done"},
            {"status": "Weird"},
        ]
        columns = group_issues_by_status(issues)
        self.assertIn("To Do", columns)
        self.assertEqual(len(columns.get("Other", [])), 1)

    def test_omits_other_when_empty(self):
        from .services import group_issues_by_status
        columns = group_issues_by_status([{"status": "To Do"}])
        self.assertNotIn("Other", columns)


@override_settings(
    JIRA_SERVICE_FIELD_ID="customfield_11905",
    JIRA_STORY_POINTS_FIELD_ID="customfield_11083",
    JIRA_AC_FIELD_ID="customfield_13061",
)
class TestBuildSprintBoard(TestCase):
    """build_sprint_board orchestrates 3 Jira calls + extraction + column
    ordering + sprint health. Mocked at the jira boundary."""

    def test_no_active_sprint(self):
        from .services import build_sprint_board
        from core.models import TeamConfig
        jira = _mock_jira()
        jira.get_active_sprint = AsyncMock(return_value=None)
        ctx = build_sprint_board(jira, TeamConfig.get())
        self.assertIsNone(ctx["sprint"])
        self.assertEqual(ctx["columns"], {})
        self.assertIsNone(ctx["sprint_health"])

    def test_no_boards(self):
        from .services import build_sprint_board
        from core.models import TeamConfig
        jira = _mock_jira()
        jira.get_active_sprint = AsyncMock(return_value=None)
        ctx = build_sprint_board(jira, TeamConfig.get())
        self.assertIsNone(ctx["sprint"])

    def test_builds_full_context(self):
        from .services import build_sprint_board
        from core.models import TeamConfig
        jira = _mock_jira()
        ctx = build_sprint_board(jira, TeamConfig.get())
        self.assertEqual(ctx["sprint"]["name"], "Sprint 1")
        self.assertIn("In Progress", ctx["columns"])
        self.assertIsNotNone(ctx["sprint_health"])
        self.assertEqual(ctx["sprint_health"]["total_count"], 1)


@override_settings(
    JIRA_SERVICE_FIELD_ID="customfield_11905",
    JIRA_STORY_POINTS_FIELD_ID="customfield_11083",
    JIRA_AC_FIELD_ID="customfield_13061",
)
class TestBuildIssueDetail(TestCase):
    def test_returns_issue_comments_attachments(self):
        from .services import build_issue_detail
        jira = _mock_jira()
        issue, comments, attachments = build_issue_detail(jira, "PL-100")
        self.assertEqual(issue["issue_key"], "PL-100")
        self.assertEqual(comments, [])
        self.assertEqual(attachments, [])


def _epic_issue(key: str, summary: str, status: str = "In Progress", issuelinks=None, created="2026-04-01T00:00:00", labels=None):
    """Shape a fake Jira epic response for the dependency tests.

    Keeps the shape aligned with what ``extract_issue_data`` +
    ``_gather_epic_list`` expect — minimal enough for the graph builder
    and its templates, but real enough that any shape drift between
    production and tests surfaces here.
    """
    return {
        "key": key,
        "fields": {
            "summary": summary,
            "status": {"name": status, "statusCategory": {"name": status}},
            "issuetype": {"name": "Epic"},
            "assignee": None, "reporter": None, "priority": None,
            "description": None,
            "customfield_11083": None, "customfield_10014": "",
            "customfield_13061": None, "customfield_11905": None,
            "sprint": None, "parent": None,
            "labels": labels or [],
            "created": created,
            "updated": "2026-04-14T00:00:00",
            "duedate": "",
            "issuelinks": issuelinks or [],
        },
    }


def _link(other_key: str, other_summary: str, outward: bool = True,
          type_outward: str = "blocks", type_inward: str = "is blocked by",
          other_status: str = "In Progress"):
    """Shape a fake Jira issue-link payload.

    Jira returns link entries with either ``outwardIssue`` or
    ``inwardIssue`` (never both). ``outward=True`` models "this issue
    {type_outward} other"; ``outward=False`` models "this issue
    {type_inward} other".
    """
    type_obj = {"name": type_outward, "outward": type_outward, "inward": type_inward}
    other_issue = {
        "key": other_key,
        "fields": {
            "summary": other_summary,
            "status": {"name": other_status},
        },
    }
    if outward:
        return {"type": type_obj, "outwardIssue": other_issue}
    return {"type": type_obj, "inwardIssue": other_issue}


@override_settings(
    JIRA_BASE_URL="https://test.atlassian.net",
    JIRA_API_TOKEN="test",
    JIRA_USER_EMAIL="test@test.com",
    JIRA_PROJECT_KEY="PL",
    JIRA_SERVICE_FIELD_ID="customfield_11905",
    JIRA_STORY_POINTS_FIELD_ID="customfield_11083",
    JIRA_AC_FIELD_ID="customfield_13061",
)
class TestDependenciesView(TestCase):
    """Shell + fragment + graph-building for the dependencies page."""

    def setUp(self):
        self.client = Client()

    def test_dependencies_view_loads_shell(self):
        """The shell renders instantly with the HTMX loader — no Jira calls."""
        response = self.client.get(reverse("jira_integration:dependencies"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Dependencies", body)
        self.assertIn("hx-get", body)
        self.assertIn("Pace is mapping", body)

    def test_dependencies_fragment_renders_with_mock_jira(self):
        """Two epics with a blocks-link between them — both show in the body
        and the target is listed as blocked-by the source."""
        jira = _mock_jira()
        jira.search_jql = AsyncMock(side_effect=[
            # First call: list of open epics
            [
                _epic_issue("PL-10", "Epic A", issuelinks=[
                    _link("PL-11", "Epic B", outward=True),
                ]),
                _epic_issue("PL-11", "Epic B"),
            ],
            # Second call: children search (no children for these tests)
            [],
        ])
        # get_issue_links uses get_issue_full under the hood — we hand
        # back the same epic shape with the inline issuelinks.
        async def _get_issue_full(key):
            for raw in [
                _epic_issue("PL-10", "Epic A", issuelinks=[
                    _link("PL-11", "Epic B", outward=True),
                ]),
                _epic_issue("PL-11", "Epic B"),
            ]:
                if raw["key"] == key:
                    return raw
            return {}
        jira.get_issue_full = AsyncMock(side_effect=_get_issue_full)
        # Use the real implementation of get_issue_links so tests verify
        # the parsing path end-to-end.
        from core.jira_client import JiraClient
        jira.get_issue_links = JiraClient.get_issue_links.__get__(jira)

        with patch("jira_integration.views.get_jira_client", return_value=jira):
            response = self.client.get(
                reverse("jira_integration:dependencies_fragment")
            )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("PL-10", body)
        self.assertIn("PL-11", body)
        self.assertIn("Epic A", body)
        self.assertIn("Epic B", body)
        # PL-10 blocks PL-11 — so "Blocks" and "Blocked by" labels both appear.
        self.assertIn("Blocks", body)
        self.assertIn("Blocked by", body)

    def test_get_issue_links_parses_jira_response(self):
        """Normalize outward + inward links into {type, direction, other_key,...}."""
        from core.jira_client import JiraClient
        from core.task_utils import run_async

        real = JiraClient.__new__(JiraClient)
        real.service_field_id = "customfield_11905"

        async def _fake_get_full(key):
            return _epic_issue("PL-10", "Epic A", issuelinks=[
                _link("PL-11", "Epic B", outward=True),
                _link("PL-12", "Epic C", outward=False),
                {"type": {}, "outwardIssue": None, "inwardIssue": None},  # malformed
            ])
        real.get_issue_full = _fake_get_full

        links = run_async(real.get_issue_links("PL-10"))
        # The malformed entry is skipped.
        self.assertEqual(len(links), 2)
        outward = next(l for l in links if l["direction"] == "outward")
        self.assertEqual(outward["other_key"], "PL-11")
        self.assertEqual(outward["type"], "blocks")
        self.assertEqual(outward["other_summary"], "Epic B")
        self.assertEqual(outward["other_status"], "In Progress")
        inward = next(l for l in links if l["direction"] == "inward")
        self.assertEqual(inward["other_key"], "PL-12")
        self.assertEqual(inward["type"], "is blocked by")

    def test_build_dependency_graph_with_no_epics(self):
        """Empty epic list -> empty graph, no Jira issue-link calls."""
        from .services import build_dependency_graph
        from core.models import TeamConfig

        jira = _mock_jira()
        jira.search_jql = AsyncMock(return_value=[])
        jira.get_issue_links = AsyncMock(return_value=[])

        graph = build_dependency_graph(jira, TeamConfig.get())
        self.assertEqual(graph, {"nodes": [], "edges": []})
        jira.get_issue_links.assert_not_called()

    def test_at_risk_detection(self):
        """Epic with progress_percent == 0 and a start_date > 60 days old is at risk."""
        from datetime import date, timedelta

        from .services import build_dependency_graph
        from core.models import TeamConfig

        jira = _mock_jira()
        # Always 90 days before "today" so the test doesn't drift with the
        # real system clock (_is_epic_at_risk uses date.today()).
        stale_day = (date.today() - timedelta(days=90)).isoformat()
        jira.search_jql = AsyncMock(side_effect=[
            [_epic_issue("PL-77", "Stuck epic", created=f"{stale_day}T00:00:00")],
            [],  # no children -> progress_percent == 0
        ])
        jira.get_issue_links = AsyncMock(return_value=[])

        graph = build_dependency_graph(jira, TeamConfig.get())
        self.assertEqual(len(graph["nodes"]), 1)
        self.assertTrue(graph["nodes"][0]["is_at_risk"])
        self.assertEqual(graph["nodes"][0]["progress_percent"], 0)


class TestJiraFragmentContracts(TestCase):
    """Contract tests for issue_ai_review_fragment + capacity_insights_fragment —
    root id includes pk, hx-trigger only while non-terminal."""

    def setUp(self):
        self.client = Client()

    def test_ai_review_fragment_pending_has_polling(self):
        review = AIReview.objects.create(issue_key="PL-100", status="pending")
        response = self.client.get(
            reverse("jira_integration:issue_ai_review_fragment", kwargs={"pk": review.pk})
        )
        body = response.content.decode()
        self.assertIn(f'id="ai-review-{review.pk}"', body)
        self.assertIn("hx-trigger", body)

    def test_ai_review_fragment_failed_no_polling(self):
        review = AIReview.objects.create(
            issue_key="PL-100", status="failed", error_message="Pace lost the trail",
        )
        response = self.client.get(
            reverse("jira_integration:issue_ai_review_fragment", kwargs={"pk": review.pk})
        )
        body = response.content.decode()
        self.assertIn(f'id="ai-review-{review.pk}"', body)
        self.assertNotIn("hx-trigger", body)
        self.assertIn("Pace lost the trail", body)

    def test_capacity_fragment_pending_has_polling(self):
        from .models import CapacityInsight
        insight = CapacityInsight.objects.create(status="pending")
        response = self.client.get(
            reverse("jira_integration:capacity_insights_fragment", kwargs={"pk": insight.pk})
        )
        body = response.content.decode()
        self.assertIn(f'id="capacity-wrapper-{insight.pk}"', body)
        self.assertIn("hx-trigger", body)

    def test_capacity_fragment_processed_no_polling(self):
        from .models import CapacityInsight
        insight = CapacityInsight.objects.create(
            status="processed",
            analysis_json={
                "member_recommendations": [],
                "team_summary": "All clear",
                "risks": [],
                "recommendations": [],
            },
        )
        response = self.client.get(
            reverse("jira_integration:capacity_insights_fragment", kwargs={"pk": insight.pk})
        )
        body = response.content.decode()
        self.assertIn(f'id="capacity-wrapper-{insight.pk}"', body)
        self.assertNotIn("hx-trigger", body)
