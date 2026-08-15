from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db import models
from django.http import HttpResponse
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone

from .models import Collection, CollectionSong, Song
from .serialization import export_songs_json, import_songs

admin.site.site_header = f"{settings.SITE_NAME} — správa"
admin.site.site_title = settings.SITE_NAME
admin.site.index_title = "Správa dat"

_MONOSPACE_BODY = forms.Textarea(
    attrs={
        "rows": 28,
        "style": "font-family: ui-monospace, Menlo, Monaco, 'Courier New', monospace; "
        "white-space: pre; width: 48em; tab-size: 4;",
        "wrap": "off",
    }
)


class JsonImportForm(forms.Form):
    """Upload an (LLM-normalized) export document and write it back."""

    file = forms.FileField(
        label="Soubor JSON",
        required=False,
        help_text="Export upravený např. jazykovým modelem. Písně se párují podle „id“.",
    )
    text = forms.CharField(
        label="…nebo vložte JSON přímo",
        required=False,
        widget=forms.Textarea(attrs={"rows": 14, "style": "width: 48em; font-family: monospace;"}),
    )
    allow_create = forms.BooleanField(
        label="Zakládat písně, které v databázi nejsou",
        required=False,
        initial=False,
        help_text="Bez zaškrtnutí se položky s neznámým „id“ jen přeskočí.",
    )

    def clean(self):
        data = super().clean()
        upload, text = data.get("file"), (data.get("text") or "").strip()
        if bool(upload) == bool(text):
            raise ValidationError("Vyberte soubor, nebo vložte JSON — právě jedno z toho.")
        data["raw"] = upload.read() if upload else text
        return data


@admin.register(Song)
class SongAdmin(admin.ModelAdmin):
    list_display = ("title", "author", "has_image", "updated")
    list_filter = ("updated",)
    search_fields = ("title", "author", "body")
    readonly_fields = ("created", "updated")
    actions = ("export_selected_to_json",)
    # Monospace, wide textarea so the chord/lyric column alignment stays visible
    # while entering songs.
    formfield_overrides = {models.TextField: {"widget": _MONOSPACE_BODY}}

    @admin.display(description="obrázek", boolean=True)
    def has_image(self, song):
        return bool(song.image)

    # --- Bulk JSON round trip ------------------------------------------------
    # Deliberately tucked away in the admin: it is a maintenance tool for pushing
    # the whole library through an LLM to normalize chord alignment, not part of
    # the everyday songbook UI.

    @admin.action(description="Exportovat vybrané písně do JSON")
    def export_selected_to_json(self, request, queryset):
        payload = export_songs_json(queryset.in_alphabetical_order())
        stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
        response = HttpResponse(payload, content_type="application/json; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="pisne-{stamp}.json"'
        return response

    def get_urls(self):
        extra = [
            path(
                "export-json/",
                self.admin_site.admin_view(self.export_all_view),
                name="songs_song_export_json",
            ),
            path(
                "import-json/",
                self.admin_site.admin_view(self.import_view),
                name="songs_song_import_json",
            ),
        ]
        return extra + super().get_urls()

    def export_all_view(self, request):
        """Download every song as one JSON document."""
        return self.export_selected_to_json(request, Song.objects.all())

    def import_view(self, request):
        """Upload a JSON document and update songs by id.

        Submitting with *Zkontrolovat* runs the import as a dry run and shows what
        would change; *Nahrát* commits it.
        """
        form = JsonImportForm(request.POST or None, request.FILES or None)
        report = None
        committed = False

        if request.method == "POST" and form.is_valid():
            dry_run = "preview" in request.POST
            try:
                report = import_songs(
                    form.cleaned_data["raw"],
                    allow_create=form.cleaned_data["allow_create"],
                    dry_run=dry_run,
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                committed = not dry_run
                if committed:
                    self.message_user(
                        request, f"Import dokončen: {report.summary()}.", messages.SUCCESS
                    )
                    if not report.skipped:
                        return redirect("admin:songs_song_changelist")

        context = {
            **self.admin_site.each_context(request),
            "title": "Import písní z JSON",
            "opts": self.model._meta,
            "form": form,
            "report": report,
            "committed": committed,
            "export_url": reverse("admin:songs_song_export_json"),
        }
        return TemplateResponse(request, "admin/songs/song/import_json.html", context)

    def changelist_view(self, request, extra_context=None):
        extra_context = {
            **(extra_context or {}),
            "json_export_url": reverse("admin:songs_song_export_json"),
            "json_import_url": reverse("admin:songs_song_import_json"),
        }
        return super().changelist_view(request, extra_context)


class CollectionSongInline(admin.TabularInline):
    model = CollectionSong
    extra = 0
    autocomplete_fields = ("song",)
    ordering = ("position",)


@admin.register(Collection)
class CollectionAdmin(admin.ModelAdmin):
    list_display = ("name", "owner", "song_count", "updated")
    list_filter = ("owner",)
    search_fields = ("name", "description", "owner__email", "owner__username")
    prepopulated_fields = {"slug": ("name",)}
    inlines = (CollectionSongInline,)

    @admin.display(description="písní")
    def song_count(self, collection):
        return collection.songs.count()
