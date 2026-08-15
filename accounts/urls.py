from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("prihlaseni/", views.EmailLoginView.as_view(), name="login"),
    path("odhlaseni/", views.SongbookLogoutView.as_view(), name="logout"),
    path("registrace/", views.signup, name="signup"),
]
