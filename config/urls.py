from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("dashboard.urls")),
    path("meetings/", include("meetings.urls")),
    path("standups/", include("standups.urls")),
    path("reviews/", include("reviews.urls")),
    path("stories/", include("stories.urls")),
    path("jira/", include("jira_integration.urls")),
    path("transcripts/", include("transcripts.urls")),
    path("retros/", include("retros.urls")),
]
