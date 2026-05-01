import base64
import hashlib
import json
import logging
import threading

import httpx
from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

# Cache TTLs in seconds — tuned for a personal tool where freshness
# matters less than page load speed. Use ?refresh=1 to bypass.
CACHE_BOARDS = 1800      # 30 min — boards almost never change
CACHE_SPRINTS = 1800     # 30 min — sprint list changes rarely
CACHE_SPRINT_ISSUES = 600  # 10 min — sprint content changes during the day
CACHE_SEARCH = 600       # 10 min — search results
CACHE_ISSUE = 300        # 5 min — single issue detail
CACHE_COMMENTS = 300     # 5 min


def _cache_key(*parts) -> str:
    """Build a namespaced cache key from parts."""
    raw = ":".join(str(p) for p in parts)
    # Hash long keys to stay within DB backend limits
    hashed = hashlib.md5(raw.encode()).hexdigest()
    return f"jira:{hashed}"


class JiraNotConfiguredError(Exception):
    """Raised when Jira credentials are not set."""
    pass


# Async-safe cache helpers (DB cache backend is sync-only)
_cache_get = sync_to_async(cache.get)
_cache_set = sync_to_async(cache.set)
_cache_delete = sync_to_async(cache.delete)

# --- Timestamp-aware caching ---
# Stores (data, fetched_at) tuples so templates can show "last fetched"

_thread_local = threading.local()


def set_force_refresh(enabled: bool):
    """Enable/disable cache bypass for the current request."""
    _thread_local.force_refresh = enabled


async def _ts_cache_get(key: str):
    """Get cached data with timestamp. Returns (data, fetched_at) or (None, None)."""
    if getattr(_thread_local, 'force_refresh', False):
        return None, None
    result = await _cache_get(key)
    if result is not None and isinstance(result, tuple) and len(result) == 2:
        return result
    if result is not None:
        # Legacy cache entry without timestamp
        return result, None
    return None, None


async def _ts_cache_set(key: str, data, ttl: int):
    """Cache data with a fetch timestamp."""
    from django.utils import timezone
    await _cache_set(key, (data, timezone.now()), ttl)


