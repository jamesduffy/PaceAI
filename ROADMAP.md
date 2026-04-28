# PaceAI — Product Review + Roadmap

**Author**: TPM review pass
**Date**: 2026-04-20
**Horizon**: 12 months (FY26Q2 → FY27Q1)

---

## 1. Executive summary

PaceAI is a **single-operator TPM assistant** built for James — an AI-native command center that ingests meeting/standup transcripts, audits Jira story quality, runs capacity analysis, and generates weekly/executive reviews. It's **working**, **polished**, and **distinctive** — Pace the beagle mascot is memorable, the warm-dark Geist+Instrument Serif design system is genuinely lovely, and the HTMX progressive-loading pattern makes the app feel instant.

**The product is in a strong spot.** Core TPM workflows are covered end-to-end. Jira write-paths are real. Claude is doing meaningful analytical work on 12+ distinct code paths. The UX polish is well above internal-tooling median.

**The question now is direction.** The app has maxed out what a solo tool can be — the next 100 hours of engineering effort can go three ways:
1. **Depth** — round out the TPM ritual coverage (retros, OKRs, roadmaps, incidents, 1:1s)
2. **Reach** — integrations that bring the PM's outside world in (Slack, GitHub, Calendar, Linear)
3. **Leverage** — multi-user, MCP server exposure, SaaS-ification

This review recommends **a Depth-first 6 months followed by Reach**, deferring multi-user / SaaS until there's a clear second user who wants it.

---

## 2. State of the product

### Strengths

| Dimension | Rating | Notes |
|-----------|--------|-------|
| Core workflow coverage | 8/10 | Meetings, standups, reviews, story audit, capacity all ship |
| Design system | 9/10 | Warm-dark palette, Geist+Instrument Serif, Pace mascot — distinctive |
| Tech hygiene | 8/10 | Django 6 + HTMX, `django.tasks`, progressive loading, 370 tests |
| Jira integration depth | 6/10 | Create/update/transition/comment work; linking + bulk missing |
| AI feature density | 8/10 | 12+ Claude-backed flows; cost tracking + feature tagging |
| Onboarding UX | 3/10 | Brand new user hits a barren dashboard; no setup wizard |
| Integration surface | 4/10 | Only Jira + Claude + Graph (manual script). No Slack, GitHub, calendar |
| Multi-user readiness | 1/10 | Singletons everywhere. No auth, no FKs to User |
| Reporting / distribution | 4/10 | CSV export + markdown clipboard; no PDF, no Slack post, no email |
| TPM ritual breadth | 5/10 | Covers meeting/standup/review. Missing retro, OKR, roadmap, incident, 1:1 |
| Observability + alerts | 4/10 | Task health page exists; silent on failures. No notification model |
| Mobile | 5/10 | Responsive. Not optimized. No PWA |

### What's actually shipped (the bright line)

**Data flows that work end-to-end:**
- VTT / pasted transcript → Meeting + action items, Jira candidates identified
- Transcript → Standup, per-person updates, proposed Jira comments
- Standup runner UI (interactive, picks up sprint + issues)
- Weekly review: aggregate overdue/open/done action items, cross-ref Jira status, Opus-generated recommendations + markdown export
- Exec summary: 5-bullet rollup with Risk / Win / Capacity / Velocity tags, copy-to-clipboard, post-to-epic
- Story quality audit: point scale check, AC format check, service field check; per-finding inline fix with Claude-drafted suggestions
- Backlog review: stalled / duplicate / stale detection + sprint placement recommendations
- Draft story from meeting candidate
- Sprint board (kanban view) + sprint health rollup
- Epic tracker + epic detail with child columns
- Team workload + velocity + capacity forecast
- Jira issue detail with inline edit (AC, description, assignee, epic, service, points) + AI review
- Command palette (⌘K) + g-nav keyboard shortcuts
- Toast history drawer
- Density toggle
- Task health monitoring
- API usage/cost dashboard

**The app is genuinely complete for solo TPM use.** What follows is "grow the product," not "finish the product."

---

## 3. Users & jobs-to-be-done

### Primary user (established)
**James** — TPM leading a Cloud & Platform Services team at Lantern. Runs standups, meetings, sprint planning, weekly reviews, exec rollups. Heavy Jira user. Lives in Teams for meetings, some Slack. Wants a daily-driver tool that reduces "PM housekeeping" so he can focus on strategy + unblocking.

