# Extensions Framework

## 1. Why this doc exists

Pace is built on Django apps, and every major feature in this codebase — standups, meetings, retros, weekly reviews, Jira — is a Django app that follows a small set of shared patterns. This document makes those patterns explicit so a new ritual or integration can be added by copying a known-good shape rather than reverse-engineering one from other apps.

The audience is James six months from now who wants "a weekly 1:1 with the VP" ritual, a future Claude Code session implementing a new feature wave, or any contributor trying to land new code without bending the architecture. For the "why" behind individual conventions, follow the pointers into `CLAUDE.md` (architecture), `MAINTAINABILITY.md` (roadmap), and `QA.md` (visual + behavioural regressions to avoid).

## 2. Ritual module vs integration

Two flavours of app exist in this repo. They look similar on disk but serve different roles and have different integration points:

| Concern | Ritual module | Integration |
|---|---|---|
| Example | `retros/`, `meetings/`, `standups/`, `reviews/` | `jira_integration/`, (future: slack, pagerduty, …) |
| What it models | A recurring TPM workflow that produces its own artifacts (notes, summaries, retros, weekly reviews) | A connection to an external system — credentials, webhooks, read/write wrappers |
| Primary data | Own Django models, typically `StatusTrackedModel`-derived, populated by async AI | Usually none of its own — it orchestrates reads/writes against the external system, optionally caches/logs events |
| AI involvement | Almost always — owns a Claude system prompt and a `ClaudeClient` method | Rarely — most logic is API plumbing and signature verification |
| UI surface | List + create/generate + detail pages (under `/retros/`, `/meetings/`, …) | Settings page with connection status + recent events; maybe a recommendation surface |
| Async pattern | `django.tasks` + `track_status()` + polling fragment | Tasks for polling / drift-detection if needed, otherwise inline webhook handling |
| Sidebar section | Under `Rituals` in `templates/base.html` | None — lives inside the global Settings page |

If you are unsure which flavour you are building, ask: "does this own data?" If yes, it is a ritual module. If it is a thin wrapper around another product's API, it is an integration. The separation matters because the two shapes have different checklists (see section 9).

## 3. Ritual module cookbook

The canonical template is `retros/`. Copy its file layout, rename `Retro` / `retro` / `retros` to your domain, and replace the Claude prompt + the fields on the model. Everything else — the task wrapper, the view shape, the fragment polling contract — stays identical.

### 3.1 Files to create

```
<name>/
  __init__.py
  admin.py              # Register the model(s) for /admin
  apps.py               # AppConfig with verbose_name
  models.py             # StatusTrackedModel subclass + any auxiliary rows
  services.py           # Pure business logic — no HTTP, no request
  tasks.py              # @task-decorated functions, one per async flow
  tests.py              # Behavioural + fragment contract + task tests
  urls.py               # app_name = "<name>" + url patterns
  views.py              # Shell + fragment + form POST + HTMX endpoints
  migrations/
    __init__.py
  templates/<name>/
    list.html
    detail.html
    generate.html       # Or "create.html" / "new.html" — whichever verb fits
    partials/
      detail_body.html  # The polling target
```

Run `python manage.py startapp <name>` to get the stubs, then overwrite each file with the shape below.

### 3.2 Step-by-step

**1. Create the app skeleton.**

```bash
cd webapp
python manage.py startapp <name>
```

Delete `models.py`'s default `from django.db import models` boilerplate, and delete `tests.py`'s unused `TestCase` stub before replacing them.

**2. Define the model inheriting `StatusTrackedModel`.**

Every row that Claude fills in asynchronously must extend `core.models.StatusTrackedModel`. That base gives you `status` / `started_at` / `completed_at` / `error_message` plus the `is_terminal` property, which the polling fragment uses to stop refreshing.

Include a nullable `user` FK from day one, even though auth is not yet wired — per `MAINTAINABILITY.md` §10, every new model has this FK ready.

