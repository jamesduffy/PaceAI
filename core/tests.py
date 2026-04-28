import json
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import TestCase, override_settings

from .claude_client import (
    ClaudeBudgetExceededError,
    ClaudeClient,
    ClaudeNotConfiguredError,
)
from .jira_client import JiraClient, JiraNotConfiguredError


class TestClaudeNotConfigured(TestCase):
    @override_settings(ANTHROPIC_API_KEY="")
    def test_raises_when_no_api_key(self):
        with self.assertRaises(ClaudeNotConfiguredError):
            ClaudeClient()


class TestParseJsonResponse(TestCase):
    """Test the JSON response parser handles various Claude output formats."""

    @override_settings(ANTHROPIC_API_KEY="test-key")
    @patch("core.claude_client.anthropic.Anthropic")
    def setUp(self, mock_anthropic):
        self.client = ClaudeClient()

    def test_clean_json(self):
        result = self.client._parse_json_response('{"key": "value"}')
        self.assertEqual(result, {"key": "value"})

    def test_json_with_markdown_wrapper(self):
        text = '```json\n{"key": "value"}\n```'
        result = self.client._parse_json_response(text)
        self.assertEqual(result, {"key": "value"})

    def test_json_with_backticks_only(self):
        text = '```\n{"key": "value"}\n```'
        result = self.client._parse_json_response(text)
        self.assertEqual(result, {"key": "value"})

    def test_json_array(self):
        result = self.client._parse_json_response('[{"a": 1}, {"b": 2}]')
        self.assertEqual(len(result), 2)

    def test_whitespace_padding(self):
        result = self.client._parse_json_response('  \n{"key": "value"}\n  ')
        self.assertEqual(result, {"key": "value"})

    def test_required_keys_pass(self):
        result = self.client._parse_json_response(
            '{"a": 1, "b": 2, "c": 3}', required_keys=["a", "b"]
        )
        self.assertEqual(result, {"a": 1, "b": 2, "c": 3})

    def test_required_keys_missing_raises(self):
        with self.assertRaises(ValueError) as ctx:
            self.client._parse_json_response(
                '{"a": 1}', required_keys=["a", "b", "c"]
            )
        self.assertIn("b", str(ctx.exception))
        self.assertIn("c", str(ctx.exception))

    def test_required_keys_ignored_for_lists(self):
        # required_keys only applies to dicts — list responses skip the check
        result = self.client._parse_json_response(
            '[{"a": 1}]', required_keys=["missing"]
        )
        self.assertEqual(result, [{"a": 1}])

    def test_expect_list_pass(self):
        result = self.client._parse_json_response('[1, 2, 3]', expect_list=True)
        self.assertEqual(result, [1, 2, 3])

    def test_expect_list_rejects_dict(self):
        with self.assertRaises(ValueError):
            self.client._parse_json_response('{"a": 1}', expect_list=True)

    def test_malformed_json_still_raises(self):
        with self.assertRaises(ValueError):
            self.client._parse_json_response("not json at all")


class TestInlineResponses(TestCase):
    """Shared HTMX inline-response helpers — emit a consistent span so
    success/error states don't drift across views."""

    def test_inline_success_message(self):
        from core.responses import inline_success
        r = inline_success("Posted to PL-1")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text-done", r.content.decode())
        self.assertIn("Posted to PL-1", r.content.decode())

    def test_inline_success_extra_html(self):
        from core.responses import inline_success
        r = inline_success("Done.", extra_html="<span>note</span>")
        self.assertIn("<span>note</span>", r.content.decode())

    def test_inline_error_status_code(self):
        from core.responses import inline_error
        r = inline_error("boom")
        self.assertEqual(r.status_code, 500)
        self.assertIn("text-blocked", r.content.decode())
        r400 = inline_error("bad input", status=400)
        self.assertEqual(r400.status_code, 400)

    def test_inline_warning(self):
        from core.responses import inline_warning
        r = inline_warning("check config")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text-pending", r.content.decode())


class TestJiraNotConfigured(TestCase):
    @override_settings(JIRA_BASE_URL="", JIRA_API_TOKEN="")
    def test_raises_when_no_credentials(self):
        with self.assertRaises(JiraNotConfiguredError):
            JiraClient()


