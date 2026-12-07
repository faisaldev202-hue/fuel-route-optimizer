import numpy as np
import pytest

from planner import geometry


def test_cumulative_miles_matches_known_distance():
    # One degree of latitude is 69.09 miles on a sphere of the Earth's mean radius.
    miles = geometry.cumulative_miles(np.array([40.0, 40.5, 41.0]), np.array([-100.0, -100.0, -100.0]))

    assert miles == pytest.approx([0.0, 34.545, 69.09], abs=0.01)


def test_densify_caps_segment_length_and_keeps_the_endpoints():
    lat, lng = np.array([40.0, 40.0, 40.0]), np.array([-100.0, -99.99, -98.0])
    miles = geometry.cumulative_miles(lat, lng)

    dense_lat, dense_lng, dense_miles = geometry.densify(lat, lng, miles, max_step_miles=0.5)

    assert np.diff(dense_miles).max() <= 0.5 + 1e-9
    assert (dense_lng[0], dense_lng[-1]) == (-100.0, -98.0)
    assert dense_miles[-1] == pytest.approx(miles[-1])
    assert np.all(np.diff(dense_miles) >= 0)


def test_match_to_route_returns_mile_marker_and_offset_within_corridor():
    route_lng = np.linspace(-100.0, -98.0, 401)
    route_lat = np.full_like(route_lng, 40.0)
    route_miles = geometry.cumulative_miles(route_lat, route_lng)
    five_miles_north = 40.0 + 5 / 69.09
    twenty_miles_north = 40.0 + 20 / 69.09

    within, mile, offset = geometry.match_to_route(
        route_lat,
        route_lng,
        route_miles,
        lat=np.array([five_miles_north, twenty_miles_north]),
        lng=np.array([-99.0, -99.0]),
        max_offset_miles=10,
    )

    assert within.tolist() == [True, False]
    assert mile[0] == pytest.approx(route_miles[-1] / 2, abs=0.2)
    assert offset[0] == pytest.approx(5.0, abs=0.05)


def test_padded_bounds_grow_by_the_padding_in_miles():
    min_lat, max_lat, min_lng, max_lng = geometry.padded_bounds(np.array([40.0, 41.0]), np.array([-100.0, -99.0]), 10)

    assert (max_lat - 41.0) * 69.0 == pytest.approx(10, rel=0.01)
    assert min_lat < 40.0 and min_lng < -100.0 and max_lng > -99.0


def test_thin_for_display_caps_points_and_keeps_both_ends():
    coordinates = np.column_stack((np.linspace(-100, -80, 5000), np.full(5000, 40.0)))
    miles = geometry.cumulative_miles(coordinates[:, 1], coordinates[:, 0])

    thinned = geometry.thin_for_display(coordinates, miles, max_points=100)

    assert len(thinned) <= 101
    assert thinned[0].tolist() == coordinates[0].tolist()
    assert thinned[-1].tolist() == coordinates[-1].tolist()


def test_thin_for_display_leaves_short_geometries_alone():
    coordinates = np.array([[-100.0, 40.0], [-99.0, 40.0]])

    assert geometry.thin_for_display(coordinates, np.array([0.0, 52.9]), max_points=100) is coordinates


def test_mile_markers_follow_a_route_that_turns():
    # 100 points east along latitude 40, then 100 points north along longitude -99.
    east = np.linspace(-100.0, -99.0, 101)
    north = np.linspace(40.0, 41.0, 101)[1:]
    route_lng = np.concatenate((east, np.full(100, -99.0)))
    route_lat = np.concatenate((np.full(101, 40.0), north))
    route_miles = geometry.cumulative_miles(route_lat, route_lng)
    corner_mile = route_miles[100]

    _, mile, _ = geometry.match_to_route(
        route_lat,
        route_lng,
        route_miles,
        lat=np.array([40.5]),
        lng=np.array([-99.0 + 2 / 53]),  # beside the northbound leg, halfway up
        max_offset_miles=10,
    )

    assert mile[0] == pytest.approx(corner_mile + 34.5, abs=0.5)
