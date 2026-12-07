"""Vectorised route geometry: distances along a polyline and matching points to it."""

import numpy as np
from scipy.spatial import cKDTree

EARTH_RADIUS_MILES = 3958.7613
MILES_PER_DEGREE_LAT = 69.0


def cumulative_miles(lat: np.ndarray, lng: np.ndarray) -> np.ndarray:
    """Great-circle distance from the first point to each point along the polyline."""
    lat_r, lng_r = np.radians(lat), np.radians(lng)
    a = np.sin(np.diff(lat_r) / 2) ** 2 + np.cos(lat_r[:-1]) * np.cos(lat_r[1:]) * np.sin(np.diff(lng_r) / 2) ** 2
    segment = 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))
    return np.concatenate(([0.0], np.cumsum(segment)))


def densify(lat: np.ndarray, lng: np.ndarray, miles: np.ndarray, max_step_miles: float):
    """Insert interpolated points so no segment is longer than `max_step_miles`.

    Stations are matched to the nearest route *vertex*, so long straight segments (common on
    rural interstates) would otherwise skew the matched mile marker by up to half a segment.
    """
    pieces = np.maximum(1, np.ceil(np.diff(miles) / max_step_miles).astype(int))
    segment = np.repeat(np.arange(len(pieces)), pieces)
    first_piece = np.repeat(np.cumsum(pieces) - pieces, pieces)
    fraction = (np.arange(pieces.sum()) - first_piece) / np.repeat(pieces, pieces)

    def interpolate(values: np.ndarray) -> np.ndarray:
        inner = values[segment] + fraction * np.diff(values)[segment]
        return np.append(inner, values[-1])

    return interpolate(lat), interpolate(lng), interpolate(miles)


def _unit_vectors(lat: np.ndarray, lng: np.ndarray) -> np.ndarray:
    lat_r, lng_r = np.radians(lat), np.radians(lng)
    return np.column_stack((np.cos(lat_r) * np.cos(lng_r), np.cos(lat_r) * np.sin(lng_r), np.sin(lat_r)))


def match_to_route(
    route_lat: np.ndarray,
    route_lng: np.ndarray,
    route_miles: np.ndarray,
    lat: np.ndarray,
    lng: np.ndarray,
    max_offset_miles: float,
):
    """Match points to their nearest route vertex.

    Returns (mask of points within `max_offset_miles`, their mile marker, their distance from the route).
    A KD-tree over 3-D unit vectors keeps distances exact at any latitude, unlike a flat lat/lng grid.
    """
    tree = cKDTree(_unit_vectors(route_lat, route_lng))
    max_chord = 2 * np.sin(max_offset_miles / (2 * EARTH_RADIUS_MILES))
    chord, nearest = tree.query(_unit_vectors(lat, lng), distance_upper_bound=max_chord)
    within = np.isfinite(chord)
    offset = 2 * EARTH_RADIUS_MILES * np.arcsin(chord[within] / 2)
    return within, route_miles[nearest[within]], offset


def padded_bounds(lat: np.ndarray, lng: np.ndarray, pad_miles: float) -> tuple[float, float, float, float]:
    """(min_lat, max_lat, min_lng, max_lng) of the points, grown by `pad_miles` in every direction."""
    pad_lat = pad_miles / MILES_PER_DEGREE_LAT
    # A degree of longitude is shortest at the highest latitude, so that sets the widest padding.
    cos_highest_lat = np.cos(np.radians(min(np.abs(lat).max() + pad_lat, 89.0)))
    pad_lng = pad_miles / (MILES_PER_DEGREE_LAT * cos_highest_lat)
    return lat.min() - pad_lat, lat.max() + pad_lat, lng.min() - pad_lng, lng.max() + pad_lng


def thin_for_display(coordinates: np.ndarray, miles: np.ndarray, max_points: int) -> np.ndarray:
    """Keep at most about `max_points` vertices, spaced evenly by distance, always keeping both ends.

    A cross-country OSRM geometry has ~35k vertices (~800 KB of JSON). Spacing by distance rather
    than by index keeps detail where the route is long, not where vertices happen to be dense.
    """
    if len(coordinates) <= max_points or miles[-1] == 0:
        return coordinates
    bucket = np.floor(miles / (miles[-1] / max_points))
    keep = np.flatnonzero(np.diff(bucket, prepend=-1))
    if keep[-1] != len(coordinates) - 1:
        keep = np.append(keep, len(coordinates) - 1)
    return coordinates[keep]
