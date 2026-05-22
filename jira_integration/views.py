import asyncio
import json
import logging

from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string

from core.jira_client import JiraNotConfiguredError, get_jira_client
from core.responses import inline_error, inline_success, inline_warning

from .models import TeamMember

logger = logging.getLogger(__name__)

NOT_CONFIGURED_MSG = (
    "Pace needs his Jira collar! Set JIRA_BASE_URL and JIRA_API_TOKEN in webapp/.env"
)

FORBIDDEN_JQL_PATTERNS = ["delete", "update", "insert", "drop", "truncate"]


def _sanitize_jql(jql: str) -> str:
    """Basic JQL sanitization — reject suspicious patterns."""
    jql_lower = jql.lower().strip()
    for pattern in FORBIDDEN_JQL_PATTERNS:
        if pattern in jql_lower:
            raise ValueError(f"Invalid JQL: contains forbidden keyword '{pattern}'")
    return jql.strip()


def search(request):
    """Shell page — renders the form instantly; if ?jql= is present, the
    results fragment is lazy-loaded below."""
    jql = request.GET.get("jql", "")
    return render(
        request,
        "jira_integration/search.html",
        {"jql": jql},
    )


def search_fragment(request):
    """HTMX fragment: run the JQL search and return the results table."""
    from core.jira_client import set_force_refresh
    if request.GET.get("refresh"):
        set_force_refresh(True)

    jql = request.GET.get("jql", "").strip()
    results = None
    last_fetched = None
    error_message = None

    if not jql:
        return HttpResponse("")

    try:
        jql = _sanitize_jql(jql)
        jira = get_jira_client()
        issues = asyncio.run(jira.search_jql(jql, max_results=50))
        results = [jira.extract_issue_data(i) for i in issues]
        last_fetched = jira.last_fetched
    except ValueError as e:
        error_message = str(e)
    except JiraNotConfiguredError:
        error_message = NOT_CONFIGURED_MSG
    except Exception:
        logger.exception("Jira search failed")
        error_message = "Pace lost the scent! Check your Jira connection."
    finally:
        set_force_refresh(False)

    return render(
        request,
        "jira_integration/partials/search_results.html",
        {
            "results": results,
            "jql": jql,
            "last_fetched": last_fetched,
            "error_message": error_message,
        },
    )


def sprint_board(request):
    """Sprint board shell — renders immediately. Actual sprint data loads via
    sprint_board_fragment after initial paint."""
    return render(request, "jira_integration/sprint.html", {})


def sprint_board_fragment(request):
    """HTMX fragment: fetch sprint + issues, return the board content."""
    from core.jira_client import set_force_refresh
    from core.models import TeamConfig
    from .services import build_sprint_board

    if request.GET.get("refresh"):
        set_force_refresh(True)

    board_ctx: dict = {
        "sprint": None, "columns": {}, "column_stats": {}, "sprint_health": None,
    }
    last_fetched = None
    error_message = None

    try:
        jira = get_jira_client()
        board_ctx = build_sprint_board(jira, TeamConfig.get())
        last_fetched = jira.last_fetched
    except JiraNotConfiguredError:
        error_message = NOT_CONFIGURED_MSG
    except Exception:
        logger.exception("Failed to load sprint board")
        error_message = "Pace couldn't round up the sprint board. Check Jira!"
    finally:
        set_force_refresh(False)

    return render(
        request,
        "jira_integration/partials/sprint_fragment.html",
        {
            **board_ctx,
            "last_fetched": last_fetched,
            "error_message": error_message,
        },
    )


# -------------------------------------------------------------------
# Epic Tracker
# -------------------------------------------------------------------


from .services import compute_epic_stats as _compute_epic_stats, fetch_velocity_data as _fetch_velocity_data  # noqa: E402


def epic_list(request):
    """Epic tracker shell — renders instantly. Epic data loads via fragment."""
    return render(request, "jira_integration/epic_list.html", {})


