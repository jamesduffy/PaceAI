"""Context processors that expose globally-useful objects to every template.

These run on every request, so they must be cheap — UserPreferences caches
the singleton in-process to avoid hitting the DB on every page load.
"""

from __future__ import annotations


def user_preferences(request):
    """Expose the `UserPreferences` singleton to every template as `user_prefs`.

    Returns `{"user_prefs": None}` if the preferences row can't be loaded
    (e.g. during initial migration or in environments where the DB is not
    yet reachable) — templates should check for None before dereferencing.
    """
    try:
        from core.models import UserPreferences
        return {"user_prefs": UserPreferences.get()}
    except Exception:
        return {"user_prefs": None}
