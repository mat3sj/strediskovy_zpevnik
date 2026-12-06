"""Lay the songbook out with WeasyPrint, in a process of its own.

WeasyPrint is the heaviest thing this app loads: importing it and laying out a
book takes far more memory than everything else together, and Python does not
hand that memory back when the render is done. So a web worker never imports
it. It renders the songbook HTML and pipes it through this module, run as a
short-lived child process, which writes the PDF to stdout and exits, freeing
everything at once:

    python -m songs.pdf <songbook.css> [--page-numbers] < songbook.html > book.pdf

Deliberately free of Django: the child needs no settings, templates or
database, so it starts quickly and renders exactly the HTML it was given.
"""

import sys

import weasyprint

# The songbook template writes this between every two songs. Each one becomes
# either nothing or a spacer, see place_spacers.
SLOT = "<!--column-slot-->"

# An empty column-filler: it takes up a column (every song starts a new one)
# and shows nothing.
SPACER = '<section class="song spacer" aria-hidden="true"></section>'

# Middle of the 8mm gutter between the two columns, in CSS px (96 dpi): a section
# whose left edge is left of this sits in column 1, otherwise column 2.
_COLUMN_SPLIT_PX = (12 + 89 + 4) * 96 / 25.4

# Footer page numbers, so the references in a table of contents are usable.
_PAGE_NUMBERS = "@page { @bottom-center { content: counter(page); font-size: 8pt; color: #666; } }"


def iter_boxes(box):
    for child in getattr(box, "children", []) or []:
        yield child
        yield from iter_boxes(child)


def measure_song_columns(html, stylesheet):
    """How many columns each song of *html* occupies (1, 2, 3, …) in the real
    two-column layout, in the order the songs appear.

    The book is rendered once and each song's fragments are counted by the
    distinct (page, column) cells they land in. Because every song starts at the
    top of a column (``break-before: column``), this count does not depend on
    where the song happens to fall, so it can drive spacer placement exactly,
    unlike estimating from raw height, which ignores the gaps that
    ``break-inside: avoid`` leaves at column ends and drifts out of sync.
    """
    doc = weasyprint.HTML(string=html).render(stylesheets=[stylesheet])
    cells = {}  # section id -> set of (page index, column index), in document order
    for page_index, page in enumerate(doc.pages):
        for box in iter_boxes(page._page_box):
            if getattr(box, "element_tag", None) != "section":
                continue
            element = getattr(box, "element", None)
            song_id = element.get("id") if element is not None else None
            if not song_id or not song_id.startswith("song-"):
                continue
            column = 0 if box.position_x < _COLUMN_SPLIT_PX else 1
            cells.setdefault(song_id, set()).add((page_index, column))
    return [len(song_cells) for song_cells in cells.values()]


def place_spacers(html, stylesheet):
    """Fill each slot of *html* with a spacer or nothing, so that a song spanning
    two columns begins at the top of a page (column 1), keeping it whole on one
    page.

    Songs flow one per column. A two-column song that would start in the
    right-hand column spills onto the next page; a spacer in that right-hand
    column instead bumps the song to the next page's left column, where both its
    columns sit on the same page. The measured column counts track exactly which
    column each song lands in.
    """
    parts = html.split(SLOT)
    if len(parts) == 1:  # a single song: nothing to arrange
        return html
    columns = measure_song_columns(html, stylesheet)
    out, col = [parts[0]], columns[0]
    for part, needed in zip(parts[1:], columns[1:]):
        if needed >= 2 and col % 2 == 1:  # would start in the right column and split
            out.append(SPACER)
            col += 1
        out.append(part)
        col += needed
    return "".join(out)


def render(html, stylesheet_path, *, page_numbers=False):
    """The songbook *html* as PDF bytes."""
    # The stylesheet is read straight from disk, not fetched over HTTP.
    stylesheet = weasyprint.CSS(filename=stylesheet_path)
    html = place_spacers(html, stylesheet)
    stylesheets = [stylesheet]
    if page_numbers:
        stylesheets.append(weasyprint.CSS(string=_PAGE_NUMBERS))
    return weasyprint.HTML(string=html).write_pdf(stylesheets=stylesheets)


def main(argv):
    stylesheet_path, *flags = argv
    html = sys.stdin.buffer.read().decode("utf-8")
    pdf = render(html, stylesheet_path, page_numbers="--page-numbers" in flags)
    sys.stdout.buffer.write(pdf)


if __name__ == "__main__":
    main(sys.argv[1:])
