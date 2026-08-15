import json
from functools import wraps

import weasyprint
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.staticfiles import finders
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from . import selection
from .forms import AddToCollectionForm, CollectionForm, SongForm
from .importer import SongImportError, fetch_song
from .models import Collection, CollectionSong, Song, title_sort_key
from .parser import parse_song

# Middle of the 8mm gutter between the two columns, in CSS px (96 dpi): a section
# whose left edge is left of this sits in column 1, otherwise column 2.
_COLUMN_SPLIT_PX = (12 + 89 + 4) * 96 / 25.4

PAGE_SIZE = 60

# The letter index. Base Latin only: sorting and filtering both fold diacritics
# (see songs.models.fold), so "Č" and "C" would select exactly the same songs —
# listing both would just be two buttons for one result. "#" collects everything
# that does not start with a letter at all.
ALPHABET = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ") + ["#"]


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


# --------------------------------------------------------------------- songs --


def song_list(request):
    """The library: search, filter by initial letter, page, and pick songs.

    Filtering and ordering happen in SQL against the denormalized ``sort_key`` /
    ``search_text`` columns, and results are paginated, so the page costs the same
    whether the library holds forty songs or four thousand. What the reader has
    picked lives in the session (see :mod:`songs.selection`), which is what lets a
    selection survive paging and re-searching.
    """
    query = request.GET.get("q", "").strip()
    letter = request.GET.get("letter", "").strip()
    sort = request.GET.get("sort", "title")

    songs = Song.objects.all()
    if query:
        songs = songs.search(query)
    if letter:
        songs = songs.starting_with(letter)

    orderings = {
        "title": ("sort_key", "pk"),
        "-title": ("-sort_key", "-pk"),
        "recent": ("-updated", "-pk"),
        "created": ("-created", "-pk"),
    }
    songs = songs.order_by(*orderings.get(sort, orderings["title"]))

    paginator = Paginator(songs, PAGE_SIZE)
    page = paginator.get_page(request.GET.get("page"))

    selected = set(selection.get_ids(request.session))
    # Which index letters actually have songs, so the index can grey out the rest
    # instead of offering links to empty pages.
    initials = {
        (key[:1].upper() if key[:1].isalpha() else "#")
        for key in Song.objects.values_list("sort_key", flat=True).distinct()
    }

    return render(
        request,
        "songs/song_list.html",
        {
            "nav": "songs",
            "page_obj": page,
            "paginator": paginator,
            "songs": page.object_list,
            "selected_ids": selected,
            "selection_count": len(selected),
            "query": query,
            "letter": letter,
            "sort": sort,
            "alphabet": ALPHABET,
            "available_initials": initials,
            "total_songs": Song.objects.count(),
            "querystring": _querystring(request, page=None),
            # Only group by letter when the list is in alphabetical order; under
            # "recently edited" a letter heading would be meaningless.
            "group_by_letter": sort in ("title", "-title"),
            "collection_form": _collection_picker(request.user),
        },
    )


def _querystring(request, **overrides):
    """Current GET params with *overrides* applied; keys set to None are dropped."""
    params = request.GET.copy()
    for key, value in overrides.items():
        params.pop(key, None)
        if value not in (None, ""):
            params[key] = value
    encoded = params.urlencode()
    return f"?{encoded}" if encoded else ""


def _field_value(form, name):
    """Current value of a form field whether the form is bound or prefilled."""
    if form.is_bound:
        return form.data.get(name, "")
    return form.initial.get(name, "") or ""


@login_required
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
                saved = form.save()
                messages.success(
                    request, f"Píseň „{saved.title}“ {'upravena' if song else 'uložena'}."
                )
                # Plain save opens the song; "save and add another" reopens a
                # blank add form to keep entering songs.
                return redirect(
                    "songs:song_add" if action == "save_new" else saved.get_absolute_url()
                )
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
            "nav": "add" if song is None else "songs",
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
    return render(
        request,
        "songs/song_detail.html",
        {
            "nav": "songs",
            "song": song,
            "entry": entry,
            "pdf": False,
            "in_selection": song.pk in selection.get_ids(request.session),
            # Offered only when there is somewhere to file the song; an empty
            # <select> would render a button that cannot succeed.
            "collection_form": _collection_picker(request.user),
        },
    )


def _collection_picker(user):
    """The "add to collection" form, or None when the user has no collections."""
    if not user.is_authenticated or not Collection.objects.filter(owner=user).exists():
        return None
    return AddToCollectionForm(user)


