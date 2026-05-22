import logging
import re

from django.conf import settings

from core.claude_client import ClaudeNotConfiguredError, _build_team_standards, get_claude_client
from core.jira_client import get_jira_client

logger = logging.getLogger(__name__)

# Severity levels
BLOCKER = "BLOCKER"
WARNING = "WARNING"
SUGGESTION = "SUGGESTION"


def _description_contains_ac_markers(desc: str) -> bool:
    """True if the description has AC-shaped text (GWT, checklists, or a
    heading). Used to surface a 'move AC to the dedicated field' finding —
    not to accept description-embedded AC as valid."""
    if not desc:
        return False
    if re.search(r"acceptance criteria", desc, re.IGNORECASE):
        return True
    # Count distinct GWT verbs (Given/When/Then). 2+ distinct signals AC
    # regardless of whether they're on separate lines or inline.
    distinct_verbs = set(
        m.lower() for m in re.findall(r"\b(Given|When|Then)\b", desc, re.IGNORECASE)
    )
    if len(distinct_verbs) >= 2:
        return True
    if re.search(r"- \[ \]", desc) or re.search(r"\* \[ \]", desc):
        return True
    return False


def check_story_quality(issue_data: dict) -> list[dict]:
    """Run quality checks on a single story. Returns list of findings with fix suggestions."""
    from core.models import TeamConfig
    config = TeamConfig.get()

    findings = []
    issue_type = issue_data.get("issue_type", "").lower()
    is_task = issue_type == "task"
    is_story = issue_type in ("story", "")

    # 0. Issue Type validation — Tasks vs Stories
    points = issue_data.get("story_points")
    desc = issue_data.get("description", "")

    if is_task and points:
        findings.append({
            "severity": WARNING,
            "check": "Issue Type",
            "message": f"Tasks should not have story points ({int(points)} pts assigned). Tasks are small, tactical items. Consider converting to a Story if this has an actionable deliverable.",
            "fix_type": None,
        })

    if is_task and desc and len(desc) > 500:
        findings.append({
            "severity": SUGGESTION,
            "check": "Issue Type",
            "message": "This Task has a long description — it may be complex enough to be a Story with acceptance criteria and story points.",
            "fix_type": None,
        })

    # 1. Story Points (only required for Stories, not Tasks)
    if not is_task:
        if not points:
            findings.append({
                "severity": BLOCKER,
                "check": "Story Points",
                "message": "No story points assigned.",
                "fix_type": "set_points",
            })
        elif points >= config.point_blocker_threshold:
            findings.append({
                "severity": BLOCKER,
                "check": "Story Points",
                "message": f"Story is {int(points)} points — must be broken down before sprint.",
                "fix_type": None,
            })
        elif points >= config.point_warning_threshold:
            findings.append({
                "severity": WARNING,
                "check": "Story Points",
                "message": f"Story is {int(points)} points — consider breaking down.",
                "fix_type": None,
            })
        elif config.point_scale and int(points) not in [int(p) for p in config.point_scale]:
            scale_str = ", ".join(str(p) for p in config.point_scale)
            findings.append({
                "severity": WARNING,
                "check": "Story Points",
                "message": f"Story is {int(points)} points — not a Fibonacci value. Valid values: {scale_str}.",
                "fix_type": "set_points",
            })

    # 2. Acceptance Criteria (required for Stories, not Tasks).
    # AC lives strictly in the dedicated custom field. Description-embedded
    # AC is a migration problem, not a pass — surfaced as a WARNING with
    # fix_type=migrate_ac so the user can one-click move it to the right place.
    ac = (issue_data.get("acceptance_criteria") or "").strip()
    if not is_task:
        if not ac and _description_contains_ac_markers(desc):
            findings.append({
                "severity": WARNING,
                "check": "Acceptance Criteria",
                "message": "Acceptance criteria detected in description — move it to the dedicated AC field.",
                "fix_type": "migrate_ac",
            })
        elif not ac:
            findings.append({
                "severity": BLOCKER,
                "check": "Acceptance Criteria",
                "message": "No acceptance criteria found.",
                "fix_type": "draft_ac",
            })

    # 3. Service Field
    if not issue_data.get("service_field"):
        findings.append({
            "severity": WARNING,
            "check": "Service Field",
            "message": "Service field is empty — required for quarterly reporting.",
            "fix_type": None,
        })

    # 4. Epic Link
    if not issue_data.get("epic_key"):
        findings.append({
            "severity": WARNING,
            "check": "Epic Link",
            "message": "Not linked to an epic — orphan stories break reporting.",
            "fix_type": None,
        })

    # 5. Summary Quality
    summary = issue_data.get("summary", "")
    if summary and not summary[0].isupper():
        findings.append({
            "severity": SUGGESTION,
            "check": "Summary",
            "message": "Summary should start with an action verb (e.g., 'Implement...', 'Fix...').",
            "fix_type": None,
        })

    # 6. Description Presence
    if not desc.strip():
        findings.append({
            "severity": WARNING,
            "check": "Description",
            "message": "No description provided.",
            "fix_type": "draft_description",
        })

    return findings


