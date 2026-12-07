"""Choose where to refuel along a fixed route, and how much to buy at each stop.

Objective: minimise fuel cost + `stop_penalty` per stop. The vehicle leaves with a full tank. With
no penalty, the cheapest plan makes many tiny stops to save cents (16 stops coast to coast); the
penalty prices in the time each stop costs.

Exactness: some optimal plan only ever does one of three things at a stop (Khuller, Malekian &
Mestre, "To Fill or Not to Fill", 2007): fill the tank, buy just enough to reach the next stop, or
buy just enough to finish. So on arrival the tank is either empty, or holds what is left from the
last fill-up. Two values per station cover every case:

    leave_full[k]    cheapest cost (fuel + penalties) to leave station k with a full tank
    arrive_empty[k]  cheapest cost to reach station k with an empty tank

Stations are processed in mile order. Each relaxes the stations within one or two tanks ahead with
NumPy slices, so the whole plan is O(n * w), where w is the number of stations within one tank.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from .exceptions import NoFeasiblePlan

# Reach comparisons allow this much slack (in miles) so the feasibility check and the DP windows
# agree on float ties, e.g. a station exactly one tank away.
_TOLERANCE_MILES = 1e-6
_FILLED_AFTER_ARRIVING_EMPTY = -2


@dataclass(frozen=True)
class StationOnRoute:
    station_id: int
    mile: float
    price: float
    offset_miles: float = 0.0


@dataclass(frozen=True)
class Purchase:
    station: StationOnRoute
    gallons: float


def plan_fuel_stops(
    stations: Iterable[StationOnRoute],
    trip_miles: float,
    range_miles: float,
    mpg: float,
    stop_penalty: float,
) -> list[Purchase]:
    if trip_miles <= range_miles + _TOLERANCE_MILES:
        return []

    stops = _cheapest_per_position(s for s in stations if s.mile <= trip_miles)
    _raise_on_gap(stops, trip_miles, range_miles)
    return _Planner(stops, trip_miles, range_miles, mpg, stop_penalty).solve()


class _Planner:
    """One DP run. Node 0 is the origin (full tank, sells nothing); node k is stops[k - 1].

    Fuel is measured in miles of driving and priced per mile, which keeps the arithmetic free of MPG.
    """

    def __init__(self, stops: list[StationOnRoute], trip: float, tank: float, mpg: float, penalty: float):
        self.stops, self.trip, self.tank, self.mpg, self.penalty = stops, trip, tank, mpg, penalty
        self.mile = np.array([0.0] + [s.mile for s in stops])
        self.price = np.array([np.inf] + [s.price / mpg for s in stops])  # dollars per mile of fuel

        size = len(self.mile)
        self.leave_full = np.full(size, np.inf)
        self.leave_full[0] = 0.0
        self.arrive_empty = np.full(size, np.inf)
        # Back-pointers. full_from[k]: node last left full, or _FILLED_AFTER_ARRIVING_EMPTY.
        # empty_after_full[m] >= 0: arrived empty after leaving that node full and topping up
        # once on the way; otherwise empty_from_stop[m] is the stop that bought just enough.
        self.full_from = np.full(size, -1)
        self.empty_after_full = np.full(size, -1)
        self.empty_from_stop = np.full(size, -1)
        self.finish = (np.inf, -1, -1)  # (cost, node left full or -1, stop that bought the last fuel)

    def solve(self) -> list[Purchase]:
        for node in range(len(self.mile)):
            # Every edge points forward, so both values for `node` are final by the time we get here.
            self._fill_after_arriving_empty(node)
            self._relax_from_full(node)
            self._relax_from_empty(node)
        if not np.isfinite(self.finish[0]):
            raise RuntimeError("no finishing stop found although the route has no gap longer than a tank")
        return [Purchase(self.stops[node - 1], fuel / self.mpg) for node, fuel in self._purchases()]

    def _reach_end(self, node: int, tanks: int = 1) -> int:
        return bisect_right(self.mile, self.mile[node] + tanks * self.tank + _TOLERANCE_MILES)

    def _first_within_a_tank_of(self, mile: float) -> int:
        return bisect_left(self.mile, mile - self.tank - _TOLERANCE_MILES)

    def _fill_after_arriving_empty(self, k: int) -> None:
        cost = self.arrive_empty[k] + self.tank * self.price[k] + self.penalty
        if cost < self.leave_full[k]:
            self.leave_full[k] = cost
            self.full_from[k] = _FILLED_AFTER_ARRIVING_EMPTY

    def _relax_from_full(self, i: int) -> None:
        if not np.isfinite(self.leave_full[i]):
            return
        lo, hi = i + 1, self._reach_end(i)
        if lo >= hi:
            return
        mile, price = self.mile, self.price

        # Refill: drive to k and fill up again.
        refill = self.leave_full[i] + (mile[lo:hi] - mile[i]) * price[lo:hi] + self.penalty
        better = refill < self.leave_full[lo:hi]
        self.leave_full[lo:hi][better] = refill[better]
        self.full_from[lo:hi][better] = i

        # Top up once at the cheapest k in range, just enough to reach m (beyond one tank) empty.
        # For m, eligible stops start at the first one within a tank of m and end at the edge of
        # i's range; the suffix minimum gives each m's cheapest eligible price in one pass.
        far_lo, far_hi = hi, self._reach_end(i, tanks=2)
        if far_lo < far_hi:
            targets = np.arange(far_lo, far_hi)
            first = np.maximum(lo, np.searchsorted(mile, mile[targets] - self.tank - _TOLERANCE_MILES))
            cheapest_from = np.minimum.accumulate(price[lo:hi][::-1])[::-1]
            eligible = first < hi
            targets, first = targets[eligible], first[eligible]
            top_up = (
                self.leave_full[i] + (mile[targets] - mile[i] - self.tank) * cheapest_from[first - lo] + self.penalty
            )
            better = top_up < self.arrive_empty[targets]
            self.arrive_empty[targets[better]] = top_up[better]
            self.empty_after_full[targets[better]] = i

        # Finish: top up once, just enough, at the cheapest stop within a tank of the destination.
        still_needed = self.trip - mile[i] - self.tank
        final_lo = max(lo, self._first_within_a_tank_of(self.trip))
        if still_needed > _TOLERANCE_MILES and final_lo < hi:
            k = final_lo + int(np.argmin(price[final_lo:hi]))
            self._offer_finish(self.leave_full[i] + still_needed * price[k] + self.penalty, i, k)

    def _relax_from_empty(self, k: int) -> None:
        if k == 0 or not np.isfinite(self.arrive_empty[k]):
            return
        lo, hi = k + 1, self._reach_end(k)
        just_enough = self.arrive_empty[k] + (self.mile[lo:hi] - self.mile[k]) * self.price[k] + self.penalty
        better = just_enough < self.arrive_empty[lo:hi]
        self.arrive_empty[lo:hi][better] = just_enough[better]
        self.empty_after_full[lo:hi][better] = -1
        self.empty_from_stop[lo:hi][better] = k

        to_finish = self.trip - self.mile[k]
        if to_finish <= self.tank + _TOLERANCE_MILES:
            self._offer_finish(self.arrive_empty[k] + to_finish * self.price[k] + self.penalty, -1, k)

    def _offer_finish(self, cost: float, left_full: int, stop: int) -> None:
        if cost < self.finish[0]:
            self.finish = (cost, left_full, stop)

    def _purchases(self) -> list[tuple[int, float]]:
        """Walk the back-pointers from the destination: (node, miles of fuel bought), in route order."""
        mile = self.mile
        _, left_full, stop = self.finish
        if left_full >= 0:
            bought = [(stop, self.trip - mile[left_full] - self.tank)]
            state, node = "full", left_full
        else:
            bought = [(stop, self.trip - mile[stop])]
            state, node = "empty", stop

        while not (state == "full" and node == 0):
            if state == "full":
                source = self.full_from[node]
                if source == _FILLED_AFTER_ARRIVING_EMPTY:
                    bought.append((node, self.tank))
                    state = "empty"
                else:
                    bought.append((node, mile[node] - mile[source]))
                    node = source
            elif (i := self.empty_after_full[node]) >= 0:
                lo = max(i + 1, self._first_within_a_tank_of(mile[node]))
                hi = self._reach_end(i)
                k = lo + int(np.argmin(self.price[lo:hi]))
                bought.append((k, mile[node] - mile[i] - self.tank))
                state, node = "full", i
            else:
                k = self.empty_from_stop[node]
                bought.append((k, mile[node] - mile[k]))
                node = k
        return bought[::-1]


def _cheapest_per_position(stations: Iterable[StationOnRoute]) -> list[StationOnRoute]:
    """Sort by mile and keep only the cheapest station at each mile: the others can never be better."""
    result: list[StationOnRoute] = []
    for station in sorted(stations, key=lambda s: (s.mile, s.price)):
        if not result or station.mile != result[-1].mile:
            result.append(station)
    return result


def _raise_on_gap(stops: list[StationOnRoute], trip_miles: float, range_miles: float) -> None:
    """A plan exists exactly when no stretch between origin, stations and destination exceeds one tank."""
    positions = [0.0] + [s.mile for s in stops] + [trip_miles]
    for start, end in zip(positions, positions[1:]):
        if end - start > range_miles + _TOLERANCE_MILES:
            raise NoFeasiblePlan(start, end, range_miles)
