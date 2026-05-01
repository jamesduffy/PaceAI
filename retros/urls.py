from django.urls import path

from . import views

app_name = "retros"

urlpatterns = [
    path("", views.retro_list, name="list"),
    path("new/", views.retro_generate, name="generate"),
    path("<int:pk>/", views.retro_detail, name="detail"),
    path("<int:pk>/fragment/", views.retro_detail_fragment, name="detail_fragment"),
    path("<int:pk>/delete/", views.retro_delete, name="delete"),
    path(
        "<int:pk>/promote-action-items/",
        views.retro_promote_action_items,
        name="promote_action_items",
    ),
]
