"""Parse a song's raw text into structured, aligned stanzas for rendering.

Two input styles are supported and may even be mixed within one song.

**Style A — chords above lyrics** (chords aligned by column over the syllable)::

    D                      G     Emi
    Déšť ti, holka, smáčel vlasy,
      A7                     D
    z tvých očí zbyl prázdný kruh,

Blank lines separate stanzas; a stanza whose first text line starts with ``R:``
(``R1:``, ``Ref:``) is a chorus, other stanzas are verses auto-numbered 1, 2, 3 …

**Style B — section markers on their own line** (lyrics without inline chords, an
optional chord-progression line at the top)::

    Am - F - C - G
    1.
    Na světě je holek spousta,
    ...
    Ref1
    So close your eyes, you can feel my heart,
    ...
    2.
    ...

Here a line that is *only* a marker starts a new stanza: ``1.``/``2.`` give a verse
its number, ``Ref1``/``Ref2``/``R2`` mark a chorus (the label is kept for display).
A leading line of chords separated by ``-``/``|`` is shown as a progression.

The parser is pure Python (no Django import) so it can be unit-tested in isolation.
It returns plain dicts/lists that Django templates can iterate directly.

Output shape::

    {
        "stanzas": [
            {
                "kind": "verse" | "chorus",
                "number": int | None,      # verse number, None otherwise
                "label": str | None,        # chorus label to show (e.g. "Ref1")
                "lines": [
                    # either a lyric line (chords stacked above the text) …
                    {
                        "has_chords": bool,  # reserve a chord row above the text?
                        "segments": [{"chord": str | None, "text": str}, ...],
                    },
                    # … or a dangling chord progression rendered inline:
                    {"progression": [{"chord": str} | {"label": str} | {"text": str}, ...]},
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
# sus, add), extension numbers (7, 9, sus4, add9), a parenthetical alteration
# note (A7(-), C(add9), E7(b5)) and a slash bass (D/F#).
CHORD_TOKEN = re.compile(
    r"^[A-H]"
    r"(#|b|is|es)?"
    r"(maj|min|mi|dim|aug|sus|add|m)?"
    r"\d*"
    r"(sus\d+|add\d+)?"
    r"(\([-+#\w]*\))?"
    r"(/[A-H](#|b)?)?"
    r"$"
)

# Decorations allowed alongside chords on a chord-progression line, e.g.
# "Intro: G Emi C", "|: Am - Am/G - F :|", "Em, D, G 4x".
CHORD_SEPARATORS = {"-", "|", ","}          # standalone separators
REPEAT_MARKS = {"|:", ":|", "[:", ":]", "||"}
REPEAT_COUNT = re.compile(r"^\d+[xX×]$")     # "4x", "2X"
SECTION_LABEL = re.compile(r"^[^\W\d_][\w.]*:$")  # "Intro:", "Mezihra:", "Sólo:"

# Inline chorus marker at the start of a text line: "R: ...", "R1: ...", "Ref: ...".
REFRAIN = re.compile(r"^\s*(R\d*|Ref\.?|Refrén)\s*:", re.IGNORECASE)

# Inline verse number at the start of a text line, e.g. "1. Dneska ...".
LEADING_NUMBER = re.compile(r"^\s*\d+[.)]\s")

# A line that is *only* a verse number: "1", "1.", "2)".
STANDALONE_VERSE = re.compile(r"^\s*(\d+)[.)]?\s*$")

# A line that is *only* a chorus marker: "R", "R2", "Ref", "Ref1", "R:", "Refrén".
STANDALONE_CHORUS = re.compile(r"^\s*(?:R|Ref|Refrén)\s*\d*\s*[:.]?\s*$", re.IGNORECASE)


def _progression_tokens(line):
    """Tokenise *line* into render tokens if it is a chord line, else return None.

    Every whitespace-separated token must be a chord or an allowed decoration
    (separator, bar/repeat mark, repeat count, or a section label such as
    ``Intro:``), and at least one real chord must be present. Returns a list of
    ``{"chord": str}`` / ``{"label": str}`` / ``{"text": str}`` tokens for
    rendering; a trailing comma on a chord (``Em,``) is dropped.
    """
    raw_tokens = line.split()
    if not raw_tokens:
        return None
    tokens, has_chord = [], False
    for raw in raw_tokens:
        if raw in REPEAT_MARKS or raw in CHORD_SEPARATORS:
            tokens.append({"text": raw})
            continue
        if REPEAT_COUNT.match(raw):
            tokens.append({"text": raw})
            continue
        core = raw.rstrip(",")
        if core and CHORD_TOKEN.match(core):
            tokens.append({"chord": core})
            has_chord = True
            continue
        if SECTION_LABEL.match(raw):
            tokens.append({"label": raw})
            continue
        return None  # a real (non-chord) word — this is a lyric line
    return tokens if has_chord else None


def is_chord_line(line):
    """True if *line* is a chord line: only chords and allowed decorations, with
    at least one real chord (so a bare separator line or lyric is not mistaken
    for chords)."""
    return _progression_tokens(line) is not None


def _first_text_line(block):
    """The first non-chord line in a block (the line carrying lyrics/markers)."""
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
    # Flush the line left: strip the leading whitespace the source used only to
    # align chords over syllables in a monospace editor (we now align them by
    # column, so it is just noise that makes lines start at ragged positions)
    # plus any trailing padding. Interior segment spacing is left untouched.
    if segments:
        segments[0]["text"] = segments[0]["text"].lstrip()
        segments[-1]["text"] = segments[-1]["text"].rstrip()
        # If stripping emptied the leading chord-less segment, drop it so it
        # adds no width and the first chord sits exactly over its syllable.
        if len(segments) > 1 and segments[0]["chord"] is None and not segments[0]["text"]:
            segments = segments[1:]
    return {
        "has_chords": any(seg["chord"] for seg in segments),
        "segments": segments,
    }


def _progression(line):
    """A dangling chord line rendered inline: chords, section labels, separators
    and repeat marks on one row (an intro/interlude/progression), not stacked
    above a lyric."""
    return {"progression": _progression_tokens(line)}


def _pair_lines(block):
    """Turn a block's raw lines into a list of rendered-line dicts.

    A chord line immediately followed by a lyric line is aligned into one output
    line. A lyric line with no chords above it becomes a single chord-less segment.
    A dangling chord line (no lyric below) renders as an inline progression.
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
                lines.append(_progression(line))
                i += 1
        else:
            lines.append(_line([{"chord": None, "text": line}]))
            i += 1
    return lines


