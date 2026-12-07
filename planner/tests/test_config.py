"""Production settings: load config/settings.py fresh under a given environment."""

import copy
import io
import logging.config
import runpy
from pathlib import Path

import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

SETTINGS_FILE = Path(__file__).resolve().parents[2] / "config" / "settings.py"
PRODUCTION_ENV = {
    "DJANGO_DEBUG": "false",
    "DJANGO_SECRET_KEY": "test-secret",
    "DATABASE_URL": "postgres://db.test/fuel",
    "REDIS_URL": "redis://cache.test:6379/0",
}


def load_settings(monkeypatch, env: dict) -> dict:
    for name in (*PRODUCTION_ENV, "TRUSTED_PROXY_COUNT", "DJANGO_ALLOWED_HOSTS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return runpy.run_path(str(SETTINGS_FILE))


@pytest.mark.parametrize("missing", ["DJANGO_SECRET_KEY", "DATABASE_URL", "REDIS_URL"])
def test_production_refuses_to_start_without_its_services(monkeypatch, missing):
    env = {name: value for name, value in PRODUCTION_ENV.items() if name != missing}

    with pytest.raises(ImproperlyConfigured, match=missing):
        load_settings(monkeypatch, env)


def test_production_uses_redis_and_postgres(monkeypatch):
    config = load_settings(monkeypatch, PRODUCTION_ENV)

    assert config["CACHES"]["default"]["BACKEND"] == "django.core.cache.backends.redis.RedisCache"
    assert config["DATABASES"]["default"]["ENGINE"] == "django.db.backends.postgresql"


def test_local_development_needs_no_services(monkeypatch):
    config = load_settings(monkeypatch, {"DJANGO_DEBUG": "true"})

    assert config["CACHES"]["default"]["BACKEND"] == "django.core.cache.backends.locmem.LocMemCache"
    assert config["DATABASES"]["default"]["ENGINE"] == "django.db.backends.sqlite3"


def test_behind_a_proxy_its_forwarded_headers_are_trusted(monkeypatch):
    config = load_settings(
        monkeypatch, {**PRODUCTION_ENV, "TRUSTED_PROXY_COUNT": "1", "DJANGO_ALLOWED_HOSTS": "api.test, www.api.test"}
    )

    assert config["REST_FRAMEWORK"]["NUM_PROXIES"] == 1
    assert config["SECURE_PROXY_SSL_HEADER"] == ("HTTP_X_FORWARDED_PROTO", "https")
    assert config["ALLOWED_HOSTS"] == ["api.test", "www.api.test"]


def test_exposed_directly_no_forwarded_header_is_trusted(monkeypatch):
    config = load_settings(monkeypatch, PRODUCTION_ENV)

    assert config["REST_FRAMEWORK"]["NUM_PROXIES"] == 0
    assert "SECURE_PROXY_SSL_HEADER" not in config


def test_production_logs_server_errors_to_the_console(monkeypatch):
    config = copy.deepcopy(load_settings(monkeypatch, PRODUCTION_ENV)["LOGGING"])
    console = io.StringIO()
    config["handlers"]["console"]["stream"] = console
    logging.config.dictConfig(config)
    try:
        logging.getLogger("django.request").error("Internal Server Error: /api/v1/route/")
    finally:
        logging.config.dictConfig(settings.LOGGING)

    assert "Internal Server Error" in console.getvalue()


@pytest.mark.parametrize("reserve", ["-10", "500", "nan"])
def test_production_refuses_a_reserve_outside_the_tank(monkeypatch, reserve):
    with pytest.raises(ImproperlyConfigured, match="FUEL_RESERVE_MILES"):
        load_settings(monkeypatch, {**PRODUCTION_ENV, "FUEL_RESERVE_MILES": reserve})


def test_local_setup_example_plans_the_cheapest_fuel():
    example = (SETTINGS_FILE.parents[1] / ".env.example").read_text()

    assert "FUEL_STOP_PENALTY_USD=0" in example.splitlines()


def test_default_plan_is_the_cheapest_and_keeps_a_reserve(monkeypatch):
    for name in ("FUEL_STOP_PENALTY_USD", "FUEL_RESERVE_MILES"):
        monkeypatch.delenv(name, raising=False)
    config = load_settings(monkeypatch, PRODUCTION_ENV)

    assert config["FUEL_STOP_PENALTY_USD"] == 0
    assert config["FUEL_RESERVE_MILES"] == 20
