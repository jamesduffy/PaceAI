# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

**PaceAI** — a Django web app that is a personal TPM assistant. The assistant is branded "Pace" (a beagle). User-facing copy (success messages, error messages, empty states) references "Pace", not "Claude" — preserve this voice when editing views and templates.

The sibling repo `../tpm-agent/` is a Claude Code agent configuration hub with its own `CLAUDE.md` covering team standards (sprint cadence, story point scale, work hierarchy, KTLO cap, required fields). Read that file for the team process rules that `ClaudeClient` system prompts reference via `_build_team_standards()`. `REPO_ROOT` in `config/settings/base.py` defaults to that path and can be overridden via the `TPM_AGENT_ROOT` env var.

## Commands

All commands are run from the repo root (`PaceAI/`). Use the Makefile — it wraps `.venv/bin/python manage.py`.

| Task | Command |
|------|---------|
| First-time setup | `make setup` (venv + deps + migrate + createcachetable) |
| Dev server | `make run` → http://localhost:8000 |
| Migrations | `make migrate` (runs both makemigrations and migrate) |
| Tests (all) | `make test` |
| Single test | `.venv/bin/python manage.py test meetings.tests.TestActionItemIsOverdue.test_open_item_past_due_is_overdue` |
| Django shell | `make shell` |
| System checks | `make check` |
| Docker dev stack | `make docker-build && make docker-up && make docker-migrate` |
| Reset local DB | `make clean` then `make setup` |

## Settings architecture

`config/settings/` is a package with three modules:
- `base.py` — shared config, env var loading via `python-dotenv`, `REPO_ROOT` defaulting to `../tpm-agent/` (for SKILL.md / planning docs), overridable via `TPM_AGENT_ROOT`
- `development.py` — SQLite at `db.sqlite3`, DEBUG=True
- `production.py` — PostgreSQL (supports `DATABASE_URL` or `DB_*` env vars), HSTS/secure cookies

`manage.py` defaults to `config.settings.development`. `wsgi.py` and the Dockerfile use `config.settings.production`. There is also a compat shim `config/settings.py` that re-exports development settings so old imports keep working.

When adding a new setting, put the `os.getenv(...)` read in `base.py` — don't scatter env access across views.

## Background tasks (`django.tasks`)

Long-running LLM/Jira work runs through Django 6.0's built-in `django.tasks` framework. `TASKS` setting in `base.py` selects the backend; default is `ImmediateBackend` (runs inline in the enqueuing process). Flip the `DJANGO_TASKS_BACKEND` env var to a real backend (e.g. `django.tasks.backends.database.DatabaseBackend` with workers) without touching any call site.

Per-app `tasks.py` modules are auto-discovered. Each task:

1. Takes JSON-serializable args only (primitives, ids — never model instances or `date` objects). Parse inside the body.
2. Loads the row by id and wraps the body in `core.task_utils.track_status(row)` — sets `status=processing/processed/failed` with timestamps, records `error_message` on exceptions, re-raises.
3. If the body needs async Jira access, wraps **exactly one** `core.task_utils.run_async(...)` call internally. Task functions stay sync so the ORM is usable. Never call `asyncio.run()` directly — `run_async` is the single indirection point that lets us migrate the async boundary later in one place.

Rows that tasks populate inherit `core.models.StatusTrackedModel` (abstract) which gives them `status`/`started_at`/`completed_at`/`error_message` and an `is_terminal` property. `Meeting`, `Standup`, `WeeklyReview`, `AIReview`, and `StoryAudit` all use it. Views create the stub in `pending` state, enqueue the task, and redirect to a detail page that polls until terminal.

**Important:** `ImmediateBackend`'s `enqueue()` does NOT re-raise on task failure — it returns a `TaskResult` with `status=FAILED` and the error is captured on the model row via `track_status`. Views don't need a try/except around `enqueue()`.

## Scheduled jobs

The `reviews/management/commands/run_weekly_review.py` management command creates + enqueues a `WeeklyReview` (and, by default, an `ExecSummary`) for the last N days:

```
python manage.py run_weekly_review           # last 7 days, both artifacts
python manage.py run_weekly_review --days 14 # custom window
python manage.py run_weekly_review --no-exec # skip the exec summary
```

