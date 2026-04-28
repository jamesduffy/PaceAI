from django.contrib import admin

from .models import Retro


@admin.register(Retro)
class RetroAdmin(admin.ModelAdmin):
    list_display = ("date", "kind", "status", "created_at")
    list_filter = ("kind", "status")
    search_fields = ("title",)
    readonly_fields = ("started_at", "completed_at", "error_message", "created_at", "updated_at")
