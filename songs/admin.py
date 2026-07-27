from django import forms
from django.contrib import admin
from django.db import models

from .models import Song


@admin.register(Song)
class SongAdmin(admin.ModelAdmin):
    list_display = ("title", "author", "updated")
    search_fields = ("title", "author", "body")
    # Monospace, wide textarea so the chord/lyric column alignment stays visible
    # while entering songs.
    formfield_overrides = {
        models.TextField: {
            "widget": forms.Textarea(
                attrs={
                    "rows": 28,
                    "style": "font-family: ui-monospace, Menlo, Monaco, "
                    "'Courier New', monospace; white-space: pre; "
                    "width: 48em; tab-size: 4;",
                    "wrap": "off",
                }
            )
        }
    }
