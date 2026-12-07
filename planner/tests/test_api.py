import time

import pytest
import requests
from rest_framework.test import APIClient, APIRequestFactory
from rest_framework.throttling import AnonRateThrottle

from planner.models import FuelStation

from .conftest import json_response

pytestmark = pytest.mark.django_db

ROUTE_URL = "/api/v1/route/"
MAP_URL = "/api/v1/route/map/"
LONG_TRIP = {"start": "West City, KS", "finish": "East City, OH"}


@pytest.fixture
def client():
    return APIClient()


def test_long_trip_gets_cheapest_stops_and_total_cost(client, upstream, highway_stations):
    response = client.get(ROUTE_URL, LONG_TRIP)

    assert response.status_code == 200
    body = response.json()
    stops = body["fuel_stops"]
    # Stop 2 ($3.00) then stop 4 ($2.90); the off-route $1.00 station is outside the corridor.
    assert [stop["station"]["opis_id"] for stop in stops] == [2, 4]
    assert [stop["mile"] for stop in stops] == sorted(stop["mile"] for stop in stops)
    assert [stop["price_per_gallon"] for stop in stops] == [3.0, 2.9]
    for stop in stops:
        # To the cent, with the price as shown: a reader can check every stop's arithmetic.
        assert stop["cost"] == round(stop["gallons"] * stop["price_per_gallon"], 2)
    summary = body["summary"]
    assert summary["fuel_stops"] == 2
    assert summary["en_route_fuel_cost"] == pytest.approx(sum(stop["cost"] for stop in stops))
    # The fuel that came from the starting tank is priced at the first station along the route.
    assert summary["starting_fuel_price_per_gallon"] == 3.5
    # Every gallon burned and not bought on the way came from the starting tank, at $3.50.
    from_tank = summary["gallons_used"] - summary["gallons_purchased"]
    assert summary["starting_fuel_cost"] == pytest.approx(from_tank * 3.5, abs=0.02)
    assert summary["total_fuel_cost"] == pytest.approx(
        summary["en_route_fuel_cost"] + summary["starting_fuel_cost"], abs=0.01
    )
    # Leaves full and keeps a 20-mile reserve: buys exactly the fuel needed beyond the first 480 miles.
    assert summary["gallons_purchased"] == pytest.approx((body["route"]["distance_miles"] - 480) / 10, abs=0.03)
    assert body["route"]["geometry"]["type"] == "LineString"
    assert body["vehicle"] == {
        "range_miles": 500,
        "reserve_miles": 20,
        "mpg": 10,
        "tank_gallons": 50.0,
        "starts_with_full_tank": True,
    }
    assert body["map_url"] == "http://testserver/api/v1/route/map/?start=West+City%2C+KS&finish=East+City%2C+OH"
    assert (upstream.geocode_calls, upstream.route_calls) == (2, 1)


def test_a_plan_reads_the_database_exactly_once(client, upstream, highway_stations, django_assert_num_queries):
    with django_assert_num_queries(1):
        assert client.get(ROUTE_URL, LONG_TRIP).status_code == 200


def test_trip_within_one_tank_needs_no_stops(client, upstream, highway_stations):
    body = client.get(ROUTE_URL, {"start": "West City, KS", "finish": "Middle Town, KS"}).json()

    assert body["fuel_stops"] == []
    summary = body["summary"]
    assert summary["en_route_fuel_cost"] == 0
    assert summary["total_fuel_cost"] == pytest.approx(summary["gallons_used"] * 3.5, abs=0.01)


def test_trip_with_no_fuel_data_at_all_is_an_error_not_free_fuel(client, upstream):
    response = client.get(ROUTE_URL, {"start": "40,-100", "finish": "40,-99"})

    assert response.status_code == 503
    assert response.json()["code"] == "no_fuel_data"


def test_trip_with_no_station_nearby_prices_its_fuel_at_the_average(client, upstream, highway_stations):
    # Latitude 35 is ~345 miles south of every test station, so none is in the corridor.
    body = client.get(ROUTE_URL, {"start": "35,-100", "finish": "35,-99"}).json()

    average = (3.5 + 3.0 + 3.2 + 2.89951234 + 3.4 + 1.0) / 6
    assert body["summary"]["starting_fuel_price_per_gallon"] == round(average, 3)
    assert body["summary"]["total_fuel_cost"] > 0


def test_trip_just_under_a_full_tank_still_stops_to_keep_the_reserve(client, upstream, highway_stations):
    # About 490 miles: inside the 500-mile tank, but past the 480 miles the reserve leaves usable.
    body = client.get(ROUTE_URL, {"start": "40,-100", "finish": "40,-90.75"}).json()

    assert 480 < body["route"]["distance_miles"] < 500
    assert [stop["station"]["opis_id"] for stop in body["fuel_stops"]] == [2]


