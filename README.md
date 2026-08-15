# Matesův zpěvník

A Django app that stores songs (chords written above the lyrics) and generates a
two-column A4 PDF songbook — red chords aligned over the syllables, small-caps
titles, numbered verses, and choruses marked with a left bar. Built to stay
comfortable at a library of hundreds of songs: search, an A–Ž index, paging, and
a selection that follows you across all of it.

## Requirements

- Python 3.12+ (Django 6 requires it; the project is developed on 3.13)
- [Homebrew](https://brew.sh) with **pango** (native dependency of WeasyPrint):
  ```sh
  brew install pango
  ```

## Setup

```sh
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser   # needed to reach the admin
python manage.py runserver
```

> On Apple Silicon, WeasyPrint needs `/opt/homebrew/lib` on the dynamic-loader
> path to find pango. `manage.py` sets `DYLD_FALLBACK_LIBRARY_PATH` automatically,
> so `python manage.py runserver` just works.

## Configuration

No secret is ever written to a tracked file. Settings live in `zpevnik/settings/`
— `base.py` (shared), `dev.py`, `prod.py` — and everything sensitive is read from
the environment. `DJANGO_SETTINGS_MODULE` stays `zpevnik.settings` everywhere; the
environment is picked with **`DJANGO_ENV=dev`** (the default) or **`DJANGO_ENV=prod`**,
so a deployment can't fall back to development defaults because a path was left
unchanged. An unknown value fails at startup rather than guessing.

Locally, put values in a git-ignored `.env`:

```sh
cp .env.example .env
python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
```

`.env.example` is the tracked template and lists every variable with an empty or
placeholder value. Real environment variables always win over `.env`, so a
container or systemd unit should set them directly and ship no `.env` at all.

Development runs without any of this: with no `DJANGO_SECRET_KEY` the dev settings
generate a throwaway key and warn, so a fresh clone can run the tests and the
server immediately — at the cost of being logged out on every restart.

Production requires what it must not guess. `DJANGO_SECRET_KEY` and
`DJANGO_ALLOWED_HOSTS` raise at import time when unset, and `prod.py` forces
`DEBUG` off, secure cookies, HSTS and hashed static files. Check a deployment
before it serves anything:

```sh
DJANGO_ENV=prod python manage.py check --deploy
```

| Variable | |
| --- | --- |
| `DJANGO_ENV` | `dev` (default) or `prod` |
| `DJANGO_SECRET_KEY` | required in prod; generated per-run in dev when empty |
| `DJANGO_ALLOWED_HOSTS` | required in prod, comma-separated |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | comma-separated, with scheme, when behind HTTPS |
| `DATABASE_URL` | defaults to the local `db.sqlite3`; keeps real credentials out of the repo |
| `SITE_NAME` | name in the header and page titles |
| `SONG_IMAGE_MAX_EDGE`, `SONG_IMAGE_QUALITY`, `SONG_IMAGE_MAX_UPLOAD_MB` | upload normalization (see [Images](#images)) |

## Accounts

Sign-in is by **e-mail address**, not username — `/ucet/prihlaseni/`, with
`/ucet/registrace/` to create an account. The project keeps Django's stock
`auth.User`; the e-mail lookup lives in `accounts/backends.py:EmailBackend`, and
sign-up derives a hidden username from the address. `ModelBackend` stays
configured behind it so the Django admin's own username form and existing
`createsuperuser` accounts keep working.

Browsing songs and generating PDFs are public. Adding, editing and collections
require an account. **Deleting a song is superuser-only** — songs are shared, so
removing one empties it out of every user's collections; a signed-in non-superuser
gets a 403.

## Usage

- **Browse:** <http://127.0.0.1:8000/> — search by title, author or lyrics
  (diacritic- and case-insensitive, so `dest` finds *Déšť*), jump with the A–Ž
  index, or sort by recently edited. Press <kbd>/</kbd> to focus the search box.
- **Pick songs:** tick as many as you want. The selection is held in your session,
  so it survives paging and re-searching — tick a few under “Nohavica”, search
  something else, tick more, and the tray at the bottom keeps the running count.
  *Vybrat všech N výsledků* selects every match, not just the visible page.
- **Generate a PDF:** press **Generovat PDF** in the tray. Songs are numbered in
  alphabetical order. A song is never split across two pages: it may span the two
  columns of one page, but if it would cross a page boundary it starts fresh on
  the next.
- **Table of contents:** tick **Obsah** before generating to prepend a contents
  page — song number, title, dotted leader and the real page number. The songs
  start on a recto page so the contents can be detached as whole sheets.
- **Add / edit songs:** **+ Přidat píseň**. Paste a song with a chord line above
  each lyric line (format below); the right-hand pane previews the parsed result
  live. Or paste a link from **pisnicky-akordy.cz** / **kytario.com** and press
  *Načíst* to fill the fields automatically. <kbd>⌘/Ctrl</kbd>+<kbd>Enter</kbd>
  saves.
- **Preview a song:** open `/song/<id>/` to see exactly how it is parsed — check
  the chords land over the right syllables before exporting. The preview loads
  the same print stylesheet as the PDF.
- **Delete a song (superusers):** **Smazat** in a library row or on the song's own
  page. It leads to a confirmation page — not a JavaScript prompt, so the guard
  works with scripting off — which previews the song and lists every collection
  (across all users) that will lose it. Confirming deletes the song and its image;
  the collections themselves survive.

### Images

Attach an optional image to a song and it fills the rest of the column beneath
the text in the PDF (scaled to fit, never cropped).

Uploads are accepted as **JPG, JPEG, PNG, WebP, GIF, BMP or TIFF** at any size up
to 25 MB. Nothing is stored as uploaded: `songs/imaging.py` re-encodes every
upload once, on save, into a single canonical form — rotated upright per its EXIF
tag, downscaled so the longest edge is at most 2000 px (still ~300 dpi across a
full column), re-encoded as lossy WebP, and stripped of EXIF/GPS metadata. A
6 MB phone photo lands as a few hundred kilobytes. Tune it with `SONG_IMAGE_MAX_EDGE`,
`SONG_IMAGE_QUALITY` and `SONG_IMAGE_MAX_UPLOAD_BYTES` in settings. Files go to
`media/` (git-ignored).

### Collections (your own songbooks)

**Sbírky** are per-user: a named, ordered pick of songs you can print again and
again. Songs themselves stay shared — deleting a collection never deletes a song,
and one song can sit in any number of collections.

Select songs in the library, then either send them to an existing collection with
**Do sbírky** or **Uložit jako sbírku** to make a new one from the selection. On
a collection page you can reorder members with ↑/↓, remove them, and generate the
PDF in that arranged order (or tick *Seřadit abecedně*).

### Bulk JSON export/import (for LLM normalization)

A maintenance round trip, deliberately kept in the admin rather than the songbook
UI. Export the library to JSON, hand it to a model to tidy up chord alignment,
upload the result back — songs are matched by `id` and updated in place, so a
normalization pass never duplicates anything.

In the admin song list (`/admin/songs/song/`):

- **Export všech do JSON** — download every song.
- The bulk action **Exportovat vybrané písně do JSON** — download a subset.
- **Import z JSON** — upload a file or paste JSON. *Zkontrolovat* runs a dry run
  and reports exactly what would change; *Nahrát* commits.

Or from the shell:

```sh
python manage.py export_songs -o pisne.json
python manage.py export_songs --ids 12 13 14
python manage.py import_songs pisne.json --dry-run
python manage.py import_songs pisne.json          # updates by id
python manage.py import_songs pisne.json --create # also inserts unknown ids
```

Document shape (a bare array of the song objects is accepted too):

```json
{
  "version": 1,
  "exported": "2026-08-11T10:00:00+02:00",
  "count": 1,
  "songs": [
    {"id": 12, "title": "Déšť", "author": "Wabi Ryvola", "body": "D\nDéšť ti…"}
  ]
}
```

Only `title`, `author` and `body` are writable; fields absent from an entry are
left untouched, so `{"id": 12, "body": "…"}` rewrites just the lyrics. Unknown
ids are skipped unless creation is explicitly allowed. Malformed entries are
reported one by one rather than aborting the import.

## Song input format

Two styles are supported and may be mixed within one song. Czech chord notation is
understood (`H` = B, `Emi`/`Ami` = minor).

### Style A — chords above lyrics

- A **chord line** sits directly above the **lyric line**; each chord is placed at
  the character column above the syllable where it changes.
- **Blank line** separates stanzas.
- A stanza whose first line starts with **`R:`** (also `R1:`, `Ref:`) is a **chorus**
  (left bar, no number). Other stanzas are **verses** and are auto-numbered.

```
D                      G     Emi
Déšť ti, holka, smáčel vlasy,
  A7                     D
z tvých očí zbyl prázdný kruh,

     D               G    Emi
R: Z celé jižní eskadrony
   A7               D
   nezbyl ani jeden muž.
```

### Style B — section markers on their own line

- A line that is **only** a number (`1.`, `2.`) starts a numbered **verse**.
- A line that is **only** a refrain marker (`Ref1`, `Ref2`, `R2`) starts a **chorus**;
  the marker is shown as its label.
- An optional **chord-progression line** (`Am - F - C - G`, `-`/`|` allowed) is shown
  as a red progression. No blank lines are needed — the markers delimit the stanzas.

```
Am - F - C - G
1.
Na světě je holek spousta,
tak řekni bože, kdo je všechny šoustá
Ref1
So close your eyes, you can feel my heart,
you're my angel in the dark,
2.
Špatně se mi na tom světě dýchá,
tak řekni bože, kdo je všechny píchá.
```

## Tests

```sh
python manage.py test
```

Covers chord-line detection, column alignment, chorus/verse parsing, page layout,
e-mail login and sign-up, image normalization, search/index/paging, the session
selection, collections, and the JSON round trip — plus end-to-end PDF generation
through the views. `zpevnik/tests.py` covers the settings layer itself: that prod
refuses to start without its secrets, that dev survives without them, and that no
tracked file carries a secret key.

## Project layout

- `songs/parser.py` — parses the two-line format into aligned `{chord, text}` segments.
- `songs/models.py` — `Song` (with denormalized `sort_key` / `search_text` columns
  that keep listing and searching a single indexed query), `Collection`, `CollectionSong`.
- `songs/views.py` — library, song editor, selection API, PDF generation, collections.
- `songs/selection.py` — the session-backed, cross-page song selection.
- `songs/imaging.py` — upload normalization (EXIF, downscale, WebP re-encode).
- `songs/serialization.py` — the bulk JSON export/import format.
- `songs/templates/songs/songbook_pdf.html` + `songs/static/songs/songbook.css` — the print layout.
- `songs/static/songs/app.css` + `app.js` — the screen UI (light/dark, tokens, progressive enhancement).
- `accounts/` — e-mail authentication backend, login/sign-up.

## Not included (possible extensions)

Guitar chord diagrams, chord transposition, sharing a collection with another
user, and drag-and-drop reordering.
