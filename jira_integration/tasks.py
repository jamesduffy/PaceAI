import logging

from django.tasks import task

from core.task_utils import run_async, track_status

logger = logging.getLogger(__name__)


@task()
def run_ai_review_task(ai_review_id: int) -> int:
    """Fetch the Jira issue + comments and ask Claude to review the story.

    The caller has already created an AIReview row with `issue_key` set and
    `status=pending`. This task transitions it through processing/processed.
    """
    from core.claude_client import _build_team_standards, get_claude_client
    from core.jira_client import get_jira_client

    from .models import AIReview

    review_row = AIReview.objects.get(pk=ai_review_id)
    key = review_row.issue_key

    with track_status(review_row):
        jira = get_jira_client()

        async def _fetch():
            raw_issue = await jira.get_issue_full(key)
            raw_comments = await jira.get_comments(key)
            return raw_issue, raw_comments

        raw_issue, raw_comments = run_async(_fetch())
        issue = jira.extract_issue_data(raw_issue, include_changelog=True)
        comments = jira.extract_comments(raw_comments)

        comments_text = "(no comments)"
        if comments:
            lines = []
            for c in comments:
                date_str = c["created_dt"].strftime("%Y-%m-%d %H:%M") if c.get("created_dt") else ""
                lines.append(f"[{date_str}] {c['author']}: {c['body']}")
            comments_text = "\n".join(lines)

        history_text = ""
        if issue.get("history"):
            hist_lines = []
            for h in issue["history"][:10]:
                hist_lines.append(
                    f"[{h['date'][:10]}] {h['author']}: {h['field']} "
                    f'"{h["from_value"][:30]}" -> "{h["to_value"][:30]}"'
                )
            history_text = "\n".join(hist_lines)

        claude = get_claude_client()
        prompt = (
            f"Review this Jira story and suggest specific improvements. "
            f"Use the comments and history for additional context about what's "
            f"been discussed and what work has been done.\n\n"
            f"## Issue Details\n"
            f"Key: {issue['issue_key']}\n"
            f"Summary: {issue['summary']}\n"
            f"Type: {issue['issue_type']}\n"
            f"Status: {issue['status']}\n"
            f"Story Points: {issue['story_points'] or 'Not set'}\n"
            f"Assignee: {issue['assignee'] or 'Unassigned'}\n"
            f"Epic: {issue['epic_key'] or 'None'}"
            + (f" ({issue['epic_summary']})" if issue.get('epic_summary') else "") + "\n"
            f"Sprint: {issue['sprint_name'] or 'None'}\n"
            f"Service: {issue['service_field'] or 'Not set'}\n"
            f"Labels: {', '.join(issue.get('labels', [])) or 'None'}\n"
            f"Created: {issue['created']}\n"
            f"Updated: {issue['updated']}\n\n"
            f"## Description\n{issue['description'] or '(empty)'}\n\n"
            f"## Comments ({len(comments)})\n{comments_text}\n\n"
        )
        if history_text:
            prompt += f"## Recent History\n{history_text}\n\n"

        prompt += (
            f"{_build_team_standards()}"
            f"- Description should explain why and what, not just the title restated.\n"
            f"- Use comments to understand real scope — if discussion reveals complexity, "
            f"points should reflect that.\n\n"
            f"Respond in JSON with:\n"
            f'- "points_assessment": string or null (if points seem wrong based on scope/comments, explain why and suggest a value)\n'
            f'- "suggested_points": number or null\n'
            f'- "description_improvements": string or null (improved description incorporating context from comments)\n'
            f'- "suggested_ac": string or null (acceptance criteria if missing/weak, informed by comment discussion. '
            f"Do NOT include a heading like 'Acceptance Criteria' — just the criteria themselves. "
            f"Format as a plain numbered list like '1. First criterion\\n2. Second criterion' — no markdown checkboxes, no bullet points. "
            f"This will be pasted directly into a Jira field.)\n"
            f'- "suggested_service": string or null (if the service field is wrong or missing, provide the exact value from the allowed list; otherwise null)\n'
            f'- "other_suggestions": string[] (list of other improvements, excluding service/points/description/AC which have dedicated fields)\n\n'
            f"IMPORTANT: Respond ONLY with valid JSON. No markdown."
        )

        response = claude._call(
            "You are a TPM assistant reviewing Jira stories for quality and completeness.",
            prompt,
            claude.sonnet_model,
            feature="issue_ai_review",
        )
        review_json = claude._parse_json_response(
            response,
            required_keys=[
                "points_assessment", "suggested_points",
                "description_improvements", "suggested_ac",
                "suggested_service", "other_suggestions",
            ],
        )
        review_json["issue_snapshot"] = issue  # the partial renders from this

        review_row.review_json = review_json
        review_row.save(update_fields=["review_json"])

    return review_row.pk


