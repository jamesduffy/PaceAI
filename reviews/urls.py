from django.urls import path

from . import views

app_name = "reviews"

urlpatterns = [
    path("", views.review_list, name="list"),
    path("generate/", views.generate, name="generate"),
    path("export/", views.export_reviews_csv, name="export_reviews"),
    path("exec/", views.exec_summary_list, name="exec_summary_list"),
    path("exec/generate/", views.exec_summary_generate, name="exec_summary_generate"),
    path("exec/<int:pk>/", views.exec_summary_detail, name="exec_summary_detail"),
    path(
        "exec/<int:pk>/fragment/",
        views.exec_summary_detail_fragment,
        name="exec_summary_detail_fragment",
    ),
    path("exec/<int:pk>/pdf/", views.export_exec_summary_pdf, name="export_exec_pdf"),
    path("<int:pk>/", views.review_detail, name="detail"),
    path("<int:pk>/fragment/", views.review_detail_fragment, name="detail_fragment"),
    path("<int:pk>/post-to-epic/", views.post_to_epic, name="post_to_epic"),
    path("<int:pk>/pdf/", views.export_review_pdf, name="export_pdf"),
]