def epic_list_fragment(request):
    """HTMX fragment: fetch epics and their children, return the epic list."""
    from core.jira_client import set_force_refresh
    from core.models import TeamConfig
    from .services import build_epic_list

    if request.GET.get("refresh"):
        set_force_refresh(True)

    epics = []
    last_fetched = None
    error_message = None

    try:
        jira = get_jira_client()
        epics = build_epic_list(jira, TeamConfig.get())
        last_fetched = jira.last_fetched
    except JiraNotConfiguredError:
        error_message = NOT_CONFIGURED_MSG
    except Exception:
        logger.exception("Failed to load epics")
        error_message = "Pace couldn't fetch the epics. Check your Jira connection."
    finally:
        set_force_refresh(False)

    return render(
        request,
        "jira_integration/partials/epic_list_fragment.html",
        {"epics": epics, "last_fetched": last_fetched, "error_message": error_message},
    )


def dependencies_view(request):
    """Dependencies shell — renders instantly. Graph loads via fragment."""
    return render(request, "jira_integration/dependencies.html", {})


def dependencies_fragment(request):
    """HTMX fragment: fetch the dependency graph and render the body.

    Mirrors the epic_list_fragment pattern — mutation to
    ``set_force_refresh`` for ``?refresh=1``, catches
    ``JiraNotConfiguredError`` separately so the "Pace needs his collar"
    copy shows up, and falls back to a generic error for anything else.
    """
    from core.jira_client import set_force_refresh
    from core.models import TeamConfig
    from .services import build_dependency_graph, group_dependencies_by_node

    if request.GET.get("refresh"):
        set_force_refresh(True)

    graph: dict = {"nodes": [], "edges": []}
    rows: list = []
    stats = {"node_count": 0, "edge_count": 0, "at_risk_count": 0, "standalone_count": 0}
    last_fetched = None
    error_message = None

    try:
        jira = get_jira_client()
        graph = build_dependency_graph(jira, TeamConfig.get())
        rows = group_dependencies_by_node(graph)
        stats = {
            "node_count": len(graph["nodes"]),
            "edge_count": len(graph["edges"]),
            "at_risk_count": sum(1 for n in graph["nodes"] if n.get("is_at_risk")),
            "standalone_count": sum(
                1 for r in rows
                if not (r["blocks"] or r["blocked_by"] or r["relates"] or r["duplicates"])
            ),
        }
        last_fetched = jira.last_fetched
    except JiraNotConfiguredError:
        error_message = NOT_CONFIGURED_MSG
    except Exception:
        logger.exception("Failed to build dependency graph")
        error_message = "Pace couldn't map the dependencies. Check your Jira connection."
    finally:
        set_force_refresh(False)

    return render(
        request,
        "jira_integration/partials/dependencies_body.html",
        {
            "graph": graph,
            "rows": rows,
            "stats": stats,
            "last_fetched": last_fetched,
            "error_message": error_message,
        },
    )


def epic_detail(request, key):
    """Shell page — renders instantly; body fetches via epic_detail_fragment."""
    jira_url = f"{settings.JIRA_BASE_URL.rstrip('/')}/browse/{key}" if settings.JIRA_BASE_URL else ""
    return render(
        request,
        "jira_integration/epic_detail.html",
        {"key": key, "jira_url": jira_url},
    )


def epic_detail_fragment(request, key):
    """HTMX fragment: fetches the epic + its children and renders the body."""
    from core.jira_client import set_force_refresh
    from core.models import TeamConfig
    from .services import build_epic_detail

    if request.GET.get("refresh"):
        set_force_refresh(True)

    epic, columns, stats = None, {}, {}
    jira_url = (
        f"{settings.JIRA_BASE_URL.rstrip('/')}/browse/{key}"
        if settings.JIRA_BASE_URL else ""
    )
    error_message = None

    try:
        jira = get_jira_client()
        epic, columns, stats = build_epic_detail(jira, TeamConfig.get(), key)
    except JiraNotConfiguredError:
        error_message = NOT_CONFIGURED_MSG
    except Exception:
        logger.exception(f"Failed to load epic {key}")
        error_message = f"Pace couldn't fetch epic {key}. Check your Jira connection."
    finally:
        set_force_refresh(False)

    return render(
        request,
        "jira_integration/partials/epic_body.html",
        {
            "epic": epic,
            "columns": columns,
            "stats": stats,
            "key": key,
            "jira_url": jira_url,
            "error_message": error_message,
        },
    )


