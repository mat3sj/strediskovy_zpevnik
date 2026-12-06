# Matesův zpěvník — application image (gunicorn behind nginx).
#
# WeasyPrint is the reason this image is not simply python:slim + pip install:
# it renders through Pango, which is a native library, so the PDF half of the
# app depends on system packages and on fonts actually being present. A missing
# font does not raise — it silently substitutes, and the songbook comes out in
# the wrong typeface.

FROM python:3.13-slim-bookworm

# Python behaves better in a container this way: no .pyc litter in the layer,
# and logs reach `docker logs` immediately instead of sitting in a buffer.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# libpangoft2 pulls in pango, harfbuzz, freetype and fontconfig — the whole
# text-shaping stack WeasyPrint needs. Pillow ships manylinux wheels with its
# own libjpeg/libwebp, so no image libraries or compilers are needed here.
#
# libharfbuzz-subset0 lets WeasyPrint cut each embedded font down to the glyphs
# the book uses with HarfBuzz. Without it, it falls back to fontTools, which is
# slower, warns on every render, and is going away in a future WeasyPrint.
#
# fonts-lmodern provides "Latin Modern Roman", the first family in
# songs/static/songs/songbook.css, with the full Czech diacritic set.
# fonts-liberation backs up the "Times New Roman" fallback, and DejaVu catches
# any glyph the other two lack so nothing ever renders as a tofu box.
RUN apt-get update && apt-get install --no-install-recommends -y \
        libpangoft2-1.0-0 \
        libharfbuzz-subset0 \
        fonts-lmodern \
        fonts-liberation \
        fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# Requirements first: this layer is rebuilt only when requirements.txt changes,
# so ordinary code edits reuse the cached dependency install.
WORKDIR /app
COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY . .

# The app runs as a normal user. /data holds the SQLite database and /app/media
# the uploads; both are Docker volumes at run time, and a named volume inherits
# the ownership of the image directory it covers — so these have to exist, and
# belong to the app user, before any volume is mounted over them.
RUN useradd --create-home --uid 10001 zpevnik \
    && mkdir -p /data /app/media /app/staticfiles \
    && chown -R zpevnik:zpevnik /data /app/media /app/staticfiles

# Fail the build, not the deploy, if the static pipeline is broken. Production
# uses ManifestStaticFilesStorage, which hashes every asset and raises on a
# stylesheet reference that does not resolve. The values below exist only to let
# the settings module import — collectstatic reads no secret, and none is baked
# into the image.
RUN DJANGO_ENV=prod \
    DJANGO_SECRET_KEY=build-time-only-not-a-secret \
    DJANGO_ALLOWED_HOSTS=localhost \
    python manage.py collectstatic --noinput \
    && rm -rf /app/staticfiles/* \
    && chown -R zpevnik:zpevnik /app/staticfiles

USER zpevnik

ENV DJANGO_ENV=prod \
    DJANGO_SETTINGS_MODULE=zpevnik.settings

EXPOSE 8000

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["gunicorn", "--config", "docker/gunicorn.conf.py", "zpevnik.wsgi:application"]
