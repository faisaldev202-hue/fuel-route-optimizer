import math
import random

import pytest

from planner.exceptions import NoFeasiblePlan
from planner.optimizer import StationOnRoute, plan_fuel_stops

RANGE, MPG = 500.0, 10.0


def station(station_id, mile, price):
    return StationOnRoute(station_id=station_id, mile=mile, price=price)


def plan(stations, trip, penalty=0.0, range_miles=RANGE):
    return plan_fuel_stops(stations, trip_miles=trip, range_miles=range_miles, mpg=MPG, stop_penalty=penalty)


def objective(purchases, penalty):
    return sum(p.gallons * p.station.price for p in purchases) + penalty * len(purchases)


def assert_drivable(purchases, trip, range_miles=RANGE):
    """Replay the plan: the tank never runs dry, never overflows, and the fuel lasts to the end."""
    fuel, position = range_miles, 0.0
    for purchase in purchases:
        assert purchase.station.mile >= position
        fuel -= purchase.station.mile - position
        assert fuel >= -1e-6, f"ran dry before mile {purchase.station.mile}"
        assert purchase.gallons > 0
        fuel += purchase.gallons * MPG
        assert fuel <= range_miles + 1e-6, f"overfilled at mile {purchase.station.mile}"
        position = purchase.station.mile
    assert fuel >= trip - position - 1e-6, "ran dry before the destination"


def test_no_stop_when_one_tank_covers_the_trip():
    assert plan([station(1, 100, 3.0)], trip=500) == []


def test_picks_the_cheapest_station_that_can_finish_the_trip():
    stations = [station(1, 150, 3.50), station(2, 300, 3.10), station(3, 450, 2.90)]

    purchases = plan(stations, trip=800)

    assert [p.station.station_id for p in purchases] == [3]
    assert purchases[0].gallons == pytest.approx(30.0)


def test_buys_only_enough_at_an_expensive_stop_to_reach_a_cheaper_one():
    stations = [station(1, 400, 5.00), station(2, 800, 2.00)]

    purchases = plan(stations, trip=1300)

    # Filling up at the $5 stop would cost $280; buying just enough to reach the $2 one costs $250.
    assert [(p.station.station_id, round(p.gallons, 6)) for p in purchases] == [(1, 30.0), (2, 50.0)]
    assert objective(purchases, 0) == pytest.approx(250.0)


def test_fills_up_at_a_cheap_stop_before_expensive_ones():
    stations = [station(1, 300, 2.00), station(2, 700, 4.00)]

    purchases = plan(stations, trip=1100)

    assert [(p.station.station_id, round(p.gallons, 6)) for p in purchases] == [(1, 30.0), (2, 30.0)]


def test_stop_penalty_trades_extra_stops_against_fuel_savings():
    stations = [station(1, 200, 2.00), station(2, 500, 3.00), station(3, 650, 2.00)]

    cheapest = plan(stations, trip=1000, penalty=0)
    fewest = plan(stations, trip=1000, penalty=1000)

    assert [p.station.station_id for p in cheapest] == [1, 3]
    assert [p.station.station_id for p in fewest] == [2]


def test_only_cheapest_station_at_the_same_position_is_considered():
    stations = [station(1, 400, 3.50), station(2, 400, 3.10)]

    assert [p.station.station_id for p in plan(stations, trip=700)] == [2]


def test_stations_past_the_destination_are_ignored():
    stations = [station(1, 400, 3.0), station(2, 950, 1.0)]

    assert [p.station.station_id for p in plan(stations, trip=800)] == [1]


@pytest.mark.parametrize(
    ("stations", "trip"),
    [
        ([station(1, 11.732, 3.0), station(2, 511.732, 3.0)], 961.732),
        ([station(1, 209.1, 3.0)], 709.1),
        ([station(1, 0.1 + 0.2, 3.0), station(2, 500.3, 2.0)], 1000.3),
    ],
    ids=["tie-between-stations", "tie-to-destination", "tie-after-float-sum"],
)
def test_stations_exactly_one_tank_apart_are_reachable(stations, trip):
    purchases = plan(stations, trip=trip)

    assert_drivable(purchases, trip)
    assert sum(p.gallons for p in purchases) == pytest.approx((trip - RANGE) / MPG)


@pytest.mark.parametrize(
    ("stations", "trip", "gap"),
    [
        ([], 900, (0, 900)),
        ([station(1, 520, 3.0)], 900, (0, 520)),
        ([station(1, 300, 3.0), station(2, 900, 3.0)], 1200, (300, 900)),
        ([station(1, 400, 3.0)], 1000, (400, 1000)),
    ],
    ids=["no-stations", "first-station-out-of-range", "gap-mid-route", "gap-before-destination"],
)
def test_reports_the_stretch_longer_than_one_tank(stations, trip, gap):
    with pytest.raises(NoFeasiblePlan) as error:
        plan(stations, trip=trip)

    assert (error.value.gap_start_mile, error.value.gap_end_mile) == gap


def exhaustive_optimum(stations, trip, tank, penalty):
    """True optimum by trying every whole-mile purchase at every station: a model-free oracle.

    With whole-mile positions the optimal purchases are whole miles too (they are differences of
    positions and the tank size), so searching integer fuel levels loses nothing.
    """
    cost_at_level = {tank: 0.0}
    position = 0
    for stop in sorted(stations, key=lambda s: s.mile):
        gap = stop.mile - position
        arrived = {level - gap: cost for level, cost in cost_at_level.items() if level >= gap}
        cost_at_level = {}
        for level, cost in arrived.items():
            for buy in range(0, tank - level + 1):
                total = cost + buy * stop.price / MPG + (penalty if buy else 0.0)
                if total < cost_at_level.get(level + buy, math.inf):
                    cost_at_level[level + buy] = total
        position = stop.mile
    return min((cost for level, cost in cost_at_level.items() if level >= trip - position), default=math.inf)


@pytest.mark.parametrize("seed", range(300))
def test_matches_exhaustive_search_on_random_routes(seed):
    rng = random.Random(seed)
    tank = 20
    trip = rng.randint(tank + 1, 4 * tank)
    stations = [station(i, rng.randint(0, trip), round(rng.uniform(2.5, 4.5), 2)) for i in range(rng.randint(1, 8))]
    penalty = rng.choice([0.0, 0.3, 1.0, 3.0])

    expected = exhaustive_optimum(stations, trip, tank, penalty)
    if expected == math.inf:
        with pytest.raises(NoFeasiblePlan):
            plan(stations, trip, penalty, range_miles=tank)
        return

    purchases = plan(stations, trip, penalty, range_miles=tank)
    assert objective(purchases, penalty) == pytest.approx(expected)
    assert_drivable(purchases, trip, range_miles=tank)


@pytest.mark.parametrize("seed", range(100))
def test_plans_are_drivable_with_fractional_miles(seed):
    rng = random.Random(seed)
    trip = rng.uniform(600, 3000)
    stations = [station(i, rng.uniform(0, trip), rng.uniform(2.5, 4.5)) for i in range(rng.randint(5, 60))]
    # Plant exact one-tank spacings, the float edge case that once broke the planner.
    stations += [station(100 + i, s.mile + RANGE, s.price) for i, s in enumerate(stations[:3]) if s.mile + RANGE < trip]

    try:
        purchases = plan(stations, trip, penalty=rng.choice([0.0, 15.0]))
    except NoFeasiblePlan:
        return
    assert_drivable(purchases, trip)
    assert sum(p.gallons for p in purchases) == pytest.approx((trip - RANGE) / MPG)
