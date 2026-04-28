"""Pure helpers for Atlassian Document Format (Jira's rich-text JSON format).

No HTTP, no Django ORM — just in-memory transformations on dicts and strings.
That's the whole point: these are the parts of Jira integration we can
unit-test without mocking the network.

Public API:
- `extract_text_from_adf(adf)` — flatten an ADF dict into plain text
- `text_to_adf(text)` — wrap plain text in a minimal ADF document
- `extract_ac_from_custom_field(fields)` — return AC custom field value (strict)
- `extract_ac_from_description(fields)` — best-effort AC extraction from desc
- `AC_HEADING_PATTERNS`, `AC_GWT_PATTERN` — shared regex constants

`fields` inputs are the `issue.fields` dict from the Jira REST response.
"""
import re


# Regex patterns for spotting AC-shaped content embedded in a description.
# Shared between the extractor and `stories.services._description_contains_ac_markers`
# so both paths agree on what counts as AC in a description.
AC_HEADING_PATTERNS = [
    r"(?:^|\n)#+\s*[Aa]cceptance\s+[Cc]riteria\s*\n([\s\S]*?)(?=\n#+\s|\Z)",
    r"(?:^|\n)[Aa]cceptance\s+[Cc]riteria[:.]?\s*\n([\s\S]*?)(?=\n[A-Z][a-z]+[:.]?\s*\n|\Z)",
    r"(?:^|\n)\*\*[Aa]cceptance\s+[Cc]riteria\*\*[:.]?\s*\n([\s\S]*?)(?=\n\*\*|\Z)",
]
AC_GWT_PATTERN = r"(?:Given|When|Then|And)\s+.+"


def extract_text_from_adf(adf) -> str:
    """Recursively flatten an ADF document (or any node) to plain text.

    Returns empty string for `None`, non-dicts, or empty structures. Handles:
    - text nodes
    - mentions, inline cards, emoji, hard breaks
    - block nodes (paragraphs, headings, list items) with trailing newlines
    """
    if not isinstance(adf, dict):
        return ""
    node_type = adf.get("type", "")
    text_parts: list[str] = []

    if node_type == "text":
        text_parts.append(adf.get("text", ""))
    elif node_type == "mention":
        text_parts.append(adf.get("attrs", {}).get("text", ""))
    elif node_type == "inlineCard":
        text_parts.append(adf.get("attrs", {}).get("url", ""))
    elif node_type == "emoji":
        text_parts.append(adf.get("attrs", {}).get("shortName", ""))
    elif node_type == "hardBreak":
        text_parts.append("\n")
    elif node_type == "listItem":
        text_parts.append("- ")
    elif node_type == "heading":
        level = adf.get("attrs", {}).get("level", 1)
        text_parts.append("#" * level + " ")

    for child in adf.get("content", []):
        text_parts.append(extract_text_from_adf(child))

    # Block-level elements get a trailing newline so flattened text reads
    # like markdown rather than a single run-on string.
    if node_type in (
        "paragraph", "heading", "listItem", "codeBlock",
        "blockquote", "rule", "mediaSingle",
    ):
        text_parts.append("\n")

    return "".join(text_parts)


def text_to_adf(text: str) -> dict:
    """Wrap plain text in a minimal ADF doc — one paragraph per newline-delimited line.
    Used for write paths (description, AC) that require ADF."""
    paragraphs = []
    for line in text.strip().split("\n"):
        paragraphs.append({
            "type": "paragraph",
            "content": [{"type": "text", "text": line}] if line.strip() else [],
        })
    return {"type": "doc", "version": 1, "content": paragraphs}


def extract_ac_from_custom_field(fields: dict, ac_field_id: str) -> str:
    """Return the AC custom field value from a Jira issue's fields dict,
    stripped. Empty string if unset."""
    ac_raw = fields.get(ac_field_id)
    if not ac_raw:
        return ""
    text = extract_text_from_adf(ac_raw) if isinstance(ac_raw, dict) else str(ac_raw)
    return text.strip()


def extract_ac_from_description(fields: dict) -> str:
    """Best-effort extraction of AC-looking text from an issue's description.

    Used by the audit layer to OFFER a migration — NOT as a fallback for
    reads. Tries heading blocks first, then multi-line GWT, then inline GWT
    (2+ distinct Given/When/Then verbs).
    """
    desc = fields.get("description")
    desc_text = extract_text_from_adf(desc) if isinstance(desc, dict) else (desc or "")
    if not desc_text:
        return ""

    for pattern in AC_HEADING_PATTERNS:
        match = re.search(pattern, desc_text)
        if match:
            return match.group(1).strip()

    # Multi-line GWT: entire lines starting with Given/When/Then/And.
    gwt_lines = re.findall(AC_GWT_PATTERN, desc_text, re.IGNORECASE)
    if len(gwt_lines) >= 2:
        return "\n".join(gwt_lines)

    # Inline GWT: one line with 2+ distinct verbs — return the lines
    # containing any verb so the user can edit from there.
    distinct = {
        m.lower()
        for m in re.findall(r"\b(Given|When|Then)\b", desc_text, re.IGNORECASE)
    }
    if len(distinct) >= 2:
        hit_lines = [
            line for line in desc_text.splitlines()
            if re.search(r"\b(Given|When|Then)\b", line, re.IGNORECASE)
        ]
        if hit_lines:
            return "\n".join(hit_lines).strip()
    return ""