class TestJiraExtractIssueData(TestCase):
    """Test extract_issue_data with a realistic Jira response fixture."""

    @override_settings(
        JIRA_BASE_URL="https://test.atlassian.net",
        JIRA_API_TOKEN="test-token",
        JIRA_USER_EMAIL="test@example.com",
        JIRA_PROJECT_KEY="PL",
        JIRA_SERVICE_FIELD_ID="customfield_11905",
        JIRA_STORY_POINTS_FIELD_ID="customfield_11083",
        JIRA_AC_FIELD_ID="customfield_13061",
    )
    def setUp(self):
        self.jira = JiraClient()
        self.fixture = {
            "key": "PL-123",
            "fields": {
                "summary": "Implement OAuth flow",
                "status": {"name": "In Progress"},
                "issuetype": {"name": "Story"},
                "assignee": {
                    "displayName": "Alice Smith",
                    "accountId": "abc123",
                },
                "reporter": {
                    "displayName": "Bob Jones",
                    "accountId": "def456",
                },
                "priority": {"name": "Medium"},
                "description": {
                    "type": "doc",
                    "version": 1,
                    "content": [
                        {
                            "type": "paragraph",
                            "content": [
                                {"type": "text", "text": "Implement OAuth 2.0 for the auth service."}
                            ],
                        }
                    ],
                },
                "customfield_11083": 5,
                "customfield_11905": {"value": "Azure"},
                "customfield_13061": None,
                "customfield_10014": "PL-50",
                "parent": {
                    "key": "PL-50",
                    "fields": {
                        "issuetype": {"name": "Epic"},
                        "summary": "Auth Overhaul",
                    },
                },
                "labels": ["backend", "security"],
                "created": "2026-04-01T10:00:00.000+0000",
                "updated": "2026-04-10T15:30:00.000+0000",
            },
        }

    def test_extracts_basic_fields(self):
        data = self.jira.extract_issue_data(self.fixture)
        self.assertEqual(data["issue_key"], "PL-123")
        self.assertEqual(data["summary"], "Implement OAuth flow")
        self.assertEqual(data["status"], "In Progress")
        self.assertEqual(data["issue_type"], "Story")
        self.assertEqual(data["assignee"], "Alice Smith")
        self.assertEqual(data["reporter"], "Bob Jones")
        self.assertEqual(data["priority"], "Medium")

    def test_extracts_story_points(self):
        data = self.jira.extract_issue_data(self.fixture)
        self.assertEqual(data["story_points"], 5)

    def test_extracts_service_field(self):
        data = self.jira.extract_issue_data(self.fixture)
        self.assertEqual(data["service_field"], "Azure")

    def test_extracts_epic_key(self):
        data = self.jira.extract_issue_data(self.fixture)
        self.assertEqual(data["epic_key"], "PL-50")
        self.assertEqual(data["epic_summary"], "Auth Overhaul")

    def test_extracts_description(self):
        data = self.jira.extract_issue_data(self.fixture)
        self.assertIn("OAuth 2.0", data["description"])

    def test_extracts_labels(self):
        data = self.jira.extract_issue_data(self.fixture)
        self.assertEqual(data["labels"], ["backend", "security"])

    def test_extracts_dates(self):
        data = self.jira.extract_issue_data(self.fixture)
        self.assertEqual(data["created"], "2026-04-01")
        self.assertEqual(data["updated"], "2026-04-10")

    def test_handles_missing_assignee(self):
        self.fixture["fields"]["assignee"] = None
        data = self.jira.extract_issue_data(self.fixture)
        self.assertEqual(data["assignee"], "")

    def test_handles_missing_points(self):
        self.fixture["fields"]["customfield_11083"] = None
        data = self.jira.extract_issue_data(self.fixture)
        self.assertIsNone(data["story_points"])

    def test_extracts_changelog(self):
        self.fixture["changelog"] = {
            "histories": [{
                "author": {"displayName": "Alice"},
                "created": "2026-04-14T10:00:00",
                "items": [{"field": "status", "fromString": "To Do", "toString": "In Progress"}],
            }]
        }
        data = self.jira.extract_issue_data(self.fixture, include_changelog=True)
        self.assertEqual(len(data["history"]), 1)
        self.assertEqual(data["history"][0]["field"], "status")

    def test_extract_text_from_adf(self):
        adf = {
            "type": "doc", "version": 1,
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "Hello"}]},
                {"type": "paragraph", "content": [{"type": "text", "text": "World"}]},
            ]
        }
        result = self.jira._extract_text_from_adf(adf)
        self.assertIn("Hello", result)
        self.assertIn("World", result)

    def test_extract_text_from_adf_empty(self):
        self.assertEqual(self.jira._extract_text_from_adf({}), "")
        self.assertEqual(self.jira._extract_text_from_adf(None), "")

    def test_extract_acceptance_criteria_is_strict_custom_field_only(self):
        """Public extractor returns empty when the custom field is empty,
        even if AC markers are present in the description."""
        fields = {
            "customfield_13061": None,
            "description": {
                "type": "doc", "version": 1,
                "content": [
                    {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Acceptance Criteria"}]},
                    {"type": "paragraph", "content": [{"type": "text", "text": "Given X When Y Then Z"}]},
                ]
            }
        }
        self.assertEqual(self.jira._extract_acceptance_criteria(fields), "")

    def test_extract_acceptance_criteria_from_custom_field(self):
        """Populated custom field is returned as-is."""
        fields = {
            "customfield_13061": {
                "type": "doc", "version": 1,
                "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": "1. First criterion"}]},
                ]
            },
        }
        self.assertIn("First criterion", self.jira._extract_acceptance_criteria(fields))

    def test_extract_ac_from_description_finds_markers(self):
        """The description-only helper still extracts AC for the audit-time
        migration flow."""
        fields = {
            "description": {
                "type": "doc", "version": 1,
                "content": [
                    {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Acceptance Criteria"}]},
                    {"type": "paragraph", "content": [{"type": "text", "text": "Given X When Y Then Z"}]},
                ]
            }
        }
        self.assertIn("Given", self.jira._extract_ac_from_description(fields))

    def test_extract_comments(self):
        from datetime import datetime, timezone
        comments = [{
            "id": "1",
            "author": {"displayName": "Alice", "avatarUrls": {}},
            "body": {"type": "doc", "version": 1, "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "Good work"}]},
            ]},
            "created": "2026-04-14T10:00:00.000-0500",
        }]
        result = self.jira.extract_comments(comments)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["author"], "Alice")
        self.assertIn("Good work", result[0]["body"])

    def test_extract_attachments(self):
        fields = {
            "attachment": [{
                "id": "1", "filename": "test.png", "mimeType": "image/png",
                "size": 1024, "content": "http://url", "thumbnail": "http://thumb",
                "author": {"displayName": "Alice"}, "created": "2026-04-14T10:00:00",
            }]
        }
        result = self.jira.extract_attachments(fields)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["filename"], "test.png")
        self.assertTrue(result[0]["is_image"])


