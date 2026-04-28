"""Shared test utilities for mocking external services."""

import json
from datetime import date, timedelta
from unittest.mock import MagicMock

from django.utils import timezone


class MockClaudeClient:
    """A mock ClaudeClient that returns configurable responses."""

    def __init__(self, meeting_response=None, standup_response=None):
        self.sonnet_model = "test-sonnet"
        self.opus_model = "test-opus"
        self.meeting_response = meeting_response or {
            "title": "Test Meeting",
            "attendees": ["Alice", "Bob"],
            "discussion_points": [
                {"topic": "Project status", "summary": "On track"}
            ],
            "decisions": ["Proceed with plan A"],
            "action_items": [
                {
                    "action": "Review the spec",
                    "owner": "Alice",
                    "due_date": "2026-04-18",
                    "notes": "",
                }
            ],
            "jira_candidates": [],
            "next_steps": ["Follow up next week"],
            "parking_lot": [],
        }
        self.standup_response = standup_response or {
            "date": "2026-04-14",
            "attendees": ["Alice", "Bob"],
            "updates": [
                {
                    "person_name": "Alice",
                    "done": "Finished PL-123",
                    "today": "Starting PL-124",
                    "blockers": "",
                    "ticket_keys": ["PL-123", "PL-124"],
                }
            ],
            "blockers": [],
            "key_callouts": [],
            "proposed_jira_comments": [],
        }

    def process_meeting_transcript(self, transcript, meeting_date):
        return self.meeting_response

    def process_standup_transcript(self, transcript, standup_date):
        return self.standup_response

    def generate_review_recommendations(self, review_data):
        return "Test recommendation: Follow up on overdue items."

    def generate_insights(self, sprint_data):
        return "Test insight: Sprint is on track."

    def draft_acceptance_criteria(self, summary, description, epic_context=""):
        return "Given X, When Y, Then Z"

    def _call(self, system_prompt, user_message, model, max_tokens=4096, feature=""):
        return json.dumps(self.meeting_response)

    def _parse_json_response(self, text, required_keys=None, expect_list=False):
        return json.loads(text)


def make_action_item(
    action="Test action item",
    owner="Alice",
    due_date=None,
    status="open",
    jira_ticket_key="",
    source_meeting=None,
    source_standup=None,
):
    """Factory function to create an ActionItem for tests."""
    from meetings.models import ActionItem

    return ActionItem.objects.create(
        action=action,
        owner=owner,
        due_date=due_date,
        status=status,
        jira_ticket_key=jira_ticket_key,
        source_meeting=source_meeting,
        source_standup=source_standup,
    )


def make_meeting(
    title="Test Meeting",
    meeting_date=None,
    notes_markdown="# Test Meeting\n\nNotes here.",
):
    """Factory function to create a Meeting for tests."""
    from meetings.models import Meeting

    if meeting_date is None:
        meeting_date = date.today()

    return Meeting.objects.create(
        title=title,
        date=meeting_date,
        notes_markdown=notes_markdown,
    )
