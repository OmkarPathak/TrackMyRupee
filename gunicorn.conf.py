"""Gunicorn defaults, auto-loaded from the working directory.

Anything passed on the command line or via env (e.g. WEB_CONCURRENCY) still wins, so this only
changes behaviour for deployments that start `gunicorn finance_tracker.wsgi` with no tuning.

Why threads rather than more workers: the server has one CPU, so a second worker would not run anything in
parallel and would cost 150-250 MB of its memory. A single worker with several threads still lets a slow request
(cold dashboard render) not block cheap ones like /settings/. The cache is Redis when REDIS_URL is set (shared and
kept across restarts); otherwise it is the process's own memory, which a second worker would not share.
"""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
worker_class = 'gthread'
workers = int(os.environ.get('GUNICORN_WORKERS', os.environ.get('WEB_CONCURRENCY', '1')))
threads = int(os.environ.get('GUNICORN_THREADS', '8'))
timeout = int(os.environ.get('GUNICORN_TIMEOUT', '60'))
keepalive = 5
# Recycle workers occasionally to bound memory on the small instance.
max_requests = 2000
max_requests_jitter = 200
