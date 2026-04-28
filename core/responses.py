"""Small HTTP response helpers used by HTMX endpoints.

Most HTMX endpoints return a tiny inline status span — a checkmark + message
on success, a red text on failure. Duplicating the SVG + tailwind classes
across every view was drift-prone; centralize the markup here.

These helpers emit design-token color classes (`text-done`, `text-blocked`,
`text-pending`) which are wired to CSS variables in `static/css/pace.css`
and the Tailwind config in `templates/base.html`. The embedded checkmark
SVG uses `stroke="currentColor"` so it inherits the span's text color.
"""
from django.http import HttpResponse

_CHECK_SVG = (
    '<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">'
    '<path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" '
    'd="M5 13l4 4L19 7"/></svg>'
)


def inline_success(message: str, extra_html: str = "") -> HttpResponse:
    """Green check + message span — the standard HTMX success swap.

    ``extra_html`` is appended after the message; use it for a subtler
    trailing note (e.g. \"Description text was not modified.\").
    """
    trailing = f" {extra_html}" if extra_html else ""
    return HttpResponse(
        f'<span class="inline-flex items-center gap-1 text-sm text-done">'
        f"{_CHECK_SVG} {message}{trailing}</span>"
    )


def inline_error(message: str, status: int = 500) -> HttpResponse:
    """Red text span. Status defaults to 500 so HTMX surfaces it."""
    return HttpResponse(
        f'<span class="text-sm text-blocked">{message}</span>',
        status=status,
    )


def inline_warning(message: str, status: int = 200) -> HttpResponse:
    """Amber text span — for 'configured wrong / not supported' conditions
    that aren't code failures."""
    return HttpResponse(
        f'<span class="text-sm text-pending">{message}</span>',
        status=status,
    )