**Jobs-to-be-done (in priority order):**
1. **Turn transcripts into commits** — a meeting happened, the outputs should be in Jira+tracker without manual re-typing.
2. **See what's at risk** — overdue items, blocked stories, over-committed engineers, slipping epics.
3. **Write less** — weekly reviews, exec summaries, AC, story descriptions should be drafted by AI then edited.
4. **Prep for recurring rituals** — standup, sprint planning, weekly review, quarterly review.
5. **Avoid context-switching** — don't leave the tool to do common Jira actions.

### Secondary / future users
- **Another TPM at the same company** (if James shares a PaceAI instance). Drives multi-user.
- **Engineering manager** who wants capacity insights for their team.
- **Staff engineer** who owns sprint planning.

Not in scope: PM-at-startup-selling-to-customers. PaceAI is a TPM tool, not a roadmap-as-a-service product.

---

## 4. Gap analysis — what's missing

Organized by severity and theme. Each item maps to a roadmap theme (§6).

### Workflow gaps (where TPM rituals aren't covered)

| Gap | Today | Impact |
|-----|-------|--------|
| **Retros** | None | CLAUDE.md mentions "Blameless Culture" as team standard but no retro model, no action-items-from-retro flow |
| **OKRs / Initiatives** | None | Teams track goals here; no OKR model, no goal-to-epic link, no quarterly check-in |
| **Roadmap** | None | No visual roadmap, no multi-quarter plan view, no timeline |
| **Incidents / post-mortems** | None | Big one for Cloud & Platform teams; no incident template, no PM-style postmortem |
| **1:1 notes** | None | TPMs run 1:1s with EM peers; no template, no running action-item tracker |
| **Dependencies** | None | No "Epic A blocks Epic B" visualization |
| **PRFAQ / spec templates** | None | No RFC / PRFAQ / design-review scaffolding |
| **Release notes** | None | No release-notes compilation from closed stories |

### Ingestion gaps (how data gets into Pace)

| Gap | Today | Impact |
|-----|-------|--------|
| **Automatic Teams transcript pull** | Manual script in `/scripts/`, not in app | User has to run CLI or manually copy-paste |
| **Calendar-driven meeting awareness** | None | No "your next meeting is in 10 min, here's the agenda" |
| **Slack thread → notes** | None | Slack convos often ARE the meeting |
| **Google Docs / Notion → Jira** | None | Many specs live in Notion; no import |
| **GitHub PR → action item resolution** | None | Action item "implement X" stays open even when PR merges |

### Distribution gaps (how Pace outputs leave)

| Gap | Today | Impact |
|-----|-------|--------|
| **Slack webhook** | None | Weekly review + exec summary are pasted manually. Killer feature if auto-posted |
| **Email digest** | None | Stakeholders not on Slack get nothing |
| **PDF export** | None | Exec summaries shared to leadership as PDF often |
| **Dashboard → public URL** | None | Can't share "state of sprint 47" with a client |
| **RSS / iCal feed** | None | Nice-to-have |

### Integration gaps (outside systems PaceAI should know about)

| System | Today | Would unlock |
|--------|-------|--------------|
| **Slack** | None | Digest, `/pace` slash command, threaded action-item capture |
| **GitHub** | None | Auto-close linked action items; PR → Jira transition; commit → changelog |
| **Calendar (Google + Outlook)** | None | "Your standup is in 5min, here's what to cover"; auto-pull transcripts |
| **Linear** | None | Market alternative to Jira (locking in one tracker is a feature-choice issue) |
| **Notion / Confluence** | None | Spec docs, meeting notes embedded |
| **DataDog / PagerDuty** | None | Incident context, on-call rotation for capacity planning |
| **Aha! Strategy** | Mentioned in CLAUDE.md | 1:1 Initiative mirror promised but not built |

### UX gaps

