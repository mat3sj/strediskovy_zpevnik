"""Tests for the settings layer — the part that keeps secrets out of the repo.

These import the settings modules directly with a patched environment rather than
going through ``django.conf``, because the point is what each module does at
import time: refuse to start, fall back safely, or read a value literally.
"""

import importlib
import os
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path
from unittest import mock, skipUnless

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

BASE_DIR = Path(__file__).resolve().parent.parent

# The env vars every settings module consults. They are cleared before each
# reload so a developer's own shell cannot make a test pass or fail.
_MANAGED = (
    "DJANGO_ENV",
    "DJANGO_SECRET_KEY",
    "DJANGO_DEBUG",
    "DJANGO_ALLOWED_HOSTS",
    "DJANGO_CSRF_TRUSTED_ORIGINS",
    "DJANGO_SESSION_COOKIE_SECURE",
    "DJANGO_CSRF_COOKIE_SECURE",
    "DATABASE_URL",
    "SITE_NAME",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
)


@contextmanager
def _environment(**environment):
    """Run a block with exactly *environment* for the managed variables.

    ``read_env`` is stubbed out for the duration: it would otherwise load the
    developer's real ``.env`` into ``os.environ`` and quietly supply the very
    secret a test is checking the absence of.

    Assertions must sit *inside* this block. ``secret()`` and ``env_list()`` read
    the environment when called, not when their module is imported, so a check
    made after the block would see the developer's real environment restored.
    """
    kept = {k: v for k, v in os.environ.items() if k not in _MANAGED}
    with (
        mock.patch.dict(os.environ, {**kept, **environment}, clear=True),
        mock.patch("environ.Env.read_env"),
    ):
        yield


def _load(module_name):
    """Re-execute a settings module against the environment in force right now."""
    return importlib.reload(importlib.import_module(module_name))


def _reload(module_name, **environment):
    """Import a settings module under *environment* and return it.

    Only safe for assertions on values a module fixes at import time (``DEBUG``,
    ``SECRET_KEY``, …). For anything evaluated later, use ``_environment``.
    """
    with _environment(**environment):
        return _load(module_name)


class SecretReadingTests(SimpleTestCase):
    def test_missing_required_secret_raises_with_a_useful_message(self):
        with _environment():
            base = _load("zpevnik.settings.base")
            with self.assertRaises(ImproperlyConfigured) as caught:
                base.secret("DJANGO_SECRET_KEY")
            self.assertIn(".env.example", str(caught.exception))

    def test_secret_beginning_with_a_dollar_is_read_literally(self):
        # django-environ resolves a leading "$" as a reference to another
        # variable, and get_random_secret_key() can emit one. Regression guard.
        with _environment(DJANGO_SECRET_KEY="$abc(def)-ghi"):
            base = _load("zpevnik.settings.base")
            self.assertEqual(base.secret("DJANGO_SECRET_KEY"), "$abc(def)-ghi")

    def test_blank_secret_counts_as_missing(self):
        with _environment(DJANGO_SECRET_KEY=""):
            base = _load("zpevnik.settings.base")
            self.assertEqual(base.secret("DJANGO_SECRET_KEY", default="fallback"), "fallback")

    def test_a_blank_database_url_falls_back_to_sqlite(self):
        # .env.example ships DATABASE_URL empty; copying it verbatim must not
        # produce an engine-less DATABASES that only breaks on the first query.
        with _environment(DATABASE_URL=""):
            base = _load("zpevnik.settings.base")
            self.assertIn("sqlite", base.DATABASES["default"]["ENGINE"])

    def test_list_values_are_stripped_and_compacted(self):
        with _environment(DJANGO_ALLOWED_HOSTS="a.cz, b.cz ,, c.cz"):
            base = _load("zpevnik.settings.base")
            self.assertEqual(base.env_list("DJANGO_ALLOWED_HOSTS"), ["a.cz", "b.cz", "c.cz"])

    def test_google_sign_in_takes_both_credentials_or_neither(self):
        for only in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"):
            with self.subTest(only=only), _environment(**{only: "x"}):
                with self.assertRaisesMessage(ImproperlyConfigured, "GOOGLE_CLIENT_SECRET"):
                    _load("zpevnik.settings.base")
        with _environment(GOOGLE_CLIENT_ID="id", GOOGLE_CLIENT_SECRET="$ecret"):
            base = _load("zpevnik.settings.base")
            # The secret is read literally, like the Django key.
            self.assertEqual((base.GOOGLE_CLIENT_ID, base.GOOGLE_CLIENT_SECRET), ("id", "$ecret"))
        with _environment():
            base = _load("zpevnik.settings.base")
            self.assertEqual((base.GOOGLE_CLIENT_ID, base.GOOGLE_CLIENT_SECRET), ("", ""))


