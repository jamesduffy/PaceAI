from django.contrib import admin

from .models import TeamConfig


@admin.register(TeamConfig)
class TeamConfigAdmin(admin.ModelAdmin):
    pass
