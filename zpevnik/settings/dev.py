"""Local development settings — never use these to serve the songbook publicly."""

import warnings

from django.core.management.utils import get_random_secret_key

from .base import *  # noqa: F403
from .base import env, env_list, secret

DEBUG = env.bool("DJANGO_DEBUG", default=True)

ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]", *env_list("DJANGO_ALLOWED_HOSTS")]

# A missing key is not fatal here: a fresh clone should be able to run the tests
# and the dev server before anyone has written a .env. The generated key lasts
# only as long as the process, so sessions drop on every restart — set
# DJANGO_SECRET_KEY in .env to make logins survive a reload.
SECRET_KEY = secret("DJANGO_SECRET_KEY", default="")
if not SECRET_KEY:
    SECRET_KEY = get_random_secret_key()
    warnings.warn(
        "DJANGO_SECRET_KEY is not set — using a throwaway key that changes on "
        "every restart, so you will be logged out each time. Copy .env.example "
        "to .env and put a generated key in it.",
        RuntimeWarning,
        stacklevel=2,
    )
