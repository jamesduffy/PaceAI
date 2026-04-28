# PaceAI — QA Report

**Scope**: Full visual + functional audit of the dark-mode redesign (Geist Sans + Instrument Serif, gold/sage accents, warm-dark palette).
**Date**: 2026-04-20
**Method**: Live smoke test of every URL (all return 200), codebase grep for light-mode leaks, template-by-template review of rendered HTML, HTMX fragment check, accessibility spot-check.

**Scoring**:
- **P0** — breaks or makes a flow unusable; ship stopper
- **P1** — visually broken or high-visibility regression; fix before broader rollout
- **P2** — noticeable polish / consistency issue; fix this week
- **P3** — cosmetic / nice-to-have; fix when hands are idle
- **E** — enhancement / feature idea (not a bug)

Net: **47 findings** — 5 P0, 12 P1, 13 P2, 11 P3, 6 enhancements.

---

## P0 — Broken / Shipping Blockers

### [P0-01] `core/responses.py` still emits light-mode tailwind classes
- **Where**: `core/responses.py:23-24, 31-32, 40-42`
- **Issue**: The shared HTMX response helpers `inline_success` / `inline_error` / `inline_warning` hardcode `text-green-700`, `text-red-600`, `text-yellow-700`. These are invisible on `#17171c` panel bg and have poor contrast on `#0e0e11` page bg. They're called from ~15 HTMX endpoints so this affects every successful action (apply fix, transition issue, post comment, etc.).
- **Fix**: Swap to design-token classes — `text-done` (with bg tint via `.pill pill-done` or just the token), `text-blocked`, `text-pending`. Also swap the inline SVG's implicit color to match the span's class.

### [P0-02] `views.py` files return raw HTML with light-mode colors (15+ sites)
- **Where**: `jira_integration/views.py:317, 328, 334, 356, 362, 381, 390, 396, 458, 465, 471, 478, 482, 487, 890`; `standups/views.py:173, 218, 234, 242, 247, 462`; `meetings/views.py:280, 305, 357, 363`; `reviews/views.py:73, 78, 113, 127`
- **Issue**: Every one of these endpoints returns an `HttpResponse` with classes like `text-red-600`, `text-green-700`, `bg-yellow-50`, `bg-red-50`. These are swapped into dark panels and either vanish or look "wrong-light." Users lose success/error feedback.
- **Fix**: Replace every inline color-class with design-token equivalents. Better: funnel ALL of these through `core.responses.inline_success/inline_error/inline_warning` (which must be fixed first per P0-01). Eliminates drift.

### [P0-03] Django `forms.py` widgets use light-mode classes
- **Where**: `meetings/forms.py:10, 19, 27, 37`; `standups/forms.py` (mirror)
- **Issue**: Form fields hardcode `border-gray-300 shadow-sm focus:border-blue-500 focus:ring-blue-500`. The `bg-blue-50 text-blue-700` file-upload chrome is **invisible** on dark bg. Users uploading transcripts hit a dropzone with an invisible button.
- **Fix**: Drop the class overrides entirely — `pace.css` already styles bare `input/textarea/select`. For file inputs, add a `.file-field` utility with `file:bg-raised file:text-body file:hover:bg-panel`.

### [P0-04] Transition response returns inline light-mode pill (not our `.pill`)
- **Where**: `standups/views.py:242`
- **Issue**: Inline HTML `'<span class="inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium bg-green-100 text-green-800">'` — hard-coded light-mode pill that replaces the issue status after a transition. Looks out of place on the dark standup-runner page.
- **Fix**: Replace with `<span class="pill pill-sm pill-done">{transition_name}</span>` or `render_to_string("partials/status_badge.html", {"status": transition_name})`.

### [P0-05] Dashboard sprint tile was stuck on "loading sprint..." (FIXED — keep as historical record)
- **Where**: `dashboard/templates/dashboard/index.html:25`
- **Status**: **Fixed** — `hx-get="{% propagate_refresh 'dashboard:sprint_fragment' %}"` passed the URL *name* as a literal. `propagate_refresh` expects a resolved URL. Now uses `{% url 'dashboard:sprint_fragment' as u %}` first.
- **Prevent regression**: `propagate_refresh` template tag should either validate input or accept both forms (if input looks like `app:name`, call `reverse()` internally).

