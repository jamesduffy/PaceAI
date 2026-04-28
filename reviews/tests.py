from datetime import date, timedelta
from unittest.mock import patch

from django.test import TestCase, Client, override_settings
from django.urls import reverse

from meetings.models import ActionItem, Meeting
from .models import WeeklyReview


class TestReviewViews(TestCase):
    def setUp(self):
        self.client = Client()

    def test_list_page_loads(self):
        response = self.client.get(reverse("reviews:list"))
        self.assertEqual(response.status_code, 200)

    def test_generate_page_loads(self):
        response = self.client.get(reverse("reviews:generate"))
        self.assertEqual(response.status_code, 200)

    @override_settings(
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_generate_creates_pending_review(self):
        response = self.client.post(reverse("reviews:generate"), {
            "period_start": (date.today() - timedelta(days=7)).isoformat(),
            "period_end": date.today().isoformat(),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(WeeklyReview.objects.count(), 1)
        review = WeeklyReview.objects.first()
        self.assertEqual(review.status, WeeklyReview.STATUS_PENDING)
        self.assertIn(f"/reviews/{review.pk}/", response["Location"])

    def test_detail_page_loads(self):
        review = WeeklyReview.objects.create(
            review_date=date.today(),
            period_start=date.today() - timedelta(days=7),
            period_end=date.today(),
            report_markdown="# Test",
            overdue_count=0, open_count=0, completed_count=0,
            status=WeeklyReview.STATUS_PROCESSED,
        )
        response = self.client.get(reverse("reviews:detail", args=[review.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test")


@override_settings(
    JIRA_BASE_URL="https://test.atlassian.net",
    JIRA_API_TOKEN="test",
    JIRA_USER_EMAIL="test@test.com",
    JIRA_PROJECT_KEY="PL",
)
class TestPostReviewToEpic(TestCase):
    """D2: posting the weekly review as a comment on the current quarter's
    Operations & KTLO epic."""

    def setUp(self):
        self.client = Client()
        self.review = WeeklyReview.objects.create(
            review_date=date.today(),
            period_start=date.today() - timedelta(days=7),
            period_end=date.today(),
            report_markdown="# Weekly review\n- action 1\n- action 2",
            overdue_count=0, open_count=0, completed_count=0,
            status=WeeklyReview.STATUS_PROCESSED,
        )

    @patch("reviews.views.get_jira_client")
    def test_post_to_epic_success(self, mock_factory):
        from jira_integration.tests import _mock_jira
        mock = _mock_jira()
        # search_jql returns a fake epic on first call
        mock.search_jql.return_value = [{
            "key": "PL-EPIC-1",
            "fields": {
                "summary": "CY26Q2 – Operations & KTLO",
                "status": {"name": "In Progress",
                           "statusCategory": {"name": "In Progress"}},
                "issuetype": {"name": "Epic"},
                "assignee": None, "reporter": None, "priority": None,
                "description": None, "customfield_13061": None,
                "customfield_11905": None, "parent": None,
                "labels": [], "created": "2026-01-01",
                "updated": "2026-04-10",
            },
        }]
        mock_factory.return_value = mock

        response = self.client.post(
            reverse("reviews:post_to_epic", kwargs={"pk": self.review.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PL-EPIC-1")
        mock.add_comment.assert_called_once()
        args, _ = mock.add_comment.call_args
        self.assertEqual(args[0], "PL-EPIC-1")
        self.assertIn("Weekly review", args[1])
        self.assertIn("action 1", args[1])

    @patch("reviews.views.get_jira_client")
    def test_post_to_epic_returns_404_when_not_found(self, mock_factory):
        from jira_integration.tests import _mock_jira
        mock = _mock_jira()
        mock.search_jql.return_value = []  # no epic found either call
        mock_factory.return_value = mock

        response = self.client.post(
            reverse("reviews:post_to_epic", kwargs={"pk": self.review.pk})
        )
        self.assertEqual(response.status_code, 404)
        mock.add_comment.assert_not_called()

    def test_post_to_epic_rejects_non_processed(self):
        pending_review = WeeklyReview.objects.create(
            review_date=date.today(),
            period_start=date.today(),
            period_end=date.today(),
            status=WeeklyReview.STATUS_PENDING,
        )
        response = self.client.post(
            reverse("reviews:post_to_epic", kwargs={"pk": pending_review.pk})
        )
        self.assertEqual(response.status_code, 400)

    def test_post_to_epic_rejects_get(self):
        response = self.client.get(
            reverse("reviews:post_to_epic", kwargs={"pk": self.review.pk})
        )
        self.assertEqual(response.status_code, 405)


class TestExecSummary(TestCase):
    """D3: exec summary list / generate / detail flow."""

    def setUp(self):
        self.client = Client()

    def test_exec_summary_list_empty(self):
        response = self.client.get(reverse("reviews:exec_summary_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No exec summaries yet")

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_exec_summary_generate_creates_pending(self):
        from .models import ExecSummary
        response = self.client.post(reverse("reviews:exec_summary_generate"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ExecSummary.objects.count(), 1)
        summary = ExecSummary.objects.first()
        self.assertEqual(summary.status, ExecSummary.STATUS_PENDING)

    @override_settings(ANTHROPIC_API_KEY="")
    def test_exec_summary_generate_warns_when_not_configured(self):
        response = self.client.post(reverse("reviews:exec_summary_generate"))
        self.assertEqual(response.status_code, 302)

    def test_exec_summary_detail_pending_shows_loader(self):
        from .models import ExecSummary
        from datetime import date, timedelta
        summary = ExecSummary.objects.create(
            period_start=date.today() - timedelta(days=7),
            period_end=date.today(),
            status=ExecSummary.STATUS_PENDING,
        )
        response = self.client.get(
            reverse("reviews:exec_summary_detail", kwargs={"pk": summary.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pace is writing")

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_run_weekly_review_command_creates_both(self):
        """D4: the scheduled command creates a WeeklyReview + ExecSummary."""
        from django.core.management import call_command
        from io import StringIO
        from .models import ExecSummary, WeeklyReview

        out = StringIO()
        call_command("run_weekly_review", "--days", "7", stdout=out)
        self.assertEqual(WeeklyReview.objects.count(), 1)
        self.assertEqual(ExecSummary.objects.count(), 1)
        self.assertIn("Enqueued WeeklyReview", out.getvalue())
        self.assertIn("Enqueued ExecSummary", out.getvalue())

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_run_weekly_review_command_no_exec(self):
        from django.core.management import call_command
        from io import StringIO
        from .models import ExecSummary, WeeklyReview

        call_command("run_weekly_review", "--no-exec", stdout=StringIO())
        self.assertEqual(WeeklyReview.objects.count(), 1)
        self.assertEqual(ExecSummary.objects.count(), 0)

    def test_exec_summary_detail_processed_shows_bullets(self):
        from .models import ExecSummary
        from datetime import date, timedelta
        summary = ExecSummary.objects.create(
            period_start=date.today() - timedelta(days=7),
            period_end=date.today(),
            status=ExecSummary.STATUS_PROCESSED,
            summary_markdown="# Exec Summary",
            result_json={
                "tagline": "Steady week.",
                "bullets": [
                    {"category": "Win", "headline": "Shipped X", "metric": "5 pts",
                     "commentary": "Team delivered on time."},
                    {"category": "Risk", "headline": "Capacity thin", "metric": "3/8 loaded",
                     "commentary": "Sprint feels light."},
                ],
            },
        )
        response = self.client.get(
            reverse("reviews:exec_summary_detail", kwargs={"pk": summary.pk})
        )
        self.assertContains(response, "Shipped X")
        self.assertContains(response, "Capacity thin")
        self.assertContains(response, "Steady week.")


class TestReviewFragments(TestCase):
    """Contract tests for HTMX fragment endpoints — root id present,
    hx-trigger only while non-terminal."""

    def setUp(self):
        self.client = Client()

    def _make_review(self, status):
        return WeeklyReview.objects.create(
            review_date=date.today(),
            period_start=date.today() - timedelta(days=7),
            period_end=date.today(),
            report_markdown="# r",
            overdue_count=0, open_count=0, completed_count=0,
            status=status,
        )

    def test_review_fragment_pending_has_polling(self):
        review = self._make_review(WeeklyReview.STATUS_PENDING)
        response = self.client.get(
            reverse("reviews:detail_fragment", kwargs={"pk": review.pk})
        )
        body = response.content.decode()
        self.assertIn('id="review-body"', body)
        self.assertIn("hx-trigger", body)

    def test_review_fragment_processed_no_polling(self):
        review = self._make_review(WeeklyReview.STATUS_PROCESSED)
        response = self.client.get(
            reverse("reviews:detail_fragment", kwargs={"pk": review.pk})
        )
        body = response.content.decode()
        self.assertIn('id="review-body"', body)
        self.assertNotIn("hx-trigger", body)

    def test_review_fragment_failed_no_polling(self):
        review = self._make_review(WeeklyReview.STATUS_FAILED)
        review.error_message = "boom"
        review.save()
        response = self.client.get(
            reverse("reviews:detail_fragment", kwargs={"pk": review.pk})
        )
        body = response.content.decode()
        self.assertNotIn("hx-trigger", body)
        self.assertIn("boom", body)

    def _make_exec(self, status):
        from .models import ExecSummary
        return ExecSummary.objects.create(
            period_start=date.today() - timedelta(days=7),
            period_end=date.today(),
            status=status,
        )

    def test_exec_fragment_pending_has_polling(self):
        from .models import ExecSummary
        summary = self._make_exec(ExecSummary.STATUS_PENDING)
        response = self.client.get(
            reverse("reviews:exec_summary_detail_fragment", kwargs={"pk": summary.pk})
        )
        body = response.content.decode()
        self.assertIn('id="exec-summary-body"', body)
        self.assertIn("hx-trigger", body)

    def test_exec_fragment_processed_no_polling(self):
        from .models import ExecSummary
        summary = self._make_exec(ExecSummary.STATUS_PROCESSED)
        summary.result_json = {"tagline": "ok", "bullets": []}
        summary.save()
        response = self.client.get(
            reverse("reviews:exec_summary_detail_fragment", kwargs={"pk": summary.pk})
        )
        body = response.content.decode()
        self.assertIn('id="exec-summary-body"', body)
        self.assertNotIn("hx-trigger", body)


class TestBuildExecSummaryContext(TestCase):
    """The context builder is pure (no HTTP) — test it directly."""

    @patch("reviews.services.get_sprint_progress", return_value=None)
    @patch("reviews.services.run_async", side_effect=lambda c: None)
    def test_empty_period(self, _mock_runasync, _mock_sprint):
        from reviews.services import build_exec_summary_context
        start = date.today() - timedelta(days=7)
        end = date.today()
        ctx = build_exec_summary_context(start, end)
        self.assertEqual(ctx["period"]["days"], 7)
        self.assertEqual(ctx["action_items"]["open"], 0)
        self.assertEqual(ctx["meetings_in_period"], 0)
        self.assertEqual(ctx["_stats"]["overdue_count"], 0)

    @patch("reviews.services.get_sprint_progress", return_value=None)
    @patch("reviews.services.run_async", side_effect=lambda c: None)
    def test_counts_items_in_window(self, _mock_runasync, _mock_sprint):
        from reviews.services import build_exec_summary_context
        start = date.today() - timedelta(days=7)
        end = date.today()
        m = Meeting.objects.create(
            date=date.today() - timedelta(days=2), title="A", slug="a",
            status=Meeting.STATUS_PROCESSED,
        )
        ActionItem.objects.create(
            action="Overdue", owner="Alice",
            due_date=date.today() - timedelta(days=10),
            status="open", source_meeting=m,
        )
        ActionItem.objects.create(
            action="Done", owner="Bob",
            status="completed", completed_date=date.today() - timedelta(days=1),
            source_meeting=m,
        )
        ctx = build_exec_summary_context(start, end)
        self.assertEqual(ctx["_stats"]["overdue_count"], 1)
        self.assertEqual(ctx["_stats"]["completed_count"], 1)
        self.assertEqual(ctx["meetings_in_period"], 1)


class TestRenderExecSummaryMarkdown(TestCase):
    def test_renders_bullets_and_stats(self):
        from reviews.services import render_exec_summary_markdown
        result = {
            "tagline": "Steady",
            "bullets": [
                {"category": "Win", "headline": "Shipped", "metric": "5 pts",
                 "commentary": "On time."},
            ],
        }
        stats = {"meetings_count": 3, "standups_count": 4, "overdue_count": 1, "completed_count": 2}
        md = render_exec_summary_markdown(
            date(2026, 4, 14), date(2026, 4, 21), result, stats
        )
        self.assertIn("Steady", md)
        self.assertIn("Shipped", md)
        self.assertIn("Meetings: 3", md)
        self.assertIn("Overdue: 1", md)

    def test_empty_result(self):
        from reviews.services import render_exec_summary_markdown
        stats = {"meetings_count": 0, "standups_count": 0, "overdue_count": 0, "completed_count": 0}
        md = render_exec_summary_markdown(
            date(2026, 4, 14), date(2026, 4, 21), {}, stats
        )
        self.assertIn("Exec Summary", md)


class TestWeeklyReviewModel(TestCase):
    def test_str(self):
        review = WeeklyReview.objects.create(
            review_date=date(2026, 4, 14),
            period_start=date(2026, 4, 7),
            period_end=date(2026, 4, 14),
            report_markdown="test",
            overdue_count=0, open_count=0, completed_count=0,
        )
        self.assertIn("2026-04-14", str(review))


class TestReviewServices(TestCase):
    @patch("reviews.services.get_jira_client")
    def test_check_jira_status(self, mock_jira_factory):
        from jira_integration.tests import _mock_jira
        mock_jira_factory.return_value = _mock_jira()

        from meetings.models import ActionItem, Meeting
        meeting = Meeting.objects.create(date="2026-04-14", title="Test", slug="svc-test", status=Meeting.STATUS_PROCESSED)
        item = ActionItem.objects.create(
            action="Test", owner="Alice", status="open",
            jira_ticket_key="PL-100", source_meeting=meeting,
        )

        import asyncio
        from reviews.services import _check_jira_status
        results = asyncio.run(_check_jira_status([item]))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["key"], "PL-100")


class TestGenerateWeeklyReview(TestCase):
    @patch("reviews.services.get_claude_client")
    def test_generates_report(self, mock_get_claude):
        from core.test_utils import MockClaudeClient
        mock_get_claude.return_value = MockClaudeClient()

        # Create some action items
        meeting = Meeting.objects.create(
            date=date.today(), title="Test", slug="test-meeting",
            status=Meeting.STATUS_PROCESSED,
        )
        ActionItem.objects.create(
            action="Overdue item", owner="Alice",
            due_date=date.today() - timedelta(days=3),
            status="open", source_meeting=meeting,
        )
        ActionItem.objects.create(
            action="Completed item", owner="Bob",
            status="completed", completed_date=date.today(),
            source_meeting=meeting,
        )

        from reviews.services import generate_weekly_review
        review = generate_weekly_review()

        self.assertIsNotNone(review)
        self.assertGreater(review.overdue_count, 0)
        self.assertIn("Overdue", review.report_markdown)


class TestExportPDF(TestCase):
    """PDF export endpoints for weekly reviews and exec summaries.

    These tests assert the HTTP contract: content-type, attachment filename,
    status-guard behavior. They exercise the real WeasyPrint pipeline — if
    WeasyPrint is missing or its native deps are broken, these tests surface
    the problem rather than hiding it behind a mock.
    """

    def setUp(self):
        self.client = Client()
        self.start = date(2026, 4, 7)
        self.end = date(2026, 4, 14)

    def _make_review(self, status=WeeklyReview.STATUS_PROCESSED):
        return WeeklyReview.objects.create(
            review_date=self.end,
            period_start=self.start,
            period_end=self.end,
            report_markdown="# Heading\n\nSome **bold** text and a list:\n\n- item a\n- item b",
            overdue_count=2, open_count=5, completed_count=3,
            status=status,
        )

    def _make_exec_summary(self, status=None):
        from .models import ExecSummary
        if status is None:
            status = ExecSummary.STATUS_PROCESSED
        return ExecSummary.objects.create(
            period_start=self.start,
            period_end=self.end,
            status=status,
            summary_markdown="# Exec Summary",
            result_json={
                "tagline": "Steady week, focus holding.",
                "bullets": [
                    {"category": "Win", "headline": "Shipped auth redesign",
                     "metric": "8 pts", "commentary": "Delivered on schedule."},
                    {"category": "Risk", "headline": "Capacity thin next sprint",
                     "metric": "3 eng", "commentary": "Two people on PTO."},
                ],
            },
        )

    def test_weekly_review_pdf_returns_pdf_content_type(self):
        review = self._make_review()
        response = self.client.get(
            reverse("reviews:export_pdf", kwargs={"pk": review.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        # WeasyPrint produces real PDF output — first bytes should be %PDF-
        self.assertTrue(response.content.startswith(b"%PDF-"))

    def test_weekly_review_pdf_filename_matches_period(self):
        review = self._make_review()
        response = self.client.get(
            reverse("reviews:export_pdf", kwargs={"pk": review.pk})
        )
        disposition = response["Content-Disposition"]
        self.assertIn("attachment", disposition)
        self.assertIn(
            f'filename="weekly-review-{self.start}-to-{self.end}.pdf"',
            disposition,
        )

    def test_weekly_review_pdf_rejects_non_processed(self):
        """Users shouldn't be able to export a review that is still pending
        or that failed — it would produce a confusing empty/truncated PDF."""
        pending = self._make_review(status=WeeklyReview.STATUS_PENDING)
        response = self.client.get(
            reverse("reviews:export_pdf", kwargs={"pk": pending.pk})
        )
        self.assertEqual(response.status_code, 400)

        failed = self._make_review(status=WeeklyReview.STATUS_FAILED)
        response = self.client.get(
            reverse("reviews:export_pdf", kwargs={"pk": failed.pk})
        )
        self.assertEqual(response.status_code, 400)

    def test_weekly_review_pdf_404_for_unknown_pk(self):
        response = self.client.get(
            reverse("reviews:export_pdf", kwargs={"pk": 99999})
        )
        self.assertEqual(response.status_code, 404)

    def test_exec_summary_pdf_returns_pdf_content_type(self):
        summary = self._make_exec_summary()
        response = self.client.get(
            reverse("reviews:export_exec_pdf", kwargs={"pk": summary.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF-"))

    def test_exec_summary_pdf_filename_matches_period(self):
        summary = self._make_exec_summary()
        response = self.client.get(
            reverse("reviews:export_exec_pdf", kwargs={"pk": summary.pk})
        )
        disposition = response["Content-Disposition"]
        self.assertIn("attachment", disposition)
        self.assertIn(
            f'filename="exec-summary-{self.start}-to-{self.end}.pdf"',
            disposition,
        )

    def test_exec_summary_pdf_rejects_non_processed(self):
        from .models import ExecSummary
        pending = self._make_exec_summary(status=ExecSummary.STATUS_PENDING)
        response = self.client.get(
            reverse("reviews:export_exec_pdf", kwargs={"pk": pending.pk})
        )
        self.assertEqual(response.status_code, 400)

    def test_weekly_review_pdf_weasyprint_missing_returns_500(self):
        """If WeasyPrint's import blows up, the view should degrade to a
        readable 500 — not crash with a traceback."""
        review = self._make_review()
        # Simulate ImportError inside the lazy import by patching the symbol
        # the function imports from.
        import sys
        real_module = sys.modules.get("weasyprint")
        sys.modules["weasyprint"] = None  # triggers ImportError on `from weasyprint import HTML`
        try:
            response = self.client.get(
                reverse("reviews:export_pdf", kwargs={"pk": review.pk})
            )
            self.assertEqual(response.status_code, 500)
            self.assertIn(b"WeasyPrint", response.content)
        finally:
            if real_module is not None:
                sys.modules["weasyprint"] = real_module
            else:
                sys.modules.pop("weasyprint", None)
