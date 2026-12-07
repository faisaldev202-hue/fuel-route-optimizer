from django.urls import include, path

from planner.views import FuelRouteMapView

urlpatterns = [
    path("", FuelRouteMapView.as_view(), name="home"),
    path("api/v1/", include("planner.urls")),
]
