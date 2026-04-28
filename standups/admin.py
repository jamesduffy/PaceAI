from django.contrib import admin

from .models import Standup, StandupNote, StandupUpdate


class StandupUpdateInline(admin.TabularInline):
    model = StandupUpdate
    extra = 0


class StandupNoteInline(admin.TabularInline):
    model = StandupNote
    extra = 0
    fields = ["category", "person_name", "text", "promoted_jira_key", "promoted_action_item"]


@admin.register(Standup)
class StandupAdmin(admin.ModelAdmin):
    list_display = ["date", "slug", "created_at"]
    list_filter = ["date"]
    inlines = [StandupUpdateInline, StandupNoteInline]


@admin.register(StandupUpdate)
class StandupUpdateAdmin(admin.ModelAdmin):
    list_display = ["person_name", "standup", "jira_comment_status"]
    list_filter = ["jira_comment_status", "person_name"]


@admin.register(StandupNote)
class StandupNoteAdmin(admin.ModelAdmin):
    list_display = ["category", "person_name", "standup", "promoted_jira_key", "created_at"]
    list_filter = ["category", "standup__date"]
    search_fields = ["text", "person_name"]
