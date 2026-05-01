"""Pure helpers extracted from views.py — nothing that touches `request` or
returns an HttpResponse lives here. Keeps views.py focused on HTTP handling
and lets the business logic be unit-tested directly.
"""
import asyncio
import logging

from core.task_utils import run_async

logger = logging.getLogger(__name__)


def compute_epic_stats(jira, children) -> dict:
    """Compute progress stats from an epic's child issues.

    `children` is a list of raw Jira issue dicts (from get_epic_children).
    Returns points + counts split by done / in-progress / todo, plus an
    overall progress percentage.
    """
    from core.models import TeamConfig
    config = TeamConfig.get()

    total_points = 0
    done_points = 0
    in_progress_points = 0
    todo_points = 0
    done_count = 0
    in_progress_count = 0
    todo_count = 0
    todo_status = config.safe_workflow_statuses()[0]

    for issue in children:
        data = jira.extract_issue_data(issue)
        pts = data.get("story_points") or 0
        status = data.get("status", "")
        total_points += pts

        if status in config.safe_done_statuses():
            done_points += pts
            done_count += 1
        elif status != todo_status:
            in_progress_points += pts
            in_progress_count += 1
        else:
            todo_points += pts
            todo_count += 1

    progress_percent = round(done_points / total_points * 100) if total_points else 0

    return {
        "total_points": total_points,
        "done_points": done_points,
        "in_progress_points": in_progress_points,
        "todo_points": todo_points,
        "progress_percent": progress_percent,
        "story_count": len(children),
        "done_count": done_count,
        "in_progress_count": in_progress_count,
        "todo_count": todo_count,
    }


async def _gather_velocity(jira, num_sprints):
    """Single-event-loop velocity fetch — boards + sprint list sequentially
    (the second depends on the first), then per-sprint issues concurrently
    via asyncio.gather."""
    boards = await jira.get_boards(jira.project_key)
    if not boards:
        return []

    closed_sprints = await jira.get_sprints(boards[0]["id"], state="closed")
    closed_sprints.sort(key=lambda s: s.get("endDate", ""), reverse=True)
    recent = closed_sprints[:num_sprints]

    issue_lists = await asyncio.gather(
        *(jira.get_sprint_issues(sprint["id"]) for sprint in recent)
    )
    return list(zip(recent, issue_lists))


def fetch_velocity_data(jira, id_to_member, num_sprints: int = 4):
    """Fetch historical velocity per team member across the last N closed
    sprints. Returns ``(velocity_by_member, error_message | None)``.

    Parallelizes the per-sprint issue fetches so the call is O(1) round-trips
    from the caller's perspective (was N+1 sequential fetches before).
    """
    from core.models import TeamConfig
    config = TeamConfig.get()

    velocity = {aid: [] for aid in id_to_member}

    try:
        sprint_issues_pairs = run_async(_gather_velocity(jira, num_sprints))
    except Exception:
        logger.debug("Could not fetch velocity data", exc_info=True)
        return {aid: [] for aid in id_to_member}, "Could not load velocity data"

    for sprint, sprint_issues in sprint_issues_pairs:
        for issue in sprint_issues:
            data = jira.extract_issue_data(issue)
            if data["status"] not in config.safe_done_statuses():
                continue
            aid = data["assignee_id"]
            if aid not in id_to_member:
                continue
            pts = data.get("story_points") or 0
            labels = [l.lower() for l in data.get("labels", [])]
            is_unplanned = config.unplanned_label.lower() in labels

            member_sprints = velocity[aid]
            sprint_entry = next(
                (s for s in member_sprints if s["id"] == sprint["id"]),
                None,
            )
            if not sprint_entry:
                sprint_entry = {
                    "id": sprint["id"],
                    "name": sprint.get("name", ""),
                    "completed": 0,
                    "planned": 0,
                    "unplanned": 0,
                }
                member_sprints.append(sprint_entry)

            sprint_entry["completed"] += pts
            if is_unplanned:
                sprint_entry["unplanned"] += pts
            else:
                sprint_entry["planned"] += pts

    return velocity, None