class TestJiraClientHttpMethods(TestCase):
    """Test JiraClient methods by mocking httpx responses."""

    @override_settings(
        JIRA_BASE_URL="https://test.atlassian.net",
        JIRA_API_TOKEN="test-token",
        JIRA_USER_EMAIL="test@test.com",
        JIRA_PROJECT_KEY="PL",
        JIRA_SERVICE_FIELD_ID="customfield_11905",
        JIRA_AC_FIELD_ID="customfield_13061",
    )
    def setUp(self):
        self.jira = JiraClient()
        # Bypass cache to avoid SQLite locking in tests
        from core.jira_client import set_force_refresh
        set_force_refresh(True)

    def tearDown(self):
        from core.jira_client import set_force_refresh
        set_force_refresh(False)

    @patch("core.jira_client.httpx.AsyncClient")
    def test_get_issue(self, mock_client_cls):
        import asyncio
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"key": "PL-100", "fields": {"summary": "Test"}}
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        result = asyncio.run(self.jira.get_issue("PL-100"))
        self.assertEqual(result["key"], "PL-100")

    @patch("core.jira_client.httpx.AsyncClient")
    def test_create_issue(self, mock_client_cls):
        import asyncio
        mock_response = MagicMock()
        mock_response.status_code = 201
        mock_response.content = b'{"key": "PL-200"}'
        mock_response.json.return_value = {"key": "PL-200"}
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        result = asyncio.run(self.jira.create_issue("PL", "Story", "Test story"))
        self.assertEqual(result["key"], "PL-200")

    @patch("core.jira_client.httpx.AsyncClient")
    def test_update_issue(self, mock_client_cls):
        import asyncio
        mock_response = MagicMock()
        mock_response.status_code = 204
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.put = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        asyncio.run(self.jira.update_issue("PL-100", {"summary": "Updated"}))

    @patch("core.jira_client.httpx.AsyncClient")
    def test_get_transitions(self, mock_client_cls):
        import asyncio
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"transitions": [{"id": "1", "name": "Done"}]}
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        result = asyncio.run(self.jira.get_transitions("PL-100"))
        self.assertEqual(len(result), 1)

    @patch("core.jira_client.httpx.AsyncClient")
    def test_transition_issue(self, mock_client_cls):
        import asyncio
        mock_response = MagicMock()
        mock_response.status_code = 204
        mock_response.content = b''
        mock_response.json.return_value = {}
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        asyncio.run(self.jira.transition_issue("PL-100", "1", comment="Done!"))

    @patch("core.jira_client.httpx.AsyncClient")
    def test_get_comments(self, mock_client_cls):
        import asyncio
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"comments": []}
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        result = asyncio.run(self.jira.get_comments("PL-100"))
        self.assertEqual(result, [])

    @patch("core.jira_client.httpx.AsyncClient")
    def test_add_comment(self, mock_client_cls):
        import asyncio
        mock_response = MagicMock()
        mock_response.status_code = 201
        mock_response.content = b'{"id": "1"}'
        mock_response.json.return_value = {"id": "1"}
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        result = asyncio.run(self.jira.add_comment("PL-100", "Test comment"))
        self.assertEqual(result["id"], "1")

    @patch("core.jira_client.httpx.AsyncClient")
    def test_get_boards(self, mock_client_cls):
        import asyncio
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"values": [{"id": 1, "name": "Board"}]}
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        result = asyncio.run(self.jira.get_boards("PL"))
        self.assertEqual(len(result), 1)

    @patch("core.jira_client.httpx.AsyncClient")
    def test_search_users(self, mock_client_cls):
        import asyncio
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = [
            {"accountId": "abc", "displayName": "Alice", "emailAddress": "a@test.com",
             "accountType": "atlassian", "active": True, "avatarUrls": {}},
        ]
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        result = asyncio.run(self.jira.search_users("alice"))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["display_name"], "Alice")

    @patch("core.jira_client.httpx.AsyncClient")
    def test_get_fields(self, mock_client_cls):
        import asyncio
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = [{"id": "summary", "name": "Summary"}]
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        result = asyncio.run(self.jira.get_fields())
        self.assertEqual(len(result), 1)

    def test_get_issues_in_epic(self):
        """get_issues_in_epic delegates to search_jql."""
        import asyncio
        self.jira.search_jql = AsyncMock(return_value=[{"key": "PL-100"}])
        result = asyncio.run(self.jira.get_issues_in_epic("PL-50"))
        self.assertEqual(len(result), 1)


