class PlanningError(Exception):
    """A request that cannot be planned. `http_status` and `code` tell the API how to report it."""

    http_status = 422
    code = "planning_error"


class LocationNotFound(PlanningError):
    code = "location_not_found"


class NoRouteFound(PlanningError):
    code = "no_route"


class NoFeasiblePlan(PlanningError):
    code = "no_feasible_fuel_plan"

    def __init__(self, gap_start_mile: float, gap_end_mile: float, range_miles: float):
        self.gap_start_mile = gap_start_mile
        self.gap_end_mile = gap_end_mile
        super().__init__(
            f"No fuel station within the vehicle's {range_miles:g}-mile range between mile "
            f"{gap_start_mile:.0f} and mile {gap_end_mile:.0f} of the route."
        )


class NoFuelData(PlanningError):
    http_status = 503
    code = "no_fuel_data"


class UpstreamServiceError(PlanningError):
    http_status = 503
    code = "upstream_unavailable"