| Gap | Today | Impact |
|-----|-------|--------|
| **Onboarding flow** | None | First-time user gets no "connect Jira" wizard, no welcome checklist |
| **Empty dashboard** | Renders fine but barren | Needs a "start here" affordance |
| **Bulk actions** | None | Can't "mark these 5 action items complete" |
| **Saved filters** | None | Can't save "overdue across all time" as a view |
| **Global search** | Jira-only search via JQL | No search across meetings/standups/action items |
| **Notification model** | None (bell icon is toast-history only) | No "your weekly review failed 2h ago" persistent alert |
| **Dark/light toggle** | Dark only | Some users want light. Trivial to add |
| **Data retention** | Everything stored forever | 10-year-old meetings not useful |
| **Mobile optimization** | Responsive but not polished | Standup from phone is awkward |

### Technical / platform gaps

| Gap | Impact |
|-----|--------|
| **No auth / multi-user** | Can't share an instance; one James per server |
| **No CI/CD pipeline** | Manual deploy only |
| **No production monitoring** | Sentry / APM / error tracking not wired |
| **Single `.env` secrets** | No rotation, no vault |
| **No data export / backup strategy** | User can't export everything to JSON |
| **No MCP server exposure** | PaceAI could expose tools to Claude Code itself — meta-value unlocked |
| **Claude model lock-in** | Hard-coded to Sonnet/Opus; no OpenAI/Gemini fallback |
| **No rate-limit / quota guardrails** | Claude costs could runaway |
| **No E2E tests** | Backend 370 tests; no Playwright / user-journey tests |

### Strategic / positioning gaps

| Gap | Impact |
|-----|--------|
| **No public landing page** | If James ever wants another user, there's no "here's what it does" |
| **No README in webapp root** | CLAUDE.md is the closest thing |
| **No changelog UI** | Users (even James, 3 months from now) lose track of what changed |
| **No metrics instrumentation** | Can't answer "how many times has James used the standup runner this month?" |

---

## 5. Opportunities — ranked

I scored each opportunity on **User Value** (1-5) and **Effort** (1-5, lower = cheaper). The ratio is the "ship-this-first" signal.

| # | Opportunity | Value | Effort | V/E | Theme |
|---|-------------|-------|--------|-----|-------|
| 1 | Slack webhook distribution (post weekly review + exec summary) | 5 | 1 | 5.0 | Reach |
| 2 | Auto-close action items when linked PR merges (GitHub webhook) | 5 | 2 | 2.5 | Reach |
| 3 | Retrospectives module (template + transcript → retro summary + action items) | 5 | 2 | 2.5 | Depth |
| 4 | Incident / post-mortem flow | 5 | 2 | 2.5 | Depth |
| 5 | Teams transcript auto-pull (move script to app, OAuth) | 4 | 2 | 2.0 | Reach |
| 6 | Calendar awareness ("next meeting in 5 min") | 4 | 2 | 2.0 | Reach |
| 7 | Notification model + persistent alerts | 4 | 2 | 2.0 | UX |
| 8 | Onboarding checklist on empty state | 4 | 1 | 4.0 | UX |
| 9 | Global search (meetings + standups + action items + Jira) | 4 | 2 | 2.0 | UX |
| 10 | Bulk actions on action items | 3 | 1 | 3.0 | UX |
| 11 | PDF export for exec summary + weekly review | 3 | 1 | 3.0 | Distribution |
| 12 | Jira issue linking (epic/parent/blocks/relates) | 4 | 2 | 2.0 | Depth |
| 13 | OKR / initiative model | 4 | 3 | 1.33 | Depth |
| 14 | Roadmap view (timeline-based) | 3 | 3 | 1.0 | Depth |
| 15 | 1:1 notes flow | 3 | 2 | 1.5 | Depth |
| 16 | MCP server (expose PaceAI as tools to Claude Code) | 5 | 3 | 1.67 | Leverage |
| 17 | Multi-user + auth | 3 | 4 | 0.75 | Leverage |
| 18 | PWA / mobile optimization | 2 | 3 | 0.67 | UX |
| 19 | Sentry / APM wire-up | 3 | 1 | 3.0 | Platform |
| 20 | CI/CD + GitHub Actions | 3 | 1 | 3.0 | Platform |
| 21 | Data retention + archive | 2 | 1 | 2.0 | Platform |
| 22 | Release notes auto-compile | 3 | 2 | 1.5 | Depth |
| 23 | Linear integration (alt to Jira) | 2 | 4 | 0.5 | Reach |
| 24 | Claude model fallback (Gemini / OpenAI) | 2 | 2 | 1.0 | Platform |

