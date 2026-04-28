# Maintainability & scalability plan — PaceAI webapp

This is a concrete roadmap for keeping PaceAI healthy as it grows. Written after a dead-code cleanup pass and the feature catalog rollout. The principle throughout: **one obvious way to do each thing** — if a pattern is repeated across three apps, either codify it or consolidate it.

## Current state (what to keep)

Patterns already in place that are working — do not break them:

- **Task pattern.** Every async flow uses `StatusTrackedModel` + `core.task_utils.track_status` + a `<app>/tasks.py` file. Call sites use `Model.enqueue()`. Clean, consistent, backend-swappable via `DJANGO_TASKS_BACKEND`.
- **Shell + HTMX fragment progressive loading.** Each slow page has an instant-rendering shell + a `_fragment` view. `pace_fetching.html`, `lazy_load.html`, and `propagate_refresh` are the shared primitives.
- **Dedup guard.** `find_in_flight()` in `core.task_utils` prevents duplicate task enqueues on rapid clicks.
- **Settings package.** `config/settings/{base,development,production}.py` — env-driven, one source of truth.
- **Template filter style.** `tpm_tags` (render_markdown, timeago, isoformat, findings_have_fix, get_item, propagate_refresh). New filters added here, not scattered.
- **"Pace" voice in user-facing strings.** Kept consistent across templates and error responses.

## Themes of concern

Each theme below has (a) the current weakness, (b) a recommended remedy, and (c) an effort size.

### 1. Test coverage skews toward smoke tests

**Weakness.** Many view tests only assert `status_code == 200`. Service-layer tests mock the SDK well, but template rendering and DB invariants aren't deeply asserted.

**Remedy.**
- Adopt a **coverage budget per app**: ≥80% line coverage, ≥60% branch. Run `coverage run manage.py test && coverage report` as a pre-push check.
- Convert smoke tests to **behavioral assertions**: instead of `status_code == 200`, assert the specific element appears (`assertContains(response, "Sprint health")`).
- Add **integration tests** that run a task end-to-end under `ImmediateBackend` with `MockClaudeClient`, asserting the resulting DB rows — we have these for meetings; extend to all apps.
- Capture **HTMX fragment contracts** explicitly: every fragment endpoint gets one test that asserts the root `<div>` has the expected id and polling-stop behavior (absence of `hx-trigger` in terminal state).

**Effort.** S–M. Incremental — one app at a time.

### 2. Async/sync boundary is manually managed in every task body

**Weakness.** Tasks that need Jira do `asyncio.run(...)` inline, intermixed with sync ORM calls. The pattern is correct but repeated (11 sites).

**Remedy.**
- Add `core.task_utils.run_async(coro)` as the canonical wrapper, so future refactor to true async views/tasks happens in one place.
- Document the rule in `CLAUDE.md`: "tasks are sync; one `run_async()` per task body, then all ORM writes sync."

**Effort.** S.

### 3. Heavy logic in views.py files

**Weakness.** `jira_integration/views.py` is 1200+ lines — epic stats, velocity fetch, AI review orchestration all mixed in with HTTP handling. Same for `standups/views.py`. Testing and refactoring is harder than it should be.

**Remedy.**
- Extract **pure helpers** to `<app>/services.py`: any function that takes dicts/objects and returns dicts/objects (no `request`, no `HttpResponse`) belongs in services. Views become orchestration-only.
- Specifically: `_compute_epic_stats`, `_fetch_velocity_data`, the status-to-columns grouping in `sprint_board_fragment`, the exec-summary context builder — all move to services.
- Target: **every views.py file under 500 lines**.

**Effort.** M. One-app sweep per session.

### 4. JSON schemas from Claude are implicit

**Weakness.** Every call that returns JSON (draft_story, audit recommendations, capacity analysis, exec summary, …) trusts the shape and walks it with `.get("category")`. Breakage on a typo in a prompt surfaces as a template KeyError or a wrong render.

**Remedy.**
- Add lightweight validation at the boundary: `core.claude_client._parse_json_response` takes an optional `schema` kwarg (a `TypedDict` or a dict of required keys). Log+raise if required keys are missing.
- Document the JSON shape expected by each `ClaudeClient` method in its docstring.
- Optional: move the JSON schemas into a `core.schemas` module; unit-test the parser.

**Effort.** S–M.

### 5. Template copy-paste across result screens

**Weakness.** Issue cards, stat-box grids, status badges are open-coded in multiple templates (audit_results, backlog_results, sprint_fragment, team_workload, issue_body, exec_summary_body). Drift is inevitable.

