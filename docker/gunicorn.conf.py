"""Gunicorn configuration, tuned around the fact that this app renders PDFs.

Generating a songbook is not a typical web request: WeasyPrint lays out every
page, which takes seconds to minutes and a lot of memory. That work happens in a
child process (see songs.pdf), so a worker stays small and only waits for it.
Every value here follows from that.
"""

import os

bind = "0.0.0.0:8000"

# One worker with a few threads. The site is mostly idle, and every extra worker
# is another copy of Django held in memory for nothing. A thread waiting for a
# PDF child process holds no GIL, so the other threads go on serving the library
# meanwhile. Override with WEB_CONCURRENCY and GUNICORN_THREADS if it ever gets
# busy.
workers = int(os.environ.get("WEB_CONCURRENCY", 1))
worker_class = "gthread"
threads = int(os.environ.get("GUNICORN_THREADS", 4))

# With threads, this is how long the worker may go without checking in, not how
# long a request may take: a long PDF render is limited in songs.views instead.
# Well above the default 30 s, so a worker starved of CPU by a render is not
# killed.
timeout = 180
graceful_timeout = 30

# A dropped connection during a slow render should not become a dead worker.
keepalive = 5

# Recycle the worker now and then, so any slow leak never adds up on a 1 GB
# droplet. The jitter stops several workers retiring on the same request.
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