---

## P1 — High Priority

### [P1-01] Search-hint text invisible on dark bg
- **Where**: `meetings/views.py:280`, `jira_integration/views.py:420`, `jira_integration/views.py:863`
- **Issue**: "Type at least 2 characters…" hints use `text-gray-400` (`#9ca3af`). On panel bg `#17171c` this has contrast ratio ~4.1:1, borderline; on the raised panel where search results appear it drops below AA.
- **Fix**: Use `text-muted` (`#8a857c`) — a branded token that's consciously tuned for this contrast ratio.

### [P1-02] Toast colors don't use design tokens
- **Where**: `static/css/pace.css:~440` (.toast-success / .toast-error / etc) + `templates/base.html` showToast()
- **Issue**: Toasts render on dark bg but success/error border backgrounds come from the old light-mode classes (`bg-emerald-50`, `bg-rose-50`, etc), which shifts them outside the warm-dark palette. Currently the CSS override sets the panel bg but not enough for the clear feedback loop. Mixed signals.
- **Fix**: Explicitly style `.toast-success/-error/-warning/-info` with `border-left: 3px solid var(--done|blocked|pending|sage)` and ensure the text + icon inherit that color.

### [P1-03] Hero numerals use inline `style="font-size:XXpx"` instead of utility classes
- **Where**: `jira_integration/partials/epic_body.html:57, 61, 65, 70, 74`; `partials/team_workload_fragment.html`; `partials/sprint_fragment.html`; `dashboard/partials/sprint_fragment.html`
- **Issue**: Mixed inline sizing breaks responsive scaling and makes the hero-numeral utility inconsistent. E.g., epic body uses `style="font-size:22px"` for counts, dashboard uses the default 40px. A user scanning the app sees wildly different serif numeral scales with no hierarchy.
- **Fix**: Add `.hero-numeral-md` (28px) and `.hero-numeral-sm` (22px) modifier classes in `pace.css`. Replace all inline sizes with class names. Document the three-step scale (40 / 28 / 22).

### [P1-04] Two forms of the same CTA compete visually
- **Where**: `stories/review.html:74`, `stories/backlog_review.html` (header), `reviews/generate.html`
- **Issue**: Primary action button style is inconsistent. Some pages use `btn btn-primary` with a Pace mascot inside, others use plain `btn btn-primary` text. Looks unintentional.
- **Fix**: Decide per-convention: primary action on "analyze/fetch/generate" pages includes the happy Pace mascot at size=18 static=1; primary action elsewhere doesn't. Codify in a comment at the top of pace.css.

### [P1-05] Pagination: `Meeting.objects.annotate()` drops model ordering
- **Where**: `meetings/views.py:26, 397`; `standups/views.py:29`
- **Issue**: Server log shows `UnorderedObjectListWarning`. The `Count()` annotation resets ordering from the Meta class. Users may see inconsistent paginated meeting/standup lists across page loads.
- **Fix**: Add `.order_by("-date", "-created_at")` explicitly after the `.annotate()` call. Or use `Meeting.objects.annotate(...).order_by(*Meeting._meta.ordering)`.

### [P1-06] `transcripts/pull.html` has leftover `style="display:none"`
- **Where**: `transcripts/templates/transcripts/pull.html:35`
- **Issue**: The "Link to existing standup" field has `style="display:none"` but no JS to toggle it when the type changes. Feature is dead — users always see "Create new" without the actual option.
- **Fix**: Either wire up the visibility toggle (when `meeting_type === 'standup'`, show this field) or remove it entirely.

