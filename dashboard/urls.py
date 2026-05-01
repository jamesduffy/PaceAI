from django.urls import path

from . import views

app_name = "dashboard"

urlpatterns = [
    path("", views.index, name="index"),
    path("sprint-fragment/", views.sprint_fragment, name="sprint_fragment"),
    path("sidebar-sprint/", views.sidebar_sprint, name="sidebar_sprint"),
    path("insights/", views.dashboard_insights, name="insights"),
    path("insights/<int:pk>/fragment/", views.dashboard_insights_fragment, name="insights_fragment"),
    path("settings/", views.health_check, name="settings"),
    path("settings/test/", views.test_connection, name="test_connection"),
    path("settings/config/", views.save_team_config, name="save_team_config"),
    path("settings/preferences/", views.save_preferences, name="save_preferences"),
    path("usage/", views.usage_dashboard, name="usage"),
    path("tasks/", views.task_health, name="task_health"),
    path("tasks/cancel/", views.cancel_task, name="cancel_task"),
    path("tasks/detail/<str:app_label>/<str:model_name>/<int:pk>/", views.task_detail, name="task_detail"),
]
