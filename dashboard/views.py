import asyncio
import logging
from datetime import timedelta

from django.core.cache import cache
from django.conf import settings as django_settings
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.jira_client import JiraNotConfiguredError
from core.models import APIUsageLog, TeamConfig, UserPreferences
from meetings.models import ActionItem, Meeting
from standups.models import Standup

from .services import INSIGHTS_CACHE_KEY, get_dashboard_insights, get_sprint_progress

logger = logging.getLogger(__name__)


def index(request):
    """Dashboard shell. Pure ORM data — renders under 100ms. Jira sprint data
    is fetched by the HTMX fragment after initial render."""
    from .models import DashboardInsight

    today = timezone.now().date()

    open_items = ActionItem.objects.filter(status="open")
    overdue_items = [i for i in open_items if i.is_overdue]

    from django.db.models import Count
    recent_meetings = Meeting.objects.annotate(
        action_items_count=Count("action_items")
    )[:5]
    recent_standups = Standup.objects.annotate(
        updates_count=Count("updates")
    )[:5]

    week_start = today - timedelta(days=today.weekday())
    meetings_this_week = Meeting.objects.filter(
        date__gte=week_start, date__lte=today
    ).count()

    # Prefer an in-flight insight if one exists so users see the loader on
    # page refresh; otherwise show the latest processed insight.
    from core.task_utils import find_in_flight
    latest_insight = find_in_flight(DashboardInsight.objects.all()) or (
        DashboardInsight.objects
        .filter(status=DashboardInsight.STATUS_PROCESSED)
        .first()
    )

    context = {
        "overdue_count": len(overdue_items),
        "open_count": open_items.count(),
        "meetings_this_week": meetings_this_week,
        "recent_meetings": recent_meetings,
        "recent_standups": recent_standups,
        "overdue_items": overdue_items[:5],
        # sprint is loaded by the dashboard:sprint_fragment HTMX call after render.
        "sprint": None,
        "latest_insight": latest_insight,
    }
    return render(request, "dashboard/index.html", context)


def sprint_fragment(request):
    """HTMX fragment: fetch sprint progress and return KPI tile + detail bar
    (the detail bar is swapped via hx-swap-oob)."""
    from core.jira_client import set_force_refresh

    if request.GET.get("refresh"):
        set_force_refresh(True)

    sprint = None
    try:
        sprint = asyncio.run(get_sprint_progress())
    except JiraNotConfiguredError:
        logger.debug("Jira not configured — skipping sprint progress")
    except Exception:
        logger.exception("Failed to fetch sprint progress")
    finally:
        set_force_refresh(False)

    return render(request, "dashboard/partials/sprint_fragment.html", {"sprint": sprint})


def sidebar_sprint(request):
    """HTMX fragment: compact sprint widget for the sidebar."""
    sprint = None
    try:
        sprint = asyncio.run(get_sprint_progress())
    except JiraNotConfiguredError:
        pass
    except Exception:
        logger.exception("Failed to fetch sidebar sprint")
    return render(request, "dashboard/partials/sidebar_sprint.html", {"sprint": sprint})


def dashboard_insights(request):
    """HTMX endpoint: enqueue a DashboardInsight + return a polling wrapper.

    If a task is already in flight (pending or processing within the last
    10 minutes), returns THAT wrapper instead of creating a new row — rapid
    clicks don't spawn duplicate work.

    Under ImmediateBackend the task runs inline so the response contains
    the rendered insights immediately. Under a real backend it polls.
    """
    from core.task_utils import find_in_flight
    from .models import DashboardInsight
    from .tasks import generate_dashboard_insights_task

    if not django_settings.ANTHROPIC_API_KEY:
        return HttpResponse(
            '<div class="p-4 bg-yellow-50 rounded-lg text-sm text-yellow-800">'
            "Pace is not configured. Set ANTHROPIC_API_KEY in webapp/.env</div>"
        )

    # Always bust the insights cache on an explicit refresh so Claude is
    # re-called rather than returning the same cached markdown.
    cache.delete(INSIGHTS_CACHE_KEY)

    insight = find_in_flight(DashboardInsight.objects.all())
    if insight is None:
        insight = DashboardInsight.objects.create(status=DashboardInsight.STATUS_PENDING)
        generate_dashboard_insights_task.enqueue(insight_id=insight.pk)
        insight.refresh_from_db()
    return render(
        request,
        "dashboard/partials/insights_wrapper.html",
        {"insight": insight},
    )


