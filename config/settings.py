import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).lower() in {"1", "true", "yes"}


DEBUG = env_bool("DJANGO_DEBUG", False)
if not DEBUG:
    # Without these, production would quietly fall back to SQLite and a per-process cache, losing
    # the shared cache and the cross-worker Nominatim rate limit.
    missing = [name for name in ("DJANGO_SECRET_KEY", "DATABASE_URL", "REDIS_URL") if not os.environ.get(name)]
    if missing:
        raise ImproperlyConfigured(f"Set {', '.join(missing)} (or DJANGO_DEBUG=true for local development).")
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or "insecure-local-development-key"

ALLOWED_HOSTS = [host.strip() for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")]
CSRF_COOKIE_SECURE = not DEBUG
# X-Forwarded-* headers are client-controlled: trust them only when this many proxies sit in front
# of the app (0 when exposed directly, 1 behind Cloud Run or a load balancer).
TRUSTED_PROXY_COUNT = int(os.environ.get("TRUSTED_PROXY_COUNT", "0"))
if TRUSTED_PROXY_COUNT:
    # The proxy terminates TLS, so take the scheme from it; otherwise map_url would say http://.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "rest_framework",
    "planner",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=60,
        conn_health_checks=True,
    )
}

if REDIS_URL := os.environ.get("REDIS_URL"):
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "fuel-route",
        }
    }
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_TZ = True
STATIC_URL = "static/"

REST_FRAMEWORK = {
    # Public, read-only API: no auth, so DRF must not depend on django.contrib.auth.
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    # Every uncached request fans out to free public routing/geocoding services; protect them.
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"anon": os.environ.get("API_RATE_LIMIT", "60/minute")},
    "NUM_PROXIES": TRUSTED_PROXY_COUNT,
}

# OSM tile servers refuse requests without a Referer; the default "same-origin" strips it.
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {
        "planner": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
        # Without this, DEBUG=False sends 500 tracebacks only to mail_admins, and there are no ADMINS.
        "django": {"handlers": ["console"], "level": "ERROR"},
    },
}

# --- Fuel planning ---------------------------------------------------------------------------
VEHICLE_RANGE_MILES = 500
VEHICLE_MPG = 10
# Stations are geocoded to their city's centre, so the corridor must absorb that imprecision.
ROUTE_CORRIDOR_MILES = float(os.environ.get("ROUTE_CORRIDOR_MILES", "10"))
ROUTE_DISPLAY_MAX_POINTS = 2000
# Optional cost per stop, to trade a few cents of fuel for fewer stops. 0 plans the cheapest fuel.
FUEL_STOP_PENALTY_USD = float(os.environ.get("FUEL_STOP_PENALTY_USD", "0"))
# Never plan to arrive empty: stations sit at city centres up to ROUTE_CORRIDOR_MILES off the route.
FUEL_RESERVE_MILES = float(os.environ.get("FUEL_RESERVE_MILES", "20"))
if not 0 <= FUEL_RESERVE_MILES < VEHICLE_RANGE_MILES:
    raise ImproperlyConfigured(f"FUEL_RESERVE_MILES must be at least 0 and under {VEHICLE_RANGE_MILES}.")

# --- External services -----------------------------------------------------------------------
OSRM_BASE_URL = os.environ.get("OSRM_BASE_URL", "https://router.project-osrm.org")
NOMINATIM_BASE_URL = os.environ.get("NOMINATIM_BASE_URL", "https://nominatim.openstreetmap.org")
# Nominatim's usage policy requires an identifying User-Agent and at most one request per second.
HTTP_USER_AGENT = os.environ.get("HTTP_USER_AGENT", "fuel-route-optimizer/1.0")
# Whole seconds: Django's Redis cache truncates expiry times to an integer.
NOMINATIM_MIN_INTERVAL_SECONDS = 1
NOMINATIM_SLOT_WAIT_SECONDS = 10
# (connect, read). Worst case for a request: 2 geocodes x (10 s slot wait + 13 s, never retried)
# + 1 route x 2 attempts x 13 s = ~72 s, inside gunicorn's 90 s worker timeout.
HTTP_TIMEOUT_SECONDS = (3.05, 10)
GEOCODE_CACHE_SECONDS = 60 * 60 * 24 * 30
ROUTE_CACHE_SECONDS = 60 * 60 * 24 * 7
# "No such place" and "no route" answers are cached too, so repeating a bad request can't be used
# to hammer the free upstream services.
NOT_FOUND_CACHE_SECONDS = 60 * 60 * 24
