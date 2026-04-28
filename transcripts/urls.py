from django.urls import path

from . import views

app_name = "transcripts"

urlpatterns = [
    path("pull/", views.pull, name="pull"),
    path("upload/", views.upload, name="upload"),
    path("<int:pk>/process/", views.process_single, name="process_single"),
    path("<int:pk>/delete/", views.delete_upload, name="delete_upload"),
]
