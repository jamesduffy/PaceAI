"""Jira-specific helpers. Currently only ADF (Atlassian Document Format)
parsing; expect transport + client to move here over time.

Public imports re-exported for convenience — no `from core.jira.adf import X`
required at call sites.
"""
from core.jira.adf import (
    AC_GWT_PATTERN,
    AC_HEADING_PATTERNS,
    extract_ac_from_custom_field,
    extract_ac_from_description,
    extract_text_from_adf,
    text_to_adf,
)

__all__ = [
    "AC_GWT_PATTERN",
    "AC_HEADING_PATTERNS",
    "extract_ac_from_custom_field",
    "extract_ac_from_description",
    "extract_text_from_adf",
    "text_to_adf",
]
