---
name: Budget guardrail pattern
description: How to shape cost/rate guardrails in PaceAI so error-handling paths stay uniform and health endpoints remain reachable
type: feedback
---

For AI/Jira guardrails in PaceAI, route every enforcement check through the single `_call` choke point rather than sprinkling checks across feature-specific methods.

**Why:** James specified this explicitly for the Claude monthly-budget guardrail — all `ClaudeClient` methods funnel through `_call`, so putting the check there covers every feature without touching call sites. Also, he asked `ClaudeBudgetExceededError` to subclass `ClaudeNotConfiguredError` *intentionally*, so existing `except ClaudeNotConfiguredError` blocks continue to work as a uniform "AI unavailable" surface.

**How to apply:**
- Put the new guardrail check as a helper (`_enforce_budget`, `_enforce_rate_limit`, etc.) called at the top of `_call` (before `self.client.messages.create`).
- Always bypass for `feature == "health_check"` — the Settings health card must stay reachable so the user can see *why* AI is offline.
- Wrap the guardrail read (DB / cache) in try/except Exception and fall through on failure — a broken guardrail must never take down a working API call.
- Make the new exception subclass `ClaudeNotConfiguredError` so all existing `except` clauses keep matching.
- User-facing message must say "Pace", not "Claude", and include the actionable remediation ("Raise the cap in Settings or wait for next month").