### [P1-07] Pace wag-on-first-load runs once, breaks on subsequent nav
- **Where**: `templates/base.html:350`
- **Issue**: `sessionStorage.getItem('pace-welcomed')` gates the tail-wag animation; but sidebar SVGs that the user navigates past also add `.pace-wag` class and remove after 700ms. On fast navigation there's a brief "wag storm" where every Pace in the sidebar wags. Feels chaotic instead of welcoming.
- **Fix**: Only apply `.pace-wag` to the Pace in the currently visible page hero (`main [class*="pace-svg"]`). Don't select sidebar Pace SVGs.

### [P1-08] `pace_fetching.html` uses hard-coded #d4a84a hex
- **Where**: `templates/partials/pace_fetching.html:19`
- **Issue**: `stroke="#d4a84a"` instead of `stroke="var(--gold)"`. Breaks the theme-token contract; if brand color ever changes, this hex is orphaned.
- **Fix**: Use `stroke="var(--gold)"` inline on the SVG path.

### [P1-09] Meeting action-items filter row misses `hx-trigger="change from:…"`
- **Where**: `meetings/templates/meetings/action_items.html:19-47`
- **Issue**: `hx-trigger="change"` on the `<form>` — works for selects, but the "Overdue only" checkbox fires on change while the user is toggling it. Rapid toggles can spawn racing partial replacements.
- **Fix**: Add `hx-trigger="change delay:200ms"` for a small debounce.

### [P1-10] `action_item_row` date-picker can't be read on dark bg in Firefox
- **Where**: `templates/partials/action_item_row.html:32`
- **Issue**: `<input type="date">` with `style="color-scheme: dark"` — in Firefox the calendar icon is still WebKit-style. And the calendar popup's contrast is weak against panel bg.
- **Fix**: Accept Firefox's native picker (it actually renders dark in FF 90+ when `color-scheme: dark` is set on html) but verify with a real FF test. If visual issue persists, substitute with a small custom picker.

### [P1-11] Epic progress bars don't render when `total_points == 0`
- **Where**: `jira_integration/partials/epic_body.html:48-51`, `epic_list_fragment.html:42-45`
- **Issue**: The `{% if total_points %}` guards the inner div with `widthratio`, but the *container* bar still renders empty. On a fresh epic with no points, you see a full-width empty bar with no context.
- **Fix**: When `total_points == 0`, render a muted placeholder `<p class="text-xs text-faint">No points assigned yet</p>` instead of the empty bar.

### [P1-12] `status_badge` size="sm" misaligns with table-cell baseline
- **Where**: `templates/partials/status_badge.html` in table rows (meetings list, action items, etc.)
- **Issue**: `.pill-sm` uses `padding: 2px 8px` + 11px font. In table cells with 13-14px siblings, it sits low. User notices the pill is 2-3px below other row content.
- **Fix**: Add `vertical-align: middle` to `.pill` or `baseline` on the parent `<td>`.

---

## P2 — Polish

### [P2-01] Inconsistent page-title capitalization
- **Where**: multiple pages — e.g. `standups/run.html`, `jira/sprint.html`, `stories/review.html`
- **Issue**: Some headings are title case ("Team Workload"), others lowercase ("Story quality review"). No consistent rule.
- **Fix**: Pick one (recommend: "Sentence case" so only the first word capitalized, matches modern web apps like Linear/Vercel). Apply site-wide.

### [P2-02] Pace expression mapping not consistent across error states
- **Where**: 9 partials with `{% if ... == "failed" %}` — all use `expression="alert"`
- **Issue**: "Alert" Pace has a red exclamation badge — reads as urgent for things like "Failed to generate exec summary." But for recoverable task failures (process_transcript timeout), "alert" is a bit extreme. On the other hand, `thinking` isn't quite right either.
- **Fix**: Introduce `expression="sad"` for error recovery states (droopy ear, concerned eyes, no red badge). Keep `alert` only for "needs user action now" (auth failures, misconfig).

### [P2-03] Tasks health page — pending expressions on in-flight Pace
- **Where**: `dashboard/templates/dashboard/task_health.html`
- **Issue**: In-flight tasks are shown with a static Pace face ("alert" at 36px) inside the warning box. But "alert" is wrong here — these are ongoing processes, not errors.
- **Fix**: Use `expression="thinking"` for in-flight tasks, reserve `alert` for the "Failed" card.

