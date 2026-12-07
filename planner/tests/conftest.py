import json
import re

import numpy as np
import pytest
import requests
from django.core.cache import cache

from planner import http
from planner.geometry import cumulative_miles
from planner.models import FuelStation

# A straight test highway along latitude 40, from 100°W to 80°W: about 1,059 miles.
ROUTE_LAT = 40.0
PLACES = {
    "west city, ks": (40.0, -100.0),
    "east city, oh": (40.0, -80.0),
    "middle town, ks": (40.0, -97.0),
}


def json_response(status: int, payload) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(payload).encode()
    response.url = "https://upstream.test"
    return response


class FakeUpstream:
    """Stands in for the shared requests session: answers Nominatim and OSRM URLs from fixtures."""

    def __init__(self):
        self.urls: list[str] = []
        self.retried_urls: list[str] = []  # requests made through the session that retries
        self.route_reply: requests.Response | None = None
        self.error: Exception | None = None
        self._retrying = True

    @property
    def geocode_calls(self) -> int:
        return sum(url.endswith("/search") for url in self.urls)

    @property
    def route_calls(self) -> int:
        return sum("/route/v1/driving/" in url for url in self.urls)

    def session(self, retry: bool) -> "FakeUpstream":
        self._retrying = retry
        return self

    def get(self, url, params=None, timeout=None):
        self.urls.append(url)
        if self._retrying:
            self.retried_urls.append(url)
        if self.error:
            raise self.error
        if url.endswith("/search"):
            coordinates = PLACES.get(params["q"].lower())
            if coordinates is None:
                return json_response(200, [])
            return json_response(
                200, [{"lat": str(coordinates[0]), "lon": str(coordinates[1]), "display_name": params["q"]}]
            )
        if "/route/v1/driving/" in url:
            # Not `or`: a requests.Response with an error status is falsy.
            return self.route_reply if self.route_reply is not None else self.straight_route(url)
        raise AssertionError(f"unexpected upstream URL {url}")

    @staticmethod
    def straight_route(url: str) -> requests.Response:
        start_lng, start_lat, end_lng, end_lat = map(
            float, re.search(r"driving/([^,]+),([^;]+);([^,]+),(.+)$", url).groups()
        )
        lng = np.linspace(start_lng, end_lng, 400)
        lat = np.linspace(start_lat, end_lat, 400)
        meters = cumulative_miles(lat, lng)[-1] * 1609.344
        return json_response(
            200,
            {
                "code": "Ok",
                "routes": [
                    {
                        "distance": meters,
                        "duration": meters / 25,
                        "geometry": {"type": "LineString", "coordinates": np.column_stack((lng, lat)).tolist()},
                    }
                ],
                "waypoints": [
                    {"distance": 12.5, "location": [start_lng, start_lat]},
                    {"distance": 8.0, "location": [end_lng, end_lat]},
                ],
            },
        )


@pytest.fixture(autouse=True)
def clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def upstream(monkeypatch):
    fake = FakeUpstream()
    monkeypatch.setattr(http, "_session", fake.session)
    return fake


@pytest.fixture
def highway_stations(db):
    """Stations along the test highway (mile markers are approximate), plus a cheap one far off it."""
    rows = [
        (1, -97.0, "3.50"),  # mile ~159
        (2, -93.0, "3.00"),  # mile ~371
        (3, -90.0, "3.20"),  # mile ~529
        (4, -88.0, "2.89951234"),  # mile ~635; shown as $2.900/gal
        (5, -85.0, "3.40"),  # mile ~794
    ]
    stations = [
        FuelStation.objects.create(
            opis_id=opis_id,
            name=f"STOP {opis_id}",
            address="I-00",
            city="Town",
            state="KS",
            rack_id=1,
            retail_price=price,
            latitude=ROUTE_LAT,
            longitude=lng,
        )
        for opis_id, lng, price in rows
    ]
    FuelStation.objects.create(
        opis_id=99,
        name="OFF ROUTE",
        address="US-00",
        city="Faraway",
        state="KS",
        rack_id=1,
        retail_price="1.00",
        latitude=ROUTE_LAT + 1.0,
        longitude=-90.0,
    )
    return stations
