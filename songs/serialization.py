"""Bulk JSON export/import of songs — the round trip an LLM can sit in the middle of.

Export a batch of songs to JSON, hand the file to a model to tidy up the
chord/lyric alignment, then upload the result back: songs are matched by their
``id`` and updated in place, so a normalization pass never duplicates the library.

Document shape::

    {
      "version": 1,
      "exported": "2026-08-11T10:00:00+02:00",
      "count": 2,
      "songs": [
        {"id": 12, "title": "Déšť", "author": "Wabi Ryvola", "body": "D\\nDéšť ti…"}
      ]
    }

A bare list of song objects is accepted too, so a model that returns just the
array still imports. An entry with no ``id`` (or an ``id`` that no longer exists,
unless ``allow_create`` is off) creates a new song.
"""

import json
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Song

FORMAT_VERSION = 1

# The only fields an import may write. Everything else on a Song (timestamps, the
# derived sort/search columns, the image) is managed by the app, so an LLM cannot
# accidentally clobber it by echoing back extra keys.
EDITABLE_FIELDS = ("title", "author", "body")


def export_songs(songs):
    """Serialize *songs* into the export document (a plain dict)."""
    songs = list(songs)
    return {
        "version": FORMAT_VERSION,
        "exported": timezone.now().isoformat(timespec="seconds"),
        "count": len(songs),
        "songs": [song.as_dict() for song in songs],
    }


def export_songs_json(songs, *, indent=2):
    """Serialize *songs* to a UTF-8 JSON string (readable, not ASCII-escaped)."""
    return json.dumps(export_songs(songs), ensure_ascii=False, indent=indent)


@dataclass
class ImportReport:
    """What an import did, so the caller can show a per-song summary."""

    updated: list = field(default_factory=list)   # (id, title)
    created: list = field(default_factory=list)   # (id, title)
    unchanged: list = field(default_factory=list)  # (id, title)
    skipped: list = field(default_factory=list)   # (identifier, reason)

    @property
    def total_written(self):
        return len(self.updated) + len(self.created)

    def summary(self):
        return (
            f"{len(self.updated)} upraveno, {len(self.created)} přidáno, "
            f"{len(self.unchanged)} beze změny, {len(self.skipped)} přeskočeno"
        )


def parse_document(raw):
    """Read *raw* (str/bytes JSON) into the list of song dicts it carries."""
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValidationError("Soubor není v kódování UTF-8.") from exc
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Neplatný JSON: {exc}") from exc

    if isinstance(document, dict):
        entries = document.get("songs")
        if entries is None:
            raise ValidationError('JSON objekt musí mít klíč "songs" se seznamem písní.')
    elif isinstance(document, list):
        entries = document  # a bare array of songs is accepted too
    else:
        raise ValidationError("JSON musí být objekt s klíčem „songs“, nebo seznam písní.")

    if not isinstance(entries, list):
        raise ValidationError('Klíč "songs" musí obsahovat seznam.')
    return entries


def import_songs(raw, *, allow_create=True, dry_run=False):
    """Apply an export document back onto the library.

    Matching is by ``id``. Fields absent from an entry are left untouched, so a
    document carrying only ``{"id": …, "body": …}`` rewrites just the lyrics.
    Returns an :class:`ImportReport`; with ``dry_run`` nothing is written, which
    is what powers the "preview" step of the admin upload page.
    """
    entries = parse_document(raw)
    report = ImportReport()

    for index, entry in enumerate(entries, start=1):
        label = f"položka #{index}"
        if not isinstance(entry, dict):
            report.skipped.append((label, "není objekt"))
            continue

        raw_id = entry.get("id")
        label = f"#{raw_id}" if raw_id is not None else label
        song = None
        if raw_id is not None:
            try:
                song = Song.objects.get(pk=int(raw_id))
            except (TypeError, ValueError):
                report.skipped.append((label, "id není číslo"))
                continue
            except Song.DoesNotExist:
                if not allow_create:
                    report.skipped.append((label, "píseň s tímto id neexistuje"))
                    continue

        changes = {
            name: entry[name]
            for name in EDITABLE_FIELDS
            if name in entry and entry[name] is not None
        }
        if not changes:
            report.skipped.append((label, "žádná známá pole (title/author/body)"))
            continue
        if not isinstance(changes.get("title", ""), str) or not all(
            isinstance(v, str) for v in changes.values()
        ):
            report.skipped.append((label, "pole musí být text"))
            continue

        if song is None:
            if not allow_create:
                report.skipped.append((label, "chybí id"))
                continue
            if not changes.get("title", "").strip():
                report.skipped.append((label, "nová píseň musí mít název"))
                continue
            song = Song(**{"author": "", "body": "", **changes})
            song.pk = int(raw_id) if raw_id is not None else None
            if not dry_run:
                song.save()
            report.created.append((song.pk, song.title))
            continue

        if all(getattr(song, name) == value for name, value in changes.items()):
            report.unchanged.append((song.pk, song.title))
            continue

        for name, value in changes.items():
            setattr(song, name, value)
        if not dry_run:
            song.save(update_fields=[*changes, "sort_key", "search_text", "updated"])
        report.updated.append((song.pk, song.title))

    return report
