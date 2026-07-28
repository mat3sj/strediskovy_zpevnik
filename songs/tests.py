import io
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .models import Song, title_sort_key
from .parser import align, is_chord_line, parse_song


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
        self.assertTrue(progression["lines"][0]["has_chords"])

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
