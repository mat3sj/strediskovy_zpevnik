from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("prihlaseni/", views.EmailLoginView.as_view(), name="login"),
    path("odhlaseni/", views.SongbookLogoutView.as_view(), name="logout"),
    path("registrace/", views.signup, name="signup"),
    path("prihlaseni/google/", views.google_login, name="google_login"),
    # The redirect URI registered with the OAuth client in Google Cloud.
    path("prihlaseni/google/callback/", views.google_callback, name="google_callback"),
]
