from django.urls import path

from . import views

app_name = "meetings"

urlpatterns = [
    path("", views.meeting_list, name="list"),
    path("upload/", views.upload, name="upload"),
    path("action-items/", views.action_items_list, name="action_items"),
    path(
        "action-items/<int:pk>/update/",
        views.action_item_update,
        name="action_item_update",
    ),
    path(
        "action-items/<int:pk>/delete/",
        views.action_item_delete,
        name="action_item_delete",
    ),
    path(
        "action-items/<int:pk>/jira-search/",
        views.action_item_jira_search,
        name="action_item_jira_search",
    ),
    path("export/", views.export_meetings_csv, name="export_meetings"),
    path("action-items/export/", views.export_action_items_csv, name="export_action_items"),
    # Id-based detail for pending meetings (slug URL still works once processed)
    path("id/<int:pk>/", views.meeting_detail_by_id, name="detail_by_id"),
    path("id/<int:pk>/fragment/", views.meeting_detail_fragment, name="detail_fragment"),
    path("<slug:slug>/delete/", views.delete_meeting, name="delete_meeting"),
    path("<slug:slug>/kind/", views.update_kind, name="update_kind"),
    path("<slug:slug>/reprocess/", views.reprocess_meeting_view, name="reprocess_meeting"),
    path(
        "<slug:slug>/candidates/<int:idx>/draft/",
        views.draft_candidate,
        name="draft_candidate",
    ),
    path("<slug:slug>/", views.meeting_detail, name="detail"),
]