```python
# <name>/models.py
from django.db import models

from core.models import StatusTrackedModel


class VPSync(StatusTrackedModel):
    """A weekly 1:1 with the VP. Captures agenda, discussion, action items."""

    date = models.DateField()
    raw_transcript = models.TextField(blank=True)
    discussion_notes = models.TextField(blank=True)

    # Claude-populated fields
    topics = models.JSONField(default=list, blank=True)
    action_items_payload = models.JSONField(default=list, blank=True)
    summary_markdown = models.TextField(blank=True)

    user = models.ForeignKey(
        "auth.User", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="vp_syncs",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "-created_at"]
```

**3. Add a Claude method to `core/claude_client.py`.**

Write a `_get_<thing>_prompt()` helper that embeds `_build_team_standards()` so the prompt stays grounded in whatever is currently in `TeamConfig`. Then add a method on `ClaudeClient`:

```python
def analyze_vp_sync(self, context: dict) -> dict:
    """Summarise a VP 1:1 transcript. Uses Sonnet."""
    user_message = (
        "Here is the VP 1:1 context (date, transcript, prior topics):\n\n"
        + json.dumps(context, indent=2, default=str)
    )
    response = self._call(
        _get_vp_sync_prompt(), user_message, self.sonnet_model,
        feature="vp_sync_summary",
    )
    return self._parse_json_response(
        response,
        required_keys=["topics", "action_items", "summary_markdown"],
    )
```

Three rules:
- Use `self.sonnet_model` for extraction and drafting; `self.opus_model` for analysis and review.
- Pass `feature="<descriptive_id>"` so `APIUsageLog` can attribute spend on the Usage dashboard.
- Use `_parse_json_response(required_keys=[...])` so missing keys surface as a clean `ValueError` instead of a downstream `KeyError`.

**4. Write the service layer.**

`services.py` is a place for pure(-ish) functions that the view and task can both call. Three conventional helpers:

```python
# <name>/services.py
from .models import VPSync

def create_pending_vp_sync(*, sync_date, raw_transcript="",
                           discussion_notes="", user=None) -> VPSync:
    return VPSync.objects.create(
        date=sync_date,
        raw_transcript=raw_transcript or "",
        discussion_notes=discussion_notes or "",
        user=user,
        status=VPSync.STATUS_PENDING,
    )


def build_vp_sync_context(sync: VPSync) -> dict:
    transcript_or_notes = (sync.raw_transcript or sync.discussion_notes or "").strip()
    return {
        "date": sync.date.isoformat(),
        "transcript_or_notes": transcript_or_notes,
    }


def persist_vp_sync_analysis(sync: VPSync, result: dict | None) -> VPSync:
    result = result or {}
    sync.topics = list(result.get("topics") or [])
    sync.action_items_payload = list(result.get("action_items") or [])
    sync.summary_markdown = (result.get("summary_markdown") or "").strip()
    sync.save(update_fields=[
        "topics", "action_items_payload", "summary_markdown", "updated_at",
    ])
    return sync
```

Keeping these in `services.py` (not `views.py` and not `tasks.py`) means tests exercise the shape conversion without ever calling Claude.

**5. Write the task body.**

The task is sync, takes JSON-serializable args only (never a model instance, never a `date` object), loads the row, and wraps the body in `track_status`:

```python
# <name>/tasks.py
from django.tasks import task

from core.task_utils import track_status


@task()
def analyze_vp_sync_task(sync_id: int) -> int:
    # Function-local imports avoid pulling ORM / SDK dependencies at
    # task auto-discovery time.
    from core.claude_client import get_claude_client
    from .models import VPSync
    from .services import build_vp_sync_context, persist_vp_sync_analysis

    sync = VPSync.objects.get(pk=sync_id)
    with track_status(sync):
        context = build_vp_sync_context(sync)
        claude = get_claude_client()
        result = claude.analyze_vp_sync(context)
        persist_vp_sync_analysis(sync, result)
    return sync.pk
```

If the task needs async Jira access, wrap **exactly one** `core.task_utils.run_async(coro)` call around the Jira work. Never call `asyncio.run()` directly — `run_async` is our single chokepoint for the async boundary.