def dashboard_insights_fragment(request, pk):
    """Polling fragment for DashboardInsight status."""
    from .models import DashboardInsight

    insight = get_object_or_404(DashboardInsight, pk=pk)
    return render(
        request,
        "dashboard/partials/insights_wrapper.html",
        {"insight": insight},
    )


# -------------------------------------------------------------------
# Health Check / Settings
# -------------------------------------------------------------------


def health_check(request):
    """Settings page showing integration health status."""
    from .services import check_integration
    integrations = ["claude", "jira", "azure", "database", "cache"]
    checks = []
    for name in integrations:
        check = check_integration(name)
        check["key"] = name  # internal key for test_connection URL
        checks.append(check)
    config = TeamConfig.get()
    prefs = UserPreferences.get()
    budget = _budget_context(config)
    return render(request, "dashboard/settings.html", {
        "checks": checks, "config": config, "prefs": prefs, "budget": budget,
    })


def _budget_context(config) -> dict:
    """Shared budget indicator dict used by /settings and /usage.

    Returns both spend and percent-used so templates don't have to do float
    arithmetic. `percent` is clamped to [0, 100] so progress-bar widths
    can be bound to it directly.
    """
    spent = APIUsageLog.get_current_month_spend()
    budget = float(config.monthly_ai_budget_usd or 0.0)
    if budget > 0:
        pct_raw = spent / budget * 100
    else:
        # Budget of 0 means AI is disabled — treat as 100% used so the UI
        # shows the "blocked" state clearly.
        pct_raw = 100.0 if spent > 0 or budget == 0 else 0.0
    pct = max(0.0, min(100.0, pct_raw))

    # Days remaining in the current calendar month (inclusive of today).
    now = timezone.now()
    if now.month == 12:
        next_month = now.replace(year=now.year + 1, month=1, day=1,
                                 hour=0, minute=0, second=0, microsecond=0)
    else:
        next_month = now.replace(month=now.month + 1, day=1,
                                 hour=0, minute=0, second=0, microsecond=0)
    days_left = max(0, (next_month.date() - now.date()).days)

    return {
        "spent": spent,
        "budget": budget,
        "percent": pct,
        "percent_raw": pct_raw,  # unclamped — useful for "over budget" banners
        "days_left": days_left,
        "over_80": pct_raw >= 80.0,
        "over_90": pct_raw >= 90.0,
        "exhausted": budget > 0 and spent >= budget,
        "disabled": budget <= 0,
    }


def test_connection(request):
    """HTMX endpoint: test a single integration and return updated card."""
    from .services import check_integration
    key = request.GET.get("key", "")
    if not key:
        return HttpResponse("Missing integration key", status=400)
    check = check_integration(key)
    check["key"] = key
    return render(request, "dashboard/partials/health_card.html", {"check": check})


def save_team_config(request):
    """Save team configuration from the settings form."""
    if request.method != "POST":
        return HttpResponse(status=405)

    config = TeamConfig.get()

    def parse_list(val):
        return [v.strip() for v in val.split(",") if v.strip()]

    def parse_int_list(val):
        return [int(v.strip()) for v in val.split(",") if v.strip().isdigit()]

    def _safe_int(val, default):
        try:
            return int(val)
        except (ValueError, TypeError):
            return default

    config.workflow_statuses = parse_list(request.POST.get("workflow_statuses", ""))
    config.done_statuses = parse_list(request.POST.get("done_statuses", ""))
    config.closed_statuses = parse_list(request.POST.get("closed_statuses", ""))
    config.service_values = parse_list(request.POST.get("service_values", ""))
    config.point_scale = parse_int_list(request.POST.get("point_scale", ""))
    config.sprint_duration_days = max(1, _safe_int(request.POST.get("sprint_duration_days"), 10))
    config.ktlo_cap_percent = max(0, min(100, _safe_int(request.POST.get("ktlo_cap_percent"), 30)))
    config.point_warning_threshold = max(1, _safe_int(request.POST.get("point_warning_threshold"), 8))
    config.point_blocker_threshold = max(1, _safe_int(request.POST.get("point_blocker_threshold"), 13))
    config.default_capacity = max(1, _safe_int(request.POST.get("default_capacity"), 8))
    config.target_points_min = max(0, _safe_int(request.POST.get("target_points_min"), 2))
    config.target_points_max = max(1, _safe_int(request.POST.get("target_points_max"), 5))
    config.unplanned_label = request.POST.get("unplanned_label", "unplanned").strip()
    config.story_issue_type = request.POST.get("story_issue_type", "Story").strip()
    config.epic_issue_type = request.POST.get("epic_issue_type", "Epic").strip()

    # Monthly AI budget — optional field, preserves the current value if the
    # form is submitted without it so we don't silently wipe the cap.
    raw_budget = request.POST.get("monthly_ai_budget_usd")
    if raw_budget is not None and raw_budget != "":
        try:
            config.monthly_ai_budget_usd = max(0.0, float(raw_budget))
        except (ValueError, TypeError):
            pass  # keep the existing budget if the value is unparseable

    config.save()
    TeamConfig.clear_cache()

    messages.success(request, "Pace learned your team's settings!")
    return redirect("dashboard:settings")


