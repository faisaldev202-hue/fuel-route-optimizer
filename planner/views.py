from django.urls import reverse
from rest_framework.renderers import TemplateHTMLRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .exceptions import PlanningError
from .serializers import TripPlanSerializer, TripQuerySerializer
from .services import plan_trip

# Choices for the map page's From/To dropdowns. The API itself takes any place or "lat,lng".
CITY_SUGGESTIONS = [
    "Albuquerque, NM",
    "Atlanta, GA",
    "Austin, TX",
    "Baltimore, MD",
    "Birmingham, AL",
    "Boise, ID",
    "Boston, MA",
    "Charlotte, NC",
    "Chicago, IL",
    "Cincinnati, OH",
    "Cleveland, OH",
    "Columbus, OH",
    "Dallas, TX",
    "Denver, CO",
    "Detroit, MI",
    "El Paso, TX",
    "Houston, TX",
    "Indianapolis, IN",
    "Jacksonville, FL",
    "Kansas City, MO",
    "Las Vegas, NV",
    "Little Rock, AR",
    "Los Angeles, CA",
    "Louisville, KY",
    "Memphis, TN",
    "Miami, FL",
    "Milwaukee, WI",
    "Minneapolis, MN",
    "Nashville, TN",
    "New Orleans, LA",
    "New York, NY",
    "Oklahoma City, OK",
    "Omaha, NE",
    "Orlando, FL",
    "Philadelphia, PA",
    "Phoenix, AZ",
    "Pittsburgh, PA",
    "Portland, OR",
    "Raleigh, NC",
    "Reno, NV",
    "Sacramento, CA",
    "Salt Lake City, UT",
    "San Antonio, TX",
    "San Diego, CA",
    "San Francisco, CA",
    "Seattle, WA",
    "St. Louis, MO",
    "Tampa, FL",
    "Tucson, AZ",
    "Washington, DC",
]


def _map_url(request: Request) -> str:
    return f"{request.build_absolute_uri(reverse('fuel-route-map'))}?{request.query_params.urlencode()}"


class FuelRouteView(APIView):
    """GET /api/v1/route/?start=<place or lat,lng>&finish=<place or lat,lng>

    Returns the driving route as GeoJSON, the cheapest fuel stops along it and the total fuel cost.
    """

    # HEAD would plan a whole trip (up to 3 external calls) only to discard the body.
    http_method_names = ["get"]

    def get(self, request: Request) -> Response:
        query = TripQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            plan = plan_trip(**query.validated_data)
        except PlanningError as exc:
            return Response({"detail": str(exc), "code": exc.code}, status=exc.http_status)
        return Response({**TripPlanSerializer(plan).data, "map_url": _map_url(request)})


class FuelRouteMapView(APIView):
    """GET /api/v1/route/map/?start=...&finish=...: the same plan drawn on an interactive map."""

    http_method_names = ["get"]
    renderer_classes = [TemplateHTMLRenderer]
    template_name = "planner/route_map.html"

    def get(self, request: Request) -> Response:
        # The form in the sidebar shows what was asked, whatever the outcome.
        trip = {"start": request.query_params.get("start", ""), "finish": request.query_params.get("finish", "")}
        response = self._page(request, trip)
        defaults = {"start": "New York, NY", "finish": "Los Angeles, CA"}
        response.data["fields"] = [
            {"name": name, "label": label, "value": trip[name] or defaults[name], "cities": CITY_SUGGESTIONS}
            for name, label in (("start", "From"), ("finish", "To"))
        ]
        return response

    def _page(self, request: Request, trip: dict) -> Response:
        if not any(trip.values()):
            return Response({"trip": trip})  # the home page: an empty map and the form
        query = TripQuerySerializer(data=request.query_params)
        if not query.is_valid():
            messages = [f"{field}: {' '.join(errors)}" for field, errors in query.errors.items()]
            return Response({"trip": trip, "error": "; ".join(messages)}, status=400)
        try:
            plan = plan_trip(**query.validated_data)
        except PlanningError as exc:
            return Response({"trip": trip, "error": str(exc)}, status=exc.http_status)
        return Response({"trip": trip, "plan": TripPlanSerializer(plan).data})