class JiraClient:
    """Async Jira REST API v3 client with Django cache layer."""

    # Tracks when data was last fetched (set by timestamp-aware cache methods)
    last_fetched = None

    def __init__(self):
        if not settings.JIRA_BASE_URL or not settings.JIRA_API_TOKEN:
            raise JiraNotConfiguredError(
                "Jira is not configured. Set JIRA_BASE_URL and JIRA_API_TOKEN in webapp/.env"
            )
        self.base_url = settings.JIRA_BASE_URL.rstrip("/")
        self.auth_header = self._build_auth_header()
        self.project_key = settings.JIRA_PROJECT_KEY
        self.board_id: int | None = getattr(settings, "JIRA_BOARD_ID", None)
        self.service_field_id = settings.JIRA_SERVICE_FIELD_ID
        self.last_fetched = None

    def _build_auth_header(self) -> str:
        credentials = f"{settings.JIRA_USER_EMAIL}:{settings.JIRA_API_TOKEN}"
        encoded = base64.b64encode(credentials.encode()).decode()
        return f"Basic {encoded}"

    def _headers(self) -> dict:
        return {
            "Authorization": self.auth_header,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def _get(self, path: str, params: dict | None = None) -> dict:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{self.base_url}{path}",
                headers=self._headers(),
                params=params,
                timeout=15.0,
            )
            response.raise_for_status()
            return response.json()

    async def _post(self, path: str, json_data: dict) -> dict:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self.base_url}{path}",
                headers=self._headers(),
                json=json_data,
                timeout=15.0,
            )
            if response.status_code >= 400:
                logger.error(
                    "Jira POST %s failed (%s): %s",
                    path, response.status_code, response.text,
                )
            response.raise_for_status()
            return response.json() if response.content else {}

    async def _put(self, path: str, json_data: dict) -> None:
        async with httpx.AsyncClient() as client:
            response = await client.put(
                f"{self.base_url}{path}",
                headers=self._headers(),
                json=json_data,
                timeout=15.0,
            )
            if response.status_code >= 400:
                logger.error(
                    "Jira PUT %s failed (%s): %s",
                    path, response.status_code, response.text,
                )
            response.raise_for_status()

    # ---------------------------------------------------------------
    # Search
    # ---------------------------------------------------------------

    # Base fields every search should request. Custom-field IDs are added at
    # query time from FieldMap so we don't bake instance-specific IDs in.
    BASE_SEARCH_FIELDS = [
        "summary", "status", "issuetype", "assignee", "description",
        "sprint", "parent",
    ]

    @property
    def SEARCH_FIELDS(self):
        from core.field_map import field_map
        return self.BASE_SEARCH_FIELDS + field_map().search_fields()

    async def search_jql(
        self, jql: str, fields: list[str] | None = None, max_results: int = 50
    ) -> list[dict]:
        """Search issues using JQL. Cached with timestamp tracking."""
        request_fields = fields or self.SEARCH_FIELDS
        if self.service_field_id and self.service_field_id not in request_fields:
            request_fields = [*request_fields, self.service_field_id]

        key = _cache_key("search", jql, ",".join(sorted(request_fields)), max_results)
        cached, fetched_at = await _ts_cache_get(key)
        if cached is not None:
            self.last_fetched = fetched_at
            return cached

        body: dict = {"jql": jql, "maxResults": max_results, "fields": request_fields}
        data = await self._post("/rest/api/3/search/jql", body)
        issues = data.get("issues", [])
        await _ts_cache_set(key, issues, CACHE_SEARCH)
        from django.utils import timezone
        self.last_fetched = timezone.now()
        return issues

    async def search_jql_all(
        self, jql: str, fields: list[str] | None = None
    ) -> list[dict]:
        """Search issues using JQL, paginating to fetch ALL results.

        Uses nextPageToken pagination on /rest/api/3/search/jql.
        """
        request_fields = fields or self.SEARCH_FIELDS
        if self.service_field_id and self.service_field_id not in request_fields:
            request_fields = [*request_fields, self.service_field_id]

        key = _cache_key("search_all", jql, ",".join(sorted(request_fields)))
        cached, fetched_at = await _ts_cache_get(key)
        if cached is not None:
            self.last_fetched = fetched_at
            return cached

        all_issues = []
        next_page_token = None

        while True:
            body = {
                "jql": jql,
                "maxResults": 100,
                "fields": request_fields,
            }
            if next_page_token:
                body["nextPageToken"] = next_page_token

            data = await self._post("/rest/api/3/search/jql", body)
            issues = data.get("issues", [])
            all_issues.extend(issues)

            next_page_token = data.get("nextPageToken")
            if not next_page_token or not issues:
                break

        await _ts_cache_set(key, all_issues, CACHE_SEARCH)
        from django.utils import timezone
        self.last_fetched = timezone.now()
        logger.debug("search_jql_all fetched %d issues", len(all_issues))
        return all_issues

    # ---------------------------------------------------------------
    # Issue CRUD
    # ---------------------------------------------------------------

    async def get_issue(self, key: str, fields: list[str] | None = None) -> dict:
        """Get a single issue by key. Cached for 1 minute."""
        cache_k = _cache_key("issue", key, ",".join(fields) if fields else "all")
        cached = await _cache_get(cache_k)
        if cached is not None:
            return cached

        params = {}
        if fields:
            params["fields"] = ",".join(fields)
        result = await self._get(f"/rest/api/3/issue/{key}", params=params)
        await _cache_set(cache_k, result, CACHE_ISSUE)
        return result

    async def get_issue_full(self, key: str) -> dict:
        """Get issue with changelog + sprint data. Cached for 1 minute.

        The REST API v3 doesn't return sprint info, so we also hit the
        Agile API and merge the sprint field in.
        """
        cache_k = _cache_key("issue_full", key)
        cached = await _cache_get(cache_k)
        if cached is not None:
            return cached

        result = await self._get(
            f"/rest/api/3/issue/{key}",
            params={"expand": "changelog", "fields": "*all"},
        )

        # Merge sprint from Agile API (REST v3 doesn't include it)
        try:
            agile_result = await self._get(f"/rest/agile/1.0/issue/{key}")
            sprint = agile_result.get("fields", {}).get("sprint")
            if sprint:
                result.setdefault("fields", {})["sprint"] = sprint
        except Exception:
            logger.debug("Could not fetch agile data for %s", key)

        await _cache_set(cache_k, result, CACHE_ISSUE)
        return result

    async def create_issue(
        self,
        project: str,
        issue_type: str,
        summary: str,
        description: str = "",
        **extra_fields,
    ) -> dict:
        """Create a new issue. Returns the created issue."""
        fields = {
            "project": {"key": project},
            "issuetype": {"name": issue_type},
            "summary": summary,
        }
        if description:
            fields["description"] = {
                "type": "doc",
                "version": 1,
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": description}],
                    }
                ],
            }
        fields.update(extra_fields)
        result = await self._post("/rest/api/3/issue", {"fields": fields})
        return result

    async def update_issue(self, key: str, fields: dict) -> None:
        """Update issue fields. Busts caches for this issue."""
        await self._put(f"/rest/api/3/issue/{key}", {"fields": fields})
        await _cache_delete(_cache_key("issue", key, "all"))
        await _cache_delete(_cache_key("issue_full", key))
        await _cache_delete(_cache_key("comments", key))

    # ---------------------------------------------------------------
    # Transitions
    # ---------------------------------------------------------------

    async def get_transitions(self, key: str) -> list[dict]:
        """Get available transitions for an issue."""
        data = await self._get(f"/rest/api/3/issue/{key}/transitions")
        return data.get("transitions", [])

    async def transition_issue(
        self, key: str, transition_id: str, comment: str | None = None
    ) -> None:
        """Transition an issue to a new status."""
        payload: dict = {"transition": {"id": transition_id}}
        if comment:
            payload["update"] = {
                "comment": [
                    {
                        "add": {
                            "body": {
                                "type": "doc",
                                "version": 1,
                                "content": [
                                    {
                                        "type": "paragraph",
                                        "content": [
                                            {"type": "text", "text": comment}
                                        ],
                                    }
                                ],
                            }
                        }
                    }
                ]
            }
        await self._post(f"/rest/api/3/issue/{key}/transitions", payload)
        await _cache_delete(_cache_key("issue", key, "all"))
        await _cache_delete(_cache_key("issue_full", key))

    # ---------------------------------------------------------------
    # Comments
    # ---------------------------------------------------------------

    async def get_comments(self, key: str) -> list[dict]:
        """Get comments on an issue. Cached for 1 minute."""
        cache_k = _cache_key("comments", key)
        cached = await _cache_get(cache_k)
        if cached is not None:
            return cached

        data = await self._get(f"/rest/api/3/issue/{key}/comment")
        comments = data.get("comments", [])
        await _cache_set(cache_k, comments, CACHE_COMMENTS)
        return comments

    async def add_comment(self, key: str, body: str) -> dict:
        """Add a comment to an issue."""
        payload = {
            "body": {
                "type": "doc",
                "version": 1,
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": body}],
                    }
                ],
            }
        }
        result = await self._post(f"/rest/api/3/issue/{key}/comment", payload)
        await _cache_delete(_cache_key("comments", key))
        return result

    # ---------------------------------------------------------------
    # Sprint / Board (Agile API)
    # ---------------------------------------------------------------

    async def get_boards(self, project_key: str | None = None) -> list[dict]:
        """Get boards. Cached for 10 minutes."""
        cache_k = _cache_key("boards", project_key or "all")
        cached = await _cache_get(cache_k)
        if cached is not None:
            return cached

        params = {}
        if project_key:
            params["projectKeyOrId"] = project_key
        data = await self._get("/rest/agile/1.0/board", params=params)
        boards = data.get("values", [])
        await _cache_set(cache_k, boards, CACHE_BOARDS)
        return boards

    async def get_sprints(self, board_id: int, state: str = "active") -> list[dict]:
        """Get sprints for a board. Cached with timestamp tracking."""
        cache_k = _cache_key("sprints", board_id, state)
        cached, fetched_at = await _ts_cache_get(cache_k)
        if cached is not None:
            self.last_fetched = fetched_at
            return cached

        params = {"state": state}
        data = await self._get(
            f"/rest/agile/1.0/board/{board_id}/sprint", params=params
        )
        sprints = data.get("values", [])
        await _ts_cache_set(cache_k, sprints, CACHE_SPRINTS)
        from django.utils import timezone
        self.last_fetched = timezone.now()
        return sprints

    async def get_active_sprint(self) -> dict | None:
        """Return the current active sprint for the configured (or auto-detected) board.

        When multiple active sprints exist (e.g. during a sprint rollover) the one
        with the most recent startDate is returned so we always show the new sprint,
        not a lingering previous one.
        """
        if self.board_id:
            board_id = self.board_id
        else:
            boards = await self.get_boards(self.project_key)
            if not boards:
                return None
            board_id = boards[0]["id"]

        sprints = await self.get_sprints(board_id, state="active")
        if not sprints:
            return None
        if len(sprints) == 1:
            return sprints[0]
        # Multiple active sprints — pick the one that started most recently.
        sprints.sort(key=lambda s: s.get("startDate", ""), reverse=True)
        return sprints[0]

    async def get_sprint_issues(self, sprint_id: int) -> list[dict]:
        """Get all issues in a sprint. Cached with timestamp tracking."""
        cache_k = _cache_key("sprint_issues", sprint_id)
        cached, fetched_at = await _ts_cache_get(cache_k)
        if cached is not None:
            self.last_fetched = fetched_at
            return cached

        data = await self._get(f"/rest/agile/1.0/sprint/{sprint_id}/issue")
        issues = data.get("issues", [])
        await _ts_cache_set(cache_k, issues, CACHE_SPRINT_ISSUES)
        from django.utils import timezone
        self.last_fetched = timezone.now()
        return issues

    # ---------------------------------------------------------------
    # User Search
    # ---------------------------------------------------------------

    async def search_users(self, query: str, max_results: int = 20) -> list[dict]:
        """Search Jira users by name or email. Returns list of user dicts."""
        data = await self._get(
            "/rest/api/3/user/search",
            params={"query": query, "maxResults": max_results},
        )
        # data is a list, not wrapped in a key
        results = []
        for user in data if isinstance(data, list) else []:
            if user.get("accountType") != "atlassian":
                continue
            results.append({
                "account_id": user.get("accountId", ""),
                "display_name": user.get("displayName", ""),
                "email": user.get("emailAddress", ""),
                "avatar_url": (user.get("avatarUrls") or {}).get("24x24", ""),
                "active": user.get("active", True),
            })
        return results

    # ---------------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------------

    async def get_issues_in_epic(self, epic_key: str) -> list[dict]:
        """Get all stories/tasks under an epic."""
        jql = f'"Epic Link" = {epic_key} ORDER BY rank'
        return await self.search_jql(jql)

    async def get_issue_links(self, key: str) -> list[dict]:
        """Return normalized issue-link dicts for `key`.

        Jira's REST v3 surfaces issue links on the issue itself under
        ``fields.issuelinks``. Each link has a ``type`` (with ``inward``
        and ``outward`` wording), and exactly one of ``inwardIssue`` /
        ``outwardIssue`` depending on which side this issue sits on.
        We flatten to the "other side" view so callers don't have to
        re-derive it:

            [
              {
                "type": "blocks",            # or "is blocked by", "relates to", etc.
                "direction": "outward",      # outward | inward
                "other_key": "PL-123",
                "other_status": "In Progress",
                "other_summary": "Ship the thing",
              },
              ...
            ]

        Reuses ``get_issue_full`` so we piggyback on the existing cache
        rather than issuing a second HTTP call per epic.
        """
        raw_issue = await self.get_issue_full(key)
        fields = raw_issue.get("fields", {}) or {}
        raw_links = fields.get("issuelinks") or []

        results: list[dict] = []
        for link in raw_links:
            link_type = link.get("type") or {}
            outward_issue = link.get("outwardIssue")
            inward_issue = link.get("inwardIssue")
            if outward_issue:
                other = outward_issue
                direction = "outward"
                type_label = link_type.get("outward") or link_type.get("name") or ""
            elif inward_issue:
                other = inward_issue
                direction = "inward"
                type_label = link_type.get("inward") or link_type.get("name") or ""
            else:
                # Defensive — malformed link entry; skip rather than raise.
                continue

            other_fields = other.get("fields") or {}
            other_status = ((other_fields.get("status") or {}).get("name")) or ""
            results.append({
                "type": type_label,
                "direction": direction,
                "other_key": other.get("key", ""),
                "other_status": other_status,
                "other_summary": other_fields.get("summary", ""),
            })
        return results

    async def get_fields(self) -> list[dict]:
        """Get all Jira fields (useful for discovering custom field IDs)."""
        return await self._get("/rest/api/3/field")

    def extract_issue_data(self, issue: dict, include_changelog: bool = False) -> dict:
        """Extract a flat dict of useful fields from a Jira issue response."""
        fields = issue.get("fields", {})
        description = fields.get("description")
        desc_text = self._extract_text_from_adf(description) if description else ""

        service_value = ""
        if self.service_field_id:
            service_raw = fields.get(self.service_field_id)
            if isinstance(service_raw, dict):
                service_value = service_raw.get("value", "")
            elif isinstance(service_raw, str):
                service_value = service_raw

        # Story points: try the instance's configured field + common fallbacks
        from core.field_map import field_map
        fm = field_map()
        story_points_raw = (
            fields.get(fm.story_points)
            or fields.get(fm.story_points_common)
            or fields.get("story_points")
            or fields.get(fm.story_points_alt)
        )
        story_points = int(story_points_raw) if story_points_raw is not None else None

        # Epic link: try custom field, then parent
        epic_key = fields.get(fm.epic_link) or ""
        epic_summary = ""
        parent = fields.get("parent")
        if parent:
            parent_type = parent.get("fields", {}).get("issuetype", {}).get("name", "")
            if not epic_key and parent_type == "Epic":
                epic_key = parent.get("key", "")
            epic_summary = parent.get("fields", {}).get("summary", "")

        data = {
            "issue_key": issue.get("key", ""),
            "summary": fields.get("summary", ""),
            "status": (fields.get("status") or {}).get("name", ""),
            "issue_type": (fields.get("issuetype") or {}).get("name", ""),
            "story_points": story_points,
            "assignee": (fields.get("assignee") or {}).get("displayName", ""),
            "assignee_id": (fields.get("assignee") or {}).get("accountId", ""),
            "reporter": (fields.get("reporter") or {}).get("displayName", ""),
            "reporter_id": (fields.get("reporter") or {}).get("accountId", ""),
            "priority": (fields.get("priority") or {}).get("name", ""),
            "epic_key": epic_key,
            "epic_summary": epic_summary,
            "service_field": service_value,
            "description": desc_text,
            "acceptance_criteria": self._extract_acceptance_criteria(fields),
            "sprint_name": (fields.get("sprint") or {}).get("name", ""),
            "sprint_id": (fields.get("sprint") or {}).get("id", ""),
            "created": fields.get("created", "")[:10],
            "updated": fields.get("updated", "")[:10],
            "labels": fields.get("labels", []),
        }

        if include_changelog:
            data["history"] = self._extract_changelog(issue.get("changelog", {}))

        return data

    def _extract_changelog(self, changelog: dict) -> list[dict]:
        """Extract a clean history list from Jira changelog."""
        entries = []
        for history in changelog.get("histories", []):
            author = history.get("author", {}).get("displayName", "")
            created = history.get("created", "")[:19]
            for item in history.get("items", []):
                entries.append({
                    "date": created,
                    "author": author,
                    "field": item.get("field", ""),
                    "from_value": item.get("fromString", "") or "",
                    "to_value": item.get("toString", "") or "",
                })
        return entries

    # ADF parsing lives in `core.jira.adf`. Methods below are thin wrappers
    # kept for backwards compat with existing callers inside this class.

    def _extract_ac_from_custom_field(self, fields: dict) -> str:
        from core.field_map import field_map
        from core.jira.adf import extract_ac_from_custom_field
        return extract_ac_from_custom_field(fields, field_map().acceptance_criteria)

    def _extract_ac_from_description(self, fields: dict) -> str:
        from core.jira.adf import extract_ac_from_description
        return extract_ac_from_description(fields)

    def _extract_acceptance_criteria(self, fields: dict) -> str:
        """Strict: return only the dedicated AC custom field value.

        Description content is no longer treated as a fallback — it's a
        migration problem, surfaced by `stories.services.check_story_quality`.
        """
        return self._extract_ac_from_custom_field(fields)

    def _extract_text_from_adf(self, adf: dict) -> str:
        """Delegates to `core.jira.adf.extract_text_from_adf` (pure function).
        Kept as a method for backwards compat with existing callers."""
        from core.jira.adf import extract_text_from_adf
        return extract_text_from_adf(adf)

    def extract_comments(self, comments: list[dict]) -> list[dict]:
        """Extract clean comment data from Jira comment response, newest first."""
        from datetime import datetime, timezone

        result = []
        for comment in comments:
            author = comment.get("author", {})
            body_adf = comment.get("body", {})

            # Parse ISO datetime (Jira returns e.g. "2026-04-07T08:18:23.456-0500")
            created_raw = comment.get("created", "")
            try:
                created_dt = datetime.fromisoformat(created_raw)
            except (ValueError, TypeError):
                created_dt = None

            result.append({
                "id": comment.get("id", ""),
                "author": author.get("displayName", "Unknown"),
                "author_avatar": author.get("avatarUrls", {}).get("24x24", ""),
                "created_dt": created_dt,
                "body": self._extract_text_from_adf(body_adf).strip(),
            })

        # Sort newest first
        result.sort(key=lambda c: c["created_dt"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        return result

    def extract_attachments(self, fields: dict) -> list[dict]:
        """Extract attachment data from issue fields."""
        result = []
        for att in fields.get("attachment", []):
            result.append({
                "id": att.get("id", ""),
                "filename": att.get("filename", ""),
                "mime_type": att.get("mimeType", ""),
                "size": att.get("size", 0),
                "content_url": att.get("content", ""),
                "thumbnail_url": att.get("thumbnail", ""),
                "author": att.get("author", {}).get("displayName", ""),
                "created": att.get("created", "")[:16].replace("T", " "),
                "is_image": att.get("mimeType", "").startswith("image/"),
            })
        return result

def get_jira_client() -> JiraClient:
    """Factory function to get a configured JiraClient instance."""
    return JiraClient()