def issue_detail(request, key):
    """Shell page: renders instantly with the key + 'Open in Jira' link.
    Body fetches via issue_detail_fragment after initial paint."""
    jira_url = f"{settings.JIRA_BASE_URL.rstrip('/')}/browse/{key}" if settings.JIRA_BASE_URL else ""
    return render(
        request,
        "jira_integration/issue.html",
        {"key": key, "jira_url": jira_url},
    )


def issue_detail_fragment(request, key):
    """HTMX fragment: fetches the issue + comments + changelog and renders
    the full issue body."""
    from .models import AIReview
    from core.jira_client import set_force_refresh

    if request.GET.get("refresh"):
        set_force_refresh(True)

    issue = None
    comments = []
    attachments = []
    jira_url = (
        f"{settings.JIRA_BASE_URL.rstrip('/')}/browse/{key}"
        if settings.JIRA_BASE_URL else ""
    )
    last_fetched = None
    error_message = None

    try:
        from .services import build_issue_detail
        jira = get_jira_client()
        issue, comments, attachments = build_issue_detail(jira, key)
        last_fetched = jira.last_fetched
    except JiraNotConfiguredError:
        error_message = NOT_CONFIGURED_MSG
    except Exception:
        logger.exception(f"Failed to load issue {key}")
        error_message = f"Pace couldn't fetch issue {key}. Check your Jira connection."
    finally:
        set_force_refresh(False)

    cached_review = None
    cached_review_time = None
    try:
        latest = AIReview.objects.filter(
            issue_key=key, status=AIReview.STATUS_PROCESSED,
        ).latest()
        cached_review = latest.review_json
        cached_review_time = latest.created_at
    except AIReview.DoesNotExist:
        pass

    # If a review is actively in flight for this issue, surface it so the
    # user sees the loader on refresh instead of a stale "Refresh" button.
    from core.task_utils import find_in_flight
    in_flight_review = find_in_flight(AIReview.objects.filter(issue_key=key))

    # Service values + recent epics for inline edit dropdowns.
    from core.models import TeamConfig
    service_values = TeamConfig.get().service_values or []

    return render(
        request,
        "jira_integration/partials/issue_body.html",
        {
            "issue": issue,
            "comments": comments,
            "attachments": attachments,
            "key": key,
            "jira_url": jira_url,
            "cached_review": cached_review,
            "cached_review_time": cached_review_time,
            "in_flight_review": in_flight_review,
            "last_fetched": last_fetched,
            "error_message": error_message,
            "service_values": service_values,
        },
    )


def issue_post_comment(request, key):
    """HTMX endpoint: post a comment to a Jira issue, return the refreshed
    comments panel. Reuses the existing comments partial."""
    if request.method != "POST":
        return HttpResponse(status=405)

    body = (request.POST.get("body") or "").strip()
    if not body:
        return inline_error("Comment cannot be empty.", status=400)

    try:
        jira = get_jira_client()
        asyncio.run(jira.add_comment(key, body))
        raw_comments = asyncio.run(jira.get_comments(key))
        comments = jira.extract_comments(raw_comments)
    except JiraNotConfiguredError:
        return inline_warning(NOT_CONFIGURED_MSG, status=400)
    except Exception:
        logger.exception(f"Failed to post comment to {key}")
        return inline_error("Pace couldn't post the comment. Try again.")

    response = render(
        request,
        "jira_integration/partials/comments_panel.html",
        {"key": key, "comments": comments},
    )
    response["HX-Trigger"] = json.dumps(
        {"showToast": {"message": f"Comment posted on {key}", "type": "success"}}
    )
    return response


def issue_get_transitions(request, key):
    """HTMX endpoint: return a transition form for the given issue."""
    try:
        jira = get_jira_client()
        transitions = asyncio.run(jira.get_transitions(key))
    except JiraNotConfiguredError:
        return inline_warning(NOT_CONFIGURED_MSG, status=400)
    except Exception:
        logger.exception(f"Failed to fetch transitions for {key}")
        return inline_error("Couldn't load transitions.")
    return render(
        request,
        "jira_integration/partials/issue_transitions.html",
        {"key": key, "transitions": transitions},
    )