def generate_recommendations(stories: list[dict]) -> list[dict]:
    """Use Claude to generate specific recommendations for stories with issues."""
    try:
        claude = get_claude_client()
    except ClaudeNotConfiguredError:
        logger.warning("Pace not configured — skipping recommendations")
        return stories

    # Only generate recommendations for stories that need work
    stories_needing_work = [s for s in stories if s["findings"]]
    if not stories_needing_work:
        return stories

    from core.models import TeamConfig
    config = TeamConfig.get()
    service_values = get_service_values()
    point_scale = config.point_scale or [1, 2, 3, 5, 8, 13]
    scale_str = ", ".join(str(p) for p in point_scale)

    # Chunk stories into batches so no single Claude call hits the output-token
    # cap. A recommendation with full AC/description draft can easily run
    # ~400 tokens per story — 15 per batch keeps us comfortably under 8192.
    BATCH_SIZE = 15
    all_recs = []
    for batch_start in range(0, len(stories_needing_work), BATCH_SIZE):
        batch = stories_needing_work[batch_start : batch_start + BATCH_SIZE]
        batch_lines = []
        for s in batch:
            checks_failing = [f["check"] for f in s["findings"]]
            batch_lines.append(
                f"- {s['issue_key']}: \"{s['summary']}\" "
                f"(epic: {s.get('epic_key', 'none')}, "
                f"missing: {', '.join(checks_failing)})"
            )

        batch_prompt = (
            "For each Jira story below, provide a brief, specific recommendation "
            "to fix the issues. If story points are missing or not on the Fibonacci scale, "
            f"suggest a point value from the team's scale: {scale_str}. "
            "suggested_points MUST be one of these values or null. "
            "If acceptance criteria are missing, draft 2-3 plain bullet points (use '- ' prefix, never '- [ ]' checkboxes). "
            "If description is missing, draft a 1-2 sentence description. "
            "If service field is missing, suggest one from the allowed values based "
            "on what the story is about.\n\n"
            f"Allowed service values: {', '.join(service_values)}\n\n"
            "Respond as a JSON array where each element has:\n"
            '- "key": the issue key\n'
            '- "suggested_points": number or null\n'
            '- "suggested_ac": string or null (acceptance criteria text)\n'
            '- "suggested_description": string or null\n'
            '- "suggested_service": string or null (must be one of the allowed values exactly)\n'
            '- "recommendation": string (one line summary of what to fix)\n\n'
            "Stories:\n" + "\n".join(batch_lines) + "\n\n"
            "IMPORTANT: Respond ONLY with valid JSON array. No markdown."
        )

        try:
            response = claude._call(
                "You are a TPM assistant helping improve Jira story quality for sprint readiness.",
                batch_prompt,
                claude.sonnet_model,
                max_tokens=8192,
                feature="story_audit_recommendations",
            )
            recs = claude._parse_json_response(response, expect_list=True)
            all_recs.extend(recs)
        except Exception:
            logger.exception(
                "Failed to generate recommendations for batch starting at %d", batch_start
            )
            # Keep going — other batches may still succeed.

    rec_by_key = {r["key"]: r for r in all_recs}
    for story in stories:
        rec = rec_by_key.get(story["issue_key"])
        if rec:
            story["suggested_points"] = rec.get("suggested_points")
            story["suggested_ac"] = rec.get("suggested_ac")
            story["suggested_description"] = rec.get("suggested_description")
            story["suggested_service"] = rec.get("suggested_service")
            story["recommendation"] = rec.get("recommendation", "")

    return stories


