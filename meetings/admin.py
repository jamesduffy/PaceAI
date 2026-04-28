from django.contrib import admin

from .models import ActionItem, Meeting


@admin.register(Meeting)
class MeetingAdmin(admin.ModelAdmin):
    list_display = ["date", "title", "source_type", "created_at"]
    list_filter = ["source_type", "date"]
    search_fields = ["title", "notes_markdown"]
    prepopulated_fields = {"slug": ("title",)}


@admin.register(ActionItem)
class ActionItemAdmin(admin.ModelAdmin):
    list_display = ["action_short", "owner", "status", "due_date", "jira_ticket_key"]
    list_filter = ["status", "owner"]
    search_fields = ["action", "owner", "jira_ticket_key"]

    @admin.display(description="Action")
    def action_short(self, obj):
        return obj.action[:80] + "..." if len(obj.action) > 80 else obj.action