def issue_transition(request, key):
    """HTMX endpoint: apply a transition. Returns a refreshed status badge."""
    if request.method != "POST":
        return HttpResponse(status=405)

    transition_id = request.POST.get("transition_id", "")
    transition_name = request.POST.get("transition_name", "")
    if not transition_id:
        return inline_error("Pick a transition first.", status=400)

    try:
        jira = get_jira_client()
        asyncio.run(jira.transition_issue(key, transition_id))
    except JiraNotConfiguredError:
        return inline_warning(NOT_CONFIGURED_MSG, status=400)
    except Exception:
        logger.exception(f"Failed to transition {key}")
        return inline_error("Transition failed.")

    label = transition_name or "Updated"
    response = HttpResponse(
        render_to_string(
            "partials/status_badge.html",
            {"status": label, "element_id": f"status-badge-{key}"},
        )
    )
    response["HX-Trigger"] = json.dumps(
        {"showToast": {"message": f"{key} moved to {label}", "type": "success"}}
    )
    return response


def issue_assignee_search(request, key):
    """HTMX endpoint: search Jira users for the inline assignee picker.
    Returns a list of clickable buttons that POST the pick back to
    issue_update_field with field=assignee."""
    query = request.GET.get("q", "").strip()
    if len(query) < 2:
        return HttpResponse(
            '<p class="text-xs text-muted py-2">Type at least 2 characters.</p>'
        )
    try:
        jira = get_jira_client()
        users = asyncio.run(jira.search_users(query))
    except JiraNotConfiguredError:
        return HttpResponse(
            '<p class="text-xs text-pending py-2">Jira not configured.</p>'
        )
    except Exception:
        logger.exception("Assignee search failed for %s q=%s", key, query)
        return HttpResponse(
            '<p class="text-xs text-blocked py-2">Search failed.</p>'
        )
    return render(
        request,
        "jira_integration/partials/assignee_search_results.html",
        {"users": users, "key": key},
    )


def issue_update_field(request, key):
    """HTMX endpoint to update a single field on a Jira issue."""
    if request.method != "POST":
        return HttpResponse(status=405)

    field = request.POST.get("field", "")
    value = request.POST.get("value", "")

    from core.field_map import field_map
    fm = field_map()

    try:
        jira = get_jira_client()

        if field == "story_points":
            asyncio.run(jira.update_issue(key, {fm.story_points: int(value)}))
            return HttpResponse(
                f'<span class="text-sm text-done font-medium">{int(value)} pts (saved)</span>'
            )
        elif field in ("assignee", "reporter"):
            payload = {field: {"accountId": value}} if value else {field: None}
            asyncio.run(jira.update_issue(key, payload))
            label = request.POST.get("display_name", "") or ("Unassigned" if not value else "Updated")
            return HttpResponse(
                f'<span class="text-sm text-done">{label} (saved)</span>'
            )
        elif field == "service":
            payload = {fm.service: {"value": value}} if value else {fm.service: None}
            asyncio.run(jira.update_issue(key, payload))
            return HttpResponse(
                f'<span class="text-sm text-done">{value or "Cleared"} (saved)</span>'
            )
        elif field == "epic_key":
            # Parent link — Jira treats epic membership as a parent relation.
            payload = {"parent": {"key": value}} if value else {"parent": None}
            asyncio.run(jira.update_issue(key, payload))
            return HttpResponse(
                f'<span class="text-sm text-done">{value or "Removed"} (saved)</span>'
            )
        else:
            return inline_error("Unknown field", status=400)
    except Exception:
        logger.exception(f"Failed to update {field} on {key}")
        return inline_error(f"Failed to update {field}")


