"""Normalize uploaded song images to one small, print-ready format.

Uploads arrive in whatever a phone or scanner produced — a 12 MP JPEG, a PNG
screenshot, a WebP, a TIFF — and the songbook only ever needs an image that fills
one A4 column. Storing the original wastes space and slows the PDF render, so
every upload is re-encoded once, on save, into a single canonical form:

* rotated upright according to its EXIF orientation tag,
* downscaled so its longest edge is at most ``SONG_IMAGE_MAX_EDGE`` px (still
  ~300 dpi across a full column — no visible loss in print),
* re-encoded as lossy WebP, which beats JPEG at the same quality and, unlike
  JPEG, keeps transparency (handy for scanned line art),
* stripped of EXIF/GPS metadata, which the re-encode drops on the floor.

The original file is never written to disk. WeasyPrint reads WebP through Pillow,
so the PDF pipeline is unaffected.
"""

import io

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

# Formats we are willing to *accept*. Everything is stored as WebP regardless.
ACCEPTED_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF"}
ACCEPTED_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff")

# What a normalized file is stored as.
STORED_FORMAT = "WEBP"
STORED_EXTENSION = ".webp"

# Pillow refuses absurdly large images by default (decompression-bomb guard); we
# accept generously sized photos but not pathological ones.
Image.MAX_IMAGE_PIXELS = 80_000_000


def _max_edge():
    return getattr(settings, "SONG_IMAGE_MAX_EDGE", 2000)


def _quality():
    return getattr(settings, "SONG_IMAGE_QUALITY", 82)


def normalize_image(fileobj, *, name="image"):
    """Re-encode *fileobj* into a small WebP and return it as a ``ContentFile``.

    Raises :class:`~django.core.exceptions.ValidationError` when the bytes are not
    a readable image in an accepted format, so callers can surface the problem as
    a form error rather than a 500.
    """
    fileobj.seek(0)
    try:
        image = Image.open(fileobj)
        source_format = image.format
        image.load()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError("Soubor se nepodařilo načíst jako obrázek.") from exc

    if source_format not in ACCEPTED_FORMATS:
        raise ValidationError(
            "Nepodporovaný formát obrázku (%s). Použijte JPG, PNG, WebP, GIF, BMP nebo TIFF."
            % (source_format or "neznámý")
        )

    # Apply the EXIF orientation tag, then forget it — the pixels are now upright.
    image = ImageOps.exif_transpose(image)

    # Palette and greyscale-with-alpha modes have no direct WebP encoding; RGB(A)
    # does. Keep an alpha channel when there is one, drop it otherwise.
    has_alpha = image.mode in ("RGBA", "LA", "PA") or (
        image.mode == "P" and "transparency" in image.info
    )
    image = image.convert("RGBA" if has_alpha else "RGB")

    # Downscale only — a small image is never blown up.
    limit = _max_edge()
    if max(image.size) > limit:
        image.thumbnail((limit, limit), Image.LANCZOS)

    buffer = io.BytesIO()
    image.save(buffer, STORED_FORMAT, quality=_quality(), method=6)
    return ContentFile(buffer.getvalue(), name=_stored_name(name))


def _stored_name(name):
    """``photo.HEIC`` -> ``photo.webp`` (basename only; storage adds the path)."""
    stem = (name or "image").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    stem = stem.rsplit(".", 1)[0] or "image"
    return stem[:80] + STORED_EXTENSION


def normalize_field_file(field_file):
    """Replace a freshly assigned ``FieldFile``'s content with its normalized WebP.

    ``FieldFile._committed`` is ``False`` exactly while the field holds an upload
    that has not been written to storage yet, which is the only moment we want to
    re-encode: re-running this on every ``save()`` would recompress the stored
    image again and again.
    """
    if not field_file or field_file._committed:
        return False
    normalized = normalize_image(field_file.file, name=field_file.name)
    # save(commit=False) swaps the file contents in place; the surrounding
    # Model.save() is what ultimately writes the row.
    field_file.save(normalized.name, normalized, save=False)
    return True
