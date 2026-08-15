"""URL configuration for the zpevnik project (Matesův zpěvník)."""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("ucet/", include("accounts.urls")),
    path("", include("songs.urls")),
]

# Serve uploaded images from the dev server (DEBUG only).
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
