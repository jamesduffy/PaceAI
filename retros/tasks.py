import logging

from django.tasks import task

from core.task_utils import track_status

logger = logging.getLogger(__name__)


@task()
def analyze_retro_task(retro_id: int) -> int:
    """Parse retro transcript/notes into structured output via Claude.

    Flow:
    1. Load the Retro row.
    2. Transition ``pending -> processing`` via ``track_status``.
    3. Build a Claude-ready context dict.
    4. Call ``ClaudeClient.analyze_retro`` (Sonnet, JSON response).
    5. Persist the five output fields back onto the row.
    6. ``track_status`` transitions to ``processed`` on clean exit, or
       ``failed`` on exception (error captured in ``error_message``).
    """
    # Imports are function-local so task auto-discovery doesn't pull in Claude
    # / ORM dependencies at module import time.
    from core.claude_client import get_claude_client

    from .models import Retro
    from .services import build_retro_context, persist_retro_analysis, retro_to_action_items

    retro = Retro.objects.get(pk=retro_id)
    with track_status(retro):
        context = build_retro_context(retro)
        claude = get_claude_client()
        result = claude.analyze_retro(context)
        persist_retro_analysis(retro, result)
        # Promote retro action items into the main ActionItem tracker so they
        # show up alongside meeting/standup items. Failures inside the helper
        # are already logged and won't prevent the retro from being marked
        # processed.
        try:
            retro_to_action_items(retro)
        except Exception:
            # Defensive: never fail the whole task because of a downstream
            # action-item promotion issue. The retro analysis itself
            # succeeded; users can re-promote via the manual button.
            logger.exception("Failed to promote retro %s action items", retro.pk)
    return retro.pk