async def get_available_sprints() -> list[dict]:
    """Fetch active and future sprints for the project board."""
    jira = get_jira_client()
    boards = await jira.get_boards(jira.project_key)
    if not boards:
        return []

    board_id = boards[0]["id"]
    sprints = []

    for state in ["active", "future"]:
        batch = await jira.get_sprints(board_id, state=state)
        for s in batch:
            sprints.append({
                "id": s["id"],
                "name": s.get("name", ""),
                "state": s.get("state", state),
                "start": s.get("startDate", ""),
                "end": s.get("endDate", ""),
            })

    return sprints


async def audit_stories(scope: str, scope_value: str = "") -> dict:
    """Audit stories against quality standards with AI recommendations."""
    from core.models import TeamConfig
    config = TeamConfig.get()

    jira = get_jira_client()

    # Build JQL based on scope
    if scope == "sprint" and scope_value:
        jql = f"project = {jira.project_key} AND sprint = {scope_value} ORDER BY rank"
    elif scope == "epic" and scope_value:
        jql = f'"Epic Link" = {scope_value} ORDER BY rank'
    elif scope == "backlog":
        closed = ", ".join(config.safe_closed_statuses())
        jql = (
            f"project = {jira.project_key} AND sprint is EMPTY "
            f"AND status NOT IN ({closed}) ORDER BY rank"
        )
    elif scope == "jql" and scope_value:
        jql = scope_value
    else:
        jql = (
            f"project = {jira.project_key} AND sprint in openSprints() "
            f"ORDER BY rank"
        )

    issues = await jira.search_jql(jql, max_results=100)

    results = []
    ready_count = 0
    needs_work_count = 0

    for issue in issues:
        data = jira.extract_issue_data(issue)
        findings = check_story_quality(data)

        has_blocker = any(f["severity"] == BLOCKER for f in findings)
        if has_blocker:
            needs_work_count += 1
        else:
            ready_count += 1

        # When AC is in the description only, pre-extract it so the audit UI
        # can offer a one-click move with the text pre-filled.
        extracted_desc_ac = ""
        if any(f.get("fix_type") == "migrate_ac" for f in findings):
            extracted_desc_ac = jira._extract_ac_from_description(issue.get("fields", {}))

        results.append({
            "issue_key": data["issue_key"],
            "summary": data["summary"],
            "status": data["status"],
            "story_points": data["story_points"],
            "assignee": data["assignee"],
            "epic_key": data["epic_key"],
            "service_field": data["service_field"],
            "description": data["description"] or "",
            "description_preview": data["description"][:200] if data["description"] else "",
            "findings": findings,
            "has_blocker": has_blocker,
            "extracted_desc_ac": extracted_desc_ac,
            # Recommendation fields (populated by generate_recommendations)
            "suggested_points": None,
            "suggested_ac": None,
            "suggested_description": None,
            "suggested_service": None,
            "recommendation": "",
        })

    # Check summaries
    check_summary = {}
    all_findings = [f for r in results for f in r["findings"]]
    for check_name in ["Story Points", "Acceptance Criteria", "Service Field", "Epic Link", "Description", "Summary"]:
        total = len(results)
        fail = sum(1 for f in all_findings if f["check"] == check_name)
        check_summary[check_name] = {"pass": total - fail, "fail": fail}

    # Scope label
    if scope == "sprint" and scope_value:
        scope_label = f"Sprint {scope_value}"
    elif scope == "epic" and scope_value:
        scope_label = f"Epic: {scope_value}"
    elif scope == "backlog":
        scope_label = "Backlog"
    elif scope == "jql":
        scope_label = f"JQL: {scope_value}"
    else:
        scope_label = "Active Sprints"

    return {
        "scope": scope_label,
        "total": len(results),
        "ready": ready_count,
        "needs_work": needs_work_count,
        "stories": results,
        "check_summary": check_summary,
    }