**6. Write the views.**

Three URL patterns at minimum: list, generate (GET = form, POST = create pending + enqueue), and detail. The detail view is paired with a fragment view that the template polls until the row is terminal.

```python
# <name>/views.py
from datetime import date
from django.conf import settings
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from .models import VPSync
from .services import create_pending_vp_sync
from .tasks import analyze_vp_sync_task


def vp_sync_list(request):
    syncs = VPSync.objects.all()[:50]
    return render(request, "vp_syncs/list.html", {"syncs": syncs})


def vp_sync_generate(request):
    if request.method == "POST":
        if not settings.ANTHROPIC_API_KEY:
            messages.warning(
                request,
                "Pace needs his API collar — set ANTHROPIC_API_KEY in webapp/.env",
            )
            return redirect("vp_syncs:generate")

        sync = create_pending_vp_sync(
            sync_date=date.today(),
            raw_transcript=request.POST.get("raw_transcript", "").strip(),
            discussion_notes=request.POST.get("discussion_notes", "").strip(),
        )
        analyze_vp_sync_task.enqueue(sync_id=sync.pk)
        return redirect("vp_syncs:detail", pk=sync.pk)

    return render(request, "vp_syncs/generate.html", {})


def vp_sync_detail(request, pk):
    sync = get_object_or_404(VPSync, pk=pk)
    return render(request, "vp_syncs/detail.html", {"sync": sync})


def vp_sync_detail_fragment(request, pk):
    sync = get_object_or_404(VPSync, pk=pk)
    return render(request, "vp_syncs/partials/detail_body.html", {"sync": sync})
```

For inline HTMX responses (apply-fix, add-comment, transition-status), funnel through `core.responses.inline_success/inline_error/inline_warning`. Do not write raw HTML with colors in Python — the helpers emit design-token classes. `QA.md` P0-01 and P0-02 are direct consequences of not following this rule.

**7. Write the templates.**

Templates use the design-system utilities from `static/css/pace.css`: `.panel`, `.panel-header`, `.panel-eyebrow`, `.pill`, `.pill-done`, `.btn`, `.btn-primary`, `.hero-numeral-md`, `.text-heading`, `.text-body`, `.text-muted`, `.text-faint`. Do not add light-mode Tailwind classes (`text-gray-*`, `bg-white`, `shadow-card`) — `QA.md` documents the regressions they cause. For small Pace mascots placed inside flex rows, always pass `static=1` (see QA P2-06).

Page titles are sentence case — "Run a retrospective", not "Run A Retrospective".

The polling contract for `detail_body.html` is simple and non-negotiable:

```django
{% if sync.is_terminal %}
<div id="vp-sync-body" class="space-y-6">
  {% if sync.status == "failed" %}
    {# Failure card with error_message #}
  {% else %}
    {# Success content #}
  {% endif %}
</div>
{% else %}
<div id="vp-sync-body"
     hx-get="{% url 'vp_syncs:detail_fragment' pk=sync.pk %}"
     hx-trigger="load delay:1.5s, every 2s"
     hx-swap="outerHTML">
  <div class="panel p-12">
    {% include "partials/pace_fetching.html" with text="Pace is reviewing the 1:1..." %}
  </div>
</div>
{% endif %}
```

Tests assert this contract directly — the `id` must be stable, `hx-trigger` must appear while non-terminal, and must be absent once the row is terminal (see section 5).

**8. Write tests.**

Minimum coverage for a new ritual is six classes (see `retros/tests.py` for the full version):

- `TestXxxListView` — empty state + populated list
- `TestXxxGenerateView` — form renders, POST creates pending row + enqueues, API-key-missing warns, empty-input warns
- `TestXxxDetailView` — processed row renders content
- `TestXxxDetailFragment` — contract tests: pending has `hx-trigger`, processed does not, failed shows `error_message`
- `TestAnalyzeXxxTask` — runs under `ImmediateBackend` with a stub Claude client and asserts DB shape after
- `TestXxxServicesPure` — pure service functions (tolerates missing keys, normalises input)

