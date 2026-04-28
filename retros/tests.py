"""Tests for the retros app.

Tests are skipped (via `skipUnless`) when the app is not yet registered in
INSTALLED_APPS — the orchestrator wires settings + runs migrations in the
final wave. Once the app is wired up, these tests exercise the full list /
generate / detail / fragment / delete / task flow end-to-end.
"""
from datetime import date
from unittest.mock import patch

from django.apps import apps
from django.test import Client, TestCase, override_settings
from django.urls import reverse

# ``retros`` is auto-wired by the orchestrator in Wave 4. Until then the
# app and its URL namespace may not be registered — guard with a module-
# level flag so importing this file doesn't blow up during test discovery
# in earlier waves.
RETROS_WIRED = apps.is_installed("retros")

from unittest import skipUnless


@skipUnless(RETROS_WIRED, "retros app is not registered in INSTALLED_APPS yet")
class TestRetroListView(TestCase):
    def setUp(self):
        self.client = Client()

    def test_retro_list_page_loads(self):
        """Empty list renders the empty-state CTA."""
        response = self.client.get(reverse("retros:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No retros yet")

    def test_retro_list_shows_created(self):
        """Once a retro exists the list shows it."""
        from .models import Retro
        Retro.objects.create(
            date=date(2026, 4, 20),
            kind=Retro.KIND_SPRINT,
            title="Sprint 42 retro",
            participants=["Alice", "Bob"],
            discussion_notes="- went well: shipped x\n- didn't: flaky tests",
            status=Retro.STATUS_PROCESSED,
        )
        response = self.client.get(reverse("retros:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sprint 42 retro")
        self.assertContains(response, "2026-04-20")


@skipUnless(RETROS_WIRED, "retros app is not registered in INSTALLED_APPS yet")
class TestRetroGenerateView(TestCase):
    def setUp(self):
        self.client = Client()

    def test_retro_generate_page_loads(self):
        response = self.client.get(reverse("retros:generate"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Run a retrospective")
        # Kind <select> renders all four options.
        self.assertContains(response, 'value="sprint"')
        self.assertContains(response, 'value="incident"')
        self.assertContains(response, 'value="quarterly"')
        self.assertContains(response, 'value="adhoc"')

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_retro_generate_creates_pending(self):
        """POST creates a Retro in pending state and enqueues the task.

        We use the DummyBackend so the task is captured but not executed —
        that way we can assert the row stays pending.
        """
        from .models import Retro

        response = self.client.post(
            reverse("retros:generate"),
            {
                "kind": "sprint",
                "date": "2026-04-20",
                "title": "Sprint 42 retro",
                "participants": "Alice, Bob, Carol",
                "discussion_notes": "- went well: shipped x\n- didn't: flaky tests",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Retro.objects.count(), 1)
        retro = Retro.objects.first()
        self.assertEqual(retro.status, Retro.STATUS_PENDING)
        self.assertEqual(retro.kind, "sprint")
        self.assertEqual(retro.participants, ["Alice", "Bob", "Carol"])
        self.assertIn(f"/retros/{retro.pk}/", response["Location"])

    @override_settings(ANTHROPIC_API_KEY="")
    def test_retro_generate_warns_when_not_configured(self):
        """Without an API key we redirect back with a warning, not 500."""
        from .models import Retro

        response = self.client.post(
            reverse("retros:generate"),
            {
                "kind": "sprint",
                "date": "2026-04-20",
                "discussion_notes": "- went well",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Retro.objects.count(), 0)

    @override_settings(ANTHROPIC_API_KEY="test-key")
    def test_retro_generate_requires_transcript_or_notes(self):
        """Empty transcript AND empty notes is a user error — redirect back."""
        from .models import Retro

        response = self.client.post(
            reverse("retros:generate"),
            {"kind": "sprint", "date": "2026-04-20"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Retro.objects.count(), 0)


@skipUnless(RETROS_WIRED, "retros app is not registered in INSTALLED_APPS yet")
class TestRetroDetailView(TestCase):
    def setUp(self):
        self.client = Client()

    def _make_processed(self):
        from .models import Retro
        return Retro.objects.create(
            date=date(2026, 4, 20),
            kind=Retro.KIND_SPRINT,
            title="Sprint 42 retro",
            participants=["Alice", "Bob"],
            discussion_notes="notes",
            went_well=["good deploys"],
            didnt_go_well=["flaky tests"],
            themes=["ops churn"],
            action_items_payload=[
                {"action": "Fix flaky test X", "owner": "Alice", "due_date_hint": "next sprint"},
            ],
            summary_markdown="# Recap\n\nSteady sprint.",
            status=Retro.STATUS_PROCESSED,
        )

    def test_retro_detail_page_loads(self):
        retro = self._make_processed()
        response = self.client.get(reverse("retros:detail", kwargs={"pk": retro.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sprint 42 retro")
        self.assertContains(response, "good deploys")
        self.assertContains(response, "flaky tests")
        self.assertContains(response, "Fix flaky test X")
        self.assertContains(response, "Recap")


@skipUnless(RETROS_WIRED, "retros app is not registered in INSTALLED_APPS yet")
class TestRetroDetailFragment(TestCase):
    """Contract tests for the HTMX fragment — polling attrs present only
    while non-terminal."""

    def setUp(self):
        self.client = Client()

    def _make(self, status):
        from .models import Retro
        return Retro.objects.create(
            date=date(2026, 4, 20),
            kind=Retro.KIND_SPRINT,
            discussion_notes="notes",
            status=status,
        )

    def test_retro_detail_fragment_pending_has_polling(self):
        from .models import Retro
        retro = self._make(Retro.STATUS_PENDING)
        response = self.client.get(
            reverse("retros:detail_fragment", kwargs={"pk": retro.pk})
        )
        body = response.content.decode()
        self.assertIn('id="retro-body"', body)
        self.assertIn("hx-trigger", body)

    def test_retro_detail_fragment_terminal_no_polling(self):
        from .models import Retro
        retro = self._make(Retro.STATUS_PROCESSED)
        response = self.client.get(
            reverse("retros:detail_fragment", kwargs={"pk": retro.pk})
        )
        body = response.content.decode()
        self.assertIn('id="retro-body"', body)
        self.assertNotIn("hx-trigger", body)

    def test_retro_detail_fragment_failed_shows_error(self):
        from .models import Retro
        retro = self._make(Retro.STATUS_FAILED)
        retro.error_message = "boom"
        retro.save()
        response = self.client.get(
            reverse("retros:detail_fragment", kwargs={"pk": retro.pk})
        )
        body = response.content.decode()
        self.assertNotIn("hx-trigger", body)
        self.assertIn("boom", body)


@skipUnless(RETROS_WIRED, "retros app is not registered in INSTALLED_APPS yet")
class TestRetroDelete(TestCase):
    def setUp(self):
        self.client = Client()

    def test_retro_delete(self):
        """POST deletes the row and redirects to the list."""
        from .models import Retro
        retro = Retro.objects.create(
            date=date(2026, 4, 20),
            kind=Retro.KIND_SPRINT,
            discussion_notes="x",
            status=Retro.STATUS_PROCESSED,
        )
        response = self.client.post(reverse("retros:delete", kwargs={"pk": retro.pk}))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Retro.objects.filter(pk=retro.pk).exists())

    def test_retro_delete_rejects_get(self):
        from .models import Retro
        retro = Retro.objects.create(
            date=date(2026, 4, 20),
            kind=Retro.KIND_SPRINT,
            discussion_notes="x",
            status=Retro.STATUS_PROCESSED,
        )
        response = self.client.get(reverse("retros:delete", kwargs={"pk": retro.pk}))
        self.assertEqual(response.status_code, 405)
        self.assertTrue(Retro.objects.filter(pk=retro.pk).exists())


class _StubClaudeClient:
    """Minimal Claude stub used by the task test — returns a deterministic
    ``analyze_retro`` payload so we can assert it lands on the row."""

    def analyze_retro(self, context):  # pragma: no cover - exercised via task test
        return {
            "went_well": ["good deploys", "tight scope"],
            "didnt_go_well": ["flaky test suite"],
            "themes": ["ops churn"],
            "action_items": [
                {"action": "Quarantine flaky test X", "owner": "Alice", "due_date_hint": "next sprint"},
            ],
            "summary_markdown": "# Recap\n\nSteady sprint.",
        }


@skipUnless(RETROS_WIRED, "retros app is not registered in INSTALLED_APPS yet")
class TestAnalyzeRetroTask(TestCase):
    """Exercise the task body end-to-end under the default ImmediateBackend."""

    @patch("core.claude_client.get_claude_client")
    def test_analyze_retro_runs_under_immediate_backend(self, mock_factory):
        from .models import Retro
        from .tasks import analyze_retro_task

        mock_factory.return_value = _StubClaudeClient()

        retro = Retro.objects.create(
            date=date(2026, 4, 20),
            kind=Retro.KIND_SPRINT,
            discussion_notes="- shipped x\n- flaky tests",
            status=Retro.STATUS_PENDING,
        )
        analyze_retro_task.enqueue(retro_id=retro.pk)
        retro.refresh_from_db()
        self.assertEqual(retro.status, Retro.STATUS_PROCESSED)
        self.assertEqual(retro.went_well, ["good deploys", "tight scope"])
        self.assertEqual(retro.didnt_go_well, ["flaky test suite"])
        self.assertEqual(retro.themes, ["ops churn"])
        self.assertEqual(len(retro.action_items_payload), 1)
        self.assertIn("Recap", retro.summary_markdown)


@skipUnless(RETROS_WIRED, "retros app is not registered in INSTALLED_APPS yet")
class TestRetroGenerateRoster(TestCase):
    """The generate form supports a TeamMember checkbox roster plus a freeform
    "others" text input. Inactive members should not appear; an empty roster
    must fall back gracefully to a text-only input."""

    def setUp(self):
        self.client = Client()

    def _add_members(self):
        from jira_integration.models import TeamMember
        TeamMember.objects.create(name="Alice", active=True)
        TeamMember.objects.create(name="Bob", active=True)
        TeamMember.objects.create(name="Inactive Ivy", active=False)

    def test_generate_get_renders_roster_checkboxes(self):
        self._add_members()
        response = self.client.get(reverse("retros:generate"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('name="team_member_names"', body)
        self.assertIn('value="Alice"', body)
        self.assertIn('value="Bob"', body)
        # Inactive members must not leak into the picker.
        self.assertNotIn("Inactive Ivy", body)

    def test_generate_get_empty_roster_falls_back_to_text(self):
        response = self.client.get(reverse("retros:generate"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        # No checkboxes rendered, and the fallback note points the user at
        # the team members admin page.
        self.assertNotIn('name="team_member_names"', body)
        self.assertIn("added to the roster", body)

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_post_with_only_checkboxes_stores_names(self):
        """Checkbox-only submission should materialise into the list on the row."""
        from .models import Retro
        self._add_members()
        response = self.client.post(
            reverse("retros:generate"),
            {
                "kind": "sprint",
                "date": "2026-04-20",
                "team_member_names": ["Alice", "Bob"],
                "discussion_notes": "- went well",
            },
        )
        self.assertEqual(response.status_code, 302)
        retro = Retro.objects.get()
        self.assertEqual(retro.participants, ["Alice", "Bob"])

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}},
    )
    def test_post_merges_checkboxes_and_freeform_with_dedup(self):
        """Roster + freeform input merges through _parse_participants — any
        duplicate in both inputs is collapsed to a single entry while order
        is preserved."""
        from .models import Retro
        self._add_members()
        response = self.client.post(
            reverse("retros:generate"),
            {
                "kind": "sprint",
                "date": "2026-04-20",
                "team_member_names": ["Alice", "Bob"],
                # "Bob" appears in both inputs; "External Guest" is new.
                "participants": "Bob, External Guest",
                "discussion_notes": "- went well",
            },
        )
        self.assertEqual(response.status_code, 302)
        retro = Retro.objects.get()
        self.assertEqual(retro.participants, ["Alice", "Bob", "External Guest"])


@skipUnless(RETROS_WIRED, "retros app is not registered in INSTALLED_APPS yet")
class TestRetroServicesPure(TestCase):
    """Pure-ish helpers — exercise without hitting Claude."""

    def test_parse_participants_handles_commas_newlines_and_dupes(self):
        from .services import _parse_participants
        raw = "Alice, Bob\nCarol\n\nBob , Dave "
        self.assertEqual(_parse_participants(raw), ["Alice", "Bob", "Carol", "Dave"])
        self.assertEqual(_parse_participants(""), [])

    def test_build_retro_context_prefers_transcript(self):
        from .models import Retro
        from .services import build_retro_context
        retro = Retro.objects.create(
            date=date(2026, 4, 20),
            kind=Retro.KIND_SPRINT,
            participants=["Alice"],
            raw_transcript="full transcript here",
            discussion_notes="just bullets",
            status=Retro.STATUS_PENDING,
        )
        ctx = build_retro_context(retro)
        self.assertEqual(ctx["kind"], "sprint")
        self.assertEqual(ctx["participants"], ["Alice"])
        self.assertEqual(ctx["transcript_or_notes"], "full transcript here")

    def test_build_retro_context_falls_back_to_notes(self):
        from .models import Retro
        from .services import build_retro_context
        retro = Retro.objects.create(
            date=date(2026, 4, 20),
            kind=Retro.KIND_SPRINT,
            discussion_notes="just bullets",
            status=Retro.STATUS_PENDING,
        )
        ctx = build_retro_context(retro)
        self.assertEqual(ctx["transcript_or_notes"], "just bullets")

    def test_persist_retro_analysis_tolerates_missing_keys(self):
        from .models import Retro
        from .services import persist_retro_analysis
        retro = Retro.objects.create(
            date=date(2026, 4, 20),
            kind=Retro.KIND_SPRINT,
            discussion_notes="x",
            status=Retro.STATUS_PROCESSING,
        )
        persist_retro_analysis(retro, {})
        retro.refresh_from_db()
        self.assertEqual(retro.went_well, [])
        self.assertEqual(retro.action_items_payload, [])
        self.assertEqual(retro.summary_markdown, "")