def compute_member_workload(
    member, projects: dict, member_velocity: list[dict]
) -> dict:
    """Derive per-member workload + velocity + forecast stats.

    ``projects`` is ``{project_key: [issue_dict, ...]}`` for this member;
    ``member_velocity`` is the list of sprint entries from ``fetch_velocity_data``.
    Pure — no Jira/ORM calls; the caller gathers inputs once and this produces
    the view-ready dict.
    """
    issue_count = sum(len(v) for v in projects.values())
    points = sum(
        i.get("story_points") or 0
        for p in projects.values()
        for i in p
    )
    in_progress = sum(
        1
        for p in projects.values()
        for i in p
        if i["status"] == "In Progress"
    )

    sprints_with_work = [s for s in member_velocity if s["completed"] > 0]
    avg_velocity = (
        round(sum(s["completed"] for s in sprints_with_work) / len(sprints_with_work), 1)
        if sprints_with_work else 0
    )
    avg_planned = (
        round(sum(s["planned"] for s in sprints_with_work) / len(sprints_with_work), 1)
        if sprints_with_work else 0
    )
    avg_unplanned = (
        round(sum(s["unplanned"] for s in sprints_with_work) / len(sprints_with_work), 1)
        if sprints_with_work else 0
    )

    capacity = member.sprint_capacity
    over_committed = points > capacity
    utilization = round(points / capacity * 100) if capacity else 0

    # Forecast: at the member's average velocity, how much of what they've
    # been assigned this sprint are they likely to finish? Flag aggressive
    # over/undercommitment.
    forecast = None
    if avg_velocity and points:
        expected_done = min(points, avg_velocity)
        carryover = max(0, points - avg_velocity)
        ratio = avg_velocity / points if points else 0
        if ratio >= 1.2:
            flag = "underloaded"
        elif ratio >= 0.9:
            flag = "on_track"
        elif ratio >= 0.6:
            flag = "stretched"
        else:
            flag = "over_committed"
        forecast = {
            "expected_done": round(expected_done, 1),
            "carryover": round(carryover, 1),
            "ratio_percent": int(ratio * 100),
            "flag": flag,
        }

    return {
        "member": member,
        "projects": dict(sorted(projects.items())),
        "issue_count": issue_count,
        "points": points,
        "in_progress": in_progress,
        "capacity": capacity,
        "over_committed": over_committed,
        "utilization": utilization,
        "forecast": forecast,
        "velocity": {
            "sprints": member_velocity,
            "avg_velocity": avg_velocity,
            "avg_planned": avg_planned,
            "avg_unplanned": avg_unplanned,
        },
    }


def group_issues_by_status(issues: list[dict]) -> dict[str, list[dict]]:
    """Sort issues into workflow columns (To Do / In Progress / Done).

    Names follow ``TeamConfig.safe_workflow_statuses()``. Anything not
    recognized falls into "Other" so the sprint board never drops a card.
    """
    from core.models import TeamConfig
    config = TeamConfig.get()

    workflow = config.safe_workflow_statuses()
    done_statuses = config.safe_done_statuses()
    columns: dict[str, list[dict]] = {s: [] for s in workflow}
    columns.setdefault("Other", [])

    for issue in issues:
        status = issue.get("status", "")
        if status in columns:
            columns[status].append(issue)
        elif status in done_statuses and workflow:
            columns[workflow[-1]].append(issue)
        else:
            columns["Other"].append(issue)

    if not columns["Other"]:
        columns.pop("Other")
    return columns


def _end_date_from_children(children: list[dict]) -> str:
    """Pick the latest 'updated' date across children as a fallback end date
    when the epic itself has no duedate."""
    child_dates = [
        c.get("fields", {}).get("updated", "")[:10]
        for c in children
        if c.get("fields", {}).get("updated")
    ]
    return max(child_dates) if child_dates else ""


async def _gather_epic_list(jira, config, max_epics: int = 20):
    """Fetch epics + all their children in two round-trips (not N+1)."""
    jql = (
        f"project = {jira.project_key} AND issuetype = {config.epic_issue_type} "
        f"AND statusCategory != Done ORDER BY rank"
    )
    raw_epics = await jira.search_jql(
        jql,
        fields=["summary", "status", "duedate", "created", "updated"],
        max_results=max_epics,
    )

    epic_keys = [raw.get("key", "") for raw in raw_epics]
    all_children = []
    if epic_keys:
        children_jql = f'"Epic Link" in ({",".join(epic_keys)}) ORDER BY rank'
        all_children = await jira.search_jql(children_jql, max_results=200)
    return raw_epics, all_children


