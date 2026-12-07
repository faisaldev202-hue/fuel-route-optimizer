import os

os.environ.setdefault("DJANGO_DEBUG", "true")

from .settings import *  # noqa: E402,F403

# Tests must never touch a shared Redis or wait on Nominatim's rate limit.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
NOMINATIM_MIN_INTERVAL_SECONDS = 0
