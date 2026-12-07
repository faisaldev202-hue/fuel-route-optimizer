"""Driving route from OSRM: one external call per (start, finish) pair, then cached."""

from dataclasses import dataclass

import numpy as np
from django.conf import settings
from django.core.cache import cache

from .exceptions import NoRouteFound, UpstreamServiceError
from .geocoding import Location
from .http import get_json

METERS_PER_MILE = 1609.344
_NO_ROUTE_CODES = {"NoRoute", "NoSegment"}
# OSRM snaps each end to the nearest road however far away it is; beyond this we refuse instead.
_MAX_SNAP_MILES = 5.0


@dataclass(frozen=True, eq=False)
class Route:
    distance_miles: float
    duration_seconds: float
    coordinates: np.ndarray  # shape (n, 2), [lng, lat] per row: GeoJSON order


def fetch_route(start: Location, finish: Location) -> Route:
    waypoints = f"{start.lng:.6f},{start.lat:.6f};{finish.lng:.6f},{finish.lat:.6f}"
    key = f"route:v2:{waypoints}"
    if (cached := cache.get(key)) is not None:
        if isinstance(cached, Route):
            return cached
        raise NoRouteFound(cached)

    # OSRM reports "no route" as HTTP 400 with an error code in the body.
    data = get_json(
        "routing",
        f"{settings.OSRM_BASE_URL}/route/v1/driving/{waypoints}",
        {"overview": "full", "geometries": "geojson"},
        accept_statuses=(400,),
    )
    code = data.get("code") if isinstance(data, dict) else None
    if code in _NO_ROUTE_CODES:
        raise _remember_no_route(key, "No drivable route connects these two locations.")
    if code != "Ok":
        raise UpstreamServiceError("The routing service could not process this request.")

    try:
        best = data["routes"][0]
        snap_miles = [float(waypoint["distance"]) / METERS_PER_MILE for waypoint in data["waypoints"]]
        route = Route(
            distance_miles=float(best["distance"]) / METERS_PER_MILE,
            duration_seconds=float(best["duration"]),
            coordinates=np.asarray(best["geometry"]["coordinates"], dtype=float),
        )
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise UpstreamServiceError("The routing service returned an unexpected response.") from exc
    if not _is_well_formed(route):
        raise UpstreamServiceError("The routing service returned an unexpected response.")
    for end, miles in zip(("start", "finish"), snap_miles):
        if miles > _MAX_SNAP_MILES:
            raise _remember_no_route(key, f"The {end} is {miles:.0f} miles from the nearest road.")

    cache.set(key, route, settings.ROUTE_CACHE_SECONDS)
    return route


def _remember_no_route(key: str, message: str) -> NoRouteFound:
    cache.set(key, message, settings.NOT_FOUND_CACHE_SECONDS)
    return NoRouteFound(message)


def _is_well_formed(route: Route) -> bool:
    coordinates = route.coordinates
    return (
        np.isfinite(route.distance_miles)
        and route.distance_miles >= 0
        and np.isfinite(route.duration_seconds)
        and route.duration_seconds >= 0
        and coordinates.ndim == 2
        and coordinates.shape[0] >= 2
        and coordinates.shape[1] == 2
        and bool(np.isfinite(coordinates).all())
    )