### [P2-04] Mobile sidebar auto-close is too eager on HTMX swap
- **Where**: `templates/base.html:343`
- **Issue**: `htmx:afterSwap` fires on every swap, including inline partial refreshes (e.g. action item row update). On mobile, user editing an action item inline sees the sidebar close even though they never opened it from the sidebar.
- **Fix**: Only close sidebar on `htmx:afterSwap` if the swap target is the main content area (`#content` or `main`). Gate: `if (evt.detail.target.closest('main'))`.

### [P2-05] Missing optimistic-ui feedback on most forms
- **Where**: action item row forms, issue-update forms, apply-fix forms
- **Issue**: When a user changes a status dropdown in the action items table, there's a noticeable flicker where the HTMX request replaces the row. No optimistic update makes it feel laggy.
- **Fix**: Add `htmx-request` opacity fade (partially applied via base.html inline CSS, but not consistent on row-level). Or introduce a subtle `data-flash` pulse on the changed cell.

### [P2-06] Breathing Pace inside flex rows causes layout jitter
- **Where**: sidebar logo area (22px Pace inside flex), team workload member rows
- **Issue**: `.pace-breathe` scales 1.0 → 1.02. When Pace is inside a fixed flex slot, the scale shifts adjacent text.
- **Fix**: Use `static=1` on all Pace instances < 32px that sit inside flex rows. Add a lint rule: grep for `pace.html with expression=... size="(16|18|20|22|24)"` and flag if `static=1` is missing.

### [P2-07] Epic list cards don't visually differentiate blocked epics
- **Where**: `jira_integration/partials/epic_list_fragment.html`
- **Issue**: All epic cards look the same regardless of health. A stalled epic (0% progress, 30 open stories) renders identically to a healthy one.
- **Fix**: Add a subtle left-accent bar based on health: red for stalled (0% + high count), gold for behind (<30% + >60% time elapsed), sage for on-track.

### [P2-08] Dashboard "quick actions" row lacks visual weight
- **Where**: `dashboard/templates/dashboard/index.html:40-70`
- **Issue**: Three cards with identical styling, evenly spaced. User can't tell at a glance which is the "most important" action.
- **Fix**: Promote one of the three (Upload Transcript, likely) to a slightly larger variant with the gold accent hairline. Demote the other two to secondary cards.

### [P2-09] Status pills in data tables use mixed sizes
- **Where**: meetings list, standups list, action items — some use `size="sm"`, some don't
- **Issue**: In the same table you can see `pill-sm` and default `pill` side by side. Looks sloppy.
- **Fix**: Standardize: table rows always use `size="sm"`; page-header context uses default size.

### [P2-10] Meetings list missing action items count when zero
- **Where**: `meetings/templates/meetings/list.html:40`
- **Issue**: `{{ meeting.action_items_count }}` renders as `0` in the cell. For a scanning user, "0" is visually noisy — prefer `—` or empty.
- **Fix**: `{% if meeting.action_items_count %}{{ meeting.action_items_count }}{% else %}<span class="text-faint">—</span>{% endif %}`.

### [P2-11] `create_story` "Loading..." selects are unstyled
- **Where**: `stories/templates/stories/create.html:41, 47`
- **Issue**: While the sprint + epic dropdowns are fetching, they render an `<option>Loading…</option>` that looks identical to a real option. User can submit the form during load and get a 400.
- **Fix**: Add `disabled` to the select during load, swap in a tiny spinner adjacent. Or use `hx-disinherit` pattern.

### [P2-12] Meeting/Standup detail pages don't show relative time
- **Where**: `meetings/detail.html`, `standups/detail.html`
- **Issue**: Only shows absolute date (e.g. "Apr 14, 2026"). For a TPM scanning their recent standups, "2 days ago" is the answer they want first.
- **Fix**: Pair the date with a muted `|timeago` — e.g. `Apr 14 · 6 days ago`.

