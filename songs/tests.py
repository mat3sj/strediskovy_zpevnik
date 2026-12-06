import io
import itertools
import json
import re
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .importer import SongImportError, fetch_song
from .importer.kytario import KytarioSource
from .importer.pisnicky import PisnickyAkordySource
from .models import Collection, CollectionSong, Song, title_sort_key
from .parser import align, is_chord_line, parse_song

_DATA = Path(__file__).parent / "tests_data"
SAMPLE_PAGE = (_DATA / "pisnicky_akordy_sample.html").read_text(encoding="utf-8")
KYTARIO_PAGE = (_DATA / "kytario_sample.html").read_text(encoding="utf-8")

_user_seq = itertools.count(1)


def _make_user(email=None, password="tajne-heslo-123"):
    """A signed-up user; e-mail is the credential everywhere in the app."""
    n = next(_user_seq)
    return get_user_model().objects.create_user(
        username=f"u{n}", email=email or f"zpevak{n}@example.com", password=password
    )


def _image_bytes(size=(6, 4), fmt="PNG", color=(200, 210, 220)):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


def _tiny_image(name="pic.png", fmt="PNG", size=(6, 4)):
    content_type = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}[fmt]
    return SimpleUploadedFile(name, _image_bytes(size, fmt), content_type=content_type)

# The example the user supplied (first two stanzas + refrain), with trailing
# spaces preserved as in a real paste.
SAMPLE = """D                      G     Emi
Déšť ti, holka, smáčel vlasy,
  A7                     D
z tvých očí zbyl prázdný kruh,

     D               G    Emi
R: Z celé jižní eskadrony
   A7               D
   nezbyl ani jeden muž.

Na kopečku v prachu cesty,
leží i tvůj generál,
"""


class ChordLineDetectionTests(SimpleTestCase):
    def test_recognises_czech_chord_lines(self):
        self.assertTrue(is_chord_line("D                      G     Emi"))
        self.assertTrue(is_chord_line("  A7                     D"))
        self.assertTrue(is_chord_line("Am Dm C E F H7 Emi Ami"))
        self.assertTrue(is_chord_line("C#m7 D/F# Gsus4 Bb"))
        # Parenthetical alterations, e.g. the refrain line of "Husita".
        self.assertTrue(is_chord_line("D Hmi Emi A7 D A7(-)"))
        self.assertTrue(is_chord_line("C(add9) E7(b5) G(+)"))

    def test_rejects_lyric_lines(self):
        self.assertFalse(is_chord_line("Déšť ti, holka, smáčel vlasy,"))
        self.assertFalse(is_chord_line("R: Z celé jižní eskadrony"))
        self.assertFalse(is_chord_line(""))

    def test_recognises_decorated_progression_lines(self):
        # Section label, repeat marks + separators, comma-separated with a count.
        self.assertTrue(is_chord_line("Intro: G Emi G Emi C D G D"))
        self.assertTrue(is_chord_line("|: Am - Am/G - F - F :|"))
        self.assertTrue(is_chord_line("Em, D, G, C, G, D 4x"))

    def test_decorations_alone_are_not_a_chord_line(self):
        self.assertFalse(is_chord_line("Intro:"))        # label, no chord
        self.assertFalse(is_chord_line("|: - - :|"))      # marks/separators only
        self.assertFalse(is_chord_line("4x"))


class ProgressionTests(SimpleTestCase):
    def _tokens(self, body):
        return parse_song(body)["stanzas"][0]["lines"][0]["progression"]

    def test_section_label_is_kept_and_bold_and_chords_follow(self):
        tokens = self._tokens("Intro: G Emi C D")
        self.assertEqual(tokens[0], {"label": "Intro:"})
        self.assertEqual([t["chord"] for t in tokens if "chord" in t], ["G", "Emi", "C", "D"])

    def test_repeat_marks_and_separators_are_text_chords_are_chords(self):
        tokens = self._tokens("|: Am - Am/G - F :|")
        self.assertEqual([t["chord"] for t in tokens if "chord" in t], ["Am", "Am/G", "F"])
        self.assertEqual([t["text"] for t in tokens if "text" in t], ["|:", "-", "-", ":|"])

    def test_comma_separated_chords_with_repeat_count(self):
        tokens = self._tokens("Em, D, G 4x")
        self.assertEqual([t["chord"] for t in tokens if "chord" in t], ["Em", "D", "G"])
        self.assertEqual([t["text"] for t in tokens if "text" in t], ["4x"])

    def test_chord_over_lyric_line_is_not_a_progression(self):
        # A chord line above a lyric still aligns into stacked segments.
        line = parse_song("C   G\nText")["stanzas"][0]["lines"][0]
        self.assertNotIn("progression", line)
        self.assertIn("segments", line)


class AlignmentTests(SimpleTestCase):
    def test_chord_lands_on_correct_syllable(self):
        chords = "D                      G     Emi"
        lyric = "Déšť ti, holka, smáčel vlasy,"
        segments = align(chords, lyric)
        # D over the very start, G over "vlasy", Emi trailing past the lyric end.
        self.assertEqual(segments[0]["chord"], "D")
        self.assertTrue(segments[0]["text"].startswith("Déšť"))
        g = next(s for s in segments if s["chord"] == "G")
        self.assertEqual(g["text"], "vlasy,")
        emi = next(s for s in segments if s["chord"] == "Emi")
        self.assertEqual(emi["text"], "")  # positioned beyond end of lyric

    def test_lyric_only_line_is_one_segment(self):
        segments = align("", "leží i tvůj generál,")
        self.assertEqual(segments, [{"chord": None, "text": "leží i tvůj generál,"}])


class ParseSongTests(SimpleTestCase):
    def setUp(self):
        self.stanzas = parse_song(SAMPLE)["stanzas"]

    def test_stanza_count_and_kinds(self):
        self.assertEqual([s["kind"] for s in self.stanzas], ["verse", "chorus", "verse"])

    def test_refrain_detected_as_chorus_without_number(self):
        chorus = self.stanzas[1]
        self.assertEqual(chorus["kind"], "chorus")
        self.assertIsNone(chorus["number"])

    def test_verses_are_auto_numbered(self):
        verses = [s for s in self.stanzas if s["kind"] == "verse"]
        self.assertEqual([v["number"] for v in verses], [1, 2])

    def test_chorded_vs_plain_lines_flagged(self):
        first_verse, _, third = self.stanzas
        self.assertTrue(first_verse["lines"][0]["has_chords"])
        # The last stanza is pure lyrics (no chord lines above).
        self.assertTrue(all(not line["has_chords"] for line in third["lines"]))

    def test_preexisting_numbers_not_doubled(self):
        stanzas = parse_song("1. První sloka\n2. Druhá sloka")["stanzas"]
        self.assertTrue(all(s["number"] is None for s in stanzas))

    def test_lyric_lines_are_flushed_left(self):
        # Leading spaces used only for monospace chord alignment are dropped so
        # every line starts at the same place.
        stanzas = parse_song("   Hmi        A\n   chudák, ten je dole,")["stanzas"]
        segments = stanzas[0]["lines"][0]["segments"]
        # The whitespace-only leader is gone, so the first chord (Hmi) now sits
        # on the first syllable and the line starts flush-left.
        self.assertFalse(segments[0]["text"].startswith(" "))
        self.assertEqual(segments[0]["chord"], "Hmi")
        self.assertEqual(segments[0]["text"], "chudák, ten")

    def test_standalone_refrain_reference_is_kept(self):
        # A lone "R:" (repeat-the-refrain marker) must survive as a labelled
        # chorus even though it has no lyric lines of its own.
        stanzas = parse_song("1. Sloka\n\nR:\n\n2. Sloka")["stanzas"]
        kinds = [s["kind"] for s in stanzas]
        self.assertIn("chorus", kinds)
        ref = next(s for s in stanzas if s["kind"] == "chorus")
        self.assertEqual(ref["lines"], [])
        self.assertEqual(ref["label"], "R:")