def build_epic_list(jira, config, max_epics: int = 20) -> list[dict]:
    """Return the list of open epics with progress stats + dates.

    Pulled out of views.py so the epic tracker can be tested without a
    request/response pair.
    """
    raw_epics, all_children = run_async(_gather_epic_list(jira, config, max_epics))

    children_by_epic: dict[str, list[dict]] = {}
    for child in all_children:
        child_data = jira.extract_issue_data(child)
        ek = child_data.get("epic_key", "")
        children_by_epic.setdefault(ek, []).append(child)

    epics = []
    for raw in raw_epics:
        fields = raw.get("fields", {})
        epic_key = raw.get("key", "")
        children = children_by_epic.get(epic_key, [])
        stats = compute_epic_stats(jira, children)

        start_date = (fields.get("created") or "")[:10]
        end_date = fields.get("duedate") or ""
        if not end_date:
            end_date = _end_date_from_children(children)

        status_obj = fields.get("status") or {}
        # Epic owner — surface in the tracker so users can ask the right
        # person about progress without clicking into Jira. Falls back to "—"
        # at template level when missing.
        assignee_obj = fields.get("assignee") or {}
        epics.append({
            "key": epic_key,
            "summary": fields.get("summary", ""),
            "status": status_obj.get("name", ""),
            "status_category": status_obj.get("statusCategory", {}).get("name", ""),
            "start_date": start_date,
            "end_date": end_date,
            "assignee": assignee_obj.get("displayName", "") if assignee_obj else "",
            **stats,
        })
    return epics


async def _gather_epic_detail(jira, key):
    """Fetch the epic + its children in one event loop, concurrently."""
    raw_epic, children = await asyncio.gather(
        jira.get_issue_full(key),
        jira.get_issues_in_epic(key),
    )
    return raw_epic, children


async def _gather_sprint_board(jira):
    """Fetch the active sprint + its issues in one event loop."""
    boards = await jira.get_boards(jira.project_key)
    if not boards:
        return None, []
    sprints = await jira.get_sprints(boards[0]["id"], state="active")
    if not sprints:
        return None, []
    sprint = sprints[0]
    issues = await jira.get_sprint_issues(sprint["id"])
    return sprint, issues


def build_sprint_board(jira, config) -> dict:
    """Fetch the active sprint board and return the template context.

    Returns a dict with ``sprint``, ``columns`` (status -> [issue]),
    ``column_stats`` and ``sprint_health``. If there's no active sprint
    all list/dict values are empty and ``sprint`` / ``sprint_health`` are
    None so the template renders the empty state.
    """
    sprint, raw_issues = run_async(_gather_sprint_board(jira))

    if not sprint:
        return {
            "sprint": None, "columns": {}, "column_stats": {},
            "sprint_health": None,
        }

    sprint_data = {
        "name": sprint.get("name", ""),
        "goal": sprint.get("goal", ""),
        "start": sprint.get("startDate", ""),
        "end": sprint.get("endDate", ""),
    }

    columns: dict[str, list[dict]] = {}
    for issue in raw_issues:
        data = jira.extract_issue_data(issue)
        columns.setdefault(data["status"], []).append(data)

    ordered: dict[str, list[dict]] = {}
    for status in config.safe_workflow_statuses():
        if status in columns:
            ordered[status] = columns.pop(status)
    ordered.update(columns)

    column_stats = {
        status: {
            "count": len(issues),
            "points": sum(i.get("story_points") or 0 for i in issues),
        }
        for status, issues in ordered.items()
    }

    sprint_health = _compute_sprint_health(ordered, sprint_data, config)
    return {
        "sprint": sprint_data,
        "columns": ordered,
        "column_stats": column_stats,
        "sprint_health": sprint_health,
    }


