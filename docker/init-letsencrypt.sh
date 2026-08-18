#!/bin/sh
# One-time certificate bootstrap. Run this once on the droplet, before the first
# `docker compose up -d`; renewal afterwards is automatic (the certbot service).
#
#   ./docker/init-letsencrypt.sh            # real certificate
#   ./docker/init-letsencrypt.sh --staging  # rehearsal against Let's Encrypt's
#                                           # test CA, which has no rate limit
#
# The awkwardness this script exists to solve: nginx refuses to start when
# ssl_certificate points at a file that is not there, but the http-01 challenge
# that obtains that file has to be served *by nginx*. So we plant a throwaway
# self-signed certificate, start nginx, swap it for the real one, and reload.
set -eu

cd "$(dirname "$0")/.."

STAGING=""
if [ "${1:-}" = "--staging" ]; then
    STAGING="--staging"
    echo "==> Using the Let's Encrypt staging CA — browsers will not trust the result."
fi

if [ ! -f .env ]; then
    echo "No .env found. Copy .env.example to .env and fill it in first." >&2
    exit 1
fi

# Read .env by grepping rather than sourcing it: values are unquoted (SITE_NAME
# contains a space), and `. ./.env` would try to run the rest of that line.
env_value() {
    grep -E "^$1=" .env | tail -n 1 | cut -d= -f2- | sed 's/[[:space:]]*$//'
}

DOMAIN="$(env_value DOMAIN)"
ACME_EMAIL="$(env_value ACME_EMAIL)"

if [ -z "$DOMAIN" ]; then
    echo "DOMAIN is not set in .env (e.g. DOMAIN=zpevnik.example.cz)." >&2
    exit 1
fi
if [ -z "$ACME_EMAIL" ]; then
    echo "ACME_EMAIL is not set in .env. Let's Encrypt uses it to warn you" >&2
    echo "before a certificate expires unrenewed." >&2
    exit 1
fi

LIVE="/etc/letsencrypt/live/$DOMAIN"

if docker compose run --rm --entrypoint sh certbot -c "[ -d '$LIVE' ]" 2>/dev/null; then
    echo "==> A certificate for $DOMAIN already exists. Nothing to bootstrap."
    echo "    Start the stack with: docker compose up -d --build"
    exit 0
fi

echo "==> Checking $DOMAIN resolves to this machine"
# Not fatal: DNS may legitimately still be propagating, and certbot's own error
# is clearer than anything guessed here. But it is the usual reason this fails.
resolved="$(getent hosts "$DOMAIN" | awk '{print $1}' | head -n 1 || true)"
public="$(curl -fsS --max-time 10 https://api.ipify.org 2>/dev/null || true)"
if [ -n "$resolved" ] && [ -n "$public" ] && [ "$resolved" != "$public" ]; then
    echo "    Warning: $DOMAIN resolves to $resolved, this host is $public."
    echo "    The http-01 challenge will fail until the A record points here."
fi

echo "==> Planting a throwaway certificate so nginx can start"
docker compose run --rm --entrypoint sh certbot -c "\
    mkdir -p '$LIVE' && \
    openssl req -x509 -nodes -newkey rsa:2048 -days 1 \
        -keyout '$LIVE/privkey.pem' \
        -out '$LIVE/fullchain.pem' \
        -subj '/CN=$DOMAIN'"

echo "==> Starting the stack"
docker compose up -d --build

echo "==> Discarding the throwaway certificate"
docker compose run --rm --entrypoint sh certbot -c "\
    rm -rf '$LIVE' '/etc/letsencrypt/archive/$DOMAIN' \
           '/etc/letsencrypt/renewal/$DOMAIN.conf'"

echo "==> Requesting the real certificate for $DOMAIN"
# --webroot writes the challenge file into the volume nginx already serves at
# /.well-known/acme-challenge/, so no port juggling and no downtime.
docker compose run --rm --entrypoint certbot certbot \
    certonly --webroot --webroot-path=/var/www/certbot \
    --domain "$DOMAIN" \
    --email "$ACME_EMAIL" \
    --agree-tos --no-eff-email --non-interactive \
    $STAGING

echo "==> Reloading nginx with the real certificate"
docker compose exec nginx nginx -s reload

echo
echo "Done. https://$DOMAIN should now serve the songbook."
echo "Create the first account with:"
echo "    docker compose run --rm web python manage.py createsuperuser"