class TestClaudeClientMethods(TestCase):
    @override_settings(ANTHROPIC_API_KEY="test-key")
    @patch("core.claude_client.anthropic.Anthropic")
    def setUp(self, mock_anthropic):
        self.client_obj = ClaudeClient()
        # Mock the _call method to avoid actual API calls
        self.client_obj._call = MagicMock()

    def test_process_meeting_transcript(self):
        self.client_obj._call.return_value = '{"title": "Test", "attendees": [], "discussion_points": [], "decisions": [], "action_items": [], "jira_candidates": [], "next_steps": [], "parking_lot": []}'
        result = self.client_obj.process_meeting_transcript("transcript", "2026-04-14")
        self.assertEqual(result["title"], "Test")

    def test_process_standup_transcript(self):
        self.client_obj._call.return_value = '{"date": "2026-04-14", "attendees": [], "updates": [], "blockers": [], "key_callouts": [], "proposed_jira_comments": []}'
        result = self.client_obj.process_standup_transcript("transcript", "2026-04-14")
        self.assertEqual(result["date"], "2026-04-14")

    def test_generate_review_recommendations(self):
        self.client_obj._call.return_value = "Recommendations text"
        result = self.client_obj.generate_review_recommendations({"data": "test"})
        self.assertEqual(result, "Recommendations text")

    def test_draft_acceptance_criteria(self):
        self.client_obj._call.return_value = "Given X When Y Then Z"
        result = self.client_obj.draft_acceptance_criteria("summary", "desc", "epic")
        self.assertIn("Given", result)

    def test_generate_insights(self):
        self.client_obj._call.return_value = "Insights text"
        result = self.client_obj.generate_insights({"sprint": {}})
        self.assertEqual(result, "Insights text")

    def test_analyze_capacity(self):
        self.client_obj._call.return_value = '{"member_recommendations": [], "team_summary": "OK", "risks": [], "recommendations": []}'
        result = self.client_obj.analyze_capacity({"members": []})
        self.assertEqual(result["team_summary"], "OK")

    def test_draft_story(self):
        self.client_obj._call.return_value = '{"summary": "Test", "description": "Desc", "acceptance_criteria": "AC", "suggested_points": 3, "suggested_service": "Github", "rationale": "Simple"}'
        result = self.client_obj.draft_story("rough desc", "epic context")
        self.assertEqual(result["summary"], "Test")