def superuser_required(view):
    """Restrict a view to superusers.

    Deleting a song is the one irreversible action in the songbook, and songs are
    shared by everyone — one person's cleanup would silently empty other people's
    collections. So unlike adding and editing, which any signed-in user may do,
    this is reserved for a superuser. An anonymous visitor is sent to the login
    page as usual; a signed-in non-superuser gets a plain 403 rather than a login
    form they are already past.
    """

    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied("Mazat písně může jen správce.")
        return view(request, *args, **kwargs)

    return wrapper


@superuser_required
def song_delete(request, pk):
    """Confirm (GET) and then delete (POST) a song.

    The confirmation is a real page rather than a JavaScript ``confirm()`` so the
    guard on an irreversible action does not depend on scripting, and so there is
    room to say what else the deletion takes with it.
    """
    song = get_object_or_404(Song, pk=pk)

    if request.method == "POST":
        title = song.title
        song.delete()  # cascades to its CollectionSong rows, not to the collections
        selection.remove(request.session, [pk])
        messages.success(request, f"Píseň „{title}“ smazána.")
        return redirect("songs:song_list")

    return render(
        request,
        "songs/song_confirm_delete.html",
        {
            "nav": "songs",
            "song": song,
            "entry": {"number": None, "song": song, "parsed": song.parsed()},
            # Every collection losing this song, across all users — the owner of
            # the songbook is rarely the only person who filed it somewhere.
            "collections": Collection.objects.filter(songs=song).select_related("owner"),
        },
    )


# ----------------------------------------------------------------- selection --


@require_POST
def selection_update(request):
    """Patch the session selection; answers with the new size.

    Called by the list page's checkboxes and bulk buttons over ``fetch``. The
    ``*_query`` operations apply to *every* song matching the current filter, not
    just the visible page — the filter is re-run server-side so "select all
    results" over a search of hundreds of songs stays one request.
    """
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "invalid json"}, status=400)

    op = payload.get("op")
    ids = payload.get("ids") or []

    if op == "add":
        selection.add(request.session, ids)
    elif op == "remove":
        selection.remove(request.session, ids)
    elif op == "clear":
        selection.clear(request.session)
    elif op in ("add_query", "remove_query"):
        songs = Song.objects.all()
        if payload.get("q"):
            songs = songs.search(payload["q"])
        if payload.get("letter"):
            songs = songs.starting_with(payload["letter"])
        matched = list(songs.in_alphabetical_order().values_list("pk", flat=True))
        if op == "add_query":
            selection.add(request.session, matched)
        else:
            selection.remove(request.session, matched)
    else:
        return JsonResponse({"error": "unknown op"}, status=400)

    return JsonResponse({"count": selection.count(request.session)})


# ------------------------------------------------------------------ the PDF --