Use `@override_settings(TASKS={"default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"}})` when you want to assert enqueue-only behaviour without running the task.

**9. Wire globally.**

Three files, in this order:

- `config/settings/base.py` — add `"<name>"` to `INSTALLED_APPS`, grouped with the other project apps.
- `config/urls.py` — add `path("<name>/", include("<name>.urls"))`.
- `templates/base.html` — add a sidebar link under `<p class="nav-section">Rituals</p>`, matching the existing shape (SVG icon + `nav-item` class + `is-active` conditional keyed on the `app` context variable).

**10. Migrate.**

```bash
python manage.py makemigrations <name>
python manage.py migrate
```

### 3.3 Useful patterns to copy

- **Fragment contract tests** — `meetings/tests.py::TestMeetingDetailFragment` and `retros/tests.py::TestRetroDetailFragment`. Pattern: one test asserts `hx-trigger` appears for pending, another asserts it is absent for processed, a third asserts the `error_message` for failed.
- **Progressive-load shell** — `reviews/templates/reviews/detail.html` plus `reviews/templates/reviews/partials/detail_body.html`. The shell owns the page chrome; the fragment owns the body. `templates/partials/lazy_load.html` is the reusable primitive when the split is simpler than the polling case.
- **Inline fix forms with HTMX swap** — `stories/templates/stories/partials/audit_results.html`. Each row's "Apply fix" button swaps the row contents with the success/error span from `core.responses`.
- **HX-Trigger toast notifications** — any view that needs to flash a non-redirect message returns an empty body with header `HX-Trigger: {"showToast": {"message": "...", "type": "success"}}`. `templates/base.html`'s `showToast` handler consumes the event.
- **`find_in_flight()` dedup** — if the ritual has a "re-run" button, guard against rapid clicks by checking `find_in_flight(VPSync.objects.filter(date=d))` before creating another pending row.

## 4. Integration cookbook

The canonical outbound integration is `jira_integration/`. Copy from `jira_integration` when you need read/write access to an external API; follow the same cookbook below (swap the credential envelope and add a webhook handler) if you primarily receive events.

### 4.1 Files to create

```
<name>_integration/
  __init__.py
  admin.py
  apps.py               # verbose_name = "<Name> integration"
  client.py             # Thin async HTTP wrapper around the external API
  models.py             # <Name>Config singleton + optional event log / cache
  services.py           # Orchestration — verifies signatures, applies events
  tasks.py              # Polling or drift-detection tasks, if any
  tests.py
  urls.py
  views.py              # Settings page + save_config + webhook_receiver
  webhook.py            # Webhook handler helpers (HMAC verify, parse, dispatch)
  migrations/
    __init__.py
  templates/<name>_integration/
    settings.html
    recent_events.html
    partials/
      connection_card.html
      event_row.html
```

### 4.2 Step-by-step

**1. Create the client.**

Use `httpx.AsyncClient` to match `JiraClient`'s shape. Store credentials in a `<Name>Config` singleton (same pattern as `TeamConfig`) or in environment variables read from `config/settings/base.py`. Raise a domain-specific `<Name>NotConfiguredError` when credentials are missing so existing `except` paths on `ClaudeNotConfiguredError` do not accidentally catch them.

```python
# <name>_integration/client.py
import httpx
from django.conf import settings


class GithubNotConfiguredError(Exception):
    """Raised when the GitHub integration is not configured."""


class GithubClient:
    def __init__(self):
        token = settings.GITHUB_TOKEN
        if not token:
            raise GithubNotConfiguredError(
                "Pace can't reach GitHub — set GITHUB_TOKEN in webapp/.env"
            )
        self._client = httpx.AsyncClient(
            base_url="https://api.github.com",
            headers={"Authorization": f"Bearer {token}"},
        )

    async def get_pr(self, owner: str, repo: str, number: int) -> dict:
        resp = await self._client.get(f"/repos/{owner}/{repo}/pulls/{number}")
        resp.raise_for_status()
        return resp.json()
```

