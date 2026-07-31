import weasyprint
from django.contrib.staticfiles import finders
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST

from .forms import SongForm
from .importer import SongImportError, fetch_song
from .models import Song, title_sort_key
from .parser import parse_song

# Middle of the 8mm gutter between the two columns, in CSS px (96 dpi): a section
# whose left edge is left of this sits in column 1, otherwise column 2.
_COLUMN_SPLIT_PX = (12 + 89 + 4) * 96 / 25.4


def _iter_boxes(box):
    for child in getattr(box, "children", []) or []:
        yield child
        yield from _iter_boxes(child)


def _measure_song_columns(entries, stylesheet):
    """How many columns each song actually occupies (1, 2, 3, …) in the real
    two-column layout. Returns a list parallel to *entries*.

    The book is rendered once (no spacers) and each song's fragments are counted
    by the distinct (page, column) cells they land in. Because every song starts
    at the top of a column (``break-before: column``), this count does not depend
    on where the song happens to fall, so it can drive spacer placement exactly —
    unlike estimating from raw height, which ignores the gaps that
    ``break-inside: avoid`` leaves at column ends and drifts out of sync.
    """
    html = render_to_string(
        "songs/songbook_pdf.html", {"entries": entries, "include_toc": False, "pdf": True}
    )
    doc = weasyprint.HTML(string=html).render(stylesheets=[stylesheet])
    cells = {}  # song id -> set of (page index, column index)
    for page_index, page in enumerate(doc.pages):
        for box in _iter_boxes(page._page_box):
            if getattr(box, "element_tag", None) != "section":
                continue
            element = getattr(box, "element", None)
            song_id = element.get("id") if element is not None else None
            if not song_id or not song_id.startswith("song-"):
                continue
            column = 0 if box.position_x < _COLUMN_SPLIT_PX else 1
            cells.setdefault(song_id, set()).add((page_index, column))
    return [max(1, len(cells.get("song-%s" % e["number"], {0}))) for e in entries]


def _layout_with_spacers(entries, stylesheet):
    """Insert empty column-filler sections so a song that spans two columns begins
    at the top of a page (column 1), keeping it whole on one page.

    Songs flow one-per-column (``break-before: column``). A multi-column song that
    would start in the right-hand column spills onto the next page; dropping an
    empty spacer into that right-hand column instead bumps the song to the next
    page's left column, where both its columns sit on the same page. Uses the
    measured column counts to track exactly which column each song lands in.
    """
    if len(entries) <= 1:
        return entries
    columns = _measure_song_columns(entries, stylesheet)
    flow, col = [], 0
    for entry, needed in zip(entries, columns):
        if needed >= 2 and col % 2 == 1:  # would start in the right column and split
            flow.append({"spacer": True})
            col += 1
        flow.append(entry)
        col += needed
    return flow


def song_list(request):
    """Selection page: all songs with a checkbox each, posting to the PDF view."""
    songs = sorted(Song.objects.all(), key=lambda s: title_sort_key(s.title))
    return render(request, "songs/song_list.html", {"songs": songs})


def _field_value(form, name):
    """Current value of a form field whether the form is bound or prefilled."""
    if form.is_bound:
        return form.data.get(name, "")
    return form.initial.get(name, "") or ""


def song_form(request, pk=None):
    """Add a new song, or edit an existing one when *pk* is given.

    The same page (with its live preview) does both: with no ``pk`` it creates a
    song, with a ``pk`` it edits that one. Two independent forms post here, told
    apart by the ``action`` button: the import form's ``import`` fetches a URL and
    pre-fills the fields; the song form's ``save`` validates and writes the song,
    and ``preview`` re-renders the parsed body without saving. Keeping import in
    its own form means the browser never blocks "Načíst" over the (empty) required
    song fields.
    """
    song = get_object_or_404(Song, pk=pk) if pk is not None else None
    # An unbound form seeded from the instance (empty when adding) — this also
    # pre-fills the fields for editing and drives the initial preview.
    form = SongForm(instance=song)
    import_url = ""
    import_error = ""
    imported = False

    if request.method == "POST":
        action = request.POST.get("action", "save")
        import_url = request.POST.get("url", "").strip()
        typed = {k: request.POST.get(k, "") for k in ("title", "author", "body")}

        if action == "import":
            if not import_url:
                import_error = "Vložte odkaz na píseň z pisnicky-akordy.cz nebo kytario.com."
            else:
                try:
                    form = SongForm(initial=fetch_song(import_url), instance=song)
                    imported = True
                except SongImportError as exc:
                    import_error = str(exc)
        elif action in ("save", "save_new"):
            form = SongForm(request.POST, request.FILES, instance=song)
            if form.is_valid():
                form.save()
                # Plain save returns to the songbook; "save and add another"
                # reopens a blank add form to keep entering songs.
                return redirect("songs:song_add" if action == "save_new" else "songs:song_list")
        else:  # "preview" — keep typed values without validating
            form = SongForm(initial=typed, instance=song)

    # Build a live preview of the parsed body (no DB write) using the shared partial.
    body = _field_value(form, "body")
    preview = None
    if body.strip():
        preview_song = {
            "title": _field_value(form, "title") or "Náhled",
            "author": _field_value(form, "author"),
            "image": song.image if song and song.image else None,
        }
        preview = {"number": None, "song": preview_song, "parsed": parse_song(body)}

    return render(
        request,
        "songs/song_form.html",
        {
            "form": form,
            "song": song,
            "preview": preview,
            "import_url": import_url,
            "import_error": import_error,
            "imported": imported,
        },
    )


def song_detail(request, pk):
    """On-screen preview of one parsed song, to review alignment before export."""
    song = get_object_or_404(Song, pk=pk)
    entry = {"number": None, "song": song, "parsed": song.parsed()}
    return render(request, "songs/song_detail.html", {"song": song, "entry": entry, "pdf": False})


@require_POST
def generate_pdf(request):
    """Render the selected songs to a PDF songbook, in alphabetical order."""
    ids = request.POST.getlist("songs")
    songs = sorted(Song.objects.filter(pk__in=ids), key=lambda s: title_sort_key(s.title))

    if not songs:
        return HttpResponse(
            "Nebyla vybrána žádná píseň.", status=400, content_type="text/plain; charset=utf-8"
        )

    include_toc = bool(request.POST.get("toc"))

    # Load the print stylesheet straight from disk so WeasyPrint doesn't have to
    # fetch it back over HTTP from this (single-threaded) dev server.
    stylesheet = weasyprint.CSS(filename=finders.find("songs/songbook.css"))

    # Number the songs sequentially in the book, then insert spacers so a song
    # that spans two columns stays whole on one page.
    entries = [{"number": i + 1, "song": s, "parsed": s.parsed()} for i, s in enumerate(songs)]
    flow = _layout_with_spacers(entries, stylesheet)
    html = render_to_string(
        "songs/songbook_pdf.html",
        {"entries": flow, "include_toc": include_toc, "pdf": True},
        request=request,
    )

    stylesheets = [stylesheet]
    if include_toc:
        # Show a footer page number on every page so the TOC references are usable.
        stylesheets.append(
            weasyprint.CSS(
                string="@page { @bottom-center { content: counter(page); "
                "font-size: 8pt; color: #666; } }"
            )
        )
    pdf = weasyprint.HTML(string=html).write_pdf(stylesheets=stylesheets)

    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = 'inline; filename="zpevnik.pdf"'
    return response