The command is stateless — run it on any schedule you want. In Docker, the easiest option is a host-level cron that `docker compose exec webapp python manage.py run_weekly_review`. In a managed environment, wire it to whatever cron equivalent ships there.

## Progressive-loading pattern

Slow Jira-read pages split into shell + HTMX fragment:

- **Shell view** renders only ORM-derived content — target is <100ms to first byte.
- **Fragment view** does the `asyncio.run(jira.*)` work and returns a partial that replaces a target `<div>` in the shell.

`templates/partials/lazy_load.html` is the reusable primitive: it takes a `url` (and optional `poll="Ns"` for polling patterns) and embeds a `hx-trigger="load"` div with `pace_fetching.html` as the loader and a `<noscript>` fallback link. Polling stops naturally when a fragment response returns markup without `hx-trigger`.

The `{% propagate_refresh url='...' %}` template tag (in `core.templatetags.tpm_tags`) forwards `?refresh=1` from the shell URL to the fragment URL so the threadlocal `set_force_refresh()` still works when only the fragment hits Jira.

Pages already split: `dashboard:index` (sprint panel), `jira_integration:sprint_board`, `epic_list`, `team_workload`. The polling-with-status pattern is used for: `meetings.Meeting` detail (`meetings:detail_by_id` + `detail_fragment`), `standups.Standup` detail, `reviews.WeeklyReview` detail, `stories.StoryAudit` detail (at `/stories/audit/<pk>/`), `jira_integration.AIReview` via the `ai_review_wrapper.html` partial.

When a task fails, the fragment renders a "failed" card with the error message and (where relevant) a retry button.

## Core integration clients (`core/`)

Both are the heart of the app. Understand them before touching anything that calls Claude or Jira.

### `ClaudeClient` (`core/claude_client.py`)

- Wraps the Anthropic SDK. Two model tiers: **Sonnet** for extraction/drafting (transcripts, AC, story drafts), **Opus** for analysis/review (weekly review, insights, capacity).
- Every system prompt uses `cache_control: {"type": "ephemeral"}` — keep system prompts stable to hit the cache.
- Prompts that reference team standards call `_build_team_standards()`, which reads the `TeamConfig` singleton. Hardcoding standards in a prompt defeats the config system.
- Every call logs a row to `APIUsageLog` for the Usage dashboard — preserve this if you add a new method.
- JSON responses: use `_parse_json_response()` — it strips markdown code fences that Claude sometimes adds despite instructions.
- `ClaudeNotConfiguredError` must surface to users as a "Pace" message pointing them at `webapp/.env`.

### `JiraClient` (`core/jira_client.py`)

- **Async** (`httpx.AsyncClient`). Views call it via `asyncio.run(...)`. The Django cache is sync-only, so cache access is wrapped with `sync_to_async`.
- Timestamp-aware caching (`_ts_cache_get`/`_ts_cache_set`) stores `(data, fetched_at)` tuples so templates can show a "last fetched" badge via `jira.last_fetched`. Regular `_cache_get`/`_cache_set` is used for endpoints where freshness doesn't need to be visible.
- `set_force_refresh(True)` is a threadlocal flag — views set it when `?refresh=1` is in the query string, then unset it at the end. Mutating calls (`update_issue`, `add_comment`, `transition_issue`) bust the relevant cache keys.
- The Jira REST API v3 does not include the sprint field on issues, so `get_issue_full` hits the Agile API and merges it in.
- `extract_issue_data()` returns a flat dict used by templates — service field, story points, and epic link each try multiple custom field IDs (the ID varies by Jira instance; override via env vars `JIRA_SERVICE_FIELD_ID`, `JIRA_STORY_POINTS_FIELD_ID`, `JIRA_AC_FIELD_ID`).
- `_extract_text_from_adf()` recursively flattens Atlassian Document Format to plain text; reuse it rather than walking ADF yourself.
- Search uses the newer `/rest/api/3/search/jql` endpoint with `nextPageToken` pagination (see `search_jql_all`).

## TeamConfig singleton

`TeamConfig` (`core/models.py`) holds per-team settings (workflow statuses, allowed service values, point scale, KTLO cap, story type names). It is a singleton at `pk=1`.