**2. Implement the webhook handler (if the system supports webhooks).**

Webhook receivers are `@csrf_exempt` POST endpoints that verify the signature before trusting the body. HMAC-SHA256 is the common shape; the secret comes from the `<Name>Config` row so it can be rotated without a deploy.

```python
# <name>_integration/webhook.py
import hmac
import hashlib
import json

from django.http import HttpResponse, HttpResponseBadRequest
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST


def _verify_signature(body: bytes, signature: str, secret: str) -> bool:
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature or "")


@csrf_exempt
@require_POST
def github_webhook(request):
    from .models import GithubConfig, GithubEvent

    config = GithubConfig.get()
    if not _verify_signature(
        request.body,
        request.headers.get("X-Hub-Signature-256", ""),
        config.webhook_secret,
    ):
        return HttpResponse(status=401)

    event_type = request.headers.get("X-GitHub-Event", "")
    payload = json.loads(request.body)

    GithubEvent.objects.create(event_type=event_type, payload=payload)
    # Dispatch to services.apply_github_event(event_type, payload) here.
    return HttpResponse(status=200)
```

Tests must cover: signature-mismatch returns 401, valid-signature-with-irrelevant-event returns 200 with no side effects, valid-signature-with-relevant-event creates the expected row + triggers the expected transition.

**3. Implement the settings page.**

The settings page is an authenticated admin surface under the global `dashboard:settings` hierarchy. Three responsibilities:

- Render the current connection state (configured, last tested, last event received).
- Let the user save credentials (secret input masked on display — render only `••••` once saved; a "reveal" button can fetch the plaintext via a guarded endpoint if needed).
- Surface a "test connection" button that hits a simple read endpoint (`/user` for GitHub, `/rest/api/3/myself` for Jira) and returns a short success / failure span via `core.responses`.

**4. Wire views.**

```python
# <name>_integration/views.py
from django.http import HttpResponse
from django.shortcuts import redirect, render

from core.responses import inline_error, inline_success
from .client import GithubClient, GithubNotConfiguredError
from .models import GithubConfig
from .webhook import github_webhook


def settings_page(request):
    config = GithubConfig.get()
    return render(request, "github_integration/settings.html", {"config": config})


def save_config(request):
    if request.method != "POST":
        return HttpResponse(status=405)
    config = GithubConfig.get()
    config.owner = request.POST.get("owner", "").strip()
    config.repo = request.POST.get("repo", "").strip()
    secret = request.POST.get("webhook_secret", "").strip()
    if secret:
        config.webhook_secret = secret
    config.save()
    GithubConfig.clear_cache()
    return redirect("github_integration:settings")


def test_connection(request):
    try:
        from core.task_utils import run_async
        client = GithubClient()
        user = run_async(client.get_authenticated_user())
        return inline_success(f"Connected as {user.get('login')}")
    except GithubNotConfiguredError as exc:
        return inline_error(str(exc), status=200)
    except Exception as exc:
        return inline_error(f"Connection failed: {exc}", status=200)
```

**5. Tests.**

Five test classes, in order of priority:

- HMAC signature verification — valid, invalid, missing header.
- Happy-path event handling — a relevant event creates the expected row / triggers the expected transition.
- Non-matching event — returns 200 but no rows created, no side effects.
- `<Name>NotConfiguredError` — raised when credentials are missing, surfaces to the UI as a "Pace can't reach …" message.
- Mock HTTP roundtrip — use `httpx.MockTransport` to assert outbound requests include the expected headers and method.

**6. Wire globally.**

- `config/settings/base.py` — add `"<name>_integration"` to `INSTALLED_APPS`; add `<NAME>_TOKEN`, `<NAME>_WEBHOOK_SECRET`, etc. via `os.getenv(...)`.
- `config/urls.py` — add `path("<name>/", include("<name>_integration.urls"))`.
- `dashboard/templates/dashboard/settings.html` — add a card linking to the integration's settings page with a connection-status pill.

