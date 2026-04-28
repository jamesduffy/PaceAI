import re
from datetime import datetime, timezone

import markdown as md
from django import template
from django.utils.safestring import mark_safe

register = template.Library()


@register.filter
def render_markdown(value):
    """Render markdown text as HTML."""
    if not value:
        return ""
    html = md.markdown(value, extensions=["tables", "fenced_code"])
    # Strip potentially dangerous tags
    html = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r'<iframe[^>]*>.*?</iframe>', '', html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r'\son\w+\s*=', ' ', html)  # Strip event handlers like onclick=
    return mark_safe(html)


@register.filter
def timeago(value):
    """Convert a datetime to a human-readable 'time ago' string."""
    if not isinstance(value, datetime):
        return ""

    now = datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    diff = now - value
    seconds = int(diff.total_seconds())

    if seconds < 0:
        return "just now"
    if seconds < 60:
        return "just now"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = hours // 24
    if days < 30:
        return f"{days} day{'s' if days != 1 else ''} ago"
    months = days // 30
    if months < 12:
        return f"{months} month{'s' if months != 1 else ''} ago"
    years = months // 12
    return f"{years} year{'s' if years != 1 else ''} ago"


@register.filter
def isoformat(value):
    """Format a datetime as a readable string."""
    if not isinstance(value, datetime):
        return ""
    return value.strftime("%Y-%m-%d %H:%M")


@register.filter
def findings_have_fix(findings, fix_type):
    """True if `findings` (a list of dicts) contains one with the given fix_type."""
    return any(f.get("fix_type") == fix_type for f in (findings or []))


@register.filter
def get_item(container, key):
    """Safe `container[key]` for use in templates. Works with dicts and lists.
    Returns None on any lookup error so templates can use |default: chains."""
    if container is None:
        return None
    try:
        return container[key]
    except (KeyError, IndexError, TypeError):
        pass
    try:
        return container.get(key)
    except AttributeError:
        return None


@register.simple_tag(takes_context=True)
def propagate_refresh(context, url):
    """Append ?refresh=1 to a fragment URL if the shell was loaded with it.

    Intended usage: pair with `{% url %}` so the fragment URL is reversed,
    not hardcoded:

        {% url 'dashboard:sprint_fragment' as sprint_url %}
        hx-get="{% propagate_refresh sprint_url %}"
    """
    request = context.get("request")
    if request and request.GET.get("refresh"):
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}refresh=1"
    return url
