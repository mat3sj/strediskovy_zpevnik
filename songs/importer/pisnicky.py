"""Import songs from pisnicky-akordy.cz.

The whole song sits in ``<div id="songtext"><pre>``: each chord line is an
``<el class="aline">`` of ``<span class="akord">`` tokens positioned by whitespace,
right above its lyric line. Stripping the tags therefore already yields the
"chords above lyrics" text the parser reads. Title and author come from the page's
``og:title`` meta tag (``"Author - Title - akordy a text písně"``).
"""

import re
from html import unescape

from .base import SongImportError, SongSource


class PisnickyAkordySource(SongSource):
    hosts = frozenset({"pisnicky-akordy.cz", "www.pisnicky-akordy.cz"})

    _SITE_NAME = "Písničky Akordy"
    # Trailing boilerplate on the site's <title>/og:title, stripped to get the name.
    _TITLE_SUFFIXES = (
        " - akordy a text písně",
        " – akordy a text písně",
        " - akordy",
        " | Písničky Akordy",
    )

    def parse(self, html, url=""):
        title, author = self._title_author(html)
        return {"title": title, "author": author, "body": self._body(html)}

    def _title_author(self, html):
        heading = self._meta_content(html, "title")
        if not heading:
            match = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
            heading = unescape(match.group(1)).strip() if match else ""
        author, title = self._split_heading(heading)
        if not title:  # fall back to the song's <h1> if the heading was unusable
            title = self._song_h1(html)
        return title, author

    def _body(self, html):
        match = re.search(
            r'id=["\']songtext["\'][^>]*>\s*(<pre\b[^>]*>.*?</pre>)', html, re.S | re.I
        )
        if not match:
            raise SongImportError("Na stránce se nepodařilo najít text písně.")
        fragment = re.sub(r"<br\s*/?>", "\n", match.group(1), flags=re.I)
        body = self.tidy_body(self.strip_tags(fragment))
        if not body:
            raise SongImportError("Text písně je prázdný.")
        return body

    @staticmethod
    def _meta_content(html, prop):
        """The ``content`` of ``<meta property="og:{prop}">`` (any attribute order)."""
        for tag in re.findall(r"<meta\b[^>]*>", html, re.I):
            if re.search(r'property\s*=\s*["\']og:%s["\']' % re.escape(prop), tag, re.I):
                content = re.search(r"""content\s*=\s*("([^"]*)"|'([^']*)')""", tag, re.I)
                if content:
                    return unescape(content.group(2) or content.group(3) or "").strip()
        return ""

    def _split_heading(self, heading):
        """Split ``"Author - Title - akordy…"`` into ``(author, title)``."""
        for suffix in self._TITLE_SUFFIXES:
            if heading.endswith(suffix):
                heading = heading[: -len(suffix)]
                break
        for dash in (" - ", " – "):
            author, sep, title = heading.partition(dash)
            if sep:
                return author.strip(), title.strip()
        return "", heading.strip()

    def _song_h1(self, html):
        """The song-title ``<h1>`` (the site logo also uses one, so skip its name)."""
        for raw in re.findall(r"<h1[^>]*>(.*?)</h1>", html, re.S | re.I):
            text = self.strip_tags(raw).strip()
            if text and text != self._SITE_NAME:
                return text
        return ""
