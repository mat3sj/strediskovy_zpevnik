"""Parse the two-line "chords above lyrics" song format into aligned segments.

The input format (as pasted into a song's ``body``) alternates a *chord line* with
the *lyric line* beneath it, where each chord is placed at the character column
above the syllable it belongs to::

    D                      G     Emi
    Déšť ti, holka, smáčel vlasy,
      A7                     D
    z tvých očí zbyl prázdný kruh,

Blank lines separate stanzas. A stanza whose first text line starts with a refrain
marker (``R:``, ``R1:``, ``Ref:``) is treated as a chorus; other stanzas are verses
and get auto-numbered 1, 2, 3 …

The parser is pure Python (no Django import) so it can be unit-tested in isolation.
It returns plain dicts/lists that Django templates can iterate directly.

Output shape::

    {
        "stanzas": [
            {
                "kind": "verse" | "chorus",
                "number": int | None,          # verse number, None for choruses
                "lines": [
                    {                            # one rendered line
                        "has_chords": bool,      # reserve a chord row above the text?
                        "segments": [{"chord": str | None, "text": str}, ...],
                    },
                    ...
                ],
            },
            ...
        ]
    }
"""

import re

# A single chord token. Czech notation: ``H`` == B, ``mi`` == minor (Emi, Ami).
# Also accepts sharps/flats (C#, Bb, Cis, Es), qualities (m, maj, min, dim, aug,
# sus, add), extension numbers (7, 9, sus4, add9) and a slash bass (D/F#).
CHORD_TOKEN = re.compile(
    r"^[A-H]"
    r"(#|b|is|es)?"
    r"(maj|min|mi|dim|aug|sus|add|m)?"
    r"\d*"
    r"(sus\d+|add\d+)?"
    r"(/[A-H](#|b)?)?"
    r"$"
)

# Refrain / chorus marker at the start of the first text line: R:, R1:, Ref:, Ref.:
REFRAIN = re.compile(r"^\s*(R\d*|Ref\.?|Refrén)\s*:", re.IGNORECASE)

# A verse whose first text line already carries its own number, e.g. "1." or "2)".
LEADING_NUMBER = re.compile(r"^\s*\d+[.)]\s")


def is_chord_line(line):
    """True if *line* is non-empty and every whitespace-separated token is a chord."""
    tokens = line.split()
    if not tokens:
        return False
    return all(CHORD_TOKEN.match(token) for token in tokens)


def _first_text_line(block):
    """The first non-chord line in a stanza (the line carrying lyrics/markers)."""
    for line in block:
        if not is_chord_line(line):
            return line
    return block[0]


def align(chord_line, lyric_line):
    """Split *lyric_line* into ``{chord, text}`` segments by the columns of *chord_line*.

    Each chord token starts a new segment at its column in the chord line; the text
    before the first chord becomes a leading chord-less segment. A chord positioned
    past the end of the lyric yields a trailing chord-only segment (empty text).
    """
    positions = [(m.start(), m.group()) for m in re.finditer(r"\S+", chord_line)]
    if not positions:
        return [{"chord": None, "text": lyric_line}]

    segments = []
    first_col = positions[0][0]
    if first_col > 0:
        segments.append({"chord": None, "text": lyric_line[:first_col]})

    for i, (col, chord) in enumerate(positions):
        end = positions[i + 1][0] if i + 1 < len(positions) else None
        segments.append({"chord": chord, "text": lyric_line[col:end]})
    return segments


def _line(segments):
    return {
        "has_chords": any(seg["chord"] for seg in segments),
        "segments": segments,
    }


def _pair_lines(block):
    """Turn a stanza's raw lines into a list of rendered-line dicts.

    A chord line immediately followed by a lyric line is aligned into one output
    line. A lyric line with no chords above it becomes a single chord-less segment.
    A dangling chord line (no lyric below) renders as chords only.
    """
    lines = []
    i, n = 0, len(block)
    while i < n:
        line = block[i]
        if is_chord_line(line):
            if i + 1 < n and not is_chord_line(block[i + 1]):
                lines.append(_line(align(line, block[i + 1])))
                i += 2
            else:
                lines.append(_line(align(line, "")))
                i += 1
        else:
            lines.append(_line([{"chord": None, "text": line}]))
            i += 1
    return lines


def parse_song(body):
    """Parse a raw song ``body`` into the structured stanza representation."""
    body = body.replace("\r\n", "\n").replace("\r", "\n").expandtabs()

    # Group non-blank lines into stanzas separated by blank line(s).
    blocks = []
    current = []
    for line in body.split("\n"):
        if line.strip() == "":
            if current:
                blocks.append(current)
                current = []
        else:
            current.append(line)
    if current:
        blocks.append(current)

    stanzas = []
    verse_no = 0
    for block in blocks:
        head = _first_text_line(block)
        pieces = _pair_lines(block)
        if REFRAIN.match(head):
            stanzas.append({"kind": "chorus", "number": None, "lines": pieces})
        elif LEADING_NUMBER.match(head):
            # Verse already numbered in the source text -> render verbatim.
            stanzas.append({"kind": "verse", "number": None, "lines": pieces})
        else:
            verse_no += 1
            stanzas.append({"kind": "verse", "number": verse_no, "lines": pieces})

    return {"stanzas": stanzas}