STYLE_B = """Am - F - C - G
1.
Na světě je holek spousta,
tak řekni bože, kdo je všechny šoustá
Ref1
So close your eyes, you can feel my heart,
you're my angel in the dark,
2.
Špatně se mi na tom světě dýchá,
tak řekni bože, kdo je všechny píchá.
Ref2
So close your eyes, you can feel my heart,
you're my angel in the dark,
"""


class StandaloneMarkerTests(SimpleTestCase):
    def setUp(self):
        self.stanzas = parse_song(STYLE_B)["stanzas"]

    def test_progression_line_is_chords(self):
        self.assertTrue(is_chord_line("Am - F - C - G"))
        self.assertTrue(is_chord_line("| Am | F |"))

    def test_block_layout(self):
        # progression, verse 1, chorus, verse 2, chorus
        self.assertEqual(
            [s["kind"] for s in self.stanzas],
            ["verse", "verse", "chorus", "verse", "chorus"],
        )

    def test_progression_is_not_numbered(self):
        progression = self.stanzas[0]
        self.assertIsNone(progression["number"])
        # A dangling chord line renders as an inline progression of chord tokens.
        chords = [t["chord"] for t in progression["lines"][0]["progression"] if "chord" in t]
        self.assertEqual(chords, ["Am", "F", "C", "G"])

    def test_standalone_verse_numbers(self):
        verses = [s for s in self.stanzas if s["kind"] == "verse" and s["number"]]
        self.assertEqual([v["number"] for v in verses], [1, 2])

    def test_chorus_labels_kept(self):
        choruses = [s for s in self.stanzas if s["kind"] == "chorus"]
        self.assertEqual([c["label"] for c in choruses], ["Ref1", "Ref2"])

    def test_marker_line_not_rendered_as_lyric(self):
        verse1 = self.stanzas[1]
        first_text = verse1["lines"][0]["segments"][0]["text"]
        self.assertTrue(first_text.startswith("Na světě"))


class TitleSortKeyTests(SimpleTestCase):
    def test_diacritics_sort_by_base_letter(self):
        # "Píseň" must come before "Postel" (í before o), unlike raw code-point
        # order where 'o' (U+006F) sorts before 'í' (U+00ED).
        titles = ["Postel", "Píseň", "Dátamtůja", "Ada"]
        self.assertEqual(
            sorted(titles, key=title_sort_key),
            ["Ada", "Dátamtůja", "Píseň", "Postel"],
        )

    def test_case_insensitive(self):
        self.assertEqual(sorted(["banán", "Ananas"], key=title_sort_key), ["Ananas", "banán"])


class SongOrderingViewTests(TestCase):
    def test_song_list_is_alphabetical(self):
        for title in ["Postel", "Ada", "Píseň", "Čokoláda"]:
            Song.objects.create(title=title, body="C\nla")
        titles = [s.title for s in self.client.get(reverse("songs:song_list")).context["songs"]]
        self.assertEqual(titles, ["Ada", "Čokoláda", "Píseň", "Postel"])


class ImporterTests(SimpleTestCase):
    def setUp(self):
        self.data = PisnickyAkordySource().parse(SAMPLE_PAGE)

    def test_title_and_author_extracted(self):
        self.assertEqual(self.data["title"], "Mám jizvu na rtu")
        self.assertEqual(self.data["author"], "Jaromír Nohavica")

    def test_body_is_chords_above_lyrics(self):
        lines = self.data["body"].splitlines()
        # A chord line (recognised by the parser) sits directly above its lyric.
        i = lines.index("1. Jsem příliš starý na to abych věřil v revoluci,")
        self.assertTrue(is_chord_line(lines[i - 1]))
        self.assertIn("C", lines[i - 1])

    def test_body_parses_into_stanzas(self):
        stanzas = parse_song(self.data["body"])["stanzas"]
        self.assertGreater(len(stanzas), 1)

    def test_missing_songtext_raises(self):
        with self.assertRaises(SongImportError):
            PisnickyAkordySource().parse("<html><body>no song here</body></html>")

    def test_fetch_rejects_foreign_host(self):
        # Host allow-list must reject other sites without any network call.
        with self.assertRaises(SongImportError):
            fetch_song("https://example.com/some/song")

    def test_timeout_fails_fast_without_curl_retry(self):
        # A tarpit (connect OK, no response) must fail fast, not also stall curl.
        from unittest import mock

        import songs.importer as imp

        with mock.patch.object(imp, "_download_with_urllib", side_effect=TimeoutError("read timed out")), \
                mock.patch.object(imp, "_download_with_curl") as curl:
            with self.assertRaises(SongImportError) as ctx:
                imp.fetch_song("https://pisnicky-akordy.cz/x/y")
        curl.assert_not_called()
        self.assertIn("blokuje", str(ctx.exception))

    def test_fetch_dispatches_to_kytario_parser(self):
        # A kytario URL must be parsed by the kytario parser, not the pisnicky one.
        from unittest import mock

        import songs.importer as imp

        with mock.patch.object(imp, "_download_with_urllib", return_value=KYTARIO_PAGE):
            data = imp.fetch_song("https://kytario.com/song/burtik-v-srdci-luftaci-5212")
        self.assertEqual(data["title"], "Buřtík v srdci")


class KytarioImporterTests(SimpleTestCase):
    def setUp(self):
        self.data = KytarioSource().parse(KYTARIO_PAGE)

    def test_title_and_author_from_json_ld(self):
        self.assertEqual(self.data["title"], "Buřtík v srdci")
        self.assertEqual(self.data["author"], "Lufťáci")

    def test_chords_are_reconstructed_above_lyrics(self):
        lines = self.data["body"].splitlines()
        i = lines.index("Kam tenhle svět pádí, kde staví tenhle vlak?")
        chord_line = lines[i - 1]
        self.assertTrue(is_chord_line(chord_line))
        # First chord sits at the start; a later chord lands over a later syllable.
        self.assertTrue(chord_line.startswith("Am"))
        self.assertIn("Dm", chord_line)

    def test_body_parses_into_verses_and_a_chorus(self):
        stanzas = parse_song(self.data["body"])["stanzas"]
        kinds = {s["kind"] for s in stanzas}
        self.assertIn("verse", kinds)
        self.assertIn("chorus", kinds)

    def test_missing_content_raises(self):
        with self.assertRaises(SongImportError):
            KytarioSource().parse("<html><body>nothing here</body></html>")


