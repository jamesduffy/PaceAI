from django.urls import path

from . import views

app_name = "standups"

urlpatterns = [
    path("", views.standup_list, name="list"),
    path("upload/", views.upload, name="upload"),
    path("run/", views.start_standup, name="start_standup"),
    path("run/<int:pk>/", views.run_standup, name="run_standup"),
    path(
        "run/<int:pk>/comment/<str:issue_key>/",
        views.post_standup_comment,
        name="post_comment",
    ),
    path(
        "run/<int:pk>/transitions/<str:issue_key>/",
        views.get_issue_transitions,
        name="get_transitions",
    ),
    path(
        "run/<int:pk>/transition/<str:issue_key>/",
        views.transition_standup_issue,
        name="transition_issue",
    ),
    path("run/<int:pk>/finish/", views.finish_standup, name="finish_standup"),
    path("run/<int:pk>/note/", views.add_standup_note, name="add_note"),
    path(
        "run/<int:pk>/note/<int:note_pk>/delete/",
        views.delete_standup_note,
        name="delete_note",
    ),
    path(
        "run/<int:pk>/note/<int:note_pk>/promote-action/",
        views.promote_note_to_action,
        name="promote_note_to_action",
    ),
    # Id-based detail used while a standup is still pending (slug gets renamed
    # after processing).
    path("id/<int:pk>/", views.standup_detail_by_id, name="detail_by_id"),
    path("id/<int:pk>/fragment/", views.standup_detail_fragment, name="detail_fragment"),
    path("<slug:slug>/", views.standup_detail, name="detail"),
    path("<slug:slug>/delete/", views.delete_standup, name="delete"),
    path(
        "<slug:slug>/upload-transcript/",
        views.upload_transcript,
        name="upload_transcript",
    ),
    path(
        "<slug:slug>/analyze/",
        views.analyze_transcript,
        name="analyze_transcript",
    ),
    path(
        "<slug:slug>/apply-action/",
        views.apply_analysis_action,
        name="apply_action",
    ),
]
