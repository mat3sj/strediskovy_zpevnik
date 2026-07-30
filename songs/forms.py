from django import forms

from .models import Song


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
                    "rows": 22,
                    "wrap": "off",
                    "spellcheck": "false",
                    "class": "body-input",
                    "placeholder": "Řádek s akordy nad řádkem s textem…",
                }
            ),
        }
