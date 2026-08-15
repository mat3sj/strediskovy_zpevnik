"""Choose the settings module for this environment.

``DJANGO_SETTINGS_MODULE`` stays ``zpevnik.settings`` everywhere — manage.py,
wsgi.py, asgi.py, the test runner — and the actual environment is selected by
``DJANGO_ENV`` instead. That way there is one knob to set on a server, and no
deployment can accidentally pick up development defaults because someone forgot
to change a settings path.

    DJANGO_ENV=dev    (default)  zpevnik/settings/dev.py
    DJANGO_ENV=prod              zpevnik/settings/prod.py
"""

import os

from django.core.exceptions import ImproperlyConfigured

DJANGO_ENV = os.environ.get("DJANGO_ENV", "dev").strip().lower()

if DJANGO_ENV in ("prod", "production"):
    from .prod import *  # noqa: F401,F403
elif DJANGO_ENV in ("dev", "development", "local", ""):
    from .dev import *  # noqa: F401,F403
else:
    raise ImproperlyConfigured(
        f"DJANGO_ENV={DJANGO_ENV!r} is not a known environment. Use 'dev' or 'prod'."
    )
