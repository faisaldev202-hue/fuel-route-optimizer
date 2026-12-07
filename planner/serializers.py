from django.conf import settings
from rest_framework import serializers

from .geocoding import Location, in_service_area, parse_coordinates
from .models import FuelStation


def _location_or_text(text: str) -> str | Location:
    """Coordinates ("lat,lng") become a Location and skip geocoding; anything else is geocoded later."""
    coordinates = parse_coordinates(text)
    if coordinates is None:
        return text
    lat, lng = coordinates
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise serializers.ValidationError("Coordinates must be 'lat,lng' with -90<=lat<=90 and -180<=lng<=180.")
    if not in_service_area(lat, lng):
        raise serializers.ValidationError(
            "Coordinates are outside the area covered by the fuel-price data (mainland USA and Canada)."
        )
    return Location(lat=lat, lng=lng, label=f"{lat},{lng}")


class TripQuerySerializer(serializers.Serializer):
    start = serializers.CharField(max_length=200, help_text='Place or address ("Dallas, TX"), or "lat,lng".')
    finish = serializers.CharField(max_length=200, help_text='Place or address ("Chicago, IL"), or "lat,lng".')

    def validate_start(self, value: str) -> str | Location:
        return _location_or_text(value)

    def validate_finish(self, value: str) -> str | Location:
        return _location_or_text(value)

    def validate(self, attrs):
        if _same_place(attrs["start"], attrs["finish"]):
            raise serializers.ValidationError("start and finish must be different locations.")
        return attrs


def _same_place(a: str | Location, b: str | Location) -> bool:
    if isinstance(a, Location) and isinstance(b, Location):
        return (a.lat, a.lng) == (b.lat, b.lng)
    if isinstance(a, str) and isinstance(b, str):
        return " ".join(a.lower().split()) == " ".join(b.lower().split())
    return False


class LocationSerializer(serializers.Serializer):
    label = serializers.CharField()
    lat = serializers.FloatField()
    lng = serializers.FloatField()


class FuelStationSerializer(serializers.ModelSerializer):
    lat = serializers.FloatField(source="latitude")
    lng = serializers.FloatField(source="longitude")

    class Meta:
        model = FuelStation
        fields = ["opis_id", "name", "address", "city", "state", "lat", "lng"]


class FuelStopSerializer(serializers.Serializer):
    station = FuelStationSerializer()
    mile = serializers.FloatField()
    distance_from_route_miles = serializers.FloatField(source="offset_miles")
    price_per_gallon = serializers.FloatField()
    gallons = serializers.FloatField()
    cost = serializers.FloatField()


class TripPlanSerializer(serializers.Serializer):
    start = LocationSerializer()
    finish = LocationSerializer()
    route = serializers.SerializerMethodField()
    vehicle = serializers.SerializerMethodField()
    fuel_stops = FuelStopSerializer(many=True)
    summary = serializers.SerializerMethodField()

    def get_route(self, plan) -> dict:
        return {
            "distance_miles": round(plan.route.distance_miles, 1),
            "duration_hours": round(plan.route.duration_seconds / 3600, 1),
            "geometry": {"type": "LineString", "coordinates": plan.display_coordinates.round(5).tolist()},
        }

    def get_vehicle(self, plan) -> dict:
        return {
            "range_miles": settings.VEHICLE_RANGE_MILES,
            "reserve_miles": settings.FUEL_RESERVE_MILES,
            "mpg": settings.VEHICLE_MPG,
            "tank_gallons": settings.VEHICLE_RANGE_MILES / settings.VEHICLE_MPG,
            "starts_with_full_tank": True,
        }

    def get_summary(self, plan) -> dict:
        return {
            "fuel_stops": len(plan.fuel_stops),
            "total_fuel_cost": round(plan.total_cost, 2),
            "en_route_fuel_cost": round(plan.en_route_cost, 2),
            "starting_fuel_cost": plan.starting_fuel_cost,
            "starting_fuel_price_per_gallon": plan.starting_fuel_price,
            "gallons_purchased": round(plan.gallons_purchased, 2),
            "gallons_used": round(plan.gallons_used, 2),
            "stations_considered": plan.stations_considered,
        }