def _render_pdf(songs, *, include_toc, filename):
    """Lay the given songs out as the two-column A4 songbook and return it."""
    # Load the print stylesheet straight from disk so WeasyPrint doesn't have to
    # fetch it back over HTTP from this (single-threaded) dev server.
    stylesheet = weasyprint.CSS(filename=finders.find("songs/songbook.css"))

    # Number the songs sequentially in the book, then insert spacers so a song
    # that spans two columns stays whole on one page.
    entries = [{"number": i + 1, "song": s, "parsed": s.parsed()} for i, s in enumerate(songs)]
    flow = _layout_with_spacers(entries, stylesheet)
    html = render_to_string(
        "songs/songbook_pdf.html", {"entries": flow, "include_toc": include_toc, "pdf": True}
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
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response


@require_POST
def generate_pdf(request):
    """Render songs to a PDF songbook.

    Takes either an explicit list of ``songs`` ids (one song's detail page, a
    plain no-JavaScript form post) or, with ``use_selection``, whatever is in the
    session selection — which is how the list page prints a pick assembled across
    several pages of results.
    """
    if request.POST.get("use_selection"):
        songs = selection.selected_songs(request.session, Song.objects.all())
        if request.POST.get("order") != "picked":
            songs = sorted(songs, key=lambda s: title_sort_key(s.title))
    else:
        ids = request.POST.getlist("songs")
        songs = sorted(Song.objects.filter(pk__in=ids), key=lambda s: title_sort_key(s.title))

    if not songs:
        return HttpResponse(
            "Nebyla vybrána žádná píseň.", status=400, content_type="text/plain; charset=utf-8"
        )

    return _render_pdf(songs, include_toc=bool(request.POST.get("toc")), filename="zpevnik.pdf")


# -------------------------------------------------------------- collections --


@login_required
def collection_list(request):
    collections = (
        Collection.objects.filter(owner=request.user)
        .annotate(song_count=Count("songs"))
        .order_by("name")
    )
    return render(
        request,
        "songs/collection_list.html",
        {
            "nav": "collections",
            "collections": collections,
            "selection_count": selection.count(request.session),
        },
    )


@login_required
def collection_form(request, pk=None):
    """Create a collection, or rename/redescribe an existing one."""
    collection = (
        get_object_or_404(Collection, pk=pk, owner=request.user) if pk is not None else None
    )
    form = CollectionForm(request.POST or None, instance=collection)

    if request.method == "POST" and form.is_valid():
        created = collection is None
        collection = form.save(commit=False)
        collection.owner = request.user
        collection.save()
        if created and request.POST.get("with_selection"):
            added = collection.add_songs(
                selection.selected_songs(request.session, Song.objects.all())
            )
            messages.success(request, f"Sbírka vytvořena, přidáno {added} písní.")
        else:
            messages.success(request, "Sbírka uložena.")
        return redirect(collection.get_absolute_url())

    return render(
        request,
        "songs/collection_form.html",
        {
            "nav": "collections",
            "form": form,
            "collection": collection,
            "selection_count": selection.count(request.session),
        },
    )


@login_required
def collection_detail(request, pk):
    collection = get_object_or_404(Collection, pk=pk, owner=request.user)
    members = (
        CollectionSong.objects.filter(collection=collection)
        .select_related("song")
        .order_by("position", "pk")
    )
    return render(
        request,
        "songs/collection_detail.html",
        {
            "nav": "collections",
            "collection": collection,
            "members": members,
            "selection_count": selection.count(request.session),
        },
    )


@login_required
@require_POST
def collection_delete(request, pk):
    collection = get_object_or_404(Collection, pk=pk, owner=request.user)
    name = collection.name
    collection.delete()  # only the membership rows go; the songs themselves stay
    messages.success(request, f"Sbírka „{name}“ smazána.")
    return redirect("songs:collection_list")


@login_required
@require_POST
def collection_add_selection(request):
    """Drop the current session selection into one of the user's collections."""
    form = AddToCollectionForm(request.user, request.POST)
    if not form.is_valid():
        messages.error(request, "Vyberte platnou sbírku.")
        return redirect(request.POST.get("next") or "songs:song_list")

    collection = form.cleaned_data["collection"]
    if request.POST.get("song"):
        songs = list(Song.objects.filter(pk=request.POST["song"]))
    else:
        songs = selection.selected_songs(request.session, Song.objects.all())

    added = collection.add_songs(songs)
    skipped = len(songs) - added
    note = f"Přidáno {added} písní do „{collection.name}“."
    if skipped:
        note += f" {skipped} už ve sbírce bylo."
    messages.success(request, note)
    return redirect(request.POST.get("next") or collection.get_absolute_url())


@login_required
@require_POST
def collection_remove_song(request, pk, song_pk):
    collection = get_object_or_404(Collection, pk=pk, owner=request.user)
    CollectionSong.objects.filter(collection=collection, song_id=song_pk).delete()
    messages.success(request, "Píseň odebrána ze sbírky.")
    return redirect(collection.get_absolute_url())


@login_required
@require_POST
def collection_move_song(request, pk, song_pk):
    """Swap a member with its neighbour, moving it one place up or down."""
    collection = get_object_or_404(Collection, pk=pk, owner=request.user)
    members = list(CollectionSong.objects.filter(collection=collection).order_by("position", "pk"))
    index = next((i for i, m in enumerate(members) if m.song_id == int(song_pk)), None)
    if index is None:
        return redirect(collection.get_absolute_url())

    target = index - 1 if request.POST.get("direction") == "up" else index + 1
    if 0 <= target < len(members):
        members[index], members[target] = members[target], members[index]
        # Rewrite the whole run: positions may be sparse or duplicated after
        # imports, and renumbering makes the order unambiguous.
        for position, member in enumerate(members, start=1):
            member.position = position
        CollectionSong.objects.bulk_update(members, ["position"])
    return redirect(collection.get_absolute_url())


@login_required
@require_POST
def collection_pdf(request, pk):
    """Print a whole collection, in its arranged order."""
    collection = get_object_or_404(Collection, pk=pk, owner=request.user)
    songs = list(collection.ordered_songs())
    if request.POST.get("order") == "alphabetical":
        songs = sorted(songs, key=lambda s: title_sort_key(s.title))
    if not songs:
        messages.error(request, "Sbírka je prázdná.")
        return redirect(collection.get_absolute_url())

    return _render_pdf(
        songs,
        include_toc=bool(request.POST.get("toc")),
        filename=f"{slugify(collection.name) or 'zpevnik'}.pdf",
    )
