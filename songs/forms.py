from django import forms
from django.conf import settings

from .imaging import ACCEPTED_EXTENSIONS, ACCEPTED_FORMATS, normalize_image
from .models import Collection, Song


class SongForm(forms.ModelForm):
    """Add/edit a song. The body keeps a monospace, no-wrap textarea so the
    chord-over-lyric column alignment stays visible while editing."""

    class Meta:
        model = Song
        fields = ["title", "author", "body", "image"]
        widgets = {
            "title": forms.TextInput(attrs={"autofocus": True, "placeholder": "Název písně"}),
            "author": forms.TextInput(attrs={"placeholder": "Autor / interpret (nepovinné)"}),
            "body": forms.Textarea(
                attrs={
                    "rows": 24,
                    "wrap": "off",
                    "spellcheck": "false",
                    "class": "body-input",
                    "placeholder": "Řádek s akordy nad řádkem s textem…",
                }
            ),
            "image": forms.ClearableFileInput(
                attrs={"accept": ",".join(ACCEPTED_EXTENSIONS) + ",image/*"}
            ),
        }

    def clean_image(self):
        """Reject unreadable or oversized uploads with a form error.

        The actual re-encoding happens in ``Song.save()`` so every write path gets
        it, but decoding the file here means a bad upload surfaces as a field
        error next to the input instead of an exception during save.
        """
        image = self.cleaned_data.get("image")
        # Unchanged (already stored) files come back as a FieldFile, not an upload.
        if not image or not hasattr(image, "size") or not hasattr(image, "read"):
            return image
        if getattr(image, "_committed", False):
            return image

        limit = getattr(settings, "SONG_IMAGE_MAX_UPLOAD_BYTES", 25 * 1024 * 1024)
        if image.size > limit:
            raise forms.ValidationError(
                "Obrázek je příliš velký (%.1f MB). Maximum je %d MB."
                % (image.size / 1048576, limit // 1048576)
            )
        # Raises ValidationError with a readable message for anything Pillow
        # cannot open or that is not one of ACCEPTED_FORMATS.
        normalize_image(image, name=getattr(image, "name", "image"))
        image.seek(0)
        return image


class SongImportForm(forms.Form):
    """The 'fetch a song from a chord site' bar above the song form."""

    url = forms.URLField(
        label="Odkaz",
        required=False,
        assume_scheme="https",
        widget=forms.URLInput(attrs={"placeholder": "https://pisnicky-akordy.cz/interpret/pisen"}),
    )


class CollectionForm(forms.ModelForm):
    """Create/rename one of the signed-in user's own songbooks."""

    class Meta:
        model = Collection
        fields = ["name", "description", "include_toc"]
        widgets = {
            "name": forms.TextInput(
                attrs={"autofocus": True, "placeholder": "Např. Tábor 2026"}
            ),
            "description": forms.Textarea(
                attrs={"rows": 3, "placeholder": "K čemu je tahle sbírka (nepovinné)"}
            ),
        }


class AddToCollectionForm(forms.Form):
    """Pick which of *user*'s collections the current selection lands in."""

    collection = forms.ModelChoiceField(
        queryset=Collection.objects.none(),
        label="Sbírka",
        empty_label=None,
        # Sits inline in the selection tray, so it sizes to its content rather
        # than stretching across the bar like a full-width form field.
        widget=forms.Select(attrs={"class": "inline-select", "aria-label": "Cílová sbírka"}),
    )

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["collection"].queryset = Collection.objects.filter(owner=user)


# Re-exported so callers can build an "accepted formats" hint without importing
# the imaging module directly.
__all__ = [
    "AddToCollectionForm",
    "CollectionForm",
    "SongForm",
    "SongImportForm",
    "ACCEPTED_FORMATS",
]
