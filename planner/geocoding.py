"""Turn user input into coordinates: parse "lat,lng" locally, or geocode text with Nominatim (cached)."""

import hashlib
import re
import time
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache

from .exceptions import LocationNotFound, UpstreamServiceError
from .http import get_json

# The fuel-price dataset covers the USA and Canada, so that is the area we can plan in.
COUNTRY_CODES = "us,ca"
SERVICE_AREA_LAT = (24.0, 72.0)
SERVICE_AREA_LNG = (-170.0, -52.0)

_COORDINATES = re.compile(r"^\s*(-?\d{1,3}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


@dataclass(frozen=True)
class Location:
    lat: float
    lng: float
    label: str


def parse_coordinates(text: str) -> tuple[float, float] | None:
    """Return (lat, lng) if `text` looks like "lat,lng", else None."""
    match = _COORDINATES.match(text)
    return (float(match[1]), float(match[2])) if match else None


def in_service_area(lat: float, lng: float) -> bool:
    return SERVICE_AREA_LAT[0] <= lat <= SERVICE_AREA_LAT[1] and SERVICE_AREA_LNG[0] <= lng <= SERVICE_AREA_LNG[1]


def geocode(query: str) -> Location:
    key = "geocode:v1:" + hashlib.sha256(" ".join(query.lower().split()).encode()).hexdigest()
    if (cached := cache.get(key)) is not None:
        if isinstance(cached, Location):
            return cached
        raise LocationNotFound(cached)

    _wait_for_nominatim_slot()
    results = get_json(
        "geocoding",
        f"{settings.NOMINATIM_BASE_URL}/search",
        {"q": query, "format": "jsonv2", "limit": 1, "countrycodes": COUNTRY_CODES},
        retry=False,  # a retry would go out without waiting for its own slot
    )
    if not isinstance(results, list):
        raise UpstreamServiceError("The geocoding service returned an unexpected response.")
    if not results:
        raise _remember_not_found(key, f"Could not find '{query}' in the USA or Canada.")
    try:
        best = results[0]
        location = Location(lat=float(best["lat"]), lng=float(best["lon"]), label=best.get("display_name") or query)
    except (KeyError, TypeError, ValueError) as exc:
        raise UpstreamServiceError("The geocoding service returned an unexpected response.") from exc

    if not in_service_area(location.lat, location.lng):
        raise _remember_not_found(key, f"'{query}' is outside the area covered by the fuel-price data.")
    cache.set(key, location, settings.GEOCODE_CACHE_SECONDS)
    return location


def _remember_not_found(key: str, message: str) -> LocationNotFound:
    """Cache misses too, so repeating a bad query can't be used to hammer Nominatim."""
    cache.set(key, message, settings.NOT_FOUND_CACHE_SECONDS)
    return LocationNotFound(message)


def _wait_for_nominatim_slot() -> None:
    """Nominatim allows one request per second per client. The slot is held in the shared cache
    (Redis in production), so the limit applies across all worker processes, not just this one."""
    deadline = time.monotonic() + settings.NOMINATIM_SLOT_WAIT_SECONDS
    while not cache.add("nominatim:request-slot", True, timeout=settings.NOMINATIM_MIN_INTERVAL_SECONDS):
        if time.monotonic() > deadline:
            raise UpstreamServiceError("The geocoding service is busy. Please retry shortly.")
        time.sleep(0.05)