**Remedy.**
- Ship shared partials: `partials/stat_card.html` (label + value + color), `partials/status_badge.html` (status name → class). Replace open-coded usages gradually.
- Audit detail pages (Meeting, Standup, WeeklyReview, ExecSummary, StoryAudit, AIReview) all follow "shell with header + `_body.html` that branches on `is_terminal`" — factor that shell into `partials/pending_detail.html` with a `{% block header %}` and the body partial slot.

**Effort.** M.

### 6. Jira client is one big file with mixed concerns

**Weakness.** `core/jira_client.py` is ~700 lines mixing transport (`_get`/`_post`), caching, ADF parsing, and business-ish extraction (`extract_issue_data`, `_extract_changelog`). Hard to test subsections in isolation; custom-field IDs are half-hardcoded (service field override at `customfield_11905` is a gotcha documented inline only).

**Remedy.**
- Split into:
  - `core/jira/transport.py` — auth + `_get`/`_post`/`_put` + cache plumbing
  - `core/jira/adf.py` — Atlassian Document Format helpers (`_extract_text_from_adf`, `_extract_ac_from_description`, `_extract_ac_from_custom_field`)
  - `core/jira/client.py` — the high-level read/write API
- Move custom-field IDs into a single `FieldMap` named-tuple configured from settings: `FieldMap(story_points=..., ac=..., service=...)`. Remove the inline "use 11905 directly" hack.
- Add unit tests against `transport.py` with httpx's test client; tests for `adf.py` on hand-crafted input.

**Effort.** M–L. Rewards: real isolated testing, easier to sub in a different Jira API (server vs cloud) if needed.

### 7. Performance concerns at the next order of magnitude

**Weakness.** Most queries are fine for a solo-user personal tool. But a few hotspots would hurt at 10× data:

- `meetings:action_items_list` filters all ActionItems and pages client-side after counting. With 1000s of items, the overdue loop is O(n) in Python.
- `team_workload_fragment` pulls **every member's velocity sequentially** inside `_fetch_velocity_data` — N+1 Jira API calls per render.
- Dashboard / Task Health pages load 20 rows from 7 models — no `select_related`.
- No DB indexes beyond what `db_index=True` gives (date fields on Meeting, Standup, WeeklyReview).

**Remedy.**
- Add `django-debug-toolbar` for dev and run a query-count check on every page.
- Wrap `_fetch_velocity_data` in `asyncio.gather` so per-member Jira fetches run concurrently.
- Add composite indexes where filters combine (Meeting: `["status", "-date"]`; ActionItem: `["status", "due_date"]`).
- Add a `SELECT_RELATED` audit: every `.all()[:N]` in a list view should specify the FK graph.

**Effort.** S–M.

### 8. Configuration is scattered at the edges

**Weakness.** `TeamConfig` centralizes most config, but there are a handful of outliers:

- Custom field IDs: some in env (`JIRA_SERVICE_FIELD_ID`), some inlined.
- Model names (`claude-sonnet-4-20250514`) are hardcoded defaults in `base.py` — hard to upgrade without a deploy.
- Task cadences (polling intervals, cache TTLs) are scattered across `core/jira_client.py` and template `hx-trigger` attrs.

**Remedy.**
- Move **all tunables** to `TeamConfig` (cache TTL, polling cadence, max batch sizes, model names) with sane defaults. Expose editable fields in Settings.
- **Document env vars** exhaustively in `.env.example` and link from Settings UI.
- Deprecate inline constants — grep for `customfield_` and replace with `settings.JIRA_FIELD_MAP.<name>`.

**Effort.** S per group, M total.

### 9. Observability is partial

**Weakness.** We have `APIUsageLog` + Task Health page. We don't have:

- A request log / "what did the user do in the last hour" trail.
- Alerting when tasks fail repeatedly.
- Any way to spot a slow page regression over time.

**Remedy.**
- Turn on Django's `LOGGING` config in `base.py` with rotated file output — currently defaults to console, which disappears in production.
- Extend `StatusTrackedModel` with a `duration_seconds` computed property and show P50/P95 on the Task Health page.
- Add an optional Sentry / Rollbar hook gated by env var (no change if unconfigured). Stay budget-friendly — the free tier is enough for a solo tool.
- Consider a weekly "self-audit" email via D4's cron: `python manage.py report_health` → counts failed tasks, top slow pages, API spend delta.

**Effort.** S–M.