@task()
def generate_capacity_insights_task(insight_id: int) -> int:
    """Build team capacity recommendations.

    Snapshots each member's current load + velocity history, passes the
    structured context to Claude, and stores the analysis JSON on the row.
    """
    from core.claude_client import get_claude_client
    from core.jira_client import get_jira_client

    from .models import CapacityInsight, TeamMember
    from .services import fetch_velocity_data

    insight = CapacityInsight.objects.get(pk=insight_id)
    with track_status(insight):
        members = TeamMember.objects.filter(active=True)
        configured = [m for m in members if m.jira_account_id]
        id_to_member = {m.jira_account_id: m for m in configured}

        if not id_to_member:
            insight.analysis_json = {"error": "No team members with Jira account IDs configured."}
            insight.save(update_fields=["analysis_json"])
            return insight.pk

        jira = get_jira_client()
        id_list = ", ".join(f'"{aid}"' for aid in id_to_member)
        jql = (
            f"assignee IN ({id_list}) "
            f"AND statusCategory != Done "
            f"ORDER BY updated DESC"
        )
        from core.field_map import field_map
        fm = field_map()
        workload_fields = [
            "summary", "status", "issuetype", "assignee",
            fm.story_points, fm.story_points_common,
            "sprint", "parent", "labels",
        ]
        raw_issues = run_async(
            jira.search_jql(jql, fields=workload_fields, max_results=200)
        )
        issues = [jira.extract_issue_data(i) for i in raw_issues]

        current_load = {}
        for issue in issues:
            aid = issue["assignee_id"]
            if aid in id_to_member:
                current_load.setdefault(aid, 0)
                current_load[aid] += issue.get("story_points") or 0

        velocity_data, _ = fetch_velocity_data(jira, id_to_member)

        member_context = []
        for aid, member in sorted(id_to_member.items(), key=lambda x: x[1].name):
            v = velocity_data.get(aid, [])
            sprints_with_work = [s for s in v if s["completed"] > 0]
            member_context.append({
                "name": member.name,
                "capacity_target": member.sprint_capacity,
                "current_load": round(current_load.get(aid, 0), 1),
                "velocity_history": [
                    {
                        "sprint": s["name"],
                        "completed": s["completed"],
                        "planned": s["planned"],
                        "unplanned": s["unplanned"],
                    }
                    for s in v
                ],
                "avg_velocity": (
                    round(sum(s["completed"] for s in sprints_with_work) / len(sprints_with_work), 1)
                    if sprints_with_work else 0
                ),
            })

        insight.member_context = member_context

        if not any(m["avg_velocity"] > 0 for m in member_context):
            insight.analysis_json = {
                "error": "No velocity history available yet. "
                         "Complete a few sprints first so Pace can analyze trends.",
            }
            insight.save(update_fields=["member_context", "analysis_json"])
            return insight.pk

        claude = get_claude_client()
        analysis = claude.analyze_capacity({"members": member_context})
        insight.analysis_json = analysis
        insight.save(update_fields=["member_context", "analysis_json"])

    return insight.pk