def issue_ai_review(request, key):
    """HTMX endpoint: enqueue a Claude review and return a polling fragment.

    If a review for this issue is already in flight within the last 10
    minutes, returns that wrapper instead of creating a new one.

    Under ImmediateBackend the task runs inline, so the fragment immediately
    swaps to the rendered review. Under a real backend the fragment polls.
    """
    from core.task_utils import find_in_flight
    from .models import AIReview
    from .tasks import run_ai_review_task

    if not settings.ANTHROPIC_API_KEY:
        return HttpResponse(
            '<div class="panel p-4 text-sm text-pending" '
            'style="background: var(--pending-soft); border-color: rgba(212,168,74,0.3);">'
            "Pace is not configured. Set ANTHROPIC_API_KEY in webapp/.env</div>"
        )

    review_row = find_in_flight(AIReview.objects.filter(issue_key=key))
    if review_row is None:
        review_row = AIReview.objects.create(
            issue_key=key, status=AIReview.STATUS_PENDING,
        )
        run_ai_review_task.enqueue(ai_review_id=review_row.pk)
        review_row.refresh_from_db()
    return render(
        request,
        "jira_integration/partials/ai_review_wrapper.html",
        {"review_row": review_row, "key": key},
    )


def issue_ai_review_fragment(request, pk):
    """Polling fragment for an AIReview — shows loader while pending,
    rendered review when processed, error when failed."""
    from .models import AIReview

    review_row = get_object_or_404(AIReview, pk=pk)
    return render(
        request,
        "jira_integration/partials/ai_review_wrapper.html",
        {"review_row": review_row, "key": review_row.issue_key},
    )


def _render_section(request, key, section, text):
    """Return an HTML snippet for a description or AC section in read mode."""
    if section == "description":
        return render(
            request,
            "jira_integration/partials/desc_section.html",
            {"key": key, "description": text},
        )
    elif section == "ac":
        return render(
            request,
            "jira_integration/partials/ac_section.html",
            {"key": key, "acceptance_criteria": text},
        )


def issue_apply_ai(request, key):
    """HTMX endpoint to apply an AI-suggested change to a Jira issue."""
    if request.method != "POST":
        return HttpResponse(status=405)

    fix_type = request.POST.get("fix_type", "")
    value = request.POST.get("value", "")
    return_section = request.POST.get("return_section", "")

    from core.field_map import field_map
    fm = field_map()

    try:
        jira = get_jira_client()

        if fix_type == "set_points":
            try:
                asyncio.run(jira.update_issue(key, {fm.story_points: int(value)}))
            except Exception as e:
                body = getattr(getattr(e, "response", None), "text", "") or ""
                if "cannot be set" in body or "not on the appropriate screen" in body:
                    return inline_warning(
                        f"Pace can't set points on {key} — "
                        "this issue type may not support story points. "
                        "Try editing in Jira directly."
                    )
                raise
            return inline_success(f"Set to {value} points")
        elif fix_type == "set_ac":
            ac_field_id = fm.acceptance_criteria
            paragraphs = []
            for line in value.strip().split("\n"):
                paragraphs.append({
                    "type": "paragraph",
                    "content": [{"type": "text", "text": line}] if line.strip() else [],
                })
            ac_adf = {"type": "doc", "version": 1, "content": paragraphs}
            asyncio.run(jira.update_issue(key, {ac_field_id: ac_adf}))

            if return_section:
                raw_issue = asyncio.run(jira.get_issue_full(key))
                updated = jira.extract_issue_data(raw_issue)
                return _render_section(request, key, "ac", updated.get("acceptance_criteria", ""))

            return inline_success("Applied acceptance criteria")
        elif fix_type == "set_service":
            payload = {fm.service: {"value": value}} if value else {fm.service: None}
            try:
                asyncio.run(jira.update_issue(key, payload))
            except Exception as e:
                body = getattr(getattr(e, "response", None), "text", "") or ""
                if "cannot be set" in body or "not on the appropriate screen" in body:
                    return inline_warning(
                        f"Pace can't set the service field on {key} — "
                        "it may not be on the edit screen for this issue type. "
                        "Try editing in Jira directly."
                    )
                raise
            return inline_success(f"Service set to {value or 'cleared'}")
        elif fix_type == "set_description":
            # Write to the description field
            paragraphs = []
            for line in value.strip().split("\n"):
                paragraphs.append({
                    "type": "paragraph",
                    "content": [{"type": "text", "text": line}] if line.strip() else [],
                })
            new_desc = {"type": "doc", "version": 1, "content": paragraphs}
            asyncio.run(jira.update_issue(key, {"description": new_desc}))

            # If called from the inline editor, return the refreshed section
            if return_section:
                # Re-fetch to get the updated text
                raw_issue = asyncio.run(jira.get_issue_full(key))
                updated = jira.extract_issue_data(raw_issue)
                if return_section == "description":
                    return _render_section(request, key, "description", updated["description"])
                elif return_section == "ac":
                    return _render_section(request, key, "ac", updated.get("acceptance_criteria", ""))

            label = "acceptance criteria" if fix_type == "set_ac" else "description"
            return inline_success(f"Applied {label}")
        else:
            return HttpResponse("Unknown fix type", status=400)
    except Exception:
        logger.exception(f"Failed to apply AI fix to {key}")
        return inline_error(f"Failed to update {key}")


