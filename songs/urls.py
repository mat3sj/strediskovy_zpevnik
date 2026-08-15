from django.urls import path

from . import views

app_name = "songs"

urlpatterns = [
    path("", views.song_list, name="song_list"),
    path("pridat/", views.song_form, name="song_add"),
    path("song/<int:pk>/", views.song_detail, name="song_detail"),
    path("song/<int:pk>/upravit/", views.song_form, name="song_edit"),
    path("song/<int:pk>/smazat/", views.song_delete, name="song_delete"),
    path("pdf/", views.generate_pdf, name="generate_pdf"),
    path("vyber/", views.selection_update, name="selection_update"),
    path("sbirky/", views.collection_list, name="collection_list"),
    path("sbirky/nova/", views.collection_form, name="collection_add"),
    path("sbirky/<int:pk>/", views.collection_detail, name="collection_detail"),
    path("sbirky/<int:pk>/upravit/", views.collection_form, name="collection_edit"),
    path("sbirky/<int:pk>/smazat/", views.collection_delete, name="collection_delete"),
    path("sbirky/<int:pk>/pdf/", views.collection_pdf, name="collection_pdf"),
    path(
        "sbirky/<int:pk>/odebrat/<int:song_pk>/",
        views.collection_remove_song,
        name="collection_remove_song",
    ),
    path(
        "sbirky/<int:pk>/presunout/<int:song_pk>/",
        views.collection_move_song,
        name="collection_move_song",
    ),
    path("sbirky/pridat-vyber/", views.collection_add_selection, name="collection_add_selection"),
]
