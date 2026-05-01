from unittest.mock import AsyncMock, MagicMock, patch

from django.test import TestCase, Client
from django.urls import reverse


class TestDashboardViews(TestCase):
    def setUp(self):
        self.client = Client()

    def test_index_loads(self):
        response = self.client.get(reverse("dashboard:index"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Dashboard")

    def test_index_with_refresh(self):
        response = self.client.get(reverse("dashboard:index") + "?refresh=1")
        self.assertEqual(response.status_code, 200)

    def test_settings_page_loads(self):
        response = self.client.get(reverse("dashboard:settings"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Settings")

    def test_task_health_page_empty(self):
        """With no task rows, the page renders with zero counts."""
        response = self.client.get(reverse("dashboard:task_health"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Task Health")
        self.assertContains(response, "No task activity")

    def test_task_health_page_surfaces_failed(self):
        from meetings.models import Meeting
        Meeting.objects.create(
            date="2026-04-14", title="Oops", slug="t1",
            status=Meeting.STATUS_FAILED, error_message="Boom",
        )
        response = self.client.get(reverse("dashboard:task_health"))
        self.assertContains(response, "Oops")
        self.assertContains(response, "Boom")

    def test_test_connection_requires_key(self):
        response = self.client.get(reverse("dashboard:test_connection"))
        self.assertEqual(response.status_code, 400)

    def test_test_connection_database(self):
        response = self.client.get(reverse("dashboard:test_connection") + "?key=database")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Connected")

    def test_test_connection_azure_not_configured(self):
        response = self.client.get(reverse("dashboard:test_connection") + "?key=azure")
        self.assertEqual(response.status_code, 200)

    def test_test_connection_cache(self):
        response = self.client.get(reverse("dashboard:test_connection") + "?key=cache")
        self.assertEqual(response.status_code, 200)

    def test_test_connection_claude_not_configured(self):
        response = self.client.get(reverse("dashboard:test_connection") + "?key=claude")
        self.assertEqual(response.status_code, 200)

    def test_test_connection_jira_not_configured(self):
        response = self.client.get(reverse("dashboard:test_connection") + "?key=jira")
        self.assertEqual(response.status_code, 200)

    def test_insights_endpoint_warns_when_claude_not_configured(self):
        """Without ANTHROPIC_API_KEY, the endpoint returns a configuration hint
        instead of enqueuing a task."""
        from django.test import override_settings
        with override_settings(ANTHROPIC_API_KEY=""):
            response = self.client.post(reverse("dashboard:insights"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pace is not configured")

    def test_insights_endpoint_creates_pending_insight(self):
        """With the API key present and DummyBackend, the endpoint creates a
        pending DashboardInsight and returns a polling wrapper."""
        from django.test import override_settings
        from dashboard.models import DashboardInsight
        with override_settings(
            ANTHROPIC_API_KEY="test-key",
            TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
        ):
            response = self.client.post(reverse("dashboard:insights"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(DashboardInsight.objects.count(), 1)
        insight = DashboardInsight.objects.first()
        self.assertEqual(insight.status, DashboardInsight.STATUS_PENDING)
        self.assertContains(response, "Pace is sniffing")


class TestDashboardFragmentContracts(TestCase):
    """Contract tests for dashboard_insights_fragment."""

    def setUp(self):
        self.client = Client()

    def test_insights_fragment_pending_has_polling(self):
        from dashboard.models import DashboardInsight
        insight = DashboardInsight.objects.create(status="pending")
        response = self.client.get(
            reverse("dashboard:insights_fragment", kwargs={"pk": insight.pk})
        )
        body = response.content.decode()
        self.assertIn(f'id="insights-wrapper-{insight.pk}"', body)
        self.assertIn("hx-trigger", body)

    def test_insights_fragment_processed_no_polling(self):
        from dashboard.models import DashboardInsight
        insight = DashboardInsight.objects.create(
            status="processed", insights_markdown="# All good",
        )
        response = self.client.get(
            reverse("dashboard:insights_fragment", kwargs={"pk": insight.pk})
        )
        body = response.content.decode()
        self.assertIn(f'id="insights-wrapper-{insight.pk}"', body)
        self.assertNotIn("hx-trigger", body)

    def test_insights_fragment_failed_no_polling(self):
        from dashboard.models import DashboardInsight
        insight = DashboardInsight.objects.create(
            status="failed", error_message="Pace ran out of energy",
        )
        response = self.client.get(
            reverse("dashboard:insights_fragment", kwargs={"pk": insight.pk})
        )
        body = response.content.decode()
        self.assertNotIn("hx-trigger", body)
        self.assertIn("Pace ran out of energy", body)


class TestDashboardServices(TestCase):
    def setUp(self):
        # Bypass async cache to avoid SQLite locking in tests
        self.cache_patcher = patch("dashboard.services._cache_get", new_callable=AsyncMock, return_value=None)
        self.cache_set_patcher = patch("dashboard.services._cache_set", new_callable=AsyncMock)
        self.cache_patcher.start()
        self.cache_set_patcher.start()

    def tearDown(self):
        self.cache_patcher.stop()
        self.cache_set_patcher.stop()

    @patch("dashboard.services.get_jira_client")
    def test_get_sprint_progress(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        import asyncio
        from dashboard.services import get_sprint_progress
        result = asyncio.run(get_sprint_progress())
        self.assertIsNotNone(result)
        self.assertIn("sprint_name", result)
        self.assertIn("progress_percent", result)
        self.assertIn("total_points", result)

    @patch("dashboard.services.get_jira_client")
    def test_get_sprint_progress_no_boards(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        from unittest.mock import AsyncMock
        jira = _mock_jira()
        jira.get_active_sprint = AsyncMock(return_value=None)
        mock_jira_factory.return_value = jira

        import asyncio
        from dashboard.services import get_sprint_progress
        result = asyncio.run(get_sprint_progress())
        self.assertIsNone(result)

    @patch("dashboard.services.get_claude_client")
    def test_get_dashboard_insights(self, mock_claude_factory):
        from core.test_utils import MockClaudeClient
        mock_claude_factory.return_value = MockClaudeClient()

        from dashboard.services import get_dashboard_insights
        # Clear cache first
        from django.core.cache import cache
        cache.delete("dashboard:insights")

        result = get_dashboard_insights({"sprint": {}}, {"open_count": 5})
        self.assertIsNotNone(result)

    @patch("dashboard.services.get_claude_client")
    def test_get_dashboard_insights_cached(self, mock_claude_factory):
        from django.core.cache import cache
        cache.set("dashboard:insights", "Cached insights", 60)

        from dashboard.services import get_dashboard_insights
        result = get_dashboard_insights({}, {})
        self.assertEqual(result, "Cached insights")
        cache.delete("dashboard:insights")