async def apply_story_points(issue_key: str, points: int) -> None:
    """Apply story points to a Jira issue."""
    from core.field_map import field_map
    jira = get_jira_client()
    await jira.update_issue(issue_key, {field_map().story_points: int(points)})


def _text_to_adf(text: str) -> dict:
    """Convert plain text to Atlassian Document Format."""
    paragraphs = []
    for line in text.strip().split("\n"):
        paragraphs.append({
            "type": "paragraph",
            "content": [{"type": "text", "text": line}] if line.strip() else [],
        })
    return {"type": "doc", "version": 1, "content": paragraphs}


async def apply_description(issue_key: str, text: str) -> None:
    """Set the description on a Jira issue."""
    jira = get_jira_client()
    await jira.update_issue(issue_key, {"description": _text_to_adf(text)})


async def apply_acceptance_criteria(issue_key: str, text: str) -> None:
    """Set the acceptance criteria custom field on a Jira issue."""
    from core.field_map import field_map
    jira = get_jira_client()
    await jira.update_issue(
        issue_key, {field_map().acceptance_criteria: _text_to_adf(text)}
    )


async def apply_service(issue_key: str, service_value: str) -> None:
    """Set the Service field on a Jira issue."""
    from core.field_map import field_map
    jira = get_jira_client()
    await jira.update_issue(
        issue_key, {field_map().service: {"value": service_value}}
    )


def get_service_values():
    from core.models import TeamConfig
    return TeamConfig.get().service_values


# -------------------------------------------------------------------
# Story Creator
# -------------------------------------------------------------------


async def get_recent_epics() -> list[dict]:
    """Fetch recent epics for the project."""
    from core.models import TeamConfig
    config = TeamConfig.get()

    jira = get_jira_client()
    jql = (
        f"project = {jira.project_key} AND issuetype = {config.epic_issue_type} "
        f"AND statusCategory != Done ORDER BY updated DESC"
    )
    raw = await jira.search_jql(
        jql,
        fields=["summary", "status"],
        max_results=30,
    )
    return [
        {
            "key": issue.get("key", ""),
            "summary": issue.get("fields", {}).get("summary", ""),
            "status": (issue.get("fields", {}).get("status") or {}).get("name", ""),
        }
        for issue in raw
    ]


async def create_jira_story(
    summary: str,
    description: str,
    acceptance_criteria: str,
    story_points: int | None,
    service: str,
    epic_key: str,
    sprint_id: int | None,
) -> dict:
    """Create a new story in Jira with all required fields.

    Some fields (service, epic link) can't be set on the create screen,
    so we create the issue first, then update those fields separately.
    """
    jira = get_jira_client()

    from core.field_map import field_map
    fm = field_map()

    # Fields that can be set on create
    create_fields = {}
    if story_points:
        create_fields[fm.story_points] = int(story_points)
    if acceptance_criteria:
        create_fields[fm.acceptance_criteria] = _text_to_adf(acceptance_criteria)

    result = await jira.create_issue(
        project=jira.project_key,
        issue_type="Story",
        summary=summary,
        description=description,
        **create_fields,
    )

    issue_key = result.get("key", "")

    # Fields that must be set via update (not on the create screen).
    # Set parent/epic separately so a service field screen restriction can't
    # block the epic link.
    if epic_key:
        try:
            await jira.update_issue(issue_key, {"parent": {"key": epic_key}})
        except Exception:
            logger.warning("Created %s but failed to set parent/epic %s", issue_key, epic_key)

    if service:
        try:
            await jira.update_issue(issue_key, {fm.service: {"value": service}})
        except Exception as e:
            body = getattr(getattr(e, "response", None), "text", "") or ""
            if "cannot be set" in body or "not on the appropriate screen" in body:
                logger.info("Created %s: service field not on edit screen, skipping", issue_key)
            else:
                logger.warning("Created %s but failed to set service field", issue_key)

    # Sprint assignment uses the Agile API
    if sprint_id:
        try:
            await jira._post(
                f"/rest/agile/1.0/sprint/{sprint_id}/issue",
                {"issues": [issue_key]},
            )
        except Exception:
            logger.warning("Created %s but failed to assign to sprint %s", issue_key, sprint_id)

    return result