**Ship-first shortlist (V/E ≥ 2.5):** #1, #3, #4, #8, #2, #10, #11, #19, #20.

---

## 6. Themes

Organizing the roadmap around four themes. Everything maps to one:

### 🟡 Depth — round out TPM ritual coverage
Retros, OKRs, incidents, 1:1s, roadmap, dependencies. Each one is a new workflow with its own model, task, template, and Claude prompt.

### 🟢 Reach — integrations with the PM's real-world stack
Slack (outbound digest + inbound slash commands), GitHub (PR sync), Google/Outlook Calendar (meeting awareness), auto-pull Teams transcripts, Notion links.

### 🔵 Leverage — amplify the tool's power
MCP server exposure, multi-user capability, SaaS-ification, template marketplace. Bets that pay off when there's a second user or a meta-use case.

### ⚪ Platform — keep the house in order
Observability, CI/CD, production monitoring, data backup, cost guardrails, accessibility audit, E2E tests.

---

## 7. Roadmap — 12 months

### 🚀 Q2 2026 — "Close the ritual loop" (Depth)

**Theme:** Finish the TPM rituals. Today we cover meetings/standups/reviews. After this quarter we cover retros, incidents, and 1:1s.

**Milestones:**

**M1: Retrospectives module** *(3 weeks)*
- `Retro` model with type (sprint / incident / quarterly), `StatusTrackedModel`
- Upload transcript OR manually enter discussion points
- Claude prompt: extract "What went well / What didn't / Actions" into structured output
- Auto-create action items tagged `kind="retro_action"`, optional Jira sync
- Retro list page + detail page with markdown export + Slack post
- **Ship criterion:** Run a real sprint retro through PaceAI, export the doc, post to Jira epic comment

**M2: Incidents + post-mortems** *(3 weeks)*
- `Incident` model with severity / status / root cause / resolution / owner
- Incident retro flow: transcript → Claude → timeline + action items + lessons
- PagerDuty read-only integration (nice-to-have — list open incidents on dashboard)
- Connect Incidents to Jira (create epic or ticket per incident)
- **Ship criterion:** Document one real incident end-to-end; have action items appear in next weekly review

**M3: 1:1 notes** *(2 weeks)*
- `OneOnOne` model: participants, date, running action-item list
- Template: "What you're working on / Blockers / Growth / Feedback"
- Claude-assisted meeting prep ("based on last 1:1, suggest topics")
- Shared history between participants (when multi-user lands)
- **Ship criterion:** James runs 4 weeks of 1:1s through Pace

**M4: Dependencies view** *(2 weeks)*
- Add `blocks` / `blocked_by` links via Jira
- Dependency graph visualization (simple directed-graph rendered with vis-network or d3-mermaid)
- Sprint-planning hint: "Epic X blocked on Epic Y — Y is still in To Do"
- **Ship criterion:** See dependency graph in epic detail; catch a real blocker

**Deliverables end-of-quarter:** 4 new modules, ~2000 LOC, ~25-40 new tests, refreshed sidebar nav.

### 🚀 Q3 2026 — "Outputs reach people" (Reach)

**Theme:** Pace's insights need to leave the app. Today everything is copy-paste. After this quarter: push to Slack, email, GitHub, and live calendar.

**Milestones:**

**M5: Slack integration** *(3 weeks)*
- Slack app (OAuth install)
- Outbound: weekly review → #pm-updates, exec summary → #exec, incident → #incident-response, configurable channel mapping
- Inbound: `/pace` slash command (create action item from thread, lookup Jira issue, summarize recent standup)
- Threaded message → action item capture
- **Ship criterion:** Weekly review auto-posts to a real Slack channel every Monday 6am

**M6: GitHub integration** *(3 weeks)*
- GitHub App install (org-level)
- Read: PR events → auto-close action items with matching Jira ticket key
- Read: Merged PR → trigger changelog / release notes compilation
- Write: Comment PaceAI review link on PRs that close action items
- **Ship criterion:** Close 3 real action items by merging PRs

