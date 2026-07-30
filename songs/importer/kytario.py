"""Import songs from kytario.com.

kytario is a React app: each line renders as ``.line-chords`` (the chord
``<span>``s) plus ``.line-content`` (the lyric, with ``chord-placer`` markers
showing where each chord belongs), grouped into labelled stanzas. We rebuild the
same "chords above lyrics" text from those, and read the title/author from the
schema.org JSON-LD embedded in the page.
"""

import json
import re
from html import unescape

from .base import SongImportError, SongSource


class KytarioSource(SongSource):
    hosts = frozenset({"kytario.com", "www.kytario.com"})

    # DOM hooks (Tailwind class fragments) that mark the pieces of a song. They are
    # the one brittle part of this source, so they are kept together and named.
    _LABEL_RE = re.compile(r'<div class="w-\[2\.4em\][^"]*">(.*?)</div>', re.S)
    _LINE_RE = re.compile(
        r'<div class="line-chords[^"]*">(.*?)</div>\s*'
        r'<div class="line-content[^"]*">(.*?)</div>',
        re.S,
    )
    _CHORD_SPAN_RE = re.compile(r"<span[^>]*>(.*?)</span>", re.S)
    _PLACER_RE = re.compile(r'<span class="chord-placer[^"]*"></span>')

    def parse(self, html, url=""):
        title, author = self._title_author(html)
        body = self.tidy_body(self._body(html))
        if not body:
            raise SongImportError("Na stránce se nepodařilo najít text písně.")
        return {"title": title, "author": author, "body": body}

    def _body(self, html):
        """Assemble the whole song body from the page's stanzas (blank-separated)."""
        return "\n\n".join(self._stanza_text(stanza) for stanza in self._stanzas(html))

    def _stanzas(self, html):
        """Group the page's lines into stanzas, in document order.

        Labels and lines are interleaved in the HTML; a label opens a stanza and
        the lines that follow (until the next label) belong to it.
        """
        events = sorted(
            [(m.start(), "label", self.strip_tags(m.group(1)).strip())
             for m in self._LABEL_RE.finditer(html)]
            + [(m.start(), "line", self._line(m.group(1), m.group(2)))
               for m in self._LINE_RE.finditer(html)]
        )
        stanzas = []
        for _, kind, value in events:
            if kind == "label":
                stanzas.append({"label": value, "lines": []})
            else:
                if not stanzas:  # a line before any label — start an unlabelled stanza
                    stanzas.append({"label": "", "lines": []})
                stanzas[-1]["lines"].append(value)
        return stanzas

    @staticmethod
    def _stanza_text(stanza):
        """Render one stanza as its label (if any) followed by its chord/lyric lines."""
        out = [stanza["label"]] if stanza["label"] else []
        for chord_line, lyric in stanza["lines"]:
            if chord_line:
                out.append(chord_line)
            out.append(lyric)
        return "\n".join(out)

    def _line(self, chords_html, content_html):
        """Rebuild one "chords above lyrics" line from a chord + content HTML pair.

        Returns ``(chord_line, lyric_line)`` — ``chord_line`` is empty when the
        line has no chords. Each chord is placed above the lyric fragment that
        follows its ``chord-placer`` marker, padding the lyric just enough that
        adjacent chords never merge into a single token.
        """
        chords = [c for c in (self.strip_tags(s).strip()
                              for s in self._CHORD_SPAN_RE.findall(chords_html)) if c]
        content = re.sub(r"<!--.*?-->", "", content_html)
        parts = [self.strip_tags(p) for p in self._PLACER_RE.split(content)]
        leading, segments = parts[0], parts[1:]
        if not chords:
            return "", (leading + "".join(segments)).rstrip()

        lyric, chord_line = leading, ""
        for i in range(max(len(chords), len(segments))):
            chord = chords[i] if i < len(chords) else ""
            text = segments[i] if i < len(segments) else ""
            if chord:
                chord_line = chord_line.ljust(len(lyric)) + chord
            lyric += text
            if chord and len(chord) + 1 > len(text):
                lyric += " " * (len(chord) + 1 - len(text))
        return chord_line.rstrip(), lyric.rstrip()

    def _title_author(self, html):
        """Title and author from the schema.org JSON-LD (``<title>`` as fallback)."""
        match = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        if match:
            try:
                data = json.loads(match.group(1))
                graph = data.get("@graph", [data]) if isinstance(data, dict) else data
                node = graph[0] if isinstance(graph, list) and graph else {}
                title = (node.get("name") or "").strip()
                composer = node.get("composer") or node.get("byArtist") or {}
                if isinstance(composer, list):
                    composer = composer[0] if composer else {}
                author = (composer.get("name") or "").strip() if isinstance(composer, dict) else ""
                if title:
                    return title, author
            except (ValueError, TypeError, KeyError, IndexError):
                pass
        # Fallback: <title> is "Song - Artist, chords and lyrics | Kytario".
        match = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
        heading = re.split(r",\s*chords|\s*\|\s*Kytario", unescape(match.group(1)))[0].strip() if match else ""
        title, _, author = heading.partition(" - ")
        return title.strip(), author.strip()