class DevSettingsTests(SimpleTestCase):
    def test_dev_runs_without_a_secret_key_but_warns(self):
        with self.assertWarns(RuntimeWarning):
            dev = _reload("zpevnik.settings.dev")
        self.assertTrue(dev.SECRET_KEY)   # a throwaway key was generated
        self.assertTrue(dev.DEBUG)

    def test_dev_prefers_a_configured_key(self):
        dev = _reload("zpevnik.settings.dev", DJANGO_SECRET_KEY="from-the-environment")
        self.assertEqual(dev.SECRET_KEY, "from-the-environment")

    def test_localhost_is_always_allowed(self):
        dev = _reload("zpevnik.settings.dev", DJANGO_SECRET_KEY="k")
        self.assertIn("127.0.0.1", dev.ALLOWED_HOSTS)


class ProdSettingsTests(SimpleTestCase):
    def test_prod_refuses_to_import_without_a_secret_key(self):
        with self.assertRaises(ImproperlyConfigured):
            _reload("zpevnik.settings.prod", DJANGO_ALLOWED_HOSTS="zpevnik.example.cz")

    def test_prod_refuses_to_import_without_allowed_hosts(self):
        with self.assertRaises(RuntimeError):
            _reload("zpevnik.settings.prod", DJANGO_SECRET_KEY="k")

    def test_prod_is_locked_down(self):
        prod = _reload(
            "zpevnik.settings.prod",
            DJANGO_SECRET_KEY="k",
            DJANGO_ALLOWED_HOSTS="zpevnik.example.cz",
        )
        self.assertFalse(prod.DEBUG)
        self.assertTrue(prod.SESSION_COOKIE_SECURE)
        self.assertTrue(prod.CSRF_COOKIE_SECURE)
        self.assertTrue(prod.SECURE_SSL_REDIRECT)
        self.assertGreater(prod.SECURE_HSTS_SECONDS, 0)
        self.assertEqual(prod.X_FRAME_OPTIONS, "DENY")

    def test_secure_cookies_can_be_relaxed_for_the_plain_http_stack(self):
        # docker-compose.http.yml serves the site by IP before a certificate
        # exists, where a Secure cookie is never sent back and login silently
        # fails. test_prod_is_locked_down above is the other half of this: the
        # default stays Secure, so relaxing it has to be asked for.
        prod = _reload(
            "zpevnik.settings.prod",
            DJANGO_SECRET_KEY="k",
            DJANGO_ALLOWED_HOSTS="203.0.113.4",
            DJANGO_SESSION_COOKIE_SECURE="False",
            DJANGO_CSRF_COOKIE_SECURE="False",
        )
        self.assertFalse(prod.SESSION_COOKIE_SECURE)
        self.assertFalse(prod.CSRF_COOKIE_SECURE)
        # Still not negotiable, whatever the transport.
        self.assertTrue(prod.SESSION_COOKIE_HTTPONLY)
        self.assertFalse(prod.DEBUG)

    def test_weasyprint_logging_is_not_left_at_info(self):
        # One PDF export at INFO would bury a day of real log lines.
        prod = _reload(
            "zpevnik.settings.prod",
            DJANGO_SECRET_KEY="k",
            DJANGO_ALLOWED_HOSTS="zpevnik.example.cz",
        )
        self.assertEqual(prod.LOGGING["loggers"]["weasyprint"]["level"], "WARNING")