### [P2-13] `data_freshness` stale indicator doesn't wiggle on hover
- **Where**: `templates/partials/data_freshness.html`
- **Issue**: "refresh" link is sage and turns gold on hover — correct. But the "sniffed Xm ago" text is muted and static; user may not realize the "refresh" is a live link.
- **Fix**: Add a subtle underline-on-hover state for the refresh link; consider a tiny chevron icon.

---

## P3 — Cosmetic

### [P3-01] `templates/base.html:118` brand subtitle is lowercase
- **Where**: `templates/base.html:118`
- **Issue**: "your pm sidekick" — all lowercase. A wordmark should be title-cased.
- **Fix**: "Your PM Sidekick."

### [P3-02] Sidebar nav items don't have a subtle divider between sections
- **Where**: `templates/base.html` nav
- **Issue**: The "Jira" and "Tools" section headers use `.nav-section` (uppercase caps) but no line above them. Visually the groups bleed together.
- **Fix**: Add `border-top: 1px solid var(--hairline); margin-top: 12px;` to `.nav-section`, or a faint separator `hr` inside the markup.

### [P3-03] Pace mascot missing a subtle drop-shadow
- **Where**: `templates/partials/pace.html` — all expressions
- **Issue**: The mascot sits on the panel bg with no depth. Adding a subtle warm-tone shadow (1px 2px rgba(126, 97, 57, 0.2)) would make Pace feel grounded.
- **Fix**: Add CSS `.pace-svg { filter: drop-shadow(0 1px 2px rgba(126, 97, 57, 0.18)); }`.

### [P3-04] Button hover states don't translate on touch devices
- **Where**: `.btn:hover` rules in pace.css
- **Issue**: Mobile users see a sticky hover state after tapping (iOS especially). Standard issue but still worth guarding.
- **Fix**: Use `@media (hover: hover)` to scope `.btn:hover` rules.

### [P3-05] Heroicons stroke-width inconsistency
- **Where**: ~30 templates use inline SVG with `stroke-width` 1.5, 1.75, or 2
- **Issue**: Icons at the same size appear with slightly different visual weight depending on template.
- **Fix**: Standardize: navigation icons at 1.75, action/CTA icons at 2. Do a one-time grep+replace.

### [P3-06] `settings` page: integration health cards don't indicate "checking..."
- **Where**: `dashboard/templates/dashboard/partials/health_card.html`
- **Issue**: When user clicks "sniff the connection →" the button shows a spinner (via HTMX) but the card around it still shows the previous status. User can briefly see stale info.
- **Fix**: On `hx-request`, tint the entire card with `--raised` bg to signal "re-checking."

### [P3-07] Empty states use the same copy style everywhere
- **Where**: `templates/partials/empty_state.html` invoked from lists
- **Issue**: "No meetings yet", "No standups yet", "No reviews yet" — repetitive. Could be more characterful per-feature ("Pace hasn't sniffed any meetings yet" / "Your standup log is pristine").
- **Fix**: Allow empty_state to accept optional flavor text that overrides the boilerplate.

### [P3-08] Action item status-select "open" / "done" / "cancel" vs get_status_display
- **Where**: `templates/partials/action_item_row.html:44-46`
- **Issue**: The select options are hardcoded lowercase ("open", "done", "cancel") while `item.get_status_display` returns "Open", "Completed", "Canceled". Inconsistent.
- **Fix**: Match the select options to the display values (title case) or make both lowercase. Pick one.

### [P3-09] `stories/review.html` scope tabs animation is abrupt
- **Where**: `stories/templates/stories/review.html:77-101`
- **Issue**: Active-tab underline snaps in JS — no transition. Could use a sliding underline effect.
- **Fix**: Tab underline via a single positioned element with `transform: translateX(...)` keyed to the active tab's left offset.

### [P3-10] Serif numerals don't use tabular figures
- **Where**: `pace.css` — `.hero-numeral` class
- **Issue**: Instrument Serif's lining figures are proportional by default; "99" and "11" have different pixel widths, making the dashboard KPIs shift when values change.
- **Fix**: Add `font-variant-numeric: tabular-nums lining-nums` to `.hero-numeral` and `.font-mono`.