class TestUserPreferencesDensity(TestCase):
    """Cover the density field and the cached-singleton accessor."""

    def setUp(self):
        from core.models import UserPreferences
        UserPreferences.clear_cache()
        # Wipe any pre-existing singleton so defaults are exercised.
        UserPreferences.objects.all().delete()

    def tearDown(self):
        from core.models import UserPreferences
        UserPreferences.clear_cache()

    def test_default_density_is_comfortable(self):
        from core.models import UserPreferences
        prefs = UserPreferences.get()
        self.assertEqual(prefs.density, "comfortable")

    def test_get_returns_cached_instance(self):
        from core.models import UserPreferences
        first = UserPreferences.get()
        second = UserPreferences.get()
        # Same object identity — second call didn't re-query.
        self.assertIs(first, second)

    def test_clear_cache_forces_reload(self):
        from core.models import UserPreferences
        first = UserPreferences.get()
        UserPreferences.clear_cache()
        second = UserPreferences.get()
        # Different object identity — cache was cleared so get() re-queried.
        self.assertIsNot(first, second)
        self.assertEqual(first.pk, second.pk)

    def test_density_choice_persists(self):
        from core.models import UserPreferences
        prefs = UserPreferences.get()
        prefs.density = "compact"
        prefs.save()
        UserPreferences.clear_cache()
        reloaded = UserPreferences.get()
        self.assertEqual(reloaded.density, "compact")


class TestUserPreferencesContextProcessor(TestCase):
    """The context processor must expose `user_prefs` to every template."""

    def tearDown(self):
        from core.models import UserPreferences
        UserPreferences.clear_cache()

    def test_context_processor_returns_prefs(self):
        from core.context_processors import user_preferences
        from core.models import UserPreferences
        UserPreferences.clear_cache()

        ctx = user_preferences(request=None)
        self.assertIn("user_prefs", ctx)
        self.assertIsNotNone(ctx["user_prefs"])
        # Default density surfaces to the template layer.
        self.assertEqual(ctx["user_prefs"].density, "comfortable")

    def test_context_processor_swallows_errors(self):
        """If `UserPreferences.get()` throws, the processor must return
        `user_prefs=None` rather than propagating — we don't want a bad
        DB to break every template render."""
        from core.context_processors import user_preferences
        with patch("core.models.UserPreferences.get", side_effect=RuntimeError("boom")):
            ctx = user_preferences(request=None)
        self.assertEqual(ctx, {"user_prefs": None})