# -------------------------------------------------------------------
# Team Workload
# -------------------------------------------------------------------


def team_workload(request):
    """Team workload shell — renders instantly. Workload + velocity data is
    loaded by team_workload_fragment via HTMX."""
    return render(request, "jira_integration/team_workload.html", {})


def team_workload_fragment(request):
    """HTMX fragment: fetch active issues + historical velocity."""
    from core.jira_client import set_force_refresh
    if request.GET.get("refresh"):
        set_force_refresh(True)

    members = TeamMember.objects.filter(active=True)

    if not members.exists():
        return render(
            request,
            "jira_integration/partials/team_workload_fragment.html",
            {"team_data": [], "unconfigured": [], "totals": {}},
        )

    configured = [m for m in members if m.jira_account_id]
    unconfigured = [m for m in members if not m.jira_account_id]
    id_to_member = {m.jira_account_id: m for m in configured}

    team_data = []
    velocity_error = None
    error_message = None
    totals = {
        "members": len(members), "issues": 0, "points": 0,
        "total_capacity": 0, "over_committed": 0,
    }
    jira = None

    if configured:
        try:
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
            raw_issues = asyncio.run(
                jira.search_jql(jql, fields=workload_fields, max_results=200)
            )
            issues = [jira.extract_issue_data(i) for i in raw_issues]

            # Group by member, then by project
            member_issues = {}
            for issue in issues:
                aid = issue["assignee_id"]
                if aid not in id_to_member:
                    continue
                project_key = issue["issue_key"].rsplit("-", 1)[0]
                member_issues.setdefault(aid, {}).setdefault(
                    project_key, []
                ).append(issue)

            # Fetch historical velocity
            velocity_data, velocity_error = _fetch_velocity_data(jira, id_to_member)

            # Build team_data list sorted by member name
            from .services import compute_member_workload
            for aid, member in sorted(id_to_member.items(), key=lambda x: x[1].name):
                projects = member_issues.get(aid, {})
                row = compute_member_workload(member, projects, velocity_data.get(aid, []))
                totals["issues"] += row["issue_count"]
                totals["points"] += row["points"]
                totals["total_capacity"] += row["capacity"]
                if row["over_committed"]:
                    totals["over_committed"] += 1
                team_data.append(row)

        except JiraNotConfiguredError:
            error_message = NOT_CONFIGURED_MSG
        except Exception:
            logger.exception("Failed to load team workload")
            error_message = "Pace couldn't round up the team workload. Check your Jira connection."

    last_fetched = jira.last_fetched if jira else None
    set_force_refresh(False)

    # Surface any in-flight capacity insight, or the latest processed one,
    # so the capacity section picks up where it left off on refresh.
    from core.task_utils import find_in_flight
    from .models import CapacityInsight
    capacity_insight = find_in_flight(CapacityInsight.objects.all()) or (
        CapacityInsight.objects.filter(status=CapacityInsight.STATUS_PROCESSED).first()
    )

    return render(
        request,
        "jira_integration/partials/team_workload_fragment.html",
        {
            "team_data": team_data,
            "unconfigured": unconfigured,
            "totals": totals,
            "last_fetched": last_fetched,
            "velocity_error": velocity_error,
            "error_message": error_message,
            "capacity_insight": capacity_insight,
        },
    )


