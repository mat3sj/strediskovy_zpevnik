"""Settings shared by every environment.

Nothing secret lives in this file, or in any file the repository tracks. Anything
that must not appear in a public repo — the secret key, the database URL, the
allowed hostnames — is read from the environment, with a git-ignored ``.env`` at
the project root as the convenient way to set it locally. ``.env.example`` lists
the variables with placeholder values and *is* tracked, so a fresh clone can see
what needs filling in without ever seeing a real value.

Pick the environment with ``DJANGO_ENV=dev`` (the default) or ``DJANGO_ENV=prod``;
see ``zpevnik/settings/__init__.py``.
"""

from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

# zpevnik/settings/base.py -> zpevnik/settings -> zpevnik -> the project root.
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, []),
    DJANGO_CSRF_TRUSTED_ORIGINS=(list, []),
    SONG_IMAGE_MAX_EDGE=(int, 2000),
    SONG_IMAGE_QUALITY=(int, 82),
    SONG_IMAGE_MAX_UPLOAD_MB=(int, 25),
)

# Read .env if it exists. It never has to: every value can equally come from real
# environment variables, which is what a container or systemd unit would use.
# Real environment variables win — read_env only fills in what is not already set.
_dotenv = BASE_DIR / ".env"
if _dotenv.is_file():
    env.read_env(_dotenv)

_UNSET = object()


def secret(name, default=_UNSET):
    """Read an opaque secret from the environment, taken literally.

    Deliberately not ``env(name)``: django-environ resolves any value beginning
    with ``$`` as a reference to *another* variable. Django's own
    ``get_random_secret_key()`` draws from an alphabet that includes ``$``, so
    about one key in fifty starts with one and would be silently looked up as a
    variable name — failing with an error naming the key itself, which is both
    baffling and a way to leak the key into a traceback. A secret is opaque
    bytes; nothing in it should ever be interpolated.
    """
    value = env.ENVIRON.get(name) or ""
    if not value:
        if default is _UNSET:
            raise ImproperlyConfigured(
                f"{name} is not set. Copy .env.example to .env and fill it in, or "
                f"export {name} in the environment."
            )
        return default
    return value


def env_list(name):
    """A comma-separated variable as a clean list.

    ``env(name)`` splits on commas but keeps the surrounding spaces, so a
    perfectly natural ``DJANGO_ALLOWED_HOSTS=a.cz, b.cz`` yields ``" b.cz"`` — a
    host that silently matches nothing and answers every request to it with a
    400. Strip the entries and drop the empties.
    """
    return [item.strip() for item in env(name) if item.strip()]


# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "songs",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "zpevnik.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "songs.context_processors.site",
            ],
        },
    },
]

WSGI_APPLICATION = "zpevnik.wsgi.application"


# Database
# DATABASE_URL keeps the credentials of a real database out of the repo; the
# default is the local SQLite file, which has none.
# https://docs.djangoproject.com/en/6.0/ref/settings/#databases
#
# Blank counts as unset. .env.example ships `DATABASE_URL=` empty on purpose, and
# `env.db_url` would take that empty string as a real answer: it parses to an
# engine-less config that passes `manage.py check` and only fails on the first
# query, with a message that says nothing about .env.

DATABASES = {
    "default": env.db_url_config(
        env("DATABASE_URL", default="") or f"sqlite:///{BASE_DIR / 'db.sqlite3'}"
    )
}

# SQLite is a perfectly good fit for a songbook — a handful of writers, no
# reporting queries — but out of the box it serializes badly behind a multi-worker
# server, where saving a song while someone renders a PDF raises "database is
# locked". These three settings are what make it behave:
#
#   WAL          readers no longer block the writer, and vice versa. Without it a
#                single long transaction stalls every other worker.
#   IMMEDIATE    take the write lock when the transaction opens rather than at the
#                first write. Django's default upgrades a read to a write halfway
#                through, which SQLite can only resolve by failing one side.
#   timeout      wait for a busy lock instead of giving up instantly.
#
# synchronous=NORMAL is the usual companion to WAL: an fsync per checkpoint
# instead of per commit. A power cut can lose the last commits, never the file.
if DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3":
    DATABASES["default"].setdefault("OPTIONS", {}).update(
        {
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
            "transaction_mode": "IMMEDIATE",
            "timeout": 15,
        }
    )


# Authentication
# Sign-in is by e-mail address, not username: EmailBackend looks the user up by a
# case-insensitive e-mail and falls back to the stock ModelBackend so existing
# username logins (and `createsuperuser`) keep working.

AUTHENTICATION_BACKENDS = [
    "accounts.backends.EmailBackend",
    "django.contrib.auth.backends.ModelBackend",
]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "songs:song_list"
LOGOUT_REDIRECT_URL = "songs:song_list"

# Sign in with Google (accounts/google.py). With both empty the button is simply
# not shown; with only one set the configuration is half done, which is refused
# here rather than discovered as an error page halfway through a sign-in.
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", default="").strip()
GOOGLE_CLIENT_SECRET = secret("GOOGLE_CLIENT_SECRET", default="")
if bool(GOOGLE_CLIENT_ID) != bool(GOOGLE_CLIENT_SECRET):
    raise ImproperlyConfigured(
        "Set both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET for Google sign-in, or neither."
    )


# Password validation
# https://docs.djangoproject.com/en/6.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.0/topics/i18n/

LANGUAGE_CODE = "cs"

TIME_ZONE = "Europe/Prague"

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.0/howto/static-files/

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Uploaded song images.
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Uploaded images are re-encoded before they are stored (see songs/imaging.py),
# so the accepted upload can be generous while what lands on disk stays small.
SONG_IMAGE_MAX_UPLOAD_BYTES = env("SONG_IMAGE_MAX_UPLOAD_MB") * 1024 * 1024
SONG_IMAGE_MAX_EDGE = env("SONG_IMAGE_MAX_EDGE")  # px — ~300 dpi across a column
SONG_IMAGE_QUALITY = env("SONG_IMAGE_QUALITY")

# Default primary key field type
# https://docs.djangoproject.com/en/6.0/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Public name of the songbook, shown in the header and page titles.
SITE_NAME = env("SITE_NAME", default="Matesův zpěvník")
