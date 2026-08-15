import unicodedata

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils.text import slugify

from .imaging import normalize_field_file
from .parser import parse_song


def fold(text):
    """Strip diacritics and case from *text* for sorting and searching.

    SQLite compares strings by raw code point, which both misorders Czech
    diacritics (it puts "Postel" before "Píseň" because 'o' < 'í') and makes
    ``icontains`` accent-sensitive, so searching "pisen" would miss "Píseň".
    Folding each accent onto its base letter fixes both — which is why every song
    stores a folded copy of its title and text alongside the originals.
    """
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def title_sort_key(title):
    """Case- and diacritic-insensitive key for Czech-friendly alphabetical order.

    Used where songs are ordered in Python (a hand-picked selection, say). Bulk
    listings order on the stored :attr:`Song.sort_key` column instead, so the
    database can sort and paginate without loading every row.
    """
    # Fall back to the full casefolded title so "a" and "á" keep a stable order.
    return (fold(title), (title or "").casefold())


class SongQuerySet(models.QuerySet):
    def in_alphabetical_order(self):
        """Czech-friendly A→Ž order, done in SQL via the folded sort column."""
        return self.order_by("sort_key", "pk")

    def search(self, query):
        """Accent- and case-insensitive match over title, author and lyrics.

        Every whitespace-separated term must appear somewhere in the song, so
        "wabi dest" finds *Déšť* by Wabi Ryvola regardless of diacritics.
        """
        for term in fold(query).split():
            self = self.filter(search_text__contains=term)
        return self

    def starting_with(self, letter):
        """Songs whose title begins with *letter* (folded), or the non-letter rest.

        ``letter="#"`` selects titles that do not start with an ASCII letter —
        numbers, quotes and the like — so the alphabet index has no dead ends.
        """
        if letter == "#":
            return self.exclude(sort_key__regex=r"^[a-z]")
        return self.filter(sort_key__startswith=fold(letter))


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
        help_text="Nepovinný obrázek – vyplní zbytek sloupce pod písní. "
        "JPG, PNG, WebP, GIF, BMP nebo TIFF; zmenší se automaticky.",
    )

    # Derived, denormalized columns kept in sync by save(). They exist so listing,
    # ordering and searching hundreds of songs stay a single indexed query instead
    # of a full table scan folded in Python.
    sort_key = models.CharField(max_length=200, editable=False, db_index=True, default="")
    search_text = models.TextField(editable=False, default="")

    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    objects = SongQuerySet.as_manager()

    class Meta:
        ordering = ["sort_key", "pk"]
        verbose_name = "píseň"
        verbose_name_plural = "písně"

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        self.sort_key = fold(self.title)[:200]
        self.search_text = fold(f"{self.title}\n{self.author}\n{self.body}")
        # Re-encode a just-uploaded image to a small WebP before it reaches disk.
        # A no-op for a song whose image is unchanged (or absent).
        normalize_field_file(self.image)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("songs:song_detail", args=[self.pk])

    def parsed(self):
        """Structured stanza representation used by the PDF template."""
        return parse_song(self.body)

    @property
    def image_file_uri(self):
        """Absolute file:// URI of the image, for WeasyPrint (no HTTP fetch)."""
        if not self.image:
            return ""
        from pathlib import Path

        return Path(self.image.path).as_uri()

    @property
    def initial(self):
        """Index letter this song files under; ``#`` for anything non-alphabetic."""
        first = (self.sort_key or fold(self.title))[:1]
        return first.upper() if first.isalpha() else "#"

    def as_dict(self):
        """Plain-JSON view of the song, used by the bulk export."""
        return {
            "id": self.pk,
            "title": self.title,
            "author": self.author,
            "body": self.body,
        }


class Collection(models.Model):
    """A user's own songbook: a named, ordered selection of songs.

    Songs themselves are shared by everyone; a collection is just one person's
    pick of them, so deleting a collection never touches a song. Membership order
    is explicit (``CollectionSong.position``) because the printed book follows the
    order the owner arranged, unless they ask for alphabetical.
    """

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="collections",
        verbose_name="vlastník",
    )
    name = models.CharField("název", max_length=120)
    slug = models.SlugField("adresa", max_length=140, blank=True)
    description = models.TextField("popis", blank=True)
    songs = models.ManyToManyField(
        Song, through="CollectionSong", related_name="collections", verbose_name="písně"
    )
    include_toc = models.BooleanField("tisknout obsah", default=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "sbírka"
        verbose_name_plural = "sbírky"
        constraints = [
            models.UniqueConstraint(fields=["owner", "slug"], name="unique_collection_slug_per_owner")
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self._unique_slug()
        super().save(*args, **kwargs)

    def _unique_slug(self):
        base = slugify(self.name, allow_unicode=False) or "sbirka"
        candidate, n = base[:130], 1
        siblings = Collection.objects.filter(owner=self.owner).exclude(pk=self.pk)
        while siblings.filter(slug=candidate).exists():
            n += 1
            candidate = f"{base[:130]}-{n}"
        return candidate

    def get_absolute_url(self):
        return reverse("songs:collection_detail", args=[self.pk])

    def ordered_songs(self):
        """Member songs in the owner's arranged order."""
        return self.songs.order_by("collectionsong__position", "collectionsong__pk")

    def add_songs(self, songs):
        """Append *songs* that are not members yet. Returns how many were added."""
        existing = set(self.songs.values_list("pk", flat=True))
        position = (
            CollectionSong.objects.filter(collection=self).aggregate(models.Max("position"))[
                "position__max"
            ]
            or 0
        )
        new = [s for s in songs if s.pk not in existing]
        CollectionSong.objects.bulk_create(
            [
                CollectionSong(collection=self, song=song, position=position + i + 1)
                for i, song in enumerate(new)
            ]
        )
        return len(new)


class CollectionSong(models.Model):
    """One song's membership in a collection, carrying its position in the book."""

    collection = models.ForeignKey(Collection, on_delete=models.CASCADE)
    song = models.ForeignKey(Song, on_delete=models.CASCADE)
    position = models.PositiveIntegerField("pořadí", default=0)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "píseň ve sbírce"
        verbose_name_plural = "písně ve sbírce"
        constraints = [
            models.UniqueConstraint(
                fields=["collection", "song"], name="unique_song_per_collection"
            )
        ]

    def __str__(self):
        return f"{self.collection}: {self.song}"