# -------------------------------------------------------------------
# Backlog Review (strategic AI analysis)
# -------------------------------------------------------------------

def _get_backlog_review_prompt():
    return (
        "You are a TPM assistant reviewing a Jira backlog for a Cloud & Platform Services team.\n\n"
        f"{_build_team_standards()}\n"
        "Analyze this backlog and produce a structured assessment. Be specific — name ticket keys, "
        "suggest concrete actions.\n\n"
        "Respond with a JSON object containing:\n\n"
        '1. "status_issues": [{"key": str, "summary": str, "current_status": str, "recommendation": str}]\n'
        '   Stories in the backlog that are NOT in "To Do" status. Backlog items should all be "To Do".\n'
        '   If status is "In Progress" or "In Review", that\'s a problem — they should be in a sprint.\n\n'
        '2. "high_priority": [{"key": str, "summary": str, "reason": str, "suggested_sprint": str}]\n'
        "   Stories that should be prioritized for the next sprint. Explain why and suggest which upcoming sprint.\n"
        "   Look for: blockers to other work, time-sensitive items, dependencies that need to unblock teams.\n\n"
        '3. "duplicates_or_combine": [{"keys": [str], "summaries": [str], "reason": str, "action": str}]\n'
        "   Groups of stories that appear to be duplicates, overlap significantly, or could be combined\n"
        "   into a single story. Explain what's similar and what action to take.\n\n"
        '4. "stale_or_irrelevant": [{"key": str, "summary": str, "created": str, "reason": str}]\n'
        "   Stories that may no longer be relevant — very old, vague, overtaken by events, or unclear\n"
        "   purpose. Suggest whether to close, clarify, or keep.\n\n"
        '5. "sprint_recommendations": [{"sprint_name": str, "stories": [{"key": str, "summary": str, '
        '"points": int|null}], "total_points": int, "rationale": str}]\n'
        "   Concrete sprint placement recommendations. Group stories into logical sprint-sized batches\n"
        "   that respect dependencies and make thematic sense. Keep total points in a reasonable sprint range.\n\n"
        '6. "summary": str\n'
        "   A 2-3 sentence executive summary of backlog health. How many stories are ready, what are the\n"
        "   biggest risks, and what's the #1 thing the TPM should do next.\n\n"
        "IMPORTANT: Respond ONLY with valid JSON. No markdown, no explanation outside the JSON."
    )


