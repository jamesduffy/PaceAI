import asyncio
import csv
import logging
from datetime import date, datetime, timedelta

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string

from core.jira_client import JiraNotConfiguredError, get_jira_client
from core.responses import inline_error, inline_success, inline_warning

from .models import ExecSummary, WeeklyReview
from .services import create_pending_review
from .tasks import generate_exec_summary_task, generate_weekly_review_task

logger = logging.getLogger(__name__)


def review_list(request):
    reviews = WeeklyReview.objects.all()
    return render(request, "reviews/list.html", {"reviews": reviews})


def generate(request):
    if request.method == "POST":
        start = request.POST.get("period_start")
        end = request.POST.get("period_end")

        today = date.today()
        period_start = date.fromisoformat(start) if start else today - timedelta(days=7)
        period_end = date.fromisoformat(end) if end else today

        review = create_pending_review(period_start, period_end)
        generate_weekly_review_task.enqueue(review_id=review.pk)
        return redirect("reviews:detail", pk=review.pk)

    today = date.today()
    default_start = (today - timedelta(days=7)).isoformat()
    default_end = today.isoformat()
    return render(
        request,
        "reviews/generate.html",
        {"default_start": default_start, "default_end": default_end},
    )


def review_detail(request, pk):
    review = get_object_or_404(WeeklyReview, pk=pk)
    return render(request, "reviews/detail.html", {"review": review})


def review_detail_fragment(request, pk):
    """HTMX fragment polled while a review is still generating."""
    review = get_object_or_404(WeeklyReview, pk=pk)
    return render(request, "reviews/partials/detail_body.html", {"review": review})


def post_to_epic(request, pk):
    """HTMX endpoint: post the weekly review as a comment on the team's
    Operations & KTLO epic for the current quarter.

    Resolves the epic by naming convention (per CLAUDE.md):
      "CY<yy>Q<q> – Operations & KTLO"
    Falls back to any epic matching "Operations & KTLO" if the dated match
    isn't found.
    """
    if request.method != "POST":
        return HttpResponse(status=405)

    review = get_object_or_404(WeeklyReview, pk=pk)
    if not review.is_terminal or review.status != WeeklyReview.STATUS_PROCESSED:
        return inline_error("Review is not ready to distribute yet.", status=400)
    if not review.report_markdown.strip():
        return inline_error("Review has no content to post.", status=400)

    from core.models import TeamConfig
    config = TeamConfig.get()
    today = date.today()
    quarter = (today.month - 1) // 3 + 1
    yy = today.year % 100
    dated_name = f"CY{yy}Q{quarter} – Operations & KTLO"

    try:
        jira = get_jira_client()

        async def _resolve_epic():
            # Try the dated name first, then a broad fallback.
            dated_jql = (
                f'project = {jira.project_key} AND issuetype = {config.epic_issue_type} '
                f'AND summary ~ "\\"{dated_name}\\"" ORDER BY updated DESC'
            )
            results = await jira.search_jql(dated_jql, max_results=5)
            if results:
                return results[0]
            # Fallback — any Operations & KTLO epic not Done
            fallback_jql = (
                f'project = {jira.project_key} AND issuetype = {config.epic_issue_type} '
                f'AND summary ~ "Operations KTLO" AND statusCategory != Done '
                f'ORDER BY updated DESC'
            )
            results = await jira.search_jql(fallback_jql, max_results=5)
            return results[0] if results else None

        epic = asyncio.run(_resolve_epic())
        if not epic:
            return inline_warning(
                f'No Operations &amp; KTLO epic found. Expected something like "{dated_name}".',
                status=404,
            )

        epic_key = epic.get("key", "")
        body = (
            f"Weekly review — {review.period_start} to {review.period_end}\n"
            f"Posted by PaceAI.\n\n"
            f"{review.report_markdown}"
        )
        asyncio.run(jira.add_comment(epic_key, body))
    except JiraNotConfiguredError:
        return inline_warning(
            "Pace needs his Jira collar — configure it in Settings.",
            status=400,
        )
    except Exception:
        logger.exception("Failed to post review %s to epic", pk)
        return inline_error("Pace couldn't post the review. Try again.")

    return inline_success(
        "Posted to",
        extra_html=f'<a href="/jira/issue/{epic_key}/" class="font-semibold underline">{epic_key}</a>',
    )


def exec_summary_list(request):
    summaries = ExecSummary.objects.all()
    return render(request, "reviews/exec_summary_list.html", {"summaries": summaries})