def usage_dashboard(request):
    """API usage tracking dashboard with real token-based cost estimates."""
    from .services import aggregate_by, cost_of_rows

    now = timezone.now()
    last_7 = now - timedelta(days=7)
    last_30 = now - timedelta(days=30)
    last_90 = now - timedelta(days=90)

    rows_7 = list(APIUsageLog.objects.filter(timestamp__gte=last_7))
    rows_30 = list(APIUsageLog.objects.filter(timestamp__gte=last_30))
    rows_90 = list(APIUsageLog.objects.filter(timestamp__gte=last_90))

    totals_7 = {
        "calls": len(rows_7),
        "input": sum(r.input_tokens for r in rows_7),
        "output": sum(r.output_tokens for r in rows_7),
        "cache_write": sum(r.cache_creation_tokens for r in rows_7),
        "cache_read": sum(r.cache_read_tokens for r in rows_7),
        "cost": cost_of_rows(rows_7),
    }
    totals_30 = {
        "calls": len(rows_30),
        "input": sum(r.input_tokens for r in rows_30),
        "output": sum(r.output_tokens for r in rows_30),
        "cache_write": sum(r.cache_creation_tokens for r in rows_30),
        "cache_read": sum(r.cache_read_tokens for r in rows_30),
        "cost": cost_of_rows(rows_30),
    }
    totals_90 = {
        "calls": len(rows_90),
        "cost": cost_of_rows(rows_90),
    }

    return render(request, "dashboard/usage.html", {
        "totals_7": totals_7,
        "totals_30": totals_30,
        "totals_90": totals_90,
        "by_feature_30d": aggregate_by(rows_30, "feature"),
        "by_model_30d": aggregate_by(rows_30, "model_used"),
        "by_feature_7d": aggregate_by(rows_7, "feature"),
        "recent_calls": APIUsageLog.objects.all()[:20],
        "budget": _budget_context(TeamConfig.get()),
    })


def task_health(request):
    """List recent background-task rows across every StatusTrackedModel.

    Surfaces failures, in-flight rows, and recent completions so the user
    has a single place to see "did my transcript/review/draft actually
    finish?" — the question that otherwise requires five page loads.
    """
    from meetings.models import Meeting
    from standups.models import Standup
    from reviews.models import WeeklyReview
    from stories.models import StoryAudit
    from jira_integration.models import AIReview, CapacityInsight
    from .models import DashboardInsight

    # (label, queryset, detail_url_name — all use pk= as the URL kwarg)
    TRACKED = [
        ("Meeting", Meeting.objects.order_by("-started_at", "-created_at"),
         "meetings:detail_by_id"),
        ("Standup", Standup.objects.order_by("-started_at", "-created_at"),
         "standups:detail_by_id"),
        ("Weekly review", WeeklyReview.objects.order_by("-started_at", "-created_at"),
         "reviews:detail"),
        ("Story audit", StoryAudit.objects.order_by("-started_at", "-created_at"),
         "stories:audit_detail"),
        ("AI review", AIReview.objects.order_by("-started_at", "-created_at"), None),
        ("Capacity insight", CapacityInsight.objects.order_by("-started_at", "-created_at"), None),
        ("Dashboard insight", DashboardInsight.objects.order_by("-started_at", "-created_at"), None),
    ]

    recent, failed, in_flight = [], [], []
    failure_cutoff = timezone.now() - timedelta(hours=24)
    for label, qs, url_name in TRACKED:
        model_cls = qs.model
        model_label = f"{model_cls._meta.app_label}.{model_cls.__name__}"
        for row in qs[:20]:
            entry = {
                "kind": label,
                "row": row,
                "detail_url_name": url_name,
                "model_label": model_label,
                "app_label": model_cls._meta.app_label,
                "model_name": model_cls.__name__,
            }
            recent.append(entry)
            if row.status == "failed":
                ref = row.completed_at or row.started_at or getattr(row, "created_at", None)
                if ref and ref >= failure_cutoff:
                    failed.append(entry)
            elif row.status in ("pending", "processing"):
                in_flight.append(entry)

    def _ts(e):
        r = e["row"]
        return (r.started_at or r.completed_at or getattr(r, "created_at", None)
                or timezone.now())

    recent.sort(key=_ts, reverse=True)
    recent = recent[:40]

    return render(request, "dashboard/task_health.html", {
        "counts": {
            "failed": len(failed),
            "in_flight": len(in_flight),
            "recent": len(recent),
        },
        "failed": failed[:10],
        "in_flight": in_flight[:10],
        "recent": recent,
    })