async def analyze_backlog(sprint_context: bool = True) -> dict:
    """Fetch backlog stories and run AI-powered strategic analysis.

    Returns a dict with the analysis results and raw story data.
    """
    from core.models import TeamConfig
    config = TeamConfig.get()

    jira = get_jira_client()

    # Fetch backlog stories (not in any sprint, not Done)
    closed = ", ".join(config.safe_closed_statuses())
    backlog_jql = (
        f"project = {jira.project_key} AND sprint is EMPTY "
        f"AND status NOT IN ({closed}) AND issuetype IN ({config.story_issue_type}, Task) ORDER BY rank"
    )
    raw_issues = await jira.search_jql_all(backlog_jql)
    stories = [jira.extract_issue_data(issue) for issue in raw_issues]

    # Fetch sprint context (active + future) for placement recommendations
    sprints = []
    sprint_stories_by_sprint = {}
    if sprint_context:
        try:
            boards = await jira.get_boards(jira.project_key)
            if boards:
                board_id = boards[0]["id"]
                for state in ["active", "future"]:
                    batch = await jira.get_sprints(board_id, state=state)
                    for s in batch:
                        sprint_info = {
                            "id": s["id"],
                            "name": s.get("name", ""),
                            "state": s.get("state", state),
                            "start": s.get("startDate", ""),
                            "end": s.get("endDate", ""),
                        }
                        sprints.append(sprint_info)
                        # Fetch current load for each sprint
                        try:
                            issues = await jira.get_sprint_issues(s["id"])
                            total_pts = sum(
                                (jira.extract_issue_data(i).get("story_points") or 0)
                                for i in issues
                            )
                            sprint_info["current_points"] = total_pts
                            sprint_info["issue_count"] = len(issues)
                        except Exception:
                            sprint_info["current_points"] = 0
                            sprint_info["issue_count"] = 0
        except Exception:
            logger.debug("Could not fetch sprint context for backlog review")

    # Run quality checks on each story
    for story in stories:
        story["findings"] = check_story_quality(story)
        story["has_blocker"] = any(
            f["severity"] == BLOCKER for f in story["findings"]
        )

    # Count stats — "To Do" is the first workflow status
    todo_status = config.safe_workflow_statuses()[0]
    status_issues = [s for s in stories if s["status"] != todo_status]
    ready_count = sum(1 for s in stories if not s["has_blocker"])
    needs_work_count = sum(1 for s in stories if s["has_blocker"])

    # Build AI prompt context — limit to top 50 stories by rank to avoid
    # exceeding token limits on large backlogs.
    ai_limit = 50
    ai_stories = stories[:ai_limit]
    story_summaries = []
    for s in ai_stories:
        checks_failing = [f["check"] for f in s["findings"]] if s["findings"] else []
        story_summaries.append(
            f"- {s['issue_key']}: \"{s['summary']}\" "
            f"(status: {s['status']}, points: {s['story_points'] or 'none'}, "
            f"assignee: {s['assignee'] or 'unassigned'}, "
            f"epic: {s['epic_key'] or 'none'}, "
            f"service: {s['service_field'] or 'none'}, "
            f"created: {s['created']}, updated: {s['updated']}, "
            f"desc: \"{(s['description'] or '')[:150]}\")"
            + (f" [quality issues: {', '.join(checks_failing)}]" if checks_failing else "")
        )

    sprint_context_text = ""
    if sprints:
        sprint_lines = []
        for sp in sprints:
            sprint_lines.append(
                f"- {sp['name']} ({sp['state']}, "
                f"{sp.get('current_points', '?')} pts / "
                f"{sp.get('issue_count', '?')} issues)"
            )
        sprint_context_text = (
            "\n\nCurrent/upcoming sprints:\n" + "\n".join(sprint_lines)
        )

    showing_note = f"Showing top {min(len(stories), ai_limit)} of {len(stories)} total backlog stories."
    user_message = (
        f"Backlog: {len(stories)} stories ({showing_note})\n\n"
        + "\n".join(story_summaries)
        + sprint_context_text
    )

    # Call Claude for strategic analysis
    ai_analysis = None
    try:
        import json as json_mod
        claude = get_claude_client()
        response = claude._call(
            _get_backlog_review_prompt(),
            user_message,
            claude.opus_model,
            max_tokens=8192,
            feature="backlog_review",
        )
        ai_analysis = claude._parse_json_response(
            response,
            required_keys=[
                "status_issues", "high_priority", "duplicates_or_combine",
                "stale_or_irrelevant", "sprint_recommendations", "summary",
            ],
        )
    except ClaudeNotConfiguredError:
        logger.warning("Pace not configured — skipping backlog AI analysis")
    except Exception:
        logger.exception("Failed to generate backlog analysis")

    return {
        "total": len(stories),
        "ready": ready_count,
        "needs_work": needs_work_count,
        "status_issue_count": len(status_issues),
        "stories": stories,
        "sprints": sprints,
        "ai_analysis": ai_analysis,
    }