Integrations do not live under the `Rituals` sidebar section.

## 5. Cross-cutting contracts

Rules that every new app — ritual or integration — is expected to honour. These are not style preferences; they are the load-bearing invariants that the rest of the app relies on.

- **Every `StatusTrackedModel` subclass** gets a nullable `user = ForeignKey("auth.User", null=True, blank=True, on_delete=models.SET_NULL)` from day one. No migrations to retrofit later. This is documented in `MAINTAINABILITY.md` §10.

- **Every new AI method on `ClaudeClient`**:
  - Includes `_build_team_standards()` in the system prompt so team config is always in scope.
  - Uses `self.sonnet_model` (extraction/drafting) or `self.opus_model` (analysis/review) — never a hardcoded string. Both are read from `settings.CLAUDE_SONNET_MODEL` / `settings.CLAUDE_OPUS_MODEL` with `os.getenv()` overrides.
  - Passes `feature="<descriptive>"` to `self._call()` so `APIUsageLog` attributes spend correctly.
  - Returns JSON that is validated by `_parse_json_response(required_keys=[...])` — never `json.loads()` directly.

- **Every HTMX fragment endpoint** returns a root `<div>` whose `id` matches the target the shell is polling. While non-terminal the fragment includes `hx-trigger` for polling; once terminal, no `hx-trigger` — polling stops naturally. Tests assert this contract directly (see `retros/tests.py::TestRetroDetailFragment`).

- **Every inline HTMX response** funnels through `core.responses.inline_success` / `inline_error` / `inline_warning`. Do not write raw HTML with colors in a view — `QA.md` P0-01 and P0-02 exist precisely because we drifted off this rule.

- **Every task body**:
  - Takes JSON-serializable args only (primitives, IDs — never model instances, never `date` objects). Parse inside the body.
  - Wraps its work in `with track_status(row):` so status, timestamps, and `error_message` all move together.
  - Uses at most one `core.task_utils.run_async(...)` call if async Jira / HTTP access is needed. Never bare `asyncio.run()`.

- **Every view that triggers a mutating Jira call** must set `set_force_refresh(True)` before the call and reset it after, so the cache busts on write. See `jira_integration/views.py` for the pattern.

- **Every test suite** includes: list empty state + populated, generate/create happy path, API-key-missing warning path, detail render, fragment contract, task under `ImmediateBackend` with a stubbed Claude client, and at least one pure-service test. Smoke tests that only assert `status_code == 200` are not acceptable per `MAINTAINABILITY.md` §1.

- **Every template**:
  - Uses design-system utilities (`.panel`, `.pill`, `.btn`, `.hero-numeral-md`, `.panel-eyebrow`) — no raw light-mode Tailwind.
  - Uses sentence-case page titles.
  - Passes `static=1` on Pace mascots smaller than 32px sitting inside flex rows (QA P2-06).
  - Uses `text-muted` / `text-faint` / `text-body` / `text-heading` tokens, not `text-gray-*`.

## 6. Optional scaffolding

The `core/management/commands/startritual.py` command automates steps 1 and 2 of the ritual cookbook — it copies `retros/` as a template, runs a safe search-replace over file names and identifier variants (`Retro` → your model, `retros` → your app, `retro` → your singular, `analyze_retro_task` → your verb + noun), and prints the next manual steps (wiring into `INSTALLED_APPS`, adding the Claude method, adding the sidebar link, running migrations). It does not generate the Claude prompt, the domain fields on your model, or the templates' body — those are domain-specific and writing them is the point of the exercise.

Usage:

```bash
python manage.py startritual --name vp_syncs --model VPSync --verb analyze --noun sync
```

Arguments:
- `--name` — new app name (plural snake_case), e.g. `vp_syncs`
- `--model` — model class name (PascalCase), e.g. `VPSync`
- `--verb` — verb for the Claude-facing task (default `analyze`)
- `--noun` — singular noun used in identifiers (defaults to `--name` minus trailing `s`; pass explicitly for irregular plurals like `stories`)
- `--force` — overwrite an existing target directory

