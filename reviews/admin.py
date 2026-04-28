from django.contrib import admin

from .models import WeeklyReview


@admin.register(WeeklyReview)
class WeeklyReviewAdmin(admin.ModelAdmin):
    list_display = ["review_date", "period_start", "period_end", "overdue_count", "open_count", "completed_count"]
    list_filter = ["review_date"]