def exec_summary_generate(request):
    """Create a pending ExecSummary + enqueue the generation task."""
    if request.method != "POST":
        return redirect("reviews:exec_summary_list")
    today = date.today()
    period_end = today
    period_start = period_end - timedelta(days=7)

    from django.conf import settings as django_settings
    if not django_settings.ANTHROPIC_API_KEY:
        messages.warning(
            request,
            "Pace needs his API collar — set ANTHROPIC_API_KEY in webapp/.env",
        )
        return redirect("reviews:exec_summary_list")

    summary = ExecSummary.objects.create(
        period_start=period_start,
        period_end=period_end,
        status=ExecSummary.STATUS_PENDING,
    )
    generate_exec_summary_task.enqueue(summary_id=summary.pk)
    return redirect("reviews:exec_summary_detail", pk=summary.pk)


def exec_summary_detail(request, pk):
    summary = get_object_or_404(ExecSummary, pk=pk)
    return render(request, "reviews/exec_summary_detail.html", {"summary": summary})


def exec_summary_detail_fragment(request, pk):
    summary = get_object_or_404(ExecSummary, pk=pk)
    return render(
        request,
        "reviews/partials/exec_summary_body.html",
        {"summary": summary},
    )


def export_reviews_csv(request):
    """Export all weekly reviews as CSV."""
    reviews = WeeklyReview.objects.all()
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="weekly_reviews.csv"'
    writer = csv.writer(response)
    writer.writerow(["Review Date", "Period Start", "Period End", "Overdue", "Open", "Completed", "Created"])
    for review in reviews:
        writer.writerow([
            review.review_date, review.period_start, review.period_end,
            review.overdue_count, review.open_count, review.completed_count,
            review.created_at.strftime("%Y-%m-%d"),
        ])
    return response


def _render_pdf_response(html: str, filename: str) -> HttpResponse:
    """Convert an HTML string to a PDF download response.

    WeasyPrint is imported lazily because its top-level import pulls in heavy
    native dependencies (cairo, pango, gobject) and noticeably slows startup.
    If the library is missing or fails, return a 500 with a readable message
    instead of a traceback — Pace's "I can't fetch this" voice.
    """
    try:
        from weasyprint import HTML  # Lazy import — see docstring.
    except ImportError:
        logger.exception("WeasyPrint is not installed")
        return HttpResponse(
            "Pace can't print right now — WeasyPrint is not installed. "
            "Install it with `pip install weasyprint==63.1` and make sure "
            "cairo, pango, and gdk-pixbuf are present on the host.",
            status=500,
            content_type="text/plain",
        )

    try:
        pdf_bytes = HTML(string=html).write_pdf()
    except Exception:
        logger.exception("WeasyPrint failed to render PDF for %s", filename)
        return HttpResponse(
            "Pace hit a snag rendering the PDF. Check the server logs for details.",
            status=500,
            content_type="text/plain",
        )

    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def export_review_pdf(request, pk):
    """Download a Weekly Review as a print-friendly PDF."""
    review = get_object_or_404(WeeklyReview, pk=pk)
    if review.status != WeeklyReview.STATUS_PROCESSED:
        return HttpResponse(
            "Pace hasn't finished this review yet — try again once it's processed.",
            status=400,
            content_type="text/plain",
        )

    html = render_to_string(
        "reviews/pdf/weekly_review.html",
        {
            "review": review,
            "generated_at": datetime.now(),
        },
    )
    filename = f"weekly-review-{review.period_start}-to-{review.period_end}.pdf"
    return _render_pdf_response(html, filename)


def export_exec_summary_pdf(request, pk):
    """Download an Exec Summary as a print-friendly PDF."""
    summary = get_object_or_404(ExecSummary, pk=pk)
    if summary.status != ExecSummary.STATUS_PROCESSED:
        return HttpResponse(
            "Pace hasn't finished this exec summary yet — try again once it's processed.",
            status=400,
            content_type="text/plain",
        )

    result = summary.result_json or {}
    html = render_to_string(
        "reviews/pdf/exec_summary.html",
        {
            "summary": summary,
            "tagline": result.get("tagline") or "",
            "bullets": result.get("bullets") or [],
            "generated_at": datetime.now(),
        },
    )
    filename = f"exec-summary-{summary.period_start}-to-{summary.period_end}.pdf"
    return _render_pdf_response(html, filename)
