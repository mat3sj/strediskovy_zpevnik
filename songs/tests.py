from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .models import Song
from .parser import align, is_chord_line, parse_song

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


class ViewTests(TestCase):
    def setUp(self):
        self.song = Song.objects.create(title="Déšť", author="Wabi Ryvola", body=SAMPLE)

    def test_song_list_renders(self):
        response = self.client.get(reverse("songs:song_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Déšť")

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