def _compute_sprint_health(ordered_columns, sprint_data, config) -> dict:
    """Fast-skim stats used by the sprint board header card."""
    from datetime import datetime, timezone as dt_tz

    done_statuses = {s.lower() for s in config.safe_done_statuses()}
    all_issues = [i for issues in ordered_columns.values() for i in issues]
    total_points = sum(i.get("story_points") or 0 for i in all_issues)
    done_points = sum(
        i.get("story_points") or 0 for i in all_issues
        if i.get("status", "").lower() in done_statuses
    )

    days_remaining = None
    if sprint_data.get("end"):
        try:
            end = datetime.fromisoformat(sprint_data["end"].replace("Z", "+00:00"))
            now = datetime.now(dt_tz.utc)
            days_remaining = max(0, (end - now).days)
        except (ValueError, TypeError):
            pass

    return {
        "total_count": len(all_issues),
        "total_points": total_points,
        "done_points": done_points,
        "progress_percent": int(done_points / total_points * 100) if total_points else 0,
        "in_progress_count": sum(
            1 for i in all_issues if i.get("status", "").lower() == "in progress"
        ),
        "in_review_count": sum(
            1 for i in all_issues if i.get("status", "").lower() == "in review"
        ),
        "blocked_count": sum(
            1 for i in all_issues
            if i.get("status", "").lower() == "blocked"
            or "blocked" in [l.lower() for l in i.get("labels", [])]
        ),
        "unassigned_count": sum(1 for i in all_issues if not i.get("assignee")),
        "days_remaining": days_remaining,
    }


async def _gather_issue_detail(jira, key):
    """Fetch issue + comments concurrently (was two sequential awaits)."""
    raw_issue, raw_comments = await asyncio.gather(
        jira.get_issue_full(key),
        jira.get_comments(key),
    )
    return raw_issue, raw_comments


def build_issue_detail(jira, key: str) -> tuple[dict, list, list]:
    """Return ``(issue, comments, attachments)`` for the issue detail page.

    Does two concurrent Jira calls (full issue + comments). Extracts and
    flattens the results so the view can drop them straight into the
    template context.
    """
    raw_issue, raw_comments = run_async(_gather_issue_detail(jira, key))
    issue = jira.extract_issue_data(raw_issue, include_changelog=True)
    comments = jira.extract_comments(raw_comments)
    attachments = jira.extract_attachments(raw_issue.get("fields", {}))
    return issue, comments, attachments


# -------------------------------------------------------------------
# Dependency graph
# -------------------------------------------------------------------

# Jira link-type labels vary per instance, but the four families below cover
# the out-of-the-box link types every Atlassian cloud ships with. Each label
# maps to ``(kind, flip)`` — the normalized kind for that side of the link,
# and whether we need to flip (epic, other) into (other, epic) to keep the
# edge pointing in a canonical direction:
#
#   blocks          -> ``from`` blocks ``to``
#   depends_on      -> ``from`` depends on ``to``
#   duplicates      -> symmetric
#   relates_to      -> symmetric
#
# "is blocked by" is just the inward view of a blocks link, so we flip it
# into ``(blocker, blocked, blocks)`` — this way the graph never carries
# two edges for the same underlying link.
_DEPENDENCY_LINK_MAP: dict[str, tuple[str, bool]] = {
    "blocks":            ("blocks",     False),
    "is blocked by":     ("blocks",     True),
    "depends on":        ("depends_on", False),
    "duplicates":        ("duplicates", False),
    "is duplicated by":  ("duplicates", True),
    "relates to":        ("relates_to", False),
}

# Max age (in days) for an epic with progress_percent == 0 to be considered
# "stalled" (a proxy for at-risk when the Jira instance doesn't carry an
# explicit at-risk label).
_STALE_START_DAYS = 60


def _classify_link_kind(link_type: str) -> tuple[str, bool]:
    """Map a Jira link-type label (e.g. "is blocked by") to ``(kind, flip)``.

    ``kind`` is one of ``blocks`` / ``depends_on`` / ``relates_to`` /
    ``duplicates``. ``flip`` is ``True`` when we need to flip the
    ``(epic, other)`` direction to keep the edge pointing from causer
    to caused. Unrecognized types fall back to ``("relates_to", False)``
    so the view never drops an edge just because a team added a custom
    link type.
    """
    return _DEPENDENCY_LINK_MAP.get(
        (link_type or "").strip().lower(), ("relates_to", False)
    )