The command skips `__pycache__` and pre-existing migrations from the template, so the new app starts with a clean migrations directory. Run `python manage.py makemigrations <name>` to generate `0001_initial.py` against your domain fields.

Ship a ritual in under an hour of focused work. The scaffolding is strictly a labour-saver — not following the cookbook is still considered a bug.

## 7. Integration extension points (future)

The surface area for future integration work, none of which is built yet:

- **MCP server.** PaceAI could expose its tools (action items, meetings, story audit, weekly review) as MCP tools so a Claude Code session can call them directly. This would make `tpm-jira-manager` and the `meeting-notes` skill talk to Pace instead of Jira directly. Not yet started; the natural home is a new `mcp_integration/` app exposing Django URLs that speak the MCP protocol.

- **REST API.** Everything today is HTMX-driven, which is sufficient for a solo operator but not for scripts, external tools, or a mobile client. The path when it becomes necessary: add Django Rest Framework, put serializers next to each app's `models.py`, expose read endpoints first, writes second. Do not build this until a real consumer exists (per `MAINTAINABILITY.md`: out-of-scope unless justified).

- **Webhook outbound.** Today integrations are inbound-only — Pace accepts webhooks from GitHub / Jira but does not push events outward. A "webhook on event" feature (fire an HTTP POST when a `WeeklyReview` completes, when an action item transitions, when a budget threshold is hit) would fit naturally as a `core/webhooks.py` module with a signal subscription plus a small `WebhookSubscription` model for destinations + retry state.

- **Second LLM backend.** `ClaudeClient` is the single choke point. If we ever need a fallback (OpenAI, local model), keep the public surface identical and introduce a `_call()` implementation behind a feature flag on `TeamConfig`. Do not fork callers.

## 8. Anti-patterns

Specific things that caused regressions and should not be repeated. Each one cites the ticket that documents it.

- **Do not emit raw HTML with light-mode classes** from a view (`text-red-600`, `bg-green-50`, `shadow-card`). The helpers in `core.responses` exist to keep colors consistent with the dark theme. See `QA.md` P0-01 and P0-02 — fifteen-plus call sites had drifted before the sweep.

- **Do not skip `track_status()` on an async task.** If the task body raises, there is no other path for `error_message` to land on the row. Silent failures that leave a row stuck in `processing` forever are the single most common bug class we have shipped.

- **Do not hardcode a Claude model name** in a new method. Always reach for `claude.sonnet_model` / `claude.opus_model`. If the environment variable changes, every call site should pick it up without a code edit.

- **Do not add `.annotate()` without a trailing `.order_by()`.** Django drops the Meta ordering on annotated querysets and silently emits `UnorderedObjectListWarning`. See `QA.md` P1-05 for two regressions in `meetings/views.py` and `standups/views.py`.

- **Do not bypass `_parse_json_response(required_keys=...)`.** Silent prompt drift — where Claude starts returning a differently-shaped dict — lands as a `KeyError` in template rendering, often weeks later, hard to diagnose. Shape validation at the boundary catches the drift on the first call.

- **Do not call `asyncio.run()` directly from a task body.** Use `core.task_utils.run_async(...)`. The indirection lets us migrate the async boundary in one place when the time comes (per `MAINTAINABILITY.md` §2).

- **Do not hardcode a custom-field ID** for Jira (`customfield_11905`). Always read from `settings.JIRA_*_FIELD_ID`. This is a common foot-gun because Jira custom fields vary by instance. See `MAINTAINABILITY.md` §6 for the planned `FieldMap` refactor.

- **Do not create a new model without a `user` FK.** Even when auth is not yet wired, this keeps the migration path to multi-user painless. Documented per model in `retros/models.py`, `meetings/models.py`, `standups/models.py`, etc.

- **Do not call `TeamConfig.get()` followed by mutation without `TeamConfig.clear_cache()`.** The singleton is memoised for async safety; stale reads after a save will show old config indefinitely until the process restarts.