### 10. Multi-user readiness

**Weakness.** `UserPreferences.get()` and `TeamConfig.get()` are pk=1 singletons. Adding auth later means retrofitting everything.

**Remedy (minimum viable path when you want to flip this on).**
- Add `user = ForeignKey(User, null=True, blank=True)` to: `UserPreferences`, `APIUsageLog`, and every `StatusTrackedModel` subclass. Null default keeps existing rows valid.
- Add `django-allauth` or the built-in auth with a single "login required" middleware. Map `request.user` to preferences.
- Move `TeamConfig` to per-`Workspace` model if you want multi-team (not multi-user).
- Don't do any of this until you have the second user. Just keep new models FK-ready (already our convention per T8 in the catalog).

**Effort.** M when/if needed. Zero now.

### 11. Dependency hygiene

**Weakness.** No `requirements.lock`. Upgrades are manual.

**Remedy.**
- Adopt `uv` or `pip-tools`: `requirements.in` → compiled `requirements.txt` with pinned transitive versions. Reproducible installs.
- Add a `make upgrade` target that runs `pip-compile --upgrade` and the test suite.
- Set up Dependabot for security patches via GitHub.

**Effort.** S.

### 12. Documentation

**Weakness.** `CLAUDE.md` at the webapp level is good. Each app lacks its own README. A new contributor (or you after six months away) needs to read views+models+templates to understand what an app does.

**Remedy.**
- Add `<app>/README.md` per Django app: 1 paragraph of purpose, link to key views/tasks, link to the team-process concept it supports (e.g. stories/README.md → "Implements Story Quality Audit and Backlog Review per `../CLAUDE.md` § Required Story Fields").
- Keep `CLAUDE.md` at the repo root as the authoritative architecture doc.
- Auto-generate a simple URL map (`python manage.py show_urls > URLS.md`) and commit it. Diff on every PR.

**Effort.** S per app, afternoon total.

---

## 90-day sequence — what to actually do in what order

**Month 1 — foundation for growth**
1. Split `core/jira_client.py` into `core/jira/{transport,adf,client}.py`. Unit tests on `adf.py` + `transport.py`. *(#6)*
2. Extract heavy view logic to services in `jira_integration` and `standups`. *(#3)*
3. Add `run_async()` helper + refactor task bodies to use it. Document the rule. *(#2)*
4. Move hardcoded custom-field IDs into a `FieldMap` structure. *(#8)*

**Month 2 — quality floor**
5. Add coverage + debug-toolbar in dev; set a coverage floor in CI. *(#1)*
6. Flesh out HTMX fragment contract tests on every `_fragment` view. *(#1)*
7. Ship shared `stat_card` + `status_badge` partials; sweep 3 templates to use them. *(#5)*
8. Add JSON schema validation to `_parse_json_response`; type-annotate each `ClaudeClient` method's return. *(#4)*

**Month 3 — ergonomics + perf**
9. Audit all list-view queries for N+1; fix with `select_related` + composite indexes. *(#7)*
10. Convert `_fetch_velocity_data` to concurrent fetch via `asyncio.gather`. *(#7)*
11. Add Django `LOGGING` config with rotating file handler; optional Sentry hook. *(#9)*
12. Per-app README (~8 files) + committed URL map. *(#12)*

**Anytime (mechanical cleanups worth doing whenever the mood strikes)**
- Adopt `uv` / `pip-tools` for dependency lockfiles. *(#11)*
- Add a `docker compose run --rm webapp python manage.py run_weekly_review` cron entry. Already documented in CLAUDE.md after D4.

## Out of scope (keep in mind; don't pre-optimize)

- **Auth** — defer until user #2 exists. When it does, follow theme #10.
- **Real background worker** — Django's `ImmediateBackend` is fine for one operator. Flip `DJANGO_TASKS_BACKEND` to a real backend only if a transcript ever blocks a gunicorn worker for >30s.
- **Multi-region / replication** — irrelevant at this scale.
- **GraphQL / REST API layer** — not needed; HTMX is the interface.
- **Microservices** — hard no.

## Litmus tests

How do you know maintainability is getting worse?

1. Adding a new AI-backed flow requires touching more than 5 files (model + task + service + view + template + URL is the budget).
2. A new contributor can't find where the task framework lives within 10 minutes.
3. `python manage.py test` takes more than 15 seconds.
4. Running a full e2e click-through requires reading code to know which URL to hit.

If any of these fail: stop shipping features, fix the foundation first.