def test_coordinates_skip_geocoding(client, upstream, highway_stations):
    response = client.get(ROUTE_URL, {"start": "40,-100", "finish": " 40.0 , -80.0 "})

    assert response.status_code == 200
    assert response.json()["start"] == {"label": "40.0,-100.0", "lat": 40.0, "lng": -100.0}
    assert (upstream.geocode_calls, upstream.route_calls) == (0, 1)


def test_repeated_trip_is_served_from_cache(client, upstream, highway_stations):
    first = client.get(ROUTE_URL, LONG_TRIP).json()
    second = client.get(ROUTE_URL, {"start": "  west city,  KS", "finish": "East City, OH"}).json()

    assert second["fuel_stops"] == first["fuel_stops"]
    assert len(upstream.urls) == 3


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({}, "start"),
        ({"start": "West City, KS"}, "finish"),
        ({"start": "West City, KS", "finish": "  west city, ks "}, "non_field_errors"),
        ({"start": "95,-100", "finish": "East City, OH"}, "start"),
        ({"start": "51.5,-0.12", "finish": "East City, OH"}, "start"),
        ({"start": "x" * 201, "finish": "East City, OH"}, "start"),
        ({"start": "West City, KS", "finish": ""}, "finish"),
    ],
    ids=[
        "missing-both",
        "missing-finish",
        "same-place",
        "latitude-out-of-range",
        "outside-service-area",
        "too-long",
        "blank",
    ],
)
def test_invalid_input_is_rejected_before_any_upstream_call(client, upstream, params, field):
    response = client.get(ROUTE_URL, params)

    assert response.status_code == 400
    assert field in response.json()
    assert upstream.urls == []


def test_unknown_place_is_reported(client, upstream, highway_stations):
    response = client.get(ROUTE_URL, {"start": "Atlantis", "finish": "East City, OH"})

    assert response.status_code == 422
    assert response.json()["code"] == "location_not_found"
    assert "Atlantis" in response.json()["detail"]


def test_unroutable_trip_is_reported_and_remembered(client, upstream, highway_stations):
    upstream.route_reply = json_response(400, {"code": "NoRoute", "message": "Impossible route between points"})

    responses = [client.get(ROUTE_URL, LONG_TRIP) for _ in range(3)]

    assert [response.status_code for response in responses] == [422] * 3
    assert {response.json()["code"] for response in responses} == {"no_route"}
    assert upstream.route_calls == 1


def test_long_trip_with_no_fuel_data_at_all_is_a_data_error(client, upstream, db):
    response = client.get(ROUTE_URL, LONG_TRIP)

    assert response.status_code == 503
    assert response.json()["code"] == "no_fuel_data"


def test_trip_with_no_reachable_stations_is_reported(client, upstream, db):
    FuelStation.objects.create(
        opis_id=1,
        name="FAR AWAY",
        address="US-00",
        city="Faraway",
        state="KS",
        rack_id=1,
        retail_price="3.00",
        latitude=30.0,
        longitude=-90.0,
    )
    response = client.get(ROUTE_URL, LONG_TRIP)

    assert response.status_code == 422
    assert response.json()["code"] == "no_feasible_fuel_plan"
    assert "between mile 0 and mile" in response.json()["detail"]


@pytest.mark.parametrize(
    "failure",
    [
        {"error": requests.ConnectionError("connection refused")},
        {"error": requests.Timeout("read timed out")},
        {"route_reply": json_response(500, {"message": "internal error"})},
        {"route_reply": json_response(200, {"code": "Ok", "routes": []})},
        {"route_reply": json_response(200, {"code": "TooBig"})},
    ],
    ids=["connection-error", "timeout", "server-error", "empty-routes", "unexpected-code"],
)
def test_upstream_failures_become_503(client, upstream, highway_stations, failure):
    for attribute, value in failure.items():
        setattr(upstream, attribute, value)

    response = client.get(ROUTE_URL, {"start": "40,-100", "finish": "40,-80"})

    assert response.status_code == 503
    assert response.json()["code"] == "upstream_unavailable"


@pytest.mark.parametrize("url", [ROUTE_URL, MAP_URL])
@pytest.mark.parametrize("method", ["head", "options", "post", "put", "patch", "delete"])
def test_only_get_is_allowed(client, upstream, url, method):
    response = getattr(client, method)(url, LONG_TRIP)

    assert response.status_code == 405
    assert upstream.urls == []


def test_map_page_draws_the_plan(client, upstream, highway_stations):
    response = client.get(MAP_URL, LONG_TRIP)

    # OSM tile servers refuse requests that carry no Referer; Django's default policy strips it.
    assert response["Referrer-Policy"] == "strict-origin-when-cross-origin"

    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/html")
    html = response.content.decode()
    assert "leaflet" in html and 'id="plan-data"' in html and "STOP 2" in html


