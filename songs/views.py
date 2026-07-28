import weasyprint
from django.contrib.staticfiles import finders
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST

from .models import Song


def song_list(request):
    """Selection page: all songs with a checkbox each, posting to the PDF view."""
    return render(request, "songs/song_list.html", {"songs": Song.objects.all()})


def song_detail(request, pk):
    """On-screen preview of one parsed song, to review alignment before export."""
    song = get_object_or_404(Song, pk=pk)
    entry = {"number": None, "song": song, "parsed": song.parsed()}
    return render(request, "songs/song_detail.html", {"song": song, "entry": entry, "pdf": False})


@require_POST
def generate_pdf(request):
    """Render the selected songs to a PDF songbook, preserving selection order."""
    ids = request.POST.getlist("songs")
    songs = list(Song.objects.filter(pk__in=ids))
    # Preserve the order in which checkboxes were submitted (document order).
    order = {int(pk): i for i, pk in enumerate(ids) if pk.isdigit()}
    songs.sort(key=lambda s: order.get(s.pk, 0))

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