def task_detail(request, app_label, model_name, pk):
    """Raw admin-style detail view for any StatusTrackedModel row.

    Lists every concrete (non-relational) field with type-aware rendering so
    background-task rows can be inspected without an admin login.
    """
    from django.apps import apps
    import json

    try:
        model_cls = apps.get_model(app_label, model_name)
    except LookupError:
        from django.http import Http404
        raise Http404("Unknown model")

    row = get_object_or_404(model_cls, pk=pk)

    fields = []
    for field in model_cls._meta.get_fields():
        if field.is_relation:
            continue
        try:
            value = getattr(row, field.name)
        except AttributeError:
            continue
        field_type = type(field).__name__
        if "JSON" in field_type:
            rendered = json.dumps(value, indent=2, default=str) if value else ""
            kind = "json"
        elif "Text" in field_type:
            rendered = value or ""
            kind = "text"
        elif "DateTime" in field_type:
            rendered = value.isoformat() if value else "—"
            kind = "datetime"
        else:
            rendered = str(value) if value is not None else "—"
            kind = "scalar"
        fields.append({
            "name": field.name,
            "verbose_name": getattr(field, "verbose_name", field.name),
            "rendered": rendered,
            "kind": kind,
        })

    return render(request, "dashboard/task_detail.html", {
        "row": row,
        "fields": fields,
        "model_label": f"{app_label}.{model_name}",
        "app_label": app_label,
        "model_name": model_name,
    })


def cancel_task(request):
    """HTMX endpoint: force a non-terminal task row into failed state.

    Accepts POST with `model_label` (e.g. "dashboard.DashboardInsight") and
    `pk`. Marks the row failed so it stops blocking find_in_flight dedup and
    new retries can be created. Returns HX-Refresh to reload the task health
    page.
    """
    if request.method != "POST":
        return HttpResponse(status=405)

    from django.apps import apps

    model_label = request.POST.get("model_label", "")
    try:
        pk = int(request.POST.get("pk", ""))
    except (ValueError, TypeError):
        return HttpResponse("Invalid pk", status=400)

    try:
        model_cls = apps.get_model(model_label)
    except (LookupError, ValueError):
        return HttpResponse("Unknown model type", status=400)

    row = get_object_or_404(model_cls, pk=pk)
    if not row.is_terminal:
        row.status = row.STATUS_FAILED
        row.error_message = "Cancelled by user"
        row.completed_at = timezone.now()
        row.save(update_fields=["status", "error_message", "completed_at"])

    return HttpResponse(headers={"HX-Refresh": "true"})


def save_preferences(request):
    """Save user preferences from the settings form."""
    if request.method != "POST":
        return HttpResponse(status=405)

    prefs = UserPreferences.get()
    prefs.timezone = request.POST.get("timezone", "America/New_York").strip()
    try:
        prefs.items_per_page = max(5, min(100, int(request.POST.get("items_per_page", 20))))
    except (ValueError, TypeError):
        prefs.items_per_page = 20
    prefs.default_view = request.POST.get("default_view", "dashboard").strip()
    density = request.POST.get("density", "comfortable")
    if density in ("comfortable", "compact"):
        prefs.density = density
    prefs.save()
    UserPreferences.clear_cache()

    messages.success(request, "Pace saved your preferences!")
    return redirect("dashboard:settings")