class TestBaseTemplateDensityAttr(TestCase):
    """End-to-end: the rendered <body> carries data-density from prefs."""

    def setUp(self):
        from core.models import UserPreferences
        UserPreferences.clear_cache()
        UserPreferences.objects.all().delete()

    def tearDown(self):
        from core.models import UserPreferences
        UserPreferences.clear_cache()

    def test_body_has_default_density(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-density="comfortable"')

    def test_body_reflects_saved_density(self):
        from core.models import UserPreferences
        prefs = UserPreferences.get()
        prefs.density = "compact"
        prefs.save()
        UserPreferences.clear_cache()

        response = self.client.get("/")
        self.assertContains(response, 'data-density="compact"')


class TestSavePreferencesDensity(TestCase):
    """`save_preferences` view must accept and persist the density field."""

    def setUp(self):
        from core.models import UserPreferences
        UserPreferences.clear_cache()
        UserPreferences.objects.all().delete()

    def tearDown(self):
        from core.models import UserPreferences
        UserPreferences.clear_cache()

    def test_post_saves_density(self):
        from core.models import UserPreferences
        from django.urls import reverse
        response = self.client.post(reverse("dashboard:save_preferences"), {
            "timezone": "America/New_York",
            "items_per_page": "20",
            "default_view": "dashboard",
            "density": "compact",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(UserPreferences.get().density, "compact")

    def test_invalid_density_ignored(self):
        """Garbage POST values must not corrupt the stored preference."""
        from core.models import UserPreferences
        from django.urls import reverse
        # Seed a known starting value.
        prefs = UserPreferences.get()
        prefs.density = "comfortable"
        prefs.save()
        UserPreferences.clear_cache()

        self.client.post(reverse("dashboard:save_preferences"), {
            "timezone": "America/New_York",
            "items_per_page": "20",
            "default_view": "dashboard",
            "density": "extra-dense",  # not in choices
        })
        self.assertEqual(UserPreferences.get().density, "comfortable")

    def test_missing_density_defaults_to_comfortable(self):
        """Back-compat: form posts without the density key still succeed."""
        from core.models import UserPreferences
        from django.urls import reverse
        response = self.client.post(reverse("dashboard:save_preferences"), {
            "timezone": "America/New_York",
            "items_per_page": "20",
            "default_view": "dashboard",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(UserPreferences.get().density, "comfortable")

    def test_save_clears_cache(self):
        """After save, the next get() must reflect the new value — proving
        the view calls clear_cache(). Regression guard: the TeamConfig
        singleton was broken once by a view forgetting this step."""
        from core.models import UserPreferences
        from django.urls import reverse
        # Prime the cache with a stale "comfortable".
        first = UserPreferences.get()
        self.assertEqual(first.density, "comfortable")

        self.client.post(reverse("dashboard:save_preferences"), {
            "timezone": "America/New_York",
            "items_per_page": "20",
            "default_view": "dashboard",
            "density": "compact",
        })
        # A fresh read without explicit clear_cache must see the new value,
        # because the view itself cleared the cache.
        self.assertEqual(UserPreferences.get().density, "compact")


class TestAIBudgetGuardrail(TestCase):
    """Budget guardrail in ClaudeClient._call — refuses once the current
    month's captured spend meets or exceeds the configured cap.

    Fabricates spend by inserting APIUsageLog rows with known token counts
    so the cost arithmetic in `estimated_cost_usd` resolves to a predictable
    dollar figure. `_call` is exercised directly with
    `messages.create` stubbed, so the guardrail is tested in isolation
    from the network.
    """

    def setUp(self):
        from core.models import APIUsageLog, TeamConfig
        TeamConfig.clear_cache()
        TeamConfig.objects.all().delete()
        APIUsageLog.objects.all().delete()

    def tearDown(self):
        from core.models import TeamConfig
        TeamConfig.clear_cache()

    def _make_client(self):
        """Build a ClaudeClient with a stubbed Anthropic SDK so _call never
        hits the network. Returns the client and the stubbed create()."""
        with override_settings(ANTHROPIC_API_KEY="test-key"):
            with patch("core.claude_client.anthropic.Anthropic") as mock_anthropic:
                mock_response = MagicMock()
                mock_response.content = [MagicMock(text="ok")]
                mock_response.usage = MagicMock(
                    input_tokens=10, output_tokens=5,
                    cache_creation_input_tokens=0, cache_read_input_tokens=0,
                )
                create = MagicMock(return_value=mock_response)
                mock_anthropic.return_value.messages.create = create
                client = ClaudeClient()
        return client, create

    @staticmethod
    def _log_spend(dollars: float, *, model: str = "claude-sonnet-4") -> None:
        """Insert an APIUsageLog row whose `estimated_cost_usd` is >= dollars.

        Sonnet output is $15/M tokens, so N output tokens cost
        N * 15/1_000_000 dollars. We invert and round *up* so the resulting
        log row always hits (or slightly exceeds) the target — integer
        division would round down and leave us a fraction of a cent shy,
        which matters for boundary tests.
        """
        import math
        from core.models import APIUsageLog
        output_tokens = math.ceil(dollars * 1_000_000 / 15.0)
        APIUsageLog.objects.create(
            feature="test_spend", model_used=model,
            input_tokens=0, output_tokens=output_tokens,
            cache_creation_tokens=0, cache_read_tokens=0,
        )

    def test_budget_not_exceeded_allows_call(self):
        from core.models import TeamConfig
        config = TeamConfig.get()
        config.monthly_ai_budget_usd = 10.0
        config.save()
        TeamConfig.clear_cache()
        self._log_spend(2.0)

        client, create = self._make_client()
        result = client._call("sys", "msg", client.sonnet_model, feature="meeting_notes")
        self.assertEqual(result, "ok")
        create.assert_called_once()

    def test_budget_exceeded_raises(self):
        from core.models import TeamConfig
        config = TeamConfig.get()
        config.monthly_ai_budget_usd = 5.0
        config.save()
        TeamConfig.clear_cache()
        # Spend that meets the cap must refuse — boundary is `spent >= budget`.
        self._log_spend(5.0)

        client, create = self._make_client()
        with self.assertRaises(ClaudeBudgetExceededError) as ctx:
            client._call("sys", "msg", client.sonnet_model, feature="meeting_notes")
        # User-facing message must reference "Pace" (project voice) and
        # include both dollar amounts so the user knows what to fix.
        self.assertIn("Pace", str(ctx.exception))
        self.assertIn("$5.00", str(ctx.exception))
        # And the exception must be catchable as ClaudeNotConfiguredError —
        # existing callers already guard against that surface.
        self.assertIsInstance(ctx.exception, ClaudeNotConfiguredError)
        # The network stub must NOT have been called.
        create.assert_not_called()

    def test_health_check_bypasses_guardrail(self):
        """health_check calls must always succeed so /settings can still
        tell the user why AI is offline, even when budget is exhausted."""
        from core.models import TeamConfig
        config = TeamConfig.get()
        config.monthly_ai_budget_usd = 1.0
        config.save()
        TeamConfig.clear_cache()
        self._log_spend(100.0)  # 100x over budget

        client, create = self._make_client()
        result = client._call(
            "sys", "ping", client.sonnet_model, feature="health_check",
        )
        self.assertEqual(result, "ok")
        create.assert_called_once()

    def test_zero_budget_disables_ai(self):
        """Budget of 0 is the 'AI off' switch — every non-health-check call
        must refuse, regardless of whether any spend has been logged."""
        from core.models import TeamConfig
        config = TeamConfig.get()
        config.monthly_ai_budget_usd = 0.0
        config.save()
        TeamConfig.clear_cache()
        # Even with zero spend, a zero cap refuses.

        client, create = self._make_client()
        with self.assertRaises(ClaudeBudgetExceededError):
            client._call("sys", "msg", client.sonnet_model, feature="meeting_notes")
        create.assert_not_called()

        # But health_check still gets through.
        result = client._call(
            "sys", "ping", client.sonnet_model, feature="health_check",
        )
        self.assertEqual(result, "ok")

    def test_get_current_month_spend_sums_rows(self):
        """get_current_month_spend must only include rows from the current
        month and must sum `estimated_cost_usd` accurately across tiers."""
        from datetime import timedelta
        from django.utils import timezone
        from core.models import APIUsageLog

        # Two in-month rows.
        self._log_spend(1.23)
        self._log_spend(0.50, model="claude-opus-4")  # opus rate, but
        # `_log_spend` uses the sonnet output formula — recompute the
        # expected total rather than hardcoding.
        in_month_total = sum(r.estimated_cost_usd for r in APIUsageLog.objects.all())

        # Back-date one row to last month — must be excluded.
        old = APIUsageLog.objects.create(
            feature="test_spend", model_used="claude-sonnet-4",
            input_tokens=0, output_tokens=1_000_000,
            cache_creation_tokens=0, cache_read_tokens=0,
        )
        APIUsageLog.objects.filter(pk=old.pk).update(
            timestamp=timezone.now().replace(day=1) - timedelta(days=1),
        )

        spend = APIUsageLog.get_current_month_spend()
        self.assertAlmostEqual(spend, in_month_total, places=6)
