"""Import a song's title, author and chord/lyric text from a supported website.

Each supported site is a :class:`~songs.importer.base.SongSource` subclass in its
own module (:mod:`~songs.importer.pisnicky`, :mod:`~songs.importer.kytario`). This
package ties them together: :func:`fetch_song` downloads a page, picks the source
by hostname, and returns the parsed song. Parsing is pure (HTML in, dict out), so
each source can be unit-tested offline without the network.

Adding a new site is a two-step job: write a ``SongSource`` subclass in a new
module, then list it in :data:`SOURCES`.
"""

import shutil
import subprocess
import urllib.request
from urllib.parse import urlparse

from .base import SongImportError, SongSource
from .kytario import KytarioSource
from .pisnicky import PisnickyAkordySource

__all__ = ["SongImportError", "SongSource", "SOURCES", "ALLOWED_HOSTS", "fetch_song"]

#: Every supported source, tried in turn to find the one that handles a host.
SOURCES = (PisnickyAkordySource(), KytarioSource())

#: Hostnames we will fetch from. The allow-list also stops the server-side fetch
#: from being pointed at an arbitrary host (SSRF).
ALLOWED_HOSTS = frozenset(host for source in SOURCES for host in source.hosts)

# A browser-like UA; a site's anti-bot layer stays quiet for browser-shaped
# requests and can hold the connection open for obviously-automated ones.
_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
_TIMEOUT = 12

# Shown when a site accepts the connection but never answers — it is throttling
# automated downloads from this IP. Retrying immediately only prolongs the block.
_TARPIT_MESSAGE = (
    "Server neodpověděl včas — nejspíš dočasně blokuje automatické stahování "
    "z této adresy. Zkuste to prosím za pár minut znovu, nebo vložte text ručně."
)


def fetch_song(url):
    """Download a supported song page and parse it. Raises SongImportError.

    A timeout means the site is throttling this IP, so we fail fast with advice
    instead of retrying; ``curl`` is tried only for genuine connection errors
    (e.g. a TLS/proxy quirk in Python's client), where it might still connect.
    """
    host = (urlparse(url).hostname or "").lower()
    source = _source_for(host)
    if source is None:
        raise SongImportError(
            "Zatím jsou podporovány jen odkazy z pisnicky-akordy.cz a kytario.com."
        )
    try:
        html = _download_with_urllib(url)
    except Exception as exc:
        if _is_timeout(exc):
            raise SongImportError(_TARPIT_MESSAGE) from exc
        html = _download_with_curl(url)  # raises SongImportError on its own failure
    return source.parse(html, url)


def _source_for(host):
    """The source that handles *host*, or None."""
    return next((source for source in SOURCES if host in source.hosts), None)


def _is_timeout(exc):
    """True if *exc* is (or wraps) a network timeout, as opposed to a real error."""
    return isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)


def _download_with_urllib(url):
    request = urllib.request.Request(
        url, headers={"User-Agent": _USER_AGENT, "Accept": _ACCEPT, "Accept-Language": "cs,en;q=0.8"}
    )
    with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, "replace")


def _download_with_curl(url):
    # Only a last resort for odd TLS/proxy setups where Python's ssl can't connect
    # at all — not for timeouts (a tarpit stalls curl just the same).
    curl = shutil.which("curl")
    if not curl:
        raise SongImportError("Spojení se nezdařilo a curl není k dispozici.")
    try:
        result = subprocess.run(
            [curl, "-sSL", "--max-time", str(_TIMEOUT), "-A", _USER_AGENT,
             "-H", f"Accept: {_ACCEPT}", url],
            capture_output=True,
            timeout=_TIMEOUT + 5,
        )
    except subprocess.TimeoutExpired:
        raise SongImportError(_TARPIT_MESSAGE)
    if result.returncode == 28:  # curl's own timeout code — same tarpit
        raise SongImportError(_TARPIT_MESSAGE)
    if result.returncode != 0 or not result.stdout:
        detail = result.stderr.decode("utf-8", "replace").strip() or f"kód {result.returncode}"
        raise SongImportError(f"Stránku se nepodařilo stáhnout ({detail}).")
    return result.stdout.decode("utf-8", "replace")
