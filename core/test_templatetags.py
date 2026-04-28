from datetime import datetime, timedelta, timezone

from django.test import TestCase

from core.templatetags.tpm_tags import isoformat, render_markdown, timeago


class TestRenderMarkdown(TestCase):
    def test_renders_bold(self):
        result = render_markdown("**bold**")
        self.assertIn("<strong>bold</strong>", result)

    def test_renders_table(self):
        md = "| A | B |\n|---|---|\n| 1 | 2 |"
        result = render_markdown(md)
        self.assertIn("<table>", result)

    def test_empty_returns_empty(self):
        self.assertEqual(render_markdown(""), "")

    def test_none_returns_empty(self):
        self.assertEqual(render_markdown(None), "")


class TestTimeago(TestCase):
    def _dt(self, **kwargs):
        return datetime.now(timezone.utc) - timedelta(**kwargs)

    def test_just_now(self):
        self.assertEqual(timeago(self._dt(seconds=5)), "just now")

    def test_minutes(self):
        self.assertIn("minute", timeago(self._dt(minutes=3)))

    def test_single_minute(self):
        self.assertEqual(timeago(self._dt(minutes=1)), "1 minute ago")

    def test_hours(self):
        self.assertIn("hour", timeago(self._dt(hours=5)))

    def test_single_hour(self):
        self.assertEqual(timeago(self._dt(hours=1)), "1 hour ago")

    def test_days(self):
        self.assertIn("day", timeago(self._dt(days=3)))

    def test_months(self):
        self.assertIn("month", timeago(self._dt(days=60)))

    def test_years(self):
        self.assertIn("year", timeago(self._dt(days=400)))

    def test_non_datetime_returns_empty(self):
        self.assertEqual(timeago("not a date"), "")

    def test_naive_datetime(self):
        naive = datetime.now() - timedelta(hours=2)
        self.assertIn("hour", timeago(naive))

    def test_future_returns_just_now(self):
        future = datetime.now(timezone.utc) + timedelta(hours=1)
        self.assertEqual(timeago(future), "just now")


class TestIsoformat(TestCase):
    def test_formats_datetime(self):
        dt = datetime(2026, 4, 14, 15, 30)
        self.assertEqual(isoformat(dt), "2026-04-14 15:30")

    def test_non_datetime_returns_empty(self):
        self.assertEqual(isoformat("not a date"), "")