def test_map_page_explains_planning_errors(client, upstream, highway_stations):
    response = client.get(MAP_URL, {"start": "Atlantis", "finish": "East City, OH"})

    assert response.status_code == 422
    assert "Could not find &#x27;Atlantis&#x27;" in response.content.decode()


def test_map_page_explains_invalid_input(client, upstream):
    response = client.get(MAP_URL, {"start": "West City, KS"})

    assert response.status_code == 400
    assert "finish: This field is required." in response.content.decode()


def test_coordinates_far_from_any_road_are_refused(client, upstream, highway_stations):
    reply = upstream.straight_route("https://osrm.test/route/v1/driving/-100,40;-80,40")
    body = reply.json()
    body["waypoints"][0]["distance"] = 40_000  # metres: OSRM snapped the start ~25 mi to a road
    upstream.route_reply = json_response(200, body)

    response = client.get(ROUTE_URL, {"start": "40,-100", "finish": "40,-80"})

    assert response.status_code == 422
    assert response.json() == {"detail": "The start is 25 miles from the nearest road.", "code": "no_route"}


def test_non_finite_route_distance_is_an_upstream_error(client, upstream, highway_stations):
    reply = upstream.straight_route("https://osrm.test/route/v1/driving/-100,40;-80,40")
    body = reply.json()
    body["routes"][0]["distance"] = "NaN"
    upstream.route_reply = json_response(200, body)

    response = client.get(ROUTE_URL, {"start": "40,-100", "finish": "40,-80"})

    assert response.status_code == 503


def test_unknown_place_is_remembered_so_retries_do_not_reach_nominatim(client, upstream):
    for _ in range(3):
        assert client.get(ROUTE_URL, {"start": "Atlantis", "finish": "East City, OH"}).status_code == 422

    assert upstream.geocode_calls == 1


def test_only_routing_is_retried_because_a_geocoding_retry_would_skip_the_rate_limit(
    client, upstream, highway_stations
):
    client.get(ROUTE_URL, LONG_TRIP)

    assert (upstream.geocode_calls, upstream.route_calls) == (2, 1)
    assert upstream.retried_urls == [url for url in upstream.urls if "/route/v1/driving/" in url]


def test_throttle_identifies_clients_by_socket_address_not_spoofable_headers():
    request = APIRequestFactory().get(ROUTE_URL, HTTP_X_FORWARDED_FOR="203.0.113.9", REMOTE_ADDR="198.51.100.7")

    assert AnonRateThrottle().get_ident(request) == "198.51.100.7"


def test_geocoding_requests_are_spaced_by_nominatims_rate_limit(client, upstream, highway_stations, settings):
    settings.NOMINATIM_MIN_INTERVAL_SECONDS = 0.3
    started = time.monotonic()
    client.get(ROUTE_URL, LONG_TRIP)

    assert upstream.geocode_calls == 2
    assert time.monotonic() - started >= 0.3


def test_starting_fuel_price_breaks_same_mile_ties_by_price():
    from planner.optimizer import StationOnRoute
    from planner.services import _starting_fuel_price

    dear, cheap = StationOnRoute(1, 10.0, 3.619), StationOnRoute(2, 10.0, 3.399)

    assert _starting_fuel_price([dear, cheap]) == _starting_fuel_price([cheap, dear]) == 3.399


def test_home_page_is_the_map_with_a_trip_form_and_examples(client):
    response = client.get("/")

    assert response.status_code == 200
    page = response.content.decode()
    assert 'id="map"' in page
    assert f'action="{MAP_URL}"' in page
    assert 'name="start"' in page and 'name="finish"' in page
    assert f'href="{MAP_URL}?start=New+York' in page


def test_map_page_keeps_the_trip_in_the_form(client, upstream, highway_stations):
    # Places that are not in the city list still show as the selected choice.
    page = client.get(MAP_URL, LONG_TRIP).content.decode()

    assert '<option value="West City, KS" selected>' in page
    assert '<option value="East City, OH" selected>' in page


def test_from_and_to_are_dropdowns_of_major_cities(client):
    page = client.get("/").content.decode()

    assert '<select name="start"' in page and '<select name="finish"' in page
    assert page.count('<option value="Chicago, IL">') == 2
    assert page.count('<option value="New York, NY" selected>') == 1
    assert page.count('<option value="Los Angeles, CA" selected>') == 1


def test_map_page_has_a_reset_back_to_the_empty_map(client, upstream, highway_stations):
    page = client.get(MAP_URL, LONG_TRIP).content.decode()

    assert '<a class="reset" href="/">Reset</a>' in page
