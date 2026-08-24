"""Production settings.

Everything sensitive is required rather than defaulted: an unset secret key or an
empty ALLOWED_HOSTS stops the process at startup instead of quietly serving the
site with a guessable key. ``django.core.exceptions.ImproperlyConfigured`` from
``env()`` is exactly the right failure — loud, immediate, and before the first
request.
"""

from .base import *  # noqa: F403
from .base import env, env_list, secret

DEBUG = False

# Required — both raise at import time when missing, before the first request.
SECRET_KEY = secret("DJANGO_SECRET_KEY")
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS")
if not ALLOWED_HOSTS:
    raise RuntimeError("DJANGO_ALLOWED_HOSTS must list the hostnames this site serves.")

CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

# --- HTTPS -----------------------------------------------------------------
# Behind a reverse proxy Django only learns the original scheme from a header;
# without this it would see plain HTTP and redirect forever.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=True)

# Start HSTS low (an hour) while you confirm certificates renew cleanly, then
# raise it — browsers honour the longest value they have seen, so a mistake here
# is not quickly undone.
SECURE_HSTS_SECONDS = env.int("DJANGO_SECURE_HSTS_SECONDS", default=3600)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool("DJANGO_HSTS_INCLUDE_SUBDOMAINS", default=True)
SECURE_HSTS_PRELOAD = env.bool("DJANGO_HSTS_PRELOAD", default=False)

# --- Cookies and headers ---------------------------------------------------
# Secure by default, and only one situation justifies turning these off: reaching
# the site by the server's IP address over plain HTTP, before a domain and a
# certificate exist (docker-compose.http.yml does exactly this). A secure cookie
# is never sent back over HTTP, so leaving them on in that case breaks login and
# CSRF with no error at all — the form just bounces back, and nothing says why.
SESSION_COOKIE_SECURE = env.bool("DJANGO_SESSION_COOKIE_SECURE", default=True)
CSRF_COOKIE_SECURE = env.bool("DJANGO_CSRF_COOKIE_SECURE", default=True)
SESSION_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

# --- Static files ----------------------------------------------------------
# Hashed filenames let static assets be cached forever without going stale.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
    },
}

# --- Logging ---------------------------------------------------------------
# With DEBUG off Django e-mails admins about 500s only if this is configured; at
# minimum keep errors on stderr so the service manager captures them.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
    },
    "root": {"handlers": ["console"], "level": env("DJANGO_LOG_LEVEL", default="INFO")},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
        # WeasyPrint narrates every stylesheet and box it processes at INFO, so
        # at the root level above one PDF export would bury a day of real logs.
        "weasyprint": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "fontTools": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}