**M7: Calendar awareness** *(2 weeks)*
- Google Calendar + Outlook OAuth
- Top-bar strip: "Next meeting: Sprint Planning in 12 min"
- Auto-link Teams transcript to calendar event (match by time)
- Meeting-agenda draft: Claude reads last meeting's notes + calendar event title → suggests agenda
- **Ship criterion:** See upcoming meetings from calendar on dashboard; link transcript to event

**M8: Teams transcript auto-pull** *(2 weeks)*
- Move `scripts/pull-transcripts.py` logic into the webapp
- OAuth flow via Microsoft Graph (device code or web auth)
- Background task: poll Graph every 30min for new transcripts
- UI: "Connect Microsoft Teams" button + status indicator
- **Ship criterion:** James never runs the Python script again

**Deliverables end-of-quarter:** 4 integrations wired, 3 OAuth flows, real scheduler running.

### 🚀 Q4 2026 — "Product gets legs" (Leverage + Platform)

**Theme:** Make the tool shareable + reliable. MCP server opens a meta-use-case for Claude Code. Multi-user prepares for user #2. Platform work is overdue.

**Milestones:**

**M9: MCP server exposure** *(3 weeks)*
- Stand up a local MCP server that exposes PaceAI as tools to Claude Code:
  - `pace.search_meetings(query)`
  - `pace.get_action_items(filter)`
  - `pace.create_story(summary, description, ...)`
  - `pace.post_weekly_review()`
  - `pace.incident_retro(transcript)`
- Authenticate with local-only token
- James can now say to Claude Code "pull my open action items" and Claude uses PaceAI tools
- **Ship criterion:** One real Claude Code session that uses 3+ Pace MCP tools

**M10: Multi-user foundation** *(4 weeks)*
- Add `django-allauth` + login page
- Add nullable `user = ForeignKey(User)` to all data models via migrations (non-breaking)
- Add per-user filtering in list views (default: show mine + unassigned)
- Per-user preferences migration (move UserPreferences from singleton to FK)
- Add "invite a teammate" flow (email invite + simple password)
- **Ship criterion:** A second person logs in, sees their own data, doesn't see James's drafts

**M11: Production-ready platform** *(2 weeks)*
- Sentry (or Datadog error tracking) wired with release tagging
- GitHub Actions CI: run tests on every PR
- GitHub Actions CD: deploy on push to main
- Docker production config hardened: HSTS, CSP, secure cookies, gunicorn tuning
- Automated nightly DB backup to S3 (or equivalent)
- **Ship criterion:** Red-green deploy pipeline running end-to-end

**M12: Cost & quota guardrails** *(1 week)*
- Monthly AI budget config (default $50)
- Hard cap: refuse new Claude calls when budget exceeded, surface on dashboard
- Feature-level opt-outs (disable exec summary if too expensive)
- Email alert at 80% budget used
- **Ship criterion:** Artificially set budget to $0.50, confirm Pace gracefully refuses and alerts

**Deliverables end-of-quarter:** MCP is live, user #2 is signed up, production pipeline is green, cost ceiling is enforced.

### 🚀 Q1 2027 — "Polish + pillars" (Depth + UX)

**Theme:** With rituals covered, integrations wired, and multi-user live — invest in the long tail that makes Pace feel world-class.

**Milestones:**

**M13: OKR / initiatives module** *(3 weeks)*
- `Initiative` model (maps to Aha! initiative — CLAUDE.md promises 1:1 mirror)
- `Objective` + `KeyResult` sub-models with percentage progress
- Link epics to initiatives; link stories to objectives
- Weekly review pulls OKR progress automatically
- **Ship criterion:** James sets Q2 OKRs in Pace; end-of-quarter check-in pulls real Jira data

**M14: Roadmap view** *(3 weeks)*
- Quarterly roadmap page: swim-lane timeline of initiatives → epics → milestones
- Color-coded by health (on track / at risk / behind)
- Export as image + markdown
- **Ship criterion:** Publish a real quarterly roadmap to the leadership team

**M15: Onboarding + templates** *(2 weeks)*
- First-time user wizard: connect Jira → configure team → import a test transcript
- Dismissible getting-started checklist on dashboard
- Template library: retro templates, 1:1 templates, PRFAQ, incident post-mortem, standup variants
- **Ship criterion:** User #3 onboards in <10 minutes unassisted

