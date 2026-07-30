"""Shared pieces for the song importers: the error type and the source base class.

Each supported website is a :class:`SongSource` subclass living in its own module
(see :mod:`songs.importer.pisnicky`, :mod:`songs.importer.kytario`). The base class
holds the small HTML/text helpers every source needs, so each source file can stay
focused on that site's own markup.
"""

import re
from html import unescape


class SongImportError(Exception):
    """A song page could not be fetched or its text could not be found."""


class SongSource:
    """A website we can import a song from.

    A subclass sets :attr:`hosts` (the hostnames it handles) and implements
    :meth:`parse`, turning fetched HTML into ``{"title", "author", "body"}`` where
    ``body`` is the "chords above lyrics" text that :func:`songs.parser.parse_song`
    understands.
    """

    #: Hostnames this source handles (lower-case, including any ``www.`` variant).
    hosts = frozenset()

    def parse(self, html, url=""):
        """Parse *html* (already downloaded) into ``{title, author, body}``."""
        raise NotImplementedError

    # --- helpers shared by the concrete sources ------------------------------
    @staticmethod
    def strip_tags(fragment):
        """Remove HTML tags from *fragment* and unescape its entities."""
        return unescape(re.sub(r"<[^>]+>", "", fragment))

    @staticmethod
    def tidy_body(text):
        """Normalise a reconstructed body to what the parser expects.

        Converts to unix newlines, trims trailing padding from each line, and
        collapses runs of blank lines to a single stanza separator. Leading
        whitespace is kept — it aligns chords over their syllables.
        """
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        out, blanks = [], 0
        for line in text.split("\n"):
            line = line.rstrip()
            if line:
                blanks = 0
                out.append(line)
            else:
                blanks += 1
                if blanks == 1:
                    out.append("")
        return "\n".join(out).strip("\n")
