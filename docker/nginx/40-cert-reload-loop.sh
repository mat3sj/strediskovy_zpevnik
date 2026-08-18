#!/bin/sh
# Pick up renewed certificates without a restart.
#
# certbot writes a renewed certificate into the shared volume, but nginx keeps
# serving the one it loaded at start-up, so without this the certificate would
# expire in place roughly a month after renewal stopped mattering to anyone.
#
# This lives in /docker-entrypoint.d/ rather than being the container's command
# because the nginx image runs its own init scripts — including the envsubst pass
# that turns zpevnik.conf.template into a real config — only when the command
# starts with "nginx". Overriding the command with a shell loop silently skips
# that, and nginx comes up serving its default welcome page instead of the app.
#
# Scripts here run before nginx starts, so the loop is backgrounded and waits out
# the first interval before touching anything.
set -eu

(
    while :; do
        sleep 6h
        # Reload only a config that still parses: a failed reload would leave the
        # old one running, but the log line is easy to miss.
        if nginx -t >/dev/null 2>&1; then
            nginx -s reload
        else
            echo "40-cert-reload-loop: config test failed, not reloading" >&2
        fi
    done
) &
