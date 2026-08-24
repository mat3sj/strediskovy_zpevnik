#!/bin/sh
# Refuse to start the TLS site without a domain, and say why.
#
# The config template needs ${DOMAIN} for both server_name and the certificate
# paths. Left empty, envsubst produces `server_name ;` and nginx dies with
# "invalid number of arguments in server_name directive" — true, but it names
# neither DOMAIN nor .env.
#
# Compose used to enforce this at interpolation time with ${DOMAIN:?...}. That
# made the requirement a property of the whole file, which docker-compose.http.yml
# then inherited through `extends` — demanding a domain from the one stack that
# deliberately has none. Checking it here keeps the two stacks independent.
#
# Runs before 20-envsubst-on-templates.sh (10 < 20), and the image's entrypoint
# runs under `set -e`, so a non-zero exit here stops the container.
set -eu

if [ -z "${DOMAIN:-}" ]; then
    cat >&2 <<'MSG'
==> DOMAIN is not set.

    The TLS stack serves one named host and needs to know its name. Put it in
    .env next to ACME_EMAIL:

        DOMAIN=zpevnik.example.cz

    To run without a domain — reachable at http://<server-ip>/, no certificate —
    use the plain-HTTP stack instead:

        docker compose -f docker-compose.http.yml up -d --build
MSG
    exit 1
fi