class EnvironmentSelectionTests(SimpleTestCase):
    def test_unknown_environment_is_rejected(self):
        try:
            with self.assertRaises(ImproperlyConfigured):
                _reload("zpevnik.settings", DJANGO_ENV="staging")
        finally:
            # Leave the package importable for anything that reloads it later.
            _reload("zpevnik.settings", DJANGO_ENV="dev", DJANGO_SECRET_KEY="k")

    def test_dev_is_the_default(self):
        settings_pkg = _reload("zpevnik.settings", DJANGO_SECRET_KEY="k")
        self.assertEqual(settings_pkg.DJANGO_ENV, "dev")
        self.assertTrue(settings_pkg.DEBUG)


def _is_a_git_checkout():
    """Whether there is a working tree here to make assertions about.

    Inside the container image there is not: .dockerignore drops .git precisely
    so that no history — and no key once committed to it — is shipped, and the
    image carries no git binary either. The class below asks questions only a
    checkout can answer, so in the image it is moot rather than failing.
    """
    return (BASE_DIR / ".git").is_dir() and shutil.which("git") is not None


@skipUnless(_is_a_git_checkout(), "not a git checkout (e.g. inside the container image)")
class NoSecretsInTheRepoTests(SimpleTestCase):
    """The whole point: a public clone must not carry a usable secret."""

    def _tracked_files(self):
        result = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=BASE_DIR, capture_output=True, text=True, check=True,
        )
        return [BASE_DIR / name for name in result.stdout.split("\0") if name]

    def _is_ignored(self, name):
        return subprocess.run(
            ["git", "check-ignore", "-q", name], cwd=BASE_DIR
        ).returncode == 0

    def test_dotenv_is_ignored_and_never_tracked(self):
        self.assertNotIn(".env", {path.name for path in self._tracked_files()})
        self.assertTrue(self._is_ignored(".env"), ".env must be git-ignored")

    def test_the_example_template_is_committable(self):
        # The negation in .gitignore has to survive the broad `.env.*` rule,
        # otherwise a fresh clone has no idea what to configure.
        self.assertTrue((BASE_DIR / ".env.example").is_file())
        self.assertFalse(self._is_ignored(".env.example"))

    def test_no_tracked_file_assigns_a_secret_key(self):
        offenders = []
        for path in self._tracked_files():
            if path.suffix not in (".py", ".cfg", ".toml", ".ini", ".yml", ".yaml"):
                continue
            if path.name == "tests.py":  # this file names the variable on purpose
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped.startswith("SECRET_KEY") or "=" not in stripped:
                    continue
                assigned = stripped.split("=", 1)[1]
                # What must never be committed is a *literal* key, so the quote is
                # the tell. An assignment with no string in it at all — dev.py's
                # get_random_secret_key() — commits nothing; one that quotes a
                # variable *name* to look it up is likewise reading, not storing.
                if '"' not in assigned and "'" not in assigned:
                    continue
                if "secret(" not in stripped and "env" not in stripped:
                    offenders.append(f"{path.relative_to(BASE_DIR)}: {stripped}")
        self.assertEqual(offenders, [], "a secret key is hard-coded in a tracked file")

    def test_the_example_env_ships_no_values_for_secrets(self):
        text = (BASE_DIR / ".env.example").read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith(("DJANGO_SECRET_KEY", "DATABASE_URL", "GOOGLE_CLIENT_SECRET")):
                self.assertRegex(line, r"=\s*$", f"{line!r} must be left blank")
