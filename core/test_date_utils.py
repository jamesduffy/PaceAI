"""Tests for ``core.date_utils.parse_due_date_hint``."""
from datetime import date

from django.test import TestCase

from core.date_utils import parse_due_date_hint


class TestParseDueDateHint(TestCase):
    # A Wednesday, picked so weekday arithmetic is unambiguous.
    WEDNESDAY = date(2026, 4, 22)

    def test_iso_date_parses_cleanly(self):
        due, hint = parse_due_date_hint("2026-05-15", today=self.WEDNESDAY)
        self.assertEqual(due, date(2026, 5, 15))
        self.assertEqual(hint, "")

    def test_empty_and_placeholder_tokens_return_none(self):
        for token in ["", None, "  ", "TBD", "None", "n/a", "null"]:
            due, hint = parse_due_date_hint(token, today=self.WEDNESDAY)
            self.assertIsNone(due, f"expected None for {token!r}")
            self.assertEqual(hint, "")

    def test_today_tomorrow_yesterday(self):
        self.assertEqual(
            parse_due_date_hint("today", today=self.WEDNESDAY),
            (self.WEDNESDAY, ""),
        )
        self.assertEqual(
            parse_due_date_hint("tomorrow", today=self.WEDNESDAY),
            (date(2026, 4, 23), ""),
        )
        self.assertEqual(
            parse_due_date_hint("yesterday", today=self.WEDNESDAY),
            (date(2026, 4, 21), ""),
        )

    def test_eod_and_eow_phrases(self):
        # EOD == today
        self.assertEqual(
            parse_due_date_hint("EOD", today=self.WEDNESDAY),
            (self.WEDNESDAY, ""),
        )
        # Wednesday → Friday is 2 days.
        self.assertEqual(
            parse_due_date_hint("end of week", today=self.WEDNESDAY),
            (date(2026, 4, 24), ""),
        )

    def test_next_week_adds_seven_days(self):
        due, hint = parse_due_date_hint("next week", today=self.WEDNESDAY)
        self.assertEqual(due, date(2026, 4, 29))
        self.assertEqual(hint, "")

    def test_end_of_month_finds_last_day(self):
        # April has 30 days.
        due, _ = parse_due_date_hint("end of month", today=self.WEDNESDAY)
        self.assertEqual(due, date(2026, 4, 30))

    def test_weekday_name_points_to_next_occurrence(self):
        # Wednesday → Friday is 2 days away.
        self.assertEqual(
            parse_due_date_hint("Friday", today=self.WEDNESDAY),
            (date(2026, 4, 24), ""),
        )
        # Wednesday → Monday of next week is 5 days away.
        self.assertEqual(
            parse_due_date_hint("Monday", today=self.WEDNESDAY),
            (date(2026, 4, 27), ""),
        )
        # Same-weekday input jumps a full week forward, never "today".
        self.assertEqual(
            parse_due_date_hint("Wednesday", today=self.WEDNESDAY),
            (date(2026, 4, 29), ""),
        )

    def test_unparseable_hint_returns_original_text(self):
        due, hint = parse_due_date_hint("before the demo", today=self.WEDNESDAY)
        self.assertIsNone(due)
        self.assertEqual(hint, "before the demo")

    def test_whitespace_is_stripped(self):
        due, hint = parse_due_date_hint("  today  ", today=self.WEDNESDAY)
        self.assertEqual(due, self.WEDNESDAY)
        self.assertEqual(hint, "")


class TestApplyAnalysisActionParsesDueDate(TestCase):
    """Regression test for the 500 that happened when Claude returned
    ``"today"`` as an action-item due date and the view tried to save it
    straight into a ``DateField``."""

    def test_create_action_item_with_natural_language_due_date(self):
        from datetime import date as _date
        from standups.models import Standup
        from meetings.models import ActionItem

        standup = Standup.objects.create(
            slug="test-standup-natural", date=_date.today(),
        )
        response = self.client.post(
            f"/standups/{standup.slug}/apply-action/",
            {
                "action_type": "create_action_item",
                "action_text": "Close out the flaky test",
                "owner": "Alice",
                "due_date": "today",
            },
        )
        self.assertEqual(response.status_code, 200)
        item = ActionItem.objects.get(action="Close out the flaky test")
        self.assertEqual(item.due_date, _date.today())

    def test_create_action_item_with_unparseable_hint_preserves_it_in_notes(self):
        from datetime import date as _date
        from standups.models import Standup
        from meetings.models import ActionItem

        standup = Standup.objects.create(
            slug="test-standup-hint", date=_date.today(),
        )
        response = self.client.post(
            f"/standups/{standup.slug}/apply-action/",
            {
                "action_type": "create_action_item",
                "action_text": "Ship the thing",
                "owner": "Bob",
                "due_date": "before the demo",
            },
        )
        self.assertEqual(response.status_code, 200)
        item = ActionItem.objects.get(action="Ship the thing")
        self.assertIsNone(item.due_date)
        self.assertIn("before the demo", item.notes)
