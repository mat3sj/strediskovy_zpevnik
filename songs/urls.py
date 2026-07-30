from django.urls import path

from . import views

app_name = "songs"

urlpatterns = [
    path("", views.song_list, name="song_list"),
    path("pridat/", views.song_form, name="song_add"),
    path("song/<int:pk>/upravit/", views.song_form, name="song_edit"),
    path("song/<int:pk>/", views.song_detail, name="song_detail"),
    path("pdf/", views.generate_pdf, name="generate_pdf"),
]