def capacity_insights(request):
    """HTMX endpoint: enqueue a CapacityInsight + return a polling wrapper.

    Reuses an in-flight insight if one exists in the last 10 minutes to
    avoid duplicate enqueues on rapid clicks.
    """
    from core.task_utils import find_in_flight
    from .models import CapacityInsight
    from .tasks import generate_capacity_insights_task

    if not settings.ANTHROPIC_API_KEY:
        return HttpResponse(
            '<div class="panel p-4 text-sm text-pending" '
            'style="background: var(--pending-soft); border-color: rgba(212,168,74,0.3);">'
            "Pace is not configured.</div>"
        )

    insight = find_in_flight(CapacityInsight.objects.all())
    if insight is None:
        insight = CapacityInsight.objects.create(status=CapacityInsight.STATUS_PENDING)
        generate_capacity_insights_task.enqueue(insight_id=insight.pk)
        insight.refresh_from_db()
    return render(
        request,
        "jira_integration/partials/capacity_wrapper.html",
        {"insight": insight},
    )


def capacity_insights_fragment(request, pk):
    """Polling fragment for CapacityInsight status."""
    from .models import CapacityInsight

    insight = get_object_or_404(CapacityInsight, pk=pk)
    return render(
        request,
        "jira_integration/partials/capacity_wrapper.html",
        {"insight": insight},
    )


# -------------------------------------------------------------------
# Team Member Management
# -------------------------------------------------------------------


def team_members(request):
    """List all team members with add/edit/delete."""
    members = TeamMember.objects.all()
    return render(
        request, "jira_integration/team_members.html", {"members": members}
    )


def team_member_add(request):
    """Add a new team member."""
    if request.method != "POST":
        return HttpResponse(status=405)

    name = request.POST.get("name", "").strip()
    jira_account_id = request.POST.get("jira_account_id", "").strip()
    email = request.POST.get("email", "").strip()

    if not name:
        messages.error(request, "Pace needs a name for this pack member!")
        return redirect("jira_integration:team_members")

    TeamMember.objects.create(
        name=name,
        jira_account_id=jira_account_id,
        email=email,
    )
    messages.success(request, f"Pace welcomed {name} to the pack!")
    return redirect("jira_integration:team_members")


def team_member_edit(request, pk):
    """Edit a team member."""
    member = get_object_or_404(TeamMember, pk=pk)

    if request.method != "POST":
        return HttpResponse(status=405)

    member.name = request.POST.get("name", member.name).strip()
    member.jira_account_id = request.POST.get(
        "jira_account_id", member.jira_account_id
    ).strip()
    member.email = request.POST.get("email", member.email).strip()
    member.active = request.POST.get("active") == "on"
    member.sprint_capacity = int(request.POST.get("sprint_capacity", member.sprint_capacity))
    member.save()

    messages.success(request, f"Pace updated {member.name}'s info.")
    return redirect("jira_integration:team_members")


def team_member_delete(request, pk):
    """Delete a team member."""
    if request.method != "POST":
        return HttpResponse(status=405)

    member = get_object_or_404(TeamMember, pk=pk)
    name = member.name
    member.delete()
    messages.success(request, f"{name} left the pack.")
    return redirect("jira_integration:team_members")


def team_member_search_jira(request):
    """HTMX endpoint: search Jira users by name/email and return results for adding."""
    query = request.GET.get("q", "").strip()
    if len(query) < 2:
        return HttpResponse(
            '<p class="text-xs text-muted py-2">Type at least 2 characters to search.</p>'
        )

    # Get existing account IDs to mark already-added members
    existing_ids = set(
        TeamMember.objects.values_list("jira_account_id", flat=True)
    )

    try:
        jira = get_jira_client()
        users = asyncio.run(jira.search_users(query))

        for user in users:
            user["already_added"] = user["account_id"] in existing_ids

        return render(
            request,
            "jira_integration/partials/jira_user_results.html",
            {"users": users, "query": query},
        )
    except JiraNotConfiguredError:
        return HttpResponse(
            '<p class="text-xs text-pending py-2">Jira not configured.</p>'
        )
    except Exception:
        logger.exception("Jira user search failed for query: %s", query)
        return HttpResponse(
            '<p class="text-xs text-blocked py-2">Search failed. Check Jira connection.</p>'
        )
