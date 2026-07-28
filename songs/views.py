import weasyprint
from django.contrib.staticfiles import finders
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST

from .models import Song, title_sort_key


def song_list(request):
    """Selection page: all songs with a checkbox each, posting to the PDF view."""
    songs = sorted(Song.objects.all(), key=lambda s: title_sort_key(s.title))
    return render(request, "songs/song_list.html", {"songs": songs})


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

    # Number the songs sequentially in the book.
    entries = [{"number": i + 1, "song": s, "parsed": s.parsed()} for i, s in enumerate(songs)]
    html = render_to_string(
        "songs/songbook_pdf.html",
        {"entries": entries, "include_toc": include_toc, "pdf": True},
        request=request,
    )

    # Load the print stylesheet straight from disk so WeasyPrint doesn't have to
    # fetch it back over HTTP from this (single-threaded) dev server.
    stylesheets = [weasyprint.CSS(filename=finders.find("songs/songbook.css"))]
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
