#!/bin/sh
# Prepare the writable state that lives in volumes, then hand over to the CMD.
#
# Migrations and collectstatic run here rather than in the image because both
# write to volumes, which exist only at run time: the database is a file on the
# /data volume, and nginx serves the hashed assets straight off the staticfiles
# volume. Baking them into the image would leave both empty on a fresh deploy.
set -eu

# Only prepare state when actually starting the server. `docker compose run web
# python manage.py createsuperuser` must not trigger a migration run of its own.
case "${1:-}" in
    gunicorn)
        echo "==> Applying migrations"
        python manage.py migrate --noinput

        # No --clear: the previous release's hashed filenames stay served, so a
        # page loaded seconds before a deploy can still fetch its stylesheet.
        echo "==> Collecting static files"
        python manage.py collectstatic --noinput

        echo "==> Starting $*"
        ;;
esac

exec "$@"