def _is_epic_at_risk(epic_summary_dict: dict, labels: list[str]) -> bool:
    """Heuristic at-risk flag.

    ``epic_summary_dict`` is the enriched node dict we've already built
    (has ``status``, ``progress_percent``, ``start_date``). ``labels`` is
    the raw labels list from the extracted issue. Three signals:

    1. An "at risk" (or "at-risk") label is on the epic.
    2. The status name is explicitly ``At Risk`` or ``Blocked``.
    3. No progress (``progress_percent == 0``) and a start_date older
       than ``_STALE_START_DAYS``.
    """
    from datetime import date, datetime

    lowered = [(l or "").lower() for l in (labels or [])]
    if any("at risk" in lab or "at-risk" in lab for lab in lowered):
        return True

    status_name = (epic_summary_dict.get("status") or "").strip().lower()
    if status_name in {"at risk", "blocked"}:
        return True

    if epic_summary_dict.get("progress_percent", 0) == 0:
        start_str = epic_summary_dict.get("start_date") or ""
        try:
            start = datetime.strptime(start_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            return False
        if (date.today() - start).days > _STALE_START_DAYS:
            return True

    return False


async def _gather_dependency_graph(jira, config, max_epics: int = 50):
    """Fetch non-Done epics + issue-links for each, concurrently.

    Returns ``(raw_epics, all_children, links_by_epic)`` where
    ``links_by_epic`` is ``{epic_key: [link_dict, ...]}``. Uses
    ``asyncio.gather`` across epics so the N round-trips run concurrently.
    """
    raw_epics, all_children = await _gather_epic_list(jira, config, max_epics)

    epic_keys = [raw.get("key", "") for raw in raw_epics if raw.get("key")]
    if not epic_keys:
        return raw_epics, all_children, {}

    link_lists = await asyncio.gather(
        *(jira.get_issue_links(k) for k in epic_keys),
        return_exceptions=True,
    )
    links_by_epic: dict[str, list[dict]] = {}
    for key, result in zip(epic_keys, link_lists):
        if isinstance(result, Exception):
            logger.warning("Failed to fetch links for %s: %s", key, result)
            links_by_epic[key] = []
        else:
            links_by_epic[key] = result or []
    return raw_epics, all_children, links_by_epic


def build_dependency_graph(jira, config, max_epics: int = 50) -> dict:
    """Return ``{"nodes": [...], "edges": [...]}`` for the dependencies view.

    Nodes: one per non-Done epic, with ``key``, ``summary``, ``status``,
    ``progress_percent``, and ``is_at_risk`` (see :func:`_is_epic_at_risk`).

    Edges: ``{from, to, kind}`` where ``kind`` is one of
    ``blocks`` / ``depends_on`` / ``relates_to`` / ``duplicates``.
    We only emit edges whose other endpoint is in the node set — a link
    from PL-101 to some cross-project key would otherwise dangle. Edges
    are deduplicated on the ``(from, to, kind)`` tuple since Jira models
    a "blocks" and an "is blocked by" as the same underlying link seen
    from two sides.
    """
    raw_epics, all_children, links_by_epic = run_async(
        _gather_dependency_graph(jira, config, max_epics)
    )

    # Group children by epic (reusing extract_issue_data so the epic_key
    # resolution matches what the rest of the app sees).
    children_by_epic: dict[str, list[dict]] = {}
    for child in all_children:
        child_data = jira.extract_issue_data(child)
        ek = child_data.get("epic_key", "")
        children_by_epic.setdefault(ek, []).append(child)

    nodes: list[dict] = []
    node_keys: set[str] = set()

    for raw in raw_epics:
        fields = raw.get("fields", {}) or {}
        epic_key = raw.get("key", "")
        if not epic_key:
            continue

        children = children_by_epic.get(epic_key, [])
        stats = compute_epic_stats(jira, children)

        status_obj = fields.get("status") or {}
        start_date = (fields.get("created") or "")[:10]
        # Labels live on the epic itself — pull from the raw fields, not
        # from children (which are stories under the epic).
        labels = fields.get("labels") or []

        node = {
            "key": epic_key,
            "summary": fields.get("summary", ""),
            "status": status_obj.get("name", ""),
            "progress_percent": stats["progress_percent"],
            "start_date": start_date,
        }
        node["is_at_risk"] = _is_epic_at_risk(node, labels)
        nodes.append(node)
        node_keys.add(epic_key)

    # Build a deduped edge set. Each link carries a ``(kind, flip)`` pair:
    # ``flip`` accounts for inward link labels (e.g. "is blocked by") so
    # that the resulting edge always points from the causing epic to the
    # dependent one. Dedup on ``(from, to, kind)`` because Jira emits the
    # same underlying link from both sides.
    edges_set: set[tuple[str, str, str]] = set()
    for epic_key in node_keys:
        for link in links_by_epic.get(epic_key, []):
            other_key = link.get("other_key", "")
            if not other_key or other_key not in node_keys:
                # Drop dangling edges; the other epic is either done,
                # in a different project, or outside the fetch window.
                continue
            kind, flip = _classify_link_kind(link.get("type", ""))
            from_key, to_key = epic_key, other_key
            if flip:
                from_key, to_key = to_key, from_key
            if from_key == to_key:
                continue
            edges_set.add((from_key, to_key, kind))

    edges = [
        {"from": f, "to": t, "kind": k}
        for (f, t, k) in sorted(edges_set)
    ]
    nodes.sort(key=lambda n: n["key"])
    return {"nodes": nodes, "edges": edges}


def group_dependencies_by_node(graph: dict) -> list[dict]:
    """Flip ``{nodes, edges}`` into a per-node rendering shape.

    Returns a list of ``{"node": node_dict, "blocks": [...],
    "blocked_by": [...], "relates": [...], "duplicates": [...]}`` — each
    related list is ``[{"key", "summary", "status", "is_at_risk"}, ...]``
    of the other epic. ``blocks`` is outgoing edges with
    ``kind="blocks"`` (plus ``to`` side of ``depends_on``); ``blocked_by``
    is incoming edges with ``kind="blocks"`` (plus ``from`` side of
    ``depends_on``). ``relates`` and ``duplicates`` are symmetric so we
    include the edge once on each node.

    Splitting this out of ``build_dependency_graph`` keeps the graph
    model focused on ``{nodes, edges}`` while the template gets the
    denormalized shape it needs without doing the work in a tight loop
    in the view.
    """
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    by_key = {n["key"]: n for n in nodes}

    buckets: dict[str, dict] = {
        n["key"]: {
            "node": n,
            "blocks": [],
            "blocked_by": [],
            "relates": [],
            "duplicates": [],
        }
        for n in nodes
    }

    def _ref(key: str) -> dict | None:
        other = by_key.get(key)
        if other is None:
            return None
        return {
            "key": other["key"],
            "summary": other["summary"],
            "status": other["status"],
            "is_at_risk": other.get("is_at_risk", False),
        }

    for edge in edges:
        f, t, kind = edge["from"], edge["to"], edge["kind"]
        from_ref = _ref(f)
        to_ref = _ref(t)
        if not (from_ref and to_ref):
            continue
        if kind == "blocks":
            if f in buckets:
                buckets[f]["blocks"].append(to_ref)
            if t in buckets:
                buckets[t]["blocked_by"].append(from_ref)
        elif kind == "depends_on":
            # "f depends on t" == "t blocks f" for display purposes.
            if f in buckets:
                buckets[f]["blocked_by"].append(to_ref)
            if t in buckets:
                buckets[t]["blocks"].append(from_ref)
        elif kind == "duplicates":
            if f in buckets:
                buckets[f]["duplicates"].append(to_ref)
            if t in buckets:
                buckets[t]["duplicates"].append(from_ref)
        else:  # relates_to
            if f in buckets:
                buckets[f]["relates"].append(to_ref)
            if t in buckets:
                buckets[t]["relates"].append(from_ref)

    rows = [buckets[n["key"]] for n in nodes]
    # Hoist at-risk epics so they read first.
    rows.sort(key=lambda row: (not row["node"].get("is_at_risk"), row["node"]["key"]))
    return rows


def build_epic_detail(jira, config, key: str) -> tuple[dict, dict, dict]:
    """Return ``(epic, columns, stats)`` for the epic detail page.

    ``epic`` is the extracted issue dict with ``start_date`` / ``end_date``
    filled in; ``columns`` is a workflow-ordered dict of ``status -> [issue]``;
    ``stats`` is the progress breakdown from ``compute_epic_stats``.
    """
    raw_epic, children = run_async(_gather_epic_detail(jira, key))
    epic = jira.extract_issue_data(raw_epic)

    raw_fields = raw_epic.get("fields", {})
    epic["start_date"] = (raw_fields.get("created") or "")[:10]
    epic["end_date"] = raw_fields.get("duedate") or ""

    stats = compute_epic_stats(jira, children)

    columns: dict[str, list[dict]] = {}
    for issue in children:
        data = jira.extract_issue_data(issue)
        columns.setdefault(data["status"], []).append(data)

    ordered: dict[str, list[dict]] = {}
    for s in config.safe_workflow_statuses():
        if s in columns:
            ordered[s] = columns.pop(s)
    ordered.update(columns)

    if not epic["end_date"]:
        epic["end_date"] = _end_date_from_children(children)

    return epic, ordered, stats