**M16: Polish + QA** *(2 weeks)*
- Formal accessibility audit (axe-core + manual keyboard nav)
- Light-mode toggle (or high-contrast variant)
- Mobile PWA install prompt + offline support for viewing recent meetings
- Data retention policy + archive view (auto-archive anything >12 months)
- **Ship criterion:** WCAG AA clean; mobile install works on iOS Safari

**Deliverables end-of-quarter:** OKRs + roadmap modules live, onboarding is smooth, accessibility is audited.

---

## 8. Success metrics (KPIs)

Pace should be measured against the user's actual life, not vanity metrics.

### Primary (does the tool help James do his job?)

| Metric | How to measure | Target |
|--------|---------------|--------|
| **Weekly active days** | James uses Pace ≥5 days/week | ≥4/5 by end of Q2 |
| **Transcripts processed/week** | `Meeting` + `Standup` count | ≥5/week sustained |
| **Action items closed through Pace** | `ActionItem.status="completed"` via inline edit | ≥80% of closes happen in Pace vs Jira directly |
| **AI cost per active day** | `APIUsageLog` spend / active days | <$5/day at steady state |
| **Weekly reviews shipped on time** | `WeeklyReview` generated + distributed each Monday | 100% by end of Q3 (Slack auto-post) |

### Secondary (does the product grow well?)

| Metric | Target |
|--------|--------|
| Task failure rate | <1% of async tasks fail and stay failed >24h |
| Median HTMX swap time | <200ms at P50, <800ms at P95 |
| Jira API calls per user per day | <100 (cache hit rate >70%) |
| Tests passing + coverage | ≥80% line, ≥60% branch; all 370+ tests green on main |

### Reach metrics (post-integration)

| Metric | Target (Q3 end) |
|--------|-----------------|
| Weekly reviews posted to Slack | 100% of generated reviews |
| Action items closed via GitHub PR merge | ≥20% of all closes |
| Transcripts auto-pulled from Teams | 100% (zero manual uploads) |

---

## 9. Risks

Real risks, in order of how much sleep they should cost.

### 🔴 High — watch closely

**R1: Claude cost runaway.** Every AI feature adds to the bill. One buggy polling loop or one user running exec summary 100 times could cost $100/day. **Mitigation:** M12 (budget guardrails) is not optional — pull it forward if spend spikes.

**R2: Jira API rate limits.** Team workload + sprint board pages make many API calls. At scale these hit Atlassian's rate limit and degrade the whole app. **Mitigation:** Aggressive caching (already in place); add request budgeting per-endpoint.

**R3: Single-operator architectural debt.** Every new feature that uses `TeamConfig.get()` or assumes one user makes multi-user migration harder. **Mitigation:** Every new model added in Q2/Q3 MUST include `user = ForeignKey(User, null=True)` from day one (cheap now, expensive later).

### 🟡 Medium — revisit each quarter

**R4: Anthropic API changes.** Model IDs / pricing / features change. App hard-codes model names. **Mitigation:** M12 + a small abstraction layer so swapping to a different model is one settings change.

**R5: Microsoft Graph / OAuth churn.** Calendar + Teams OAuth flows break often. **Mitigation:** Use a library (social-auth-app-django) rather than roll-your-own; graceful "reconnect" UI.

**R6: Scope creep.** Every new TPM ritual adds more surface. **Mitigation:** Be ruthless — incidents + retros + 1:1s are in; the rest (PRFAQ templates, release notes compiler) is only worth it if there's a specific real need.

### 🟢 Low — acknowledge but don't spend on yet

**R7: Multi-user rearchitecture if user #2 appears before Q4.** Can be done earlier if needed but not a today-problem.

**R8: Accessibility non-compliance.** Dark-only mode and custom widgets risk WCAG gaps. **Mitigation:** Formal audit in Q1 2027.

**R9: Browser compatibility.** HTMX + modern CSS → should work fine in all current browsers, but Firefox quirks already caught (QA P1-10). **Mitigation:** One manual Firefox pass per quarter.

---

## 10. Explicitly NOT doing

Flags to wave, not bags to pack:

- **SaaS / public launch** — No revenue, no pricing, no landing page. This stays an internal tool unless there's demand.
- **Linear / Asana / ClickUp integration** — Jira-only for now. Adding more trackers is engineering toil without user pull.
- **Custom AI model training / fine-tuning** — Claude is more than good enough; no need.
- **Mobile native apps** — PWA is the ceiling of effort; no iOS/Android native.
- **Real-time collaboration** — No Google Docs-style cursor presence. This is a single-operator tool; multi-user in Q4 is "two people, asynchronous."
- **Browser extension** — Not on the table.
- **Voice / audio I/O** — No Whisper, no Pace-speaks.
- **Video / screen recording** — No Loom-style recording.
- **Tasking for non-TPMs** — Pace is a TPM tool. Engineers should use Jira directly; designers should use Figma; support should use Zendesk.

---

## 11. Open questions (need decisions before Q2 starts)

1. **Slack app: public or private?** Internal-only Slack app is easier to install. Public one would be a bigger commitment.
2. **Multi-user scope: just James + 1, or a real team?** Radically different effort (M10 as-designed targets 2-5 users, not 50).
3. **Retro model shape: sprint-only or more generic?** Could shoehorn incident post-mortem into same model, or keep distinct.
4. **MCP server: local-only or hostable?** Local-only is simpler; hostable unlocks using Pace from anywhere.
5. **OKRs: Aha! mirror or standalone?** CLAUDE.md says mirror Aha!. If Aha! has an API, integrate. If not, standalone + manual sync.
6. **Budget for Claude costs: $50/mo or $200/mo?** Depth features drive spend up. Need a ceiling.

---

## 12. TL;DR — the 90-day plan

If you only read one thing, read this.

**Next 30 days (April–May 2026):**
- Ship Slack webhook (Opportunity #1, V/E 5.0) — 3 days of work
- Ship Retros module (#3) — 3 weeks
- Ship onboarding checklist (#8) — 3 days
- Wire Sentry + GitHub Actions CI (#19 + #20) — 1 week

**Next 60 days (May–June):**
- Ship Incidents module (#4) — 3 weeks
- Ship GitHub PR → action item sync (#2) — 2 weeks
- Ship 1:1 notes (#15) — 2 weeks

**Next 90 days (June–July):**
- Ship Teams auto-pull (#5) — 2 weeks
- Ship Calendar awareness (#6) — 2 weeks
- Ship Dependencies view — 2 weeks
- Ship notification model + persistent alerts (#7) — 2 weeks

**By Q3 end you have:** all TPM rituals covered, outputs flowing to Slack, transcripts auto-ingested, action items closing via GitHub merges, platform hardened. That's the minimum for "genuinely indispensable daily tool."

**End of year (2026):** MCP server for Claude Code meta-use, multi-user for teammate James-adjacent.

**Q1 2027:** OKRs, roadmap view, onboarding polish — the "wow, this is a real product" layer.

---

## Appendix A — Mapping to existing docs

- **`CLAUDE.md`** at repo root: team standards (sprint cadence, story point scale, work hierarchy, KTLO cap, required story fields). Product must respect these — they are team-level product requirements. Referenced by Claude prompts via `_build_team_standards()`.
- **`webapp/CLAUDE.md`**: engineering architecture. Roadmap items should follow established patterns (`StatusTrackedModel`, progressive HTMX loading, `core.task_utils.run_async`, etc).
- **`webapp/MAINTAINABILITY.md`**: engineering-debt roadmap (already largely executed). Remaining: per-app README, dependency lockfiles.
- **`webapp/QA.md`**: visual/UX findings (fully addressed). Enhancement section at bottom (E-01 through E-06) shipped as of this review.

## Appendix B — Team standards compatibility check

Every roadmap item respects the team's published standards (in `/Users/james.duffy/Projects/tpm-agent/CLAUDE.md`):

- ✅ **Retros / Incidents:** every new model/flow creates action items with due-dates, owner, Jira links → feeds the existing workflow
- ✅ **OKR module (Q1 2027):** sits one level above Jira Initiative → Jira Epic hierarchy. Maps naturally.
- ✅ **Slack digest:** posts "CY26Q2 – Operations & KTLO" summary to leadership, matches quarterly reporting convention
- ✅ **KTLO cap guardrail:** not changing this; existing 20-30% cap stays enforced
- ✅ **Story point scale:** all AI prompts already use `_build_team_standards()` — any new AI feature inherits
