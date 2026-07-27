# Střediskový zpěvník

A small local-only Django app that stores songs (chords written above the lyrics)
and generates a two-column A4 PDF songbook — red chords aligned over the syllables,
small-caps titles, numbered verses, and choruses marked with a left bar.

## Requirements

- Python 3.11
- [Homebrew](https://brew.sh) with **pango** (native dependency of WeasyPrint):
  ```sh
  brew install pango
  ```

## Setup

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser   # needed to reach the admin
python manage.py runserver
```

> On Apple Silicon, WeasyPrint needs `/opt/homebrew/lib` on the dynamic-loader
> path to find pango. `manage.py` sets `DYLD_FALLBACK_LIBRARY_PATH` automatically,
> so `python manage.py runserver` just works.

## Usage

- **Add / edit songs:** <http://127.0.0.1:8000/admin/> → *Písně*. Paste the song
  with a chord line above each lyric line (see the format below). The text box uses
  a monospace font so the column alignment stays visible.
- **Generate a PDF:** <http://127.0.0.1:8000/> — tick the songs you want and press
  **Generovat PDF**. Songs are numbered in the order they appear in the list.

The database ships with two example songs (*Déšť*, *Bedna od whisky*) so you can try
the PDF export immediately.

## Song input format

- A **chord line** sits directly above the **lyric line**; each chord is placed at
  the character column above the syllable where it changes.
- **Blank line** separates stanzas.
- A stanza whose first line starts with **`R:`** (also `R1:`, `Ref:`) is a **chorus**
  (left bar, no number). Other stanzas are **verses** and are auto-numbered.
- Czech chord notation is understood (`H` = B, `Emi`/`Ami` = minor).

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

## Tests

```sh
python manage.py test songs
```

Covers chord-line detection, column alignment, chorus/verse parsing, and an
end-to-end PDF generation through the view.

## Project layout

- `songs/parser.py` — parses the two-line format into aligned `{chord, text}` segments.
- `songs/views.py` — selection page + PDF generation (WeasyPrint).
- `songs/templates/songs/songbook_pdf.html` + `songs/static/songs/songbook.css` — the print layout.
- `songs/admin.py` — song data entry (monospace textarea).

## Not included (possible extensions)

Guitar chord diagrams, per-song photos, saved songbook collections, a table of
contents / index, chord transposition, and footer page numbers.