`TeamConfig.get()` caches the instance in a class-level `_cached` attribute **because the ORM can't be called from async contexts** — the Jira client and async views need to read config without hitting the DB. After saving changes (e.g. the Settings form), call `TeamConfig.clear_cache()` or config reads will be stale.

## App layout

Each Django app follows the same shape: `models.py`, `views.py`, `services.py` (business logic that calls Claude/Jira), `urls.py`, `templates/<app>/`. Tests live in `tests.py`, or `test_<topic>.py` for `core/`.

| App | Purpose |
|-----|---------|
| `core` | `ClaudeClient`, `JiraClient`, `TeamConfig`, `APIUsageLog`, `UserPreferences`, `tpm_tags` template tags (`render_markdown`, `timeago`) |
| `dashboard` | Home page, Settings (integration health checks + team config form), Usage dashboard |
| `meetings` | `Meeting` + `ActionItem` models. Transcript upload → Claude → structured notes + action items. `Meeting.kind` is a lightweight tag (`general` / `oneonone`) so any meeting can be marked as a 1:1 without a separate app. `reprocess_meeting` re-runs Claude with the prior notes as context. |
| `standups` | `Standup` + `StandupUpdate` models. Extracts per-person updates and proposed Jira comments. |
| `reviews` | `WeeklyReview` model. Aggregates overdue/open/completed action items and asks Opus for recommendations. |
| `stories` | Story quality audit, create-story flow, backlog review. No local models — reads and writes Jira directly. |
| `jira_integration` | `JiraIssueCache`, `AIReview`, `TeamMember`. Epic tracker, sprint board, JQL search, team workload/capacity views. |
| `transcripts` | `TranscriptUpload` model. Handles VTT parsing (Teams exports), classifies subjects as `standup` / `oneonone` / `meeting` by keyword (see `ONEONONE_KEYWORDS` / `STANDUP_KEYWORDS` in `transcripts.services`), then dispatches to `standups.services.process_standup` or `meetings.services.process_transcript` (threading `kind` through). |

Cross-app FKs: `meetings.ActionItem` has nullable FKs to both `Meeting` and `standups.Standup`. `transcripts.TranscriptUpload` has nullable FKs to `meetings.Meeting` and `standups.Standup`.

## Frontend

- **Tailwind via CDN** (config inline in `templates/base.html`), custom `brand` (indigo) / `accent` (amber) / `surface` palettes.
- **HTMX 2.x** with `hx-boost="true"` on `<body>`. When adding a partial-return view, check `HX-Request` AND confirm it is NOT `HX-Boosted` — boosted nav sends the same header but expects a full page. See `meetings.views.action_items_list` for the pattern.
- **Toasts**: Django messages are rendered as toasts on page load. HTMX responses trigger toasts via `HX-Trigger: {"showToast": {"message": "...", "type": "success"}}`.
- **Partials** in `templates/partials/` are shared across apps (action item row, pagination, empty state, Pace loader).
- **Mobile sidebar**: `openSidebar()`/`closeSidebar()` in base.html; auto-closes on `htmx:afterSwap`.

## Cache backend

Uses Django's DB cache (`django.core.cache.backends.db.DatabaseCache`, table `django_cache`). The table must be created with `python manage.py createcachetable` (part of `make setup` and `make docker-migrate`). A missing cache table surfaces as an error on the Settings health check page.

Cache keys from the Jira client are MD5-hashed (`_cache_key()`) to stay under the DB backend's key length limit.

## Environment variables

Copy `.env.example` → `.env` and fill in:
- `ANTHROPIC_API_KEY` — required for any Claude-backed feature
- `JIRA_BASE_URL`, `JIRA_USER_EMAIL`, `JIRA_API_TOKEN`, `JIRA_PROJECT_KEY` — required for Jira
- `JIRA_SERVICE_FIELD_ID`, `JIRA_STORY_POINTS_FIELD_ID`, `JIRA_AC_FIELD_ID` — custom field IDs; defaults target a specific Jira instance and usually need to be changed
- `AZURE_TENANT_ID`, `AZURE_CLIENT_ID` — Microsoft Graph for Teams transcript pulling (optional)
- `DJANGO_SECRET_KEY`, `DB_PASSWORD`, `ALLOWED_HOSTS` — production only

`.env` is gitignored. The dev `SECRET_KEY` is hardcoded in `config/settings/development.py` and is fine for local use only.