def _split_blocks(body):
    """Split the body into (marker, lines) blocks.

    A block ends at a blank line or at the start of the next standalone marker.
    ``marker`` is ``None``, ``("verse", n)`` or ``("chorus", label)``.
    """
    blocks = []
    marker = None
    current = []

    def flush():
        nonlocal marker, current
        if current or marker is not None:
            blocks.append((marker, current))
        marker, current = None, []

    for line in body.split("\n"):
        if line.strip() == "":
            flush()
            continue
        verse_match = STANDALONE_VERSE.match(line)
        if verse_match:
            flush()
            marker = ("verse", int(verse_match.group(1)))
            continue
        if STANDALONE_CHORUS.match(line):
            flush()
            marker = ("chorus", line.strip())
            continue
        current.append(line)
    flush()

    # Keep every non-empty block, plus a bare chorus marker: a lone "R:" that
    # references the refrain carries no lines of its own but must still show.
    return [(m, lines) for (m, lines) in blocks if lines or (m and m[0] == "chorus")]


def parse_song(body):
    """Parse a raw song ``body`` into the structured stanza representation."""
    body = body.replace("\r\n", "\n").replace("\r", "\n").expandtabs()

    stanzas = []
    verse_no = 0
    for marker, block in _split_blocks(body):
        pieces = _pair_lines(block)

        if marker and marker[0] == "chorus":
            stanzas.append(
                {"kind": "chorus", "number": None, "label": marker[1], "lines": pieces}
            )
            continue
        if marker and marker[0] == "verse":
            verse_no = marker[1]
            stanzas.append(
                {"kind": "verse", "number": verse_no, "label": None, "lines": pieces}
            )
            continue

        # No standalone marker: fall back to inline detection on the first text line.
        head = _first_text_line(block)
        has_lyrics = any(not is_chord_line(line) for line in block)
        if REFRAIN.match(head):
            stanzas.append({"kind": "chorus", "number": None, "label": None, "lines": pieces})
        elif LEADING_NUMBER.match(head):
            # Verse already numbered in the source text -> render verbatim.
            stanzas.append({"kind": "verse", "number": None, "label": None, "lines": pieces})
        elif not has_lyrics:
            # Chords-only block (e.g. a progression line): show it, don't number it.
            stanzas.append({"kind": "verse", "number": None, "label": None, "lines": pieces})
        else:
            verse_no += 1
            stanzas.append({"kind": "verse", "number": verse_no, "label": None, "lines": pieces})

    return {"stanzas": stanzas}
