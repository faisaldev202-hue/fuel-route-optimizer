from django.db import models


class FuelStationQuerySet(models.QuerySet):
    def within_bounds(self, min_lat: float, max_lat: float, min_lng: float, max_lng: float):
        return self.filter(latitude__range=(min_lat, max_lat), longitude__range=(min_lng, max_lng))


class FuelStation(models.Model):
    opis_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    rack_id = models.PositiveIntegerField()
    retail_price = models.DecimalField(max_digits=10, decimal_places=8)
    latitude = models.FloatField()
    longitude = models.FloatField()

    objects = FuelStationQuerySet.as_manager()

    class Meta:
        indexes = [models.Index(fields=["latitude", "longitude"], name="station_lat_lng_idx")]
        constraints = [
            models.CheckConstraint(condition=models.Q(retail_price__gt=0), name="station_price_positive"),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state})"