### [P3-11] Prose blockquotes use a 2px gold left border that clips
- **Where**: `pace.css:~500` (`.prose blockquote`)
- **Issue**: `border-left: 2px solid var(--gold)` visually works, but with `padding-left: 1em` the text starts close to the bar. Reads cramped in the weekly review body.
- **Fix**: Widen padding to `1.25em` and add a subtle `background: var(--gold-soft)` for warmth.

---

## Enhancements

### [E-01] Ctrl-K command palette
- **What**: A `⌘K` / `Ctrl-K` keyboard-activated overlay that fuzzy-searches the URL map and opens any page in one keystroke.
- **Why**: A daily-driver tool needs keyboard-first nav. Matches Linear, Raycast, Vercel patterns.
- **Effort**: S — new partial `command_palette.html`, 150 lines of vanilla JS, existing `URLS.md` is the search corpus.

### [E-02] Density toggle (compact / comfortable)
- **What**: A global setting that switches table row height (40px ↔ 56px), panel padding (p-4 ↔ p-6), and button sizes.
- **Why**: Power users on big monitors want compact; everyone else wants comfortable.
- **Effort**: M — CSS variable swap via `data-density=compact` on body; persisted in `UserPreferences`.

### [E-03] Inline `hx-confirm` polish
- **What**: Replace browser `confirm()` dialogs (used on delete/mark-complete actions) with a custom styled confirmation modal.
- **Why**: Native `confirm()` is unstyled and visually breaks the theme.
- **Effort**: S — custom HTMX extension or small `hx-prompt` wrapper.

### [E-04] Optimistic UI on status pill changes
- **What**: When user changes action-item status via the pill dropdown, immediately swap to the new pill tint before the server responds.
- **Why**: 200-300ms roundtrip feels laggy on a simple state change.
- **Effort**: S — an `hx-swap-oob="innerHTML"` on the form itself + a small JS helper.

### [E-05] Sidebar keyboard nav (`g d`, `g m`, `g s`)
- **What**: Two-key shortcuts (Gmail-style) to jump between sections: `g d` → dashboard, `g m` → meetings, `g s` → stories, etc.
- **Why**: Power-user flow.
- **Effort**: S — small vanilla JS listener.

### [E-06] Persistent toast history / drawer
- **What**: Add a bell icon in the top-right that shows the last 10 toasts with timestamps. Useful for re-reading the message you dismissed.
- **Why**: Toasts disappear after 5s; there's no way to recall what was said.
- **Effort**: M — client-side log + a dropdown panel; no backend needed.

---

## Quick-fix batch (for a single session)

If you want one-session wins, tackle these in order:
1. **P0-01 + P0-02** — funnel all inline HTML responses through `core.responses` + update the helpers to use design tokens. ~1 hour.
2. **P0-03** — rip class overrides out of Django `forms.py` (pace.css styles bare inputs). 15 min.
3. **P1-01** — search-hint color sweep. 10 min.
4. **P1-05** — add `.order_by()` after `.annotate()`. 5 min.
5. **P1-06** — wire or delete the standup-link field. 10 min.
6. **P2-01** — pick sentence case, sweep the page titles with grep + replace. 20 min.

Total: ~2 hours, closes 5 P0/P1s and 1 P2.

---

## Notes on what's working well

- **Color system** is consistent and well-implemented; the warm-dark palette with gold/sage accents feels intentional and distinct.
- **Typography** — Geist Sans + Instrument Serif pairing is elegant. The serif-hero-numeral move is the app's signature and lands.
- **Pace mascot** — cute, approachable, functional. Breathing is delightful; tail-wag on entry is a memorable first impression.
- **HTMX patterns** — all fragment endpoints return 200, polling ends cleanly on terminal state, data-freshness partial works.
- **Navigation** — sidebar active state (gold left bar + tinted bg) is clear and understated.

The app is polished. These findings are refinements, not a rebuild.
