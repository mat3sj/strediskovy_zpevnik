"""Gunicorn configuration, tuned around the fact that this app renders PDFs.

Generating a songbook is not a typical web request: WeasyPrint lays out every
page synchronously, holding the worker for seconds, and a few hundred songs is
both slow and memory-hungry. Every value here follows from that.
"""

import os

bind = "0.0.0.0:8000"

# Sync workers, deliberately. WeasyPrint is CPU-bound C code, so async workers
# would buy nothing and threads would contend on the GIL. Two per core leaves
# one rendering a PDF while another still serves the library. Override with
# WEB_CONCURRENCY on a larger droplet.
workers = int(os.environ.get("WEB_CONCURRENCY", 3))
worker_class = "sync"

# The default 30s kills a large songbook mid-render and returns a 502. Three
# minutes is generous enough for the whole library on the smallest droplet.
timeout = 180
graceful_timeout = 30

# A dropped connection during a slow render should not become a dead worker.
keepalive = 5

# Recycle workers periodically: a long-lived process that has rendered hundreds
# of documents holds on to a lot of memory, which matters on a 1 GB droplet. The
# jitter stops every worker retiring on the same request.
max_requests = 200
max_requests_jitter = 50

# nginx is the only client, and it is on a private compose network, so the real
# client address arrives in X-Forwarded-For.
forwarded_allow_ips = "*"

accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOG_LEVEL", "info")
# Log the forwarded client address, not nginx's, and record how long each
# request took — the only way to see PDF renders creeping towards the timeout.
access_log_format = '%({x-forwarded-for}i)s "%(r)s" %(s)s %(b)s %(M)sms "%(a)s"'
