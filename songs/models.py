import unicodedata
from pathlib import Path

from django.db import models

from .parser import parse_song


def title_sort_key(title):
    """Case- and diacritic-insensitive key for Czech-friendly alphabetical order.

    The database sorts titles by raw Unicode code point, which misplaces Czech
    diacritics (e.g. it puts "Postel" before "Píseň" because 'o' < 'í'). Folding
    each accent onto its base letter and casefolding sorts titles the way a
    reader expects, so we order in Python with this key instead.
    """
    base = "".join(
        c for c in unicodedata.normalize("NFKD", title) if not unicodedata.combining(c)
    )
    # Fall back to the full casefolded title so "a" and "á" keep a stable order.
    return (base.casefold(), title.casefold())


class Song(models.Model):
    """A single song: title, optional author/performer, and the raw chord+lyric text."""

    title = models.CharField("název", max_length=200)
    author = models.CharField("autor / interpret", max_length=200, blank=True)
    body = models.TextField(
        "text s akordy",
        help_text="Řádek s akordy nad řádkem s textem. Sloky oddělte prázdným "
        "řádkem. Refrén začněte značkou „R:“ (nebo R1:, Ref:).",
    )
    image = models.ImageField(
        "obrázek",
        upload_to="song_images/",
        blank=True,
        help_text="Nepovinný obrázek – vyplní zbytek sloupce pod písní.",
    )
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title"]
        verbose_name = "píseň"
        verbose_name_plural = "písně"

    def __str__(self):
        return self.title

    def parsed(self):
        """Structured stanza representation used by the PDF template."""
        return parse_song(self.body)

    @property
    def image_file_uri(self):
        """Absolute file:// URI of the image, for WeasyPrint (no HTTP fetch)."""
        return Path(self.image.path).as_uri() if self.image else ""
