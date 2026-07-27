#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys


def _ensure_native_lib_path():
    """Make Homebrew's native libs (pango/cairo) discoverable for WeasyPrint.

    On Apple Silicon these live in /opt/homebrew/lib, which macOS' dynamic
    loader does not search by default. dyld reads DYLD_FALLBACK_LIBRARY_PATH at
    process start, so if it is missing we set it and re-exec this process once.
    """
    brew_lib = "/opt/homebrew/lib"
    if sys.platform != "darwin" or not os.path.isdir(brew_lib):
        return
    current = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "")
    if brew_lib in current.split(":"):
        return
    os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = (
        brew_lib + (":" + current if current else "")
    )
    os.execv(sys.executable, [sys.executable] + sys.argv)


def main():
    """Run administrative tasks."""
    _ensure_native_lib_path()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "zpevnik.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