- **Do not use raw `git` / light-mode Tailwind classes in templates.** Always prefer the design-system utilities. `QA.md` catalogues five P0 visual regressions caused by this drift alone.

## 9. Quick reference checklists

### Ritual module checklist

When you ship a new ritual module, every item below should be true:

| Area | Item |
|---|---|
| Model | Extends `StatusTrackedModel` |
| Model | Has a nullable `user = ForeignKey("auth.User", ..., on_delete=models.SET_NULL)` |
| Model | `Meta.ordering` set |
| Claude | New `_get_<thing>_prompt()` helper embeds `_build_team_standards()` |
| Claude | Method on `ClaudeClient` uses `sonnet_model` or `opus_model` (never hardcoded) |
| Claude | Method passes `feature="<descriptive>"` for cost attribution |
| Claude | Method uses `_parse_json_response(required_keys=[...])` |
| Service | `create_pending_<name>`, `build_<name>_context`, `persist_<name>_analysis` exist as pure functions |
| Task | Takes JSON-serializable args only |
| Task | Body wrapped in `with track_status(row):` |
| Task | At most one `run_async()` call (if any) |
| View | Shell view renders in <100ms (no Claude / no Jira) |
| View | Fragment view returns a div with the id the shell targets |
| View | Inline HTMX responses use `core.responses.inline_success/error/warning` |
| Template | Uses `.panel`, `.pill`, `.btn`, sentence-case titles |
| Template | Pace mascots under 32px in flex rows pass `static=1` |
| Template | Fragment has `hx-trigger` while non-terminal, absent when terminal |
| Tests | List, generate, detail, fragment contract (pending + terminal + failed) |
| Tests | Task under `ImmediateBackend` with stub Claude, asserting DB shape |
| Tests | At least one pure-service test (no DB, no Claude) |
| Wiring | Added to `INSTALLED_APPS` in `config/settings/base.py` |
| Wiring | URL included in `config/urls.py` |
| Wiring | Sidebar link added under `Rituals` in `templates/base.html` |
| Wiring | Migration created and applied |

### Integration checklist

When you ship a new integration, every item below should be true:

| Area | Item |
|---|---|
| Client | Uses `httpx.AsyncClient` for outbound API calls |
| Client | Raises `<Name>NotConfiguredError` when credentials missing |
| Client | Reads credentials from `<Name>Config` singleton or `settings.<NAME>_*` |
| Webhook | `@csrf_exempt` + `@require_POST` decorators |
| Webhook | HMAC (or equivalent) signature verification with `hmac.compare_digest` |
| Webhook | Unknown event types return 200 with no side effects |
| Webhook | Invalid signatures return 401 |
| Webhook | Event body persisted to `<Name>Event` table before downstream dispatch |
| Settings | Connection status card showing configured, last tested, last event |
| Settings | Secret inputs masked on display |
| Settings | "Test connection" button returns inline success/error span via `core.responses` |
| Tests | Signature verification — valid, invalid, missing header |
| Tests | Happy-path event — creates row, triggers expected transition |
| Tests | Non-matching event — returns 200, no side effects |
| Tests | `<Name>NotConfiguredError` surfaces as a Pace-voiced warning |
| Tests | Mock HTTP roundtrip (e.g. `httpx.MockTransport`) asserts outbound request shape |
| Wiring | Added to `INSTALLED_APPS` in `config/settings/base.py` |
| Wiring | URL included in `config/urls.py` |
| Wiring | Env vars documented in `.env.example` |
| Wiring | Settings card linked from `dashboard/settings.html` |

---

For the "why" behind any rule above, the canonical sources are:

- **`CLAUDE.md`** — architecture, task pattern, progressive loading, cache model, template filters.
- **`MAINTAINABILITY.md`** — themes 1–12, why each rule exists, 90-day sequence.
- **`QA.md`** — the specific visual / behavioural regressions that drove the anti-patterns in section 8.
