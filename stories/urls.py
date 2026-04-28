from django.urls import path

from . import views

app_name = "stories"

urlpatterns = [
    path("", views.review, name="review"),
    path("planning/", views.sprint_planning, name="sprint_planning"),
    path("backlog/", views.backlog_review, name="backlog_review"),
    path("backlog/action/", views.backlog_action, name="backlog_action"),
    path("create/", views.create_story, name="create_story"),
    path("create/draft/", views.draft_story, name="draft_story"),
    path("create/draft/<int:pk>/fragment/", views.draft_story_fragment, name="draft_story_fragment"),
    path("create/draft/<int:pk>/create/", views.create_from_draft, name="create_from_draft"),
    path(
        "fragment/sprint-options/",
        views.sprint_options_fragment,
        name="sprint_options_fragment",
    ),
    path(
        "fragment/sprint-epic-options/",
        views.sprint_epic_options_fragment,
        name="sprint_epic_options_fragment",
    ),
    path("audit/<int:pk>/", views.audit_detail, name="audit_detail"),
    path("audit/<int:pk>/fragment/", views.audit_detail_fragment, name="audit_detail_fragment"),
    path(
        "audit/<int:pk>/regenerate/",
        views.regenerate_audit_recommendations,
        name="regenerate_audit_recommendations",
    ),
    path("apply/", views.apply_fix, name="apply_fix"),
]
