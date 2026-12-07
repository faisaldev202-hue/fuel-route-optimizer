"""Plan a trip: resolve both ends, fetch the route, find stations along it, choose the cheapest stops."""

import itertools
import logging
import math
from dataclasses import dataclass

import numpy as np
from django.conf import settings
from django.db.models import Avg

from . import geometry
from .exceptions import NoFuelData
from .geocoding import Location, geocode
from .models import FuelStation
from .optimizer import Purchase, StationOnRoute, plan_fuel_stops
from .routing import Route, fetch_route

logger = logging.getLogger(__name__)

# Route vertices are at most this far apart when matching, so a mile marker is off by <= half of it.
_MATCH_STEP_MILES = 0.5
_STATION_FIELDS = (
    "id",
    "opis_id",
    "name",
    "address",
    "city",
    "state",
    "rack_id",
    "retail_price",
    "latitude",
    "longitude",
)


@dataclass(frozen=True)
class FuelStop:
    station: FuelStation
    mile: float
    offset_miles: float
    price_per_gallon: float
    gallons: float
    cost: float


@dataclass(frozen=True, eq=False)
class TripPlan:
    start: Location
    finish: Location
    route: Route
    display_coordinates: np.ndarray
    stations_considered: int
    fuel_stops: list[FuelStop]
    gallons_used: float
    starting_fuel_price: float

    @property
    def gallons_purchased(self) -> float:
        return sum(stop.gallons for stop in self.fuel_stops)

    @property
    def en_route_cost(self) -> float:
        return sum(stop.cost for stop in self.fuel_stops)

    @property
    def starting_fuel_cost(self) -> float:
        # The fuel burned that was not bought on the way came from the tank the trip started with.
        return round(max(self.gallons_used - self.gallons_purchased, 0) * self.starting_fuel_price, 2)

    @property
    def total_cost(self) -> float:
        return self.en_route_cost + self.starting_fuel_cost


def plan_trip(start: str | Location, finish: str | Location) -> TripPlan:
    start = start if isinstance(start, Location) else geocode(start)
    finish = finish if isinstance(finish, Location) else geocode(finish)
    route = fetch_route(start, finish)

    lng, lat = route.coordinates.T
    miles = geometry.cumulative_miles(lat, lng)
    if miles[-1] > 0:
        # Mile markers must add up to OSRM's road distance, which is what we report and plan against.
        miles *= route.distance_miles / miles[-1]

    # One query loads everything the plan needs. Looking stations up again by id afterwards could
    # miss rows that a concurrent re-import (a full replace) has just swapped out.
    stations = _stations_near(lat, lng)
    candidates = _stations_along_route(list(stations.values()), lat, lng, miles)
    # Before planning, so an empty station table reads as missing data rather than an unplannable route.
    starting_fuel_price = _starting_fuel_price(candidates)
    purchases = plan_fuel_stops(
        candidates,
        trip_miles=route.distance_miles,
        range_miles=settings.VEHICLE_RANGE_MILES - settings.FUEL_RESERVE_MILES,
        mpg=settings.VEHICLE_MPG,
        stop_penalty=settings.FUEL_STOP_PENALTY_USD,
    )

    plan = TripPlan(
        start=start,
        finish=finish,
        route=route,
        display_coordinates=geometry.thin_for_display(route.coordinates, miles, settings.ROUTE_DISPLAY_MAX_POINTS),
        stations_considered=len(candidates),
        fuel_stops=[
            _fuel_stop(purchase, FuelStation(**stations[purchase.station.station_id])) for purchase in purchases
        ],
        gallons_used=route.distance_miles / settings.VEHICLE_MPG,
        starting_fuel_price=starting_fuel_price,
    )
    logger.info(
        "planned %.0f mi: %d stations in corridor, %d stops, $%.2f",
        route.distance_miles,
        len(candidates),
        len(plan.fuel_stops),
        plan.total_cost,
    )
    return plan


def _starting_fuel_price(candidates: list[StationOnRoute]) -> float:
    """What filling up before leaving costs: the first station along the route, else the average."""
    if candidates:
        # Stations in one city share a mile marker; take the cheapest so the answer is stable.
        price = min(candidates, key=lambda station: (station.mile, station.price)).price
    else:
        # Only trips with no station in the corridor pay for this second query.
        price = FuelStation.objects.aggregate(average=Avg("retail_price"))["average"]
        if price is None:
            raise NoFuelData("No fuel prices are loaded. Run manage.py import_fuel_prices.")
    return round(float(price), 3)


def _stations_near(lat: np.ndarray, lng: np.ndarray) -> dict[int, dict]:
    bounds = geometry.padded_bounds(lat, lng, settings.ROUTE_CORRIDOR_MILES)
    return {row["id"]: row for row in FuelStation.objects.within_bounds(*bounds).values(*_STATION_FIELDS)}


def _stations_along_route(
    stations: list[dict], lat: np.ndarray, lng: np.ndarray, miles: np.ndarray
) -> list[StationOnRoute]:
    """The stations within the corridor, each with its mile marker along the route."""
    if not stations:
        return []
    station_lat = np.array([s["latitude"] for s in stations])
    station_lng = np.array([s["longitude"] for s in stations])
    dense_lat, dense_lng, dense_miles = geometry.densify(lat, lng, miles, _MATCH_STEP_MILES)
    within, mile, offset = geometry.match_to_route(
        dense_lat, dense_lng, dense_miles, station_lat, station_lng, settings.ROUTE_CORRIDOR_MILES
    )
    return [
        StationOnRoute(
            station_id=station["id"], mile=float(m), price=float(station["retail_price"]), offset_miles=float(o)
        )
        for station, m, o in zip(itertools.compress(stations, within), mile, offset)
    ]


def _fuel_stop(purchase: Purchase, station: FuelStation) -> FuelStop:
    # Pumps quote prices to a tenth of a cent. Charging the price we show keeps every stop's
    # gallons x price = cost checkable by the reader.
    price = round(float(station.retail_price), 3)
    # Rounded up so a stop never buys less than the plan needs, and never shows as "0.00 gal".
    gallons = math.ceil(purchase.gallons * 100 - 1e-9) / 100
    return FuelStop(
        station=station,
        mile=round(purchase.station.mile, 1),
        offset_miles=round(purchase.station.offset_miles, 1),
        price_per_gallon=price,
        gallons=gallons,
        cost=round(gallons * price, 2),
    )
