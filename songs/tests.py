import io
import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .importer import SongImportError, fetch_song
from .importer.kytario import KytarioSource
from .importer.pisnicky import PisnickyAkordySource
from .models import Song, title_sort_key
from .parser import align, is_chord_line, parse_song

_DATA = Path(__file__).parent / "tests_data"
SAMPLE_PAGE = (_DATA / "pisnicky_akordy_sample.html").read_text(encoding="utf-8")
KYTARIO_PAGE = (_DATA / "kytario_sample.html").read_text(encoding="utf-8")


def _tiny_image():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (6, 4), (200, 210, 220)).save(buf, "PNG")
    return SimpleUploadedFile("pic.png", buf.getvalue(), content_type="image/png")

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

    def test_save_creates_song_and_redirects_to_song_list(self):
        response = self.client.post(
            reverse("songs:song_add"),
            {"action": "save", "title": "Nová", "author": "X", "body": "C\nText"},
        )
        self.assertTrue(Song.objects.filter(title="Nová").exists())
        self.assertRedirects(response, reverse("songs:song_list"))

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
        # the (empty) required title/body of the song form.
        html = self.client.get(reverse("songs:song_add")).content.decode()
        self.assertEqual(html.count("<form"), 2)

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
        self.assertNotContains(response, 'class="errors"')  # no field errors rendered
        self.assertEqual(Song.objects.count(), 0)


class SongEditViewTests(TestCase):
    def setUp(self):
        self.song = Song.objects.create(
            title="Původní", author="Autor", body="C\nPůvodní text"
        )

    def test_edit_get_prefills_existing_song(self):
        response = self.client.get(reverse("songs:song_edit", args=[self.song.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Upravit píseň")
        self.assertContains(response, 'value="Původní"')      # title pre-filled
        self.assertContains(response, "Původní text")          # body pre-filled + previewed

    def test_edit_save_updates_song_and_redirects_to_song_list(self):
        response = self.client.post(
            reverse("songs:song_edit", args=[self.song.pk]),
            {"action": "save", "title": "Změněná", "author": "Autor", "body": "D\nNový text"},
        )
        self.assertRedirects(response, reverse("songs:song_list"))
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

    def test_spacer_inserted_before_two_column_song_in_right_column(self):
        from songs.views import _layout_with_spacers

        # A short song fills column 1; the long song (clearly > 1 column) would
        # otherwise start in column 2 and straddle the page — a spacer prevents that.
        entries = [self._entry(1, 1), self._entry(2, 30)]
        flow = _layout_with_spacers(entries, self._stylesheet())
        kinds = ["spacer" if item.get("spacer") else item["number"] for item in flow]
        self.assertEqual(kinds, [1, "spacer", 2])

    def test_short_songs_get_no_spacers(self):
        from songs.views import _layout_with_spacers

        entries = [self._entry(i, 2) for i in range(1, 5)]
        flow = _layout_with_spacers(entries, self._stylesheet())
        self.assertFalse(any(item.get("spacer") for item in flow))

    def _pages_of(self, flow, stylesheet, song_id):
        import weasyprint
        from django.template.loader import render_to_string

        from songs import views

        html = render_to_string(
            "songs/songbook_pdf.html", {"entries": flow, "include_toc": False, "pdf": True}
        )
        doc = weasyprint.HTML(string=html).render(stylesheets=[stylesheet])
        pages = set()
        for page_index, page in enumerate(doc.pages):
            for box in views._iter_boxes(page._page_box):
                element = getattr(box, "element", None)
                if getattr(box, "element_tag", None) == "section" and element is not None \
                        and element.get("id") == song_id:
                    pages.add(page_index)
        return pages

    def test_two_column_song_never_splits_across_pages(self):
        # Regression for a two-column song that would start in the right column:
        # after spacer placement it must sit whole on one page, not spill over.
        from songs.views import _layout_with_spacers

        stylesheet = self._stylesheet()
        entries = [self._entry(1, 1), self._entry(2, 30)]  # short, then a 2-column song
        flow = _layout_with_spacers(entries, stylesheet)
        self.assertEqual(len(self._pages_of(flow, stylesheet, "song-2")), 1)

    def test_measurement_reports_actual_column_counts(self):
        from songs.views import _measure_song_columns

        columns = _measure_song_columns([self._entry(1, 1), self._entry(2, 30)], self._stylesheet())
        self.assertEqual(columns[0], 1)          # a one-stanza song is one column
        self.assertGreaterEqual(columns[1], 2)   # a 30-stanza song spans two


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
