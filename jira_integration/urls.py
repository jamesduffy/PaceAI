from django.urls import path

from . import views

app_name = "jira_integration"

urlpatterns = [
    path("", views.search, name="search"),
    path("fragment/search/", views.search_fragment, name="search_fragment"),
    path("sprint/", views.sprint_board, name="sprint"),
    path("sprint/fragment/", views.sprint_board_fragment, name="sprint_board_fragment"),
    path("team/", views.team_workload, name="team_workload"),
    path("team/fragment/", views.team_workload_fragment, name="team_workload_fragment"),
    path("team/capacity-insights/", views.capacity_insights, name="capacity_insights"),
    path(
        "team/capacity-insights/<int:pk>/fragment/",
        views.capacity_insights_fragment,
        name="capacity_insights_fragment",
    ),
    path("team/members/", views.team_members, name="team_members"),
    path("team/members/add/", views.team_member_add, name="team_member_add"),
    path(
        "team/members/search-jira/",
        views.team_member_search_jira,
        name="team_member_search_jira",
    ),
    path("team/members/<int:pk>/edit/", views.team_member_edit, name="team_member_edit"),
    path(
        "team/members/<int:pk>/delete/",
        views.team_member_delete,
        name="team_member_delete",
    ),
    path("epics/", views.epic_list, name="epic_list"),
    path("epics/fragment/", views.epic_list_fragment, name="epic_list_fragment"),
    path("dependencies/", views.dependencies_view, name="dependencies"),
    path(
        "dependencies/fragment/",
        views.dependencies_fragment,
        name="dependencies_fragment",
    ),
    path("epics/<str:key>/", views.epic_detail, name="epic_detail"),
    path("epics/<str:key>/fragment/", views.epic_detail_fragment, name="epic_detail_fragment"),
    path("issue/<str:key>/", views.issue_detail, name="issue_detail"),
    path("issue/<str:key>/fragment/", views.issue_detail_fragment, name="issue_detail_fragment"),
    path("issue/<str:key>/update/", views.issue_update_field, name="issue_update"),
    path(
        "issue/<str:key>/assignee-search/",
        views.issue_assignee_search,
        name="issue_assignee_search",
    ),
    path("issue/<str:key>/comment/", views.issue_post_comment, name="issue_post_comment"),
    path("issue/<str:key>/transitions/", views.issue_get_transitions, name="issue_get_transitions"),
    path("issue/<str:key>/transition/", views.issue_transition, name="issue_transition"),
    path("issue/<str:key>/ai-review/", views.issue_ai_review, name="issue_ai_review"),
    path(
        "ai-review/<int:pk>/fragment/",
        views.issue_ai_review_fragment,
        name="issue_ai_review_fragment",
    ),
    path("issue/<str:key>/apply-ai/", views.issue_apply_ai, name="issue_apply_ai"),
]
