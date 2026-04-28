"""Helpers for tasks that update a StatusTrackedModel row in place."""
import asyncio
import logging
from contextlib import contextmanager
from datetime import timedelta

from django.utils import timezone

logger = logging.getLogger(__name__)


def run_async(coro):
    """Canonical wrapper for awaiting a coroutine from sync task code.

    Why a helper and not a bare `asyncio.run(...)`:
    - Provides a single place to rework when/if we move to async tasks.
    - Future: swap in a shared event loop / anyio, without touching call sites.
    - Makes grep hits obvious — "what sync contexts still call async Jira?"

    Rule: tasks stay `def` (sync). At most ONE `run_async()` per task body,
    used to collect dicts from async IO. All ORM writes happen sync before
    or after that call. Don't nest run_async() calls.
    """
    return asyncio.run(coro)


def find_in_flight(queryset, max_age_minutes: int = 10):
    """Return the most recent non-terminal StatusTrackedModel row from
    `queryset`, or None if the newest pending/processing row is older than
    `max_age_minutes` (stale row — ignore and let the caller create a fresh one).

    Used to dedup "click this button to enqueue a task" flows so rapid clicks
    don't spawn duplicate rows for the same work.
    """
    from core.models import StatusTrackedModel

    cutoff = timezone.now() - timedelta(minutes=max_age_minutes)
    candidate = (
        queryset.filter(
            status__in=[
                StatusTrackedModel.STATUS_PENDING,
                StatusTrackedModel.STATUS_PROCESSING,
            ],
        )
        .order_by("-started_at", "-pk")
        .first()
    )
    if candidate is None:
        return None
    # Use started_at if the task has begun, otherwise fall back to the row's
    # created_at or the current time as the reference for staleness.
    ref = candidate.started_at or getattr(candidate, "created_at", None)
    if ref and ref < cutoff:
        return None
    return candidate


@contextmanager
def track_status(row):
    """Wrap a task body with status transitions.

    On enter: row.status = processing, row.started_at = now.
    On clean exit: row.status = processed, row.completed_at = now.
    On exception: row.status = failed, row.error_message = str(exc)[:500], re-raise.

    The row must be a concrete StatusTrackedModel subclass instance with a pk.
    """
    from core.models import StatusTrackedModel

    if not isinstance(row, StatusTrackedModel):
        raise TypeError(f"track_status requires a StatusTrackedModel, got {type(row).__name__}")

    row.status = StatusTrackedModel.STATUS_PROCESSING
    row.started_at = timezone.now()
    row.error_message = ""
    row.save(update_fields=["status", "started_at", "error_message"])

    try:
        yield row
    except Exception as exc:
        logger.exception("Task failed for %s pk=%s", type(row).__name__, row.pk)
        row.status = StatusTrackedModel.STATUS_FAILED
        row.error_message = str(exc)[:500]
        row.completed_at = timezone.now()
        row.save(update_fields=["status", "error_message", "completed_at"])
        raise

    row.status = StatusTrackedModel.STATUS_PROCESSED
    row.completed_at = timezone.now()
    row.save(update_fields=["status", "completed_at"])