class SongAddViewTests(TestCase):
    def setUp(self):
        # Adding and editing songs is for signed-in users; browsing stays public.
        self.client.force_login(_make_user())

    def test_get_renders_empty_add_form(self):
        response = self.client.get(reverse("songs:song_add"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Přidat píseň")
        self.assertContains(response, "Načíst z webu")

    def test_preview_action_shows_parsed_body_without_saving(self):
        response = self.client.post(
            reverse("songs:song_add"),
            {"action": "preview", "title": "Test", "author": "", "body": "C\nla la la"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "la la la")
        self.assertEqual(Song.objects.count(), 0)

    def test_save_creates_song_and_opens_it(self):
        response = self.client.post(
            reverse("songs:song_add"),
            {"action": "save", "title": "Nová", "author": "X", "body": "C\nText"},
        )
        song = Song.objects.get(title="Nová")
        self.assertRedirects(response, song.get_absolute_url())

    def test_save_and_add_another_creates_song_and_reopens_blank_form(self):
        response = self.client.post(
            reverse("songs:song_add"),
            {"action": "save_new", "title": "První", "author": "", "body": "C\nText"},
        )
        self.assertTrue(Song.objects.filter(title="První").exists())
        self.assertRedirects(response, reverse("songs:song_add"))

    def test_save_with_blank_title_is_rejected(self):
        response = self.client.post(
            reverse("songs:song_add"), {"action": "save", "title": "", "body": "C\nText"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Song.objects.count(), 0)

    def test_page_has_two_independent_forms(self):
        # The import form must be separate so its Načíst button is never blocked by
        # the (empty) required title/body of the song form. Counted inside the
        # editor column only, so the site chrome's own forms don't interfere.
        html = self.client.get(reverse("songs:song_add")).content.decode()
        editor = html.split('class="grid-2"', 1)[1]
        self.assertEqual(editor.count("<form"), 2)

    def test_import_action_fills_form_and_does_not_validate(self):
        # Načíst posts only the URL (no title/body). It must fill the fields and
        # never report the empty song fields as errors, nor save anything.
        from unittest import mock

        import songs.views as views_module

        fake = {"title": "Mám jizvu na rtu", "author": "Jaromír Nohavica", "body": "C\n1. Text"}
        with mock.patch.object(views_module, "fetch_song", return_value=fake):
            response = self.client.post(
                reverse("songs:song_add"),
                {"action": "import", "url": "https://pisnicky-akordy.cz/x/y"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="Mám jizvu na rtu"')
        self.assertNotContains(response, 'class="field-errors"')  # no field errors rendered
        self.assertEqual(Song.objects.count(), 0)


class SongEditViewTests(TestCase):
    def setUp(self):
        self.client.force_login(_make_user())
        self.song = Song.objects.create(
            title="Původní", author="Autor", body="C\nPůvodní text"
        )

    def test_edit_get_prefills_existing_song(self):
        response = self.client.get(reverse("songs:song_edit", args=[self.song.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Upravit píseň")
        self.assertContains(response, 'value="Původní"')      # title pre-filled
        self.assertContains(response, "Původní text")          # body pre-filled + previewed

    def test_edit_save_updates_song_and_opens_it(self):
        response = self.client.post(
            reverse("songs:song_edit", args=[self.song.pk]),
            {"action": "save", "title": "Změněná", "author": "Autor", "body": "D\nNový text"},
        )
        self.assertRedirects(response, self.song.get_absolute_url())
        self.assertEqual(Song.objects.count(), 1)
        self.song.refresh_from_db()
        self.assertEqual(self.song.title, "Změněná")
        self.assertIn("Nový text", self.song.body)

    def test_edit_save_and_add_another_reopens_blank_add_form(self):
        response = self.client.post(
            reverse("songs:song_edit", args=[self.song.pk]),
            {"action": "save_new", "title": "Upravená", "author": "Autor", "body": "C\nText"},
        )
        self.assertRedirects(response, reverse("songs:song_add"))
        self.song.refresh_from_db()
        self.assertEqual(self.song.title, "Upravená")  # the edit was still saved

    def test_edit_preview_does_not_persist_changes(self):
        self.client.post(
            reverse("songs:song_edit", args=[self.song.pk]),
            {"action": "preview", "title": "Neuložím", "author": "", "body": "C\nzkouška"},
        )
        self.song.refresh_from_db()
        self.assertEqual(self.song.title, "Původní")

    def test_edit_missing_song_returns_404(self):
        response = self.client.get(reverse("songs:song_edit", args=[999999]))
        self.assertEqual(response.status_code, 404)

    def test_detail_links_to_edit_view(self):
        response = self.client.get(reverse("songs:song_detail", args=[self.song.pk]))
        self.assertContains(response, reverse("songs:song_edit", args=[self.song.pk]))

    def test_failed_import_shows_error(self):
        response = self.client.post(
            reverse("songs:song_add"), {"action": "import", "url": "https://example.com/x"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "pisnicky-akordy.cz")


class SongbookLayoutTests(SimpleTestCase):
    """A song tall enough to spill into the second column must stay on one page."""

    def _entry(self, number, nstanzas):
        body = "\n\n".join(f"{i + 1}. Radek sloky {i + 1}\n   druhy radek dole" for i in range(nstanzas))
        return {
            "number": number,
            "song": {"title": f"Song {number}", "author": "", "image": None},
            "parsed": parse_song(body),
        }

    def _stylesheet(self):
        import weasyprint
        from django.contrib.staticfiles import finders

        return weasyprint.CSS(filename=finders.find("songs/songbook.css"))

    def _html(self, entries, include_toc=False):
        from django.template.loader import render_to_string

        return render_to_string(
            "songs/songbook_pdf.html", {"entries": entries, "include_toc": include_toc, "pdf": True}
        )

    def _render(self, html):
        import weasyprint

        return weasyprint.HTML(string=html).render(stylesheets=[self._stylesheet()])

    def test_spacer_inserted_before_two_column_song_in_right_column(self):
        from songs import pdf

        # A short song fills column 1; the long song (clearly > 1 column) would
        # otherwise start in column 2 and straddle the page — a spacer prevents that.
        html = pdf.place_spacers(self._html([self._entry(1, 1), self._entry(2, 30)]), self._stylesheet())
        kinds = [song_id or "spacer" for song_id in re.findall(r'id="(song-\d+)"|class="song spacer"', html)]
        self.assertEqual(kinds, ["song-1", "spacer", "song-2"])
        self.assertNotIn(pdf.SLOT, html)

    def test_short_songs_get_no_spacers(self):
        from songs import pdf

        html = pdf.place_spacers(self._html([self._entry(i, 2) for i in range(1, 5)]), self._stylesheet())
        self.assertNotIn(pdf.SPACER, html)

    def _pages_of(self, html, song_id):
        from songs import pdf

        pages = set()
        for page_index, page in enumerate(self._render(html).pages):
            for box in pdf.iter_boxes(page._page_box):
                element = getattr(box, "element", None)
                if getattr(box, "element_tag", None) == "section" and element is not None \
                        and element.get("id") == song_id:
                    pages.add(page_index)
        return pages

    def test_two_column_song_never_splits_across_pages(self):
        # Regression for a two-column song that would start in the right column:
        # after spacer placement it must sit whole on one page, not spill over.
        from songs import pdf

        entries = [self._entry(1, 1), self._entry(2, 30)]  # short, then a 2-column song
        html = pdf.place_spacers(self._html(entries), self._stylesheet())
        self.assertEqual(len(self._pages_of(html, "song-2")), 1)

    def test_measurement_reports_actual_column_counts(self):
        from songs import pdf

        columns = pdf.measure_song_columns(
            self._html([self._entry(1, 1), self._entry(2, 30)]), self._stylesheet()
        )
        self.assertEqual(columns[0], 1)          # a one-stanza song is one column
        self.assertGreaterEqual(columns[1], 2)   # a 30-stanza song spans two

    def test_render_returns_a_pdf(self):
        from django.contrib.staticfiles import finders

        from songs import pdf

        html = self._html([self._entry(1, 1), self._entry(2, 30)], include_toc=True)
        book = pdf.render(html, finders.find("songs/songbook.css"), page_numbers=True)
        self.assertTrue(book.startswith(b"%PDF"))

    def _page_kinds_with_toc(self, entries):
        """Render *entries* with a table of contents; classify each page as
        'toc' / 'song' / 'blank'."""
        from songs import pdf

        kinds = []
        for page in self._render(self._html(entries, include_toc=True)).pages:
            tags = {getattr(b, "element_tag", None) for b in pdf.iter_boxes(page._page_box)}
            kinds.append("toc" if "nav" in tags else ("song" if "section" in tags else "blank"))
        return kinds

    def test_songs_start_on_recto_page_after_toc(self):
        # For double-sided printing the songs must start on a recto (odd) page,
        # so the contents occupy a whole number of sheets. A one-page TOC gets a
        # blank verso page inserted after it.
        kinds = self._page_kinds_with_toc([self._entry(i, 1) for i in range(1, 6)])
        self.assertEqual(kinds[0], "toc")
        self.assertEqual(kinds[1], "blank")           # inserted filler page
        first_song = kinds.index("song") + 1
        self.assertEqual(first_song % 2, 1)           # recto / odd page

    def test_no_toc_means_no_leading_blank_page(self):
        from songs import pdf

        doc = self._render(self._html([self._entry(1, 1)]))
        # The very first page carries a song — no forced blank when there is no TOC.
        tags = {getattr(b, "element_tag", None) for b in pdf.iter_boxes(doc.pages[0]._page_box)}
        self.assertIn("section", tags)


class ViewTests(TestCase):
    def setUp(self):
        self.song = Song.objects.create(title="Déšť", author="Wabi Ryvola", body=SAMPLE)

    def test_song_list_renders(self):
        response = self.client.get(reverse("songs:song_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Déšť")

    def test_song_detail_preview_renders(self):
        response = self.client.get(reverse("songs:song_detail", args=[self.song.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Déšť")
        # A plain-lyric line stays contiguous (chorded lines are split by chords).
        self.assertContains(response, "Na kopečku v prachu cesty,")

    def test_song_detail_404_for_missing(self):
        response = self.client.get(reverse("songs:song_detail", args=[999999]))
        self.assertEqual(response.status_code, 404)

    def test_generate_pdf_returns_pdf(self):
        response = self.client.post(
            reverse("songs:generate_pdf"), {"songs": [str(self.song.pk)]}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_generate_pdf_without_selection_is_rejected(self):
        response = self.client.post(reverse("songs:generate_pdf"), {})
        self.assertEqual(response.status_code, 400)

    def test_generate_pdf_while_another_renders_is_refused(self):
        import threading
        from unittest import mock

        from songs import views

        busy = threading.Semaphore(0)  # another book holds the only slot
        with mock.patch.object(views, "_pdf_slot", busy), mock.patch.object(views, "PDF_QUEUE_SECONDS", 0):
            response = self.client.post(reverse("songs:generate_pdf"), {"songs": [str(self.song.pk)]})
        self.assertEqual(response.status_code, 503)

    def test_generate_pdf_with_toc(self):
        response = self.client.post(
            reverse("songs:generate_pdf"), {"songs": [str(self.song.pk)], "toc": "1"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class SongImageTests(TestCase):
    def test_pdf_generates_with_song_image(self):
        song = Song.objects.create(title="S obrázkem", body="C\nla la", image=_tiny_image())
        response = self.client.post(reverse("songs:generate_pdf"), {"songs": [str(song.pk)]})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_preview_marks_song_as_having_image(self):
        song = Song.objects.create(title="S obrázkem", body="C\nla la", image=_tiny_image())
        response = self.client.get(reverse("songs:song_detail", args=[song.pk]))
        self.assertContains(response, "has-image")
        self.assertContains(response, song.image.url)


class EmailLoginTests(TestCase):
    """Signing in is by e-mail address; the username is an internal detail."""

    def setUp(self):
        self.user = _make_user(email="Zpevak@Example.com")

    def test_login_with_email_succeeds(self):
        response = self.client.post(
            reverse("accounts:login"),
            {"username": "Zpevak@Example.com", "password": "tajne-heslo-123"},
        )
        self.assertRedirects(response, reverse("songs:song_list"))
        self.assertEqual(self.client.session["_auth_user_id"], str(self.user.pk))

    def test_login_email_is_case_insensitive(self):
        self.client.post(
            reverse("accounts:login"),
            {"username": "zpevak@EXAMPLE.com", "password": "tajne-heslo-123"},
        )
        self.assertEqual(self.client.session["_auth_user_id"], str(self.user.pk))

    def test_login_with_wrong_password_fails(self):
        response = self.client.post(
            reverse("accounts:login"),
            {"username": "Zpevak@Example.com", "password": "spatne"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertContains(response, "Nesprávný e-mail nebo heslo.")

    def test_login_form_asks_for_an_email_not_a_username(self):
        response = self.client.get(reverse("accounts:login"))
        self.assertContains(response, 'type="email"')
        self.assertNotContains(response, "Uživatelské jméno")

    def test_duplicate_email_refuses_to_guess(self):
        # auth.User has no unique constraint on email, so two accounts can end up
        # sharing one. The backend must refuse rather than pick one arbitrarily.
        get_user_model().objects.create_user(
            username="jiny", email="Zpevak@Example.com", password="tajne-heslo-123"
        )
        self.client.post(
            reverse("accounts:login"),
            {"username": "zpevak@example.com", "password": "tajne-heslo-123"},
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_site_login_will_not_take_a_username(self):
        # The field validates as an e-mail, so a bare username never even reaches
        # a backend — which is the point of the change.
        response = self.client.post(
            reverse("accounts:login"),
            {"username": self.user.username, "password": "tajne-heslo-123"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_admin_login_still_accepts_a_username(self):
        # ModelBackend stays configured behind EmailBackend so the admin's own
        # username/password form (and createsuperuser accounts) keep working.
        staff = get_user_model().objects.create_superuser(
            username="spravce", email="spravce@example.com", password="tajne-heslo-123"
        )
        response = self.client.post(
            reverse("admin:login"),
            {"username": "spravce", "password": "tajne-heslo-123", "next": reverse("admin:index")},
        )
        self.assertRedirects(response, reverse("admin:index"))
        self.assertEqual(self.client.session["_auth_user_id"], str(staff.pk))


class SignupTests(TestCase):
    def _payload(self, **overrides):
        return {
            "email": "novy@example.com",
            "first_name": "Mates",
            "password1": "silne-heslo-456",
            "password2": "silne-heslo-456",
            **overrides,
        }

    def test_signup_creates_user_and_logs_in(self):
        response = self.client.post(reverse("accounts:signup"), self._payload())
        self.assertRedirects(response, reverse("songs:song_list"))
        user = get_user_model().objects.get(email="novy@example.com")
        self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))

    def test_username_is_derived_from_the_email_and_never_asked_for(self):
        self.client.post(reverse("accounts:signup"), self._payload())
        self.assertEqual(get_user_model().objects.get(email="novy@example.com").username, "novy")

    def test_derived_username_is_deduplicated(self):
        _make_user(email="novy@jinde.cz").__class__.objects.filter(email="novy@jinde.cz").update(
            username="novy"
        )
        self.client.post(reverse("accounts:signup"), self._payload())
        self.assertEqual(get_user_model().objects.get(email="novy@example.com").username, "novy2")

    def test_existing_email_is_rejected(self):
        _make_user(email="novy@example.com")
        response = self.client.post(reverse("accounts:signup"), self._payload())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "už existuje")
        self.assertEqual(get_user_model().objects.filter(email="novy@example.com").count(), 1)

    def test_new_account_can_sign_in_by_email(self):
        self.client.post(reverse("accounts:signup"), self._payload())
        self.client.post(reverse("accounts:logout"))
        response = self.client.post(
            reverse("accounts:login"),
            {"username": "novy@example.com", "password": "silne-heslo-456"},
        )
        self.assertRedirects(response, reverse("songs:song_list"))


class AuthorizationTests(TestCase):
    """Reading the songbook is public; changing it is not."""

    def setUp(self):
        self.song = Song.objects.create(title="Veřejná", body="C\nText")

    def test_browsing_is_public(self):
        for url in (reverse("songs:song_list"), self.song.get_absolute_url()):
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_pdf_export_is_public(self):
        response = self.client.post(reverse("songs:generate_pdf"), {"songs": [str(self.song.pk)]})
        self.assertEqual(response.status_code, 200)

    def test_editing_requires_login(self):
        for url in (
            reverse("songs:song_add"),
            reverse("songs:song_edit", args=[self.song.pk]),
            reverse("songs:collection_list"),
        ):
            self.assertRedirects(
                self.client.get(url), f"{reverse('accounts:login')}?next={url}"
            )


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(), SONG_IMAGE_MAX_EDGE=64)
class ImageNormalizationTests(TestCase):
    """Uploads of any common format and size become one small, stored WebP."""

    def setUp(self):
        self.client.force_login(_make_user())

    def _upload(self, upload):
        response = self.client.post(
            reverse("songs:song_add"),
            {"action": "save", "title": "S obrázkem", "author": "", "body": "C\nText",
             "image": upload},
        )
        return response

    def test_jpeg_png_and_webp_are_all_accepted(self):
        for i, fmt in enumerate(("JPEG", "PNG", "WEBP")):
            upload = _tiny_image(f"pic{i}.{fmt.lower()}", fmt=fmt, size=(200, 120))
            response = self.client.post(
                reverse("songs:song_add"),
                {"action": "save", "title": f"Píseň {fmt}", "body": "C\nText", "image": upload},
            )
            self.assertEqual(response.status_code, 302, fmt)
            song = Song.objects.get(title=f"Píseň {fmt}")
            self.assertTrue(song.image.name.endswith(".webp"), song.image.name)

    def test_large_image_is_downscaled_to_the_configured_edge(self):
        self._upload(_tiny_image("velky.jpg", fmt="JPEG", size=(1200, 600)))
        song = Song.objects.get(title="S obrázkem")
        from PIL import Image

        with Image.open(song.image.path) as stored:
            self.assertEqual(max(stored.size), 64)   # SONG_IMAGE_MAX_EDGE
            self.assertEqual(stored.size, (64, 32))  # aspect ratio kept
            self.assertEqual(stored.format, "WEBP")

    def test_small_image_is_not_upscaled(self):
        self._upload(_tiny_image("maly.png", fmt="PNG", size=(20, 10)))
        from PIL import Image

        with Image.open(Song.objects.get(title="S obrázkem").image.path) as stored:
            self.assertEqual(stored.size, (20, 10))

    def test_normalized_file_is_smaller_than_the_original(self):
        # A big noisy-ish JPEG shrinks substantially once resized and re-encoded.
        original = _image_bytes((1600, 1200), "PNG", (30, 90, 170))
        self._upload(SimpleUploadedFile("velky.png", original, content_type="image/png"))
        song = Song.objects.get(title="S obrázkem")
        self.assertLess(song.image.size, len(original))

    def test_a_non_image_upload_is_rejected_with_a_field_error(self):
        bogus = SimpleUploadedFile("song.txt", b"tohle neni obrazek", content_type="image/png")
        response = self._upload(bogus)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Song.objects.count(), 0)

    @override_settings(SONG_IMAGE_MAX_UPLOAD_BYTES=1024)
    def test_oversized_upload_is_rejected(self):
        response = self._upload(_tiny_image("obr.png", fmt="PNG", size=(900, 900)))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "příliš velký")
        self.assertEqual(Song.objects.count(), 0)

    def test_resaving_a_song_does_not_recompress_its_image(self):
        song = Song.objects.create(title="Stálá", body="C\nText", image=_tiny_image())
        name, size = song.image.name, song.image.size
        song.title = "Přejmenovaná"
        song.save()
        song.refresh_from_db()
        self.assertEqual(song.image.name, name)
        self.assertEqual(song.image.size, size)

    def test_exif_orientation_is_applied_and_dropped(self):
        from PIL import Image

        buf = io.BytesIO()
        # Orientation 6 = rotate 90° CW on display, so a 40x20 becomes 20x40.
        source = Image.new("RGB", (40, 20), (10, 20, 30))
        exif = source.getexif()
        exif[274] = 6
        source.save(buf, "JPEG", exif=exif)
        song = Song.objects.create(
            title="Otočený",
            body="C\nText",
            image=SimpleUploadedFile("rot.jpg", buf.getvalue(), content_type="image/jpeg"),
        )
        with Image.open(song.image.path) as stored:
            self.assertEqual(stored.size, (20, 40))
            self.assertFalse(stored.getexif().get(274))


class SongLibraryTests(TestCase):
    """Search, index and paging — what a library of hundreds of songs needs."""

    @classmethod
    def setUpTestData(cls):
        cls.dest = Song.objects.create(title="Déšť", author="Wabi Ryvola", body="D\nPrší")
        cls.bedna = Song.objects.create(title="Bedna od whisky", author="Greenhorns", body="C\nAž")
        cls.cislo = Song.objects.create(title="1. máj", author="", body="G\nMáj")

    def test_derived_columns_are_kept_in_sync_on_save(self):
        self.assertEqual(self.dest.sort_key, "dest")
        self.assertIn("wabi ryvola", self.dest.search_text)
        self.dest.title = "Déšť podzimní"
        self.dest.save()
        self.assertEqual(self.dest.sort_key, "dest podzimni")

    def test_search_ignores_diacritics_and_case(self):
        for query in ("dest", "DÉŠŤ", "Dešt"):
            self.assertEqual(list(Song.objects.search(query)), [self.dest], query)

    def test_search_matches_author_and_lyrics(self):
        self.assertEqual(list(Song.objects.search("greenhorns")), [self.bedna])
        self.assertEqual(list(Song.objects.search("prsi")), [self.dest])

    def test_search_requires_every_term(self):
        self.assertEqual(list(Song.objects.search("wabi dest")), [self.dest])
        self.assertEqual(list(Song.objects.search("wabi greenhorns")), [])

    def test_alphabetical_order_is_czech_friendly(self):
        titles = [s.title for s in Song.objects.in_alphabetical_order()]
        self.assertEqual(titles, ["1. máj", "Bedna od whisky", "Déšť"])

    def test_letter_index_filters_and_hash_collects_non_letters(self):
        self.assertEqual(list(Song.objects.starting_with("D")), [self.dest])
        self.assertEqual(list(Song.objects.starting_with("Ď")), [self.dest])  # folded
        self.assertEqual(list(Song.objects.starting_with("#")), [self.cislo])

    def test_initial_property_matches_the_index(self):
        self.assertEqual(self.dest.initial, "D")
        self.assertEqual(self.cislo.initial, "#")

    def test_list_view_filters_by_query(self):
        response = self.client.get(reverse("songs:song_list"), {"q": "whisky"})
        self.assertContains(response, "Bedna od whisky")
        self.assertNotContains(response, "Wabi Ryvola")

    def test_list_view_filters_by_letter(self):
        response = self.client.get(reverse("songs:song_list"), {"letter": "B"})
        self.assertContains(response, "Bedna od whisky")
        self.assertNotContains(response, ">Déšť<")

    def test_list_view_paginates(self):
        Song.objects.bulk_create(
            [Song(title=f"Píseň {i:03d}", body="C\nx", sort_key=f"pisen {i:03d}") for i in range(150)]
        )
        first = self.client.get(reverse("songs:song_list"))
        self.assertEqual(len(first.context["songs"]), 60)
        self.assertEqual(first.context["paginator"].num_pages, 3)
        last = self.client.get(reverse("songs:song_list"), {"page": 3})
        self.assertEqual(last.context["page_obj"].number, 3)

    def test_list_view_offers_only_letters_that_have_songs(self):
        initials = self.client.get(reverse("songs:song_list")).context["available_initials"]
        self.assertEqual(initials, {"B", "D", "#"})


class SelectionTests(TestCase):
    """The selection lives in the session so it survives paging and searching."""

    @classmethod
    def setUpTestData(cls):
        cls.songs = [
            Song.objects.create(title=t, body="C\nx")
            for t in ("Alfa", "Beta", "Gama", "Delta")
        ]

    def _post(self, payload):
        return self.client.post(
            reverse("songs:selection_update"),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_add_and_remove_update_the_count(self):
        response = self._post({"op": "add", "ids": [self.songs[0].pk, self.songs[1].pk]})
        self.assertEqual(response.json()["count"], 2)
        self.assertEqual(self._post({"op": "remove", "ids": [self.songs[0].pk]}).json()["count"], 1)
        self.assertEqual(self._post({"op": "clear"}).json()["count"], 0)

    def test_adding_the_same_song_twice_does_not_duplicate_it(self):
        self._post({"op": "add", "ids": [self.songs[0].pk]})
        self.assertEqual(self._post({"op": "add", "ids": [self.songs[0].pk]}).json()["count"], 1)

    def test_add_query_selects_every_match_not_just_the_page(self):
        self.assertEqual(self._post({"op": "add_query", "q": "a"}).json()["count"], 4)
        self.assertEqual(self._post({"op": "remove_query", "q": "alfa"}).json()["count"], 3)

    def test_selection_survives_a_new_search(self):
        self._post({"op": "add", "ids": [self.songs[0].pk]})
        response = self.client.get(reverse("songs:song_list"), {"q": "delta"})
        self.assertEqual(response.context["selection_count"], 1)

    def test_unknown_op_is_a_bad_request(self):
        self.assertEqual(self._post({"op": "nonsense"}).status_code, 400)

    def test_pdf_from_the_selection(self):
        self._post({"op": "add", "ids": [s.pk for s in self.songs[:2]]})
        response = self.client.post(reverse("songs:generate_pdf"), {"use_selection": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_pdf_from_an_empty_selection_is_rejected(self):
        response = self.client.post(reverse("songs:generate_pdf"), {"use_selection": "1"})
        self.assertEqual(response.status_code, 400)

    def test_deleted_songs_drop_out_of_the_selection(self):
        from songs import selection as selection_module

        self._post({"op": "add", "ids": [s.pk for s in self.songs]})
        self.songs[0].delete()
        session = self.client.session
        kept = selection_module.selected_songs(session, Song.objects.all())
        self.assertEqual(len(kept), 3)


class CollectionTests(TestCase):
    def setUp(self):
        self.user = _make_user()
        self.other = _make_user()
        self.client.force_login(self.user)
        self.songs = [
            Song.objects.create(title=t, body="C\nx") for t in ("Alfa", "Beta", "Gama")
        ]

    def _create(self, name="Tábor 2026", **extra):
        self.client.post(reverse("songs:collection_add"), {"name": name, **extra})
        return Collection.objects.get(owner=self.user, name=name)

    def test_create_collection(self):
        collection = self._create()
        self.assertEqual(collection.slug, "tabor-2026")
        self.assertEqual(collection.owner, self.user)

    def test_slugs_are_unique_per_owner_but_may_repeat_across_owners(self):
        first = self._create()
        second = self._create(name="Tábor-2026")  # slugifies to the same base
        self.assertNotEqual(first.slug, second.slug)
        mine = Collection.objects.create(owner=self.other, name="Tábor 2026")
        self.assertEqual(mine.slug, first.slug)

    def test_create_from_the_current_selection(self):
        self.client.post(
            reverse("songs:selection_update"),
            data=json.dumps({"op": "add", "ids": [s.pk for s in self.songs[:2]]}),
            content_type="application/json",
        )
        collection = self._create(with_selection="1")
        self.assertEqual(collection.songs.count(), 2)

    def test_add_selection_to_an_existing_collection_skips_duplicates(self):
        collection = self._create()
        collection.add_songs(self.songs[:1])
        self.client.post(
            reverse("songs:selection_update"),
            data=json.dumps({"op": "add", "ids": [s.pk for s in self.songs]}),
            content_type="application/json",
        )
        self.client.post(
            reverse("songs:collection_add_selection"), {"collection": collection.pk}
        )
        self.assertEqual(collection.songs.count(), 3)  # not 4

    def test_membership_keeps_the_order_songs_were_added_in(self):
        collection = self._create()
        collection.add_songs([self.songs[2], self.songs[0]])
        self.assertEqual(
            [s.title for s in collection.ordered_songs()], ["Gama", "Alfa"]
        )

    def test_moving_a_song_reorders_the_book(self):
        collection = self._create()
        collection.add_songs(self.songs)
        self.client.post(
            reverse("songs:collection_move_song", args=[collection.pk, self.songs[2].pk]),
            {"direction": "up"},
        )
        self.assertEqual(
            [s.title for s in collection.ordered_songs()], ["Alfa", "Gama", "Beta"]
        )

    def test_moving_past_the_end_is_a_no_op(self):
        collection = self._create()
        collection.add_songs(self.songs)
        self.client.post(
            reverse("songs:collection_move_song", args=[collection.pk, self.songs[0].pk]),
            {"direction": "up"},
        )
        self.assertEqual(
            [s.title for s in collection.ordered_songs()], ["Alfa", "Beta", "Gama"]
        )

    def test_removing_a_song_leaves_the_song_itself_alone(self):
        collection = self._create()
        collection.add_songs(self.songs)
        self.client.post(
            reverse("songs:collection_remove_song", args=[collection.pk, self.songs[0].pk])
        )
        self.assertEqual(collection.songs.count(), 2)
        self.assertTrue(Song.objects.filter(pk=self.songs[0].pk).exists())

    def test_deleting_a_collection_leaves_the_songs_alone(self):
        collection = self._create()
        collection.add_songs(self.songs)
        self.client.post(reverse("songs:collection_delete", args=[collection.pk]))
        self.assertFalse(Collection.objects.filter(pk=collection.pk).exists())
        self.assertEqual(Song.objects.count(), 3)

    def test_collection_pdf_follows_the_arranged_order(self):
        collection = self._create()
        collection.add_songs(self.songs)
        response = self.client.post(reverse("songs:collection_pdf", args=[collection.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertIn("tabor-2026.pdf", response["Content-Disposition"])

    def test_empty_collection_cannot_be_printed(self):
        collection = self._create()
        response = self.client.post(reverse("songs:collection_pdf", args=[collection.pk]))
        self.assertRedirects(response, collection.get_absolute_url())

    def test_a_users_collections_are_private(self):
        theirs = Collection.objects.create(owner=self.other, name="Cizí")
        self.assertEqual(
            self.client.get(reverse("songs:collection_detail", args=[theirs.pk])).status_code, 404
        )
        self.assertNotContains(self.client.get(reverse("songs:collection_list")), "Cizí")

    def test_a_song_can_be_in_a_collection_only_once(self):
        from django.db import IntegrityError, transaction

        collection = self._create()
        CollectionSong.objects.create(collection=collection, song=self.songs[0], position=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CollectionSong.objects.create(collection=collection, song=self.songs[0], position=2)


class JsonRoundTripTests(TestCase):
    """Export songs, let an LLM rewrite them, import the result back by id."""

    def setUp(self):
        self.song = Song.objects.create(title="Déšť", author="Wabi", body="D\nPrší")
        self.other = Song.objects.create(title="Bedna", author="", body="C\nAž")

    def _export(self):
        from songs.serialization import export_songs_json

        return json.loads(export_songs_json(Song.objects.in_alphabetical_order()))

    def test_export_shape(self):
        document = self._export()
        self.assertEqual(document["version"], 1)
        self.assertEqual(document["count"], 2)
        self.assertEqual(
            document["songs"][1],
            {"id": self.song.pk, "title": "Déšť", "author": "Wabi", "body": "D\nPrší"},
        )

    def test_round_trip_updates_the_same_songs(self):
        from songs.serialization import import_songs

        document = self._export()
        document["songs"][1]["body"] = "D    G\nPrší, prší"
        report = import_songs(json.dumps(document))
        self.assertEqual([t for _, t in report.updated], ["Déšť"])
        self.assertEqual(len(report.unchanged), 1)
        self.song.refresh_from_db()
        self.assertEqual(self.song.body, "D    G\nPrší, prší")
        self.assertEqual(Song.objects.count(), 2)  # nothing duplicated

    def test_import_accepts_a_bare_array(self):
        from songs.serialization import import_songs

        report = import_songs(json.dumps([{"id": self.song.pk, "title": "Přejmenováno"}]))
        self.assertEqual(len(report.updated), 1)
        self.song.refresh_from_db()
        self.assertEqual(self.song.title, "Přejmenováno")

    def test_partial_entries_only_touch_the_fields_they_carry(self):
        from songs.serialization import import_songs

        import_songs(json.dumps([{"id": self.song.pk, "body": "nový text"}]))
        self.song.refresh_from_db()
        self.assertEqual(self.song.body, "nový text")
        self.assertEqual(self.song.author, "Wabi")  # untouched

    def test_import_refreshes_the_derived_search_columns(self):
        from songs.serialization import import_songs

        import_songs(json.dumps([{"id": self.song.pk, "title": "Sluníčko"}]))
        self.song.refresh_from_db()
        self.assertEqual(self.song.sort_key, "slunicko")
        self.assertEqual(list(Song.objects.search("slunicko")), [self.song])

    def test_unknown_id_is_skipped_unless_creating_is_allowed(self):
        from songs.serialization import import_songs

        payload = json.dumps([{"id": 999999, "title": "Nová", "body": "C\nx"}])
        self.assertEqual(len(import_songs(payload, allow_create=False).skipped), 1)
        self.assertEqual(Song.objects.count(), 2)
        self.assertEqual(len(import_songs(payload, allow_create=True).created), 1)
        self.assertEqual(Song.objects.count(), 3)

    def test_dry_run_reports_without_writing(self):
        from songs.serialization import import_songs

        report = import_songs(
            json.dumps([{"id": self.song.pk, "title": "Jiný"}]), dry_run=True
        )
        self.assertEqual(len(report.updated), 1)
        self.song.refresh_from_db()
        self.assertEqual(self.song.title, "Déšť")

    def test_malformed_json_raises_a_validation_error(self):
        from django.core.exceptions import ValidationError

        from songs.serialization import import_songs

        for payload in ("{not json", '{"nope": 1}', "42"):
            with self.assertRaises(ValidationError):
                import_songs(payload)

    def test_junk_entries_are_reported_not_fatal(self):
        from songs.serialization import import_songs

        report = import_songs(
            json.dumps([{"id": self.song.pk}, "text", {"id": "abc", "title": "x"}, {"title": 5}])
        )
        self.assertEqual(len(report.skipped), 4)
        self.assertEqual(report.total_written, 0)


class JsonAdminTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_superuser(
            username="admin", email="admin@example.com", password="tajne-heslo-123"
        )
        self.client.force_login(self.staff)
        self.song = Song.objects.create(title="Déšť", author="Wabi", body="D\nPrší")

    def test_export_view_downloads_json(self):
        response = self.client.get(reverse("admin:songs_song_export_json"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertEqual(json.loads(response.content)["songs"][0]["title"], "Déšť")

    def test_changelist_links_to_the_json_tools(self):
        response = self.client.get(reverse("admin:songs_song_changelist"))
        self.assertContains(response, reverse("admin:songs_song_import_json"))
        self.assertContains(response, reverse("admin:songs_song_export_json"))

    def test_import_page_previews_before_committing(self):
        payload = json.dumps([{"id": self.song.pk, "title": "Upraveno"}])
        response = self.client.post(
            reverse("admin:songs_song_import_json"), {"text": payload, "preview": "1"}
        )
        self.assertContains(response, "nic nebylo uloženo")
        self.song.refresh_from_db()
        self.assertEqual(self.song.title, "Déšť")

        response = self.client.post(
            reverse("admin:songs_song_import_json"), {"text": payload, "commit": "1"}
        )
        self.assertRedirects(response, reverse("admin:songs_song_changelist"))
        self.song.refresh_from_db()
        self.assertEqual(self.song.title, "Upraveno")

    def test_import_page_uploads_a_file(self):
        payload = json.dumps([{"id": self.song.pk, "body": "nový"}]).encode()
        upload = SimpleUploadedFile("pisne.json", payload, content_type="application/json")
        self.client.post(
            reverse("admin:songs_song_import_json"), {"file": upload, "commit": "1"}
        )
        self.song.refresh_from_db()
        self.assertEqual(self.song.body, "nový")

    def test_import_page_needs_exactly_one_source(self):
        response = self.client.post(reverse("admin:songs_song_import_json"), {"commit": "1"})
        self.assertContains(response, "právě jedno")

    def test_bulk_export_action(self):
        response = self.client.post(
            reverse("admin:songs_song_changelist"),
            {"action": "export_selected_to_json", "_selected_action": [str(self.song.pk)]},
        )
        self.assertEqual(json.loads(response.content)["count"], 1)


class ManagementCommandTests(TestCase):
    def setUp(self):
        self.song = Song.objects.create(title="Déšť", author="Wabi", body="D\nPrší")

    def test_export_then_import_command_round_trip(self):
        import tempfile as tempfile_module
        from io import StringIO

        from django.core.management import call_command

        with tempfile_module.NamedTemporaryFile("w+", suffix=".json", delete=False) as handle:
            path = handle.name
        call_command("export_songs", "--output", path, stdout=StringIO())
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        document["songs"][0]["body"] = "D\nPrší celý den"
        Path(path).write_text(json.dumps(document), encoding="utf-8")

        out = StringIO()
        call_command("import_songs", path, stdout=out)
        self.song.refresh_from_db()
        self.assertEqual(self.song.body, "D\nPrší celý den")
        self.assertIn("1 upraveno", out.getvalue())

    def test_import_command_dry_run_writes_nothing(self):
        from io import StringIO

        from django.core.management import call_command

        with tempfile.NamedTemporaryFile("w+", suffix=".json", delete=False) as handle:
            handle.write(json.dumps([{"id": self.song.pk, "title": "Jiný"}]))
            path = handle.name

        out = StringIO()
        call_command("import_songs", path, "--dry-run", stdout=out)
        self.song.refresh_from_db()
        self.assertEqual(self.song.title, "Déšť")
        self.assertIn("Dry run", out.getvalue())


class BrandingTests(TestCase):
    def test_pages_carry_the_songbook_name(self):
        response = self.client.get(reverse("songs:song_list"))
        self.assertContains(response, "Matesův zpěvník")

    def test_admin_is_branded_too(self):
        from django.contrib import admin as admin_module

        self.assertIn("Matesův zpěvník", admin_module.site.site_header)


class CzechPluralFilterTests(SimpleTestCase):
    """Django's `pluralize` handles two forms; Czech needs three."""

    def test_picks_the_right_of_three_forms(self):
        from songs.templatetags.songbook import czplural

        forms = "píseň,písně,písní"
        self.assertEqual(czplural(1, forms), "píseň")
        self.assertEqual(czplural(2, forms), "písně")
        self.assertEqual(czplural(4, forms), "písně")
        self.assertEqual(czplural(5, forms), "písní")
        self.assertEqual(czplural(0, forms), "písní")
        self.assertEqual(czplural(11, forms), "písní")

    def test_non_numeric_falls_back_to_the_many_form(self):
        from songs.templatetags.songbook import czplural

        self.assertEqual(czplural(None, "píseň,písně,písní"), "písní")


class SongCountRenderingTests(TestCase):
    def test_library_size_is_rendered_with_the_right_plural(self):
        Song.objects.create(title="Jedna", body="C\nx")
        self.assertContains(self.client.get(reverse("songs:song_list")), "1 píseň v knihovně")
        Song.objects.create(title="Dvě", body="C\nx")
        self.assertContains(self.client.get(reverse("songs:song_list")), "2 písně v knihovně")
        for i in range(8):
            Song.objects.create(title=f"Další {i}", body="C\nx")
        self.assertContains(self.client.get(reverse("songs:song_list")), "10 písní v knihovně")


class SongDeleteTests(TestCase):
    """Deleting a song is superuser-only and always goes through a confirmation."""

    def setUp(self):
        self.superuser = get_user_model().objects.create_superuser(
            username="sef", email="sef@example.com", password="tajne-heslo-123"
        )
        self.member = _make_user()
        self.song = Song.objects.create(title="Na odstřel", author="Kdosi", body="C\nText")

    def _url(self):
        return reverse("songs:song_delete", args=[self.song.pk])

    def test_anonymous_is_sent_to_the_login_page(self):
        self.assertRedirects(
            self.client.get(self._url()), f"{reverse('accounts:login')}?next={self._url()}"
        )
        self.client.post(self._url())
        self.assertTrue(Song.objects.filter(pk=self.song.pk).exists())

    def test_ordinary_signed_in_user_is_forbidden(self):
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self._url()).status_code, 403)
        self.assertEqual(self.client.post(self._url()).status_code, 403)
        self.assertTrue(Song.objects.filter(pk=self.song.pk).exists())

    def test_get_shows_a_confirmation_without_deleting(self):
        self.client.force_login(self.superuser)
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Smazat píseň?")
        self.assertContains(response, "Na odstřel")
        self.assertTrue(Song.objects.filter(pk=self.song.pk).exists())

    def test_post_deletes_and_returns_to_the_library(self):
        self.client.force_login(self.superuser)
        response = self.client.post(self._url())
        self.assertRedirects(response, reverse("songs:song_list"))
        self.assertFalse(Song.objects.filter(pk=self.song.pk).exists())

    def test_confirmation_names_the_collections_that_will_lose_the_song(self):
        collection = Collection.objects.create(owner=self.member, name="Cizí sbírka")
        collection.add_songs([self.song])
        self.client.force_login(self.superuser)
        response = self.client.get(self._url())
        self.assertContains(response, "Cizí sbírka")

    def test_deleting_removes_the_song_from_collections_but_keeps_them(self):
        collection = Collection.objects.create(owner=self.member, name="Tábor")
        collection.add_songs([self.song, Song.objects.create(title="Zůstává", body="C\nx")])
        self.client.force_login(self.superuser)
        self.client.post(self._url())
        collection.refresh_from_db()
        self.assertEqual([s.title for s in collection.ordered_songs()], ["Zůstává"])

    def test_deleting_drops_the_song_from_the_session_selection(self):
        self.client.force_login(self.superuser)
        self.client.post(
            reverse("songs:selection_update"),
            data=json.dumps({"op": "add", "ids": [self.song.pk]}),
            content_type="application/json",
        )
        self.client.post(self._url())
        self.assertEqual(self.client.session.get("song_selection"), [])

    def test_delete_control_is_shown_only_to_superusers(self):
        detail, listing = self.song.get_absolute_url(), reverse("songs:song_list")

        self.assertNotContains(self.client.get(detail), self._url())      # anonymous
        self.assertNotContains(self.client.get(listing), self._url())

        self.client.force_login(self.member)
        self.assertNotContains(self.client.get(detail), self._url())      # plain member
        self.assertNotContains(self.client.get(listing), self._url())

        self.client.force_login(self.superuser)
        self.assertContains(self.client.get(detail), self._url())         # superuser
        self.assertContains(self.client.get(listing), self._url())

    def test_missing_song_is_a_404_for_a_superuser(self):
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(reverse("songs:song_delete", args=[999999])).status_code, 404)
