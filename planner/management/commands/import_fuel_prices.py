import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from planner.models import FuelStation

DATA_DIR = Path(settings.BASE_DIR) / "data"
REQUIRED_COLUMNS = {"OPIS Truckstop ID", "Truckstop Name", "Address", "City", "State", "Rack ID", "Retail Price"}
PRICE_STEP = Decimal("0.00000001")  # FuelStation.retail_price has 8 decimal places
# Dollars per gallon. Anything outside this is a data error, and a near-zero price would win every plan.
PLAUSIBLE_PRICE = (Decimal("0.50"), Decimal("20.00"))
MAX_ID = 2_147_483_647  # PositiveIntegerField is a 32-bit integer column on PostgreSQL


class Command(BaseCommand):
    help = (
        "Replace all fuel stations with the rows of a fuel-price CSV. Coordinates come from "
        "data/city_coordinates.csv (see scripts/build_city_coordinates.py)."
    )

    def add_arguments(self, parser):
        parser.add_argument("csv_path", nargs="?", default=DATA_DIR / "fuel-prices.csv", type=Path)
        parser.add_argument("--coordinates", default=DATA_DIR / "city_coordinates.csv", type=Path)

    def handle(self, *args, csv_path, coordinates, **options):
        # call_command() passes options through without argparse's `type=Path` conversion.
        city_coordinates = _load_city_coordinates(Path(coordinates))
        stations: dict[int, FuelStation] = {}
        invalid = no_coordinates = 0

        for row in _read_rows(Path(csv_path)):
            try:
                fields = _parse_row(row)
            except (ValueError, InvalidOperation):
                invalid += 1
                continue
            location = city_coordinates.get((fields["city"].lower(), fields["state"]))
            if location is None:
                no_coordinates += 1
                continue

            # The file lists some stations more than once at different prices; plan with the cheapest.
            existing = stations.get(fields["opis_id"])
            if existing is None or fields["retail_price"] < existing.retail_price:
                stations[fields["opis_id"]] = FuelStation(**fields, latitude=location[0], longitude=location[1])

        if not stations:
            raise CommandError("No valid stations found; the existing data was left untouched.")

        with transaction.atomic():
            FuelStation.objects.all().delete()
            FuelStation.objects.bulk_create(stations.values(), batch_size=2000)

        self.stdout.write(self.style.SUCCESS(f"Imported {len(stations)} stations."))
        if invalid or no_coordinates:
            self.stdout.write(
                f"Skipped {invalid} rows with invalid values and {no_coordinates} rows with no known city."
            )


def _parse_row(row: dict) -> dict:
    """Validated model fields for one CSV row. Raises ValueError (or InvalidOperation) if any is bad."""

    def text(column: str, max_length: int, required: bool = True) -> str:
        value = " ".join((row.get(column) or "").split())  # csv yields None for missing trailing cells
        if (required and not value) or len(value) > max_length:
            raise ValueError(f"bad {column!r}")
        return value

    price = Decimal(text("Retail Price", 20)).quantize(PRICE_STEP)
    if not PLAUSIBLE_PRICE[0] <= price <= PLAUSIBLE_PRICE[1]:
        raise ValueError(f"implausible price {price}")
    opis_id, rack_id = int(text("OPIS Truckstop ID", 10)), int(text("Rack ID", 10))
    if not (0 < opis_id <= MAX_ID and 0 <= rack_id <= MAX_ID):
        raise ValueError("id out of range")
    state = text("State", 2).upper()
    if len(state) != 2:
        raise ValueError(f"bad state {state!r}")
    return {
        "opis_id": opis_id,
        "name": text("Truckstop Name", 255),
        "address": text("Address", 255, required=False),
        "city": text("City", 100),
        "state": state,
        "rack_id": rack_id,
        "retail_price": price,
    }


def _read_rows(path: Path):
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
            if missing:
                raise CommandError(f"{path} is missing columns: {', '.join(sorted(missing))}")
            yield from reader
    except FileNotFoundError as exc:
        raise CommandError(f"File not found: {path}") from exc
    except (UnicodeDecodeError, csv.Error) as exc:
        raise CommandError(f"{path} is not a readable UTF-8 CSV file: {exc}") from exc


def _load_city_coordinates(path: Path) -> dict[tuple[str, str], tuple[float, float]]:
    try:
        with path.open(newline="", encoding="utf-8") as fh:
            return {
                (" ".join(row["city"].split()).lower(), row["state"]): (float(row["latitude"]), float(row["longitude"]))
                for row in csv.DictReader(fh)
            }
    except FileNotFoundError as exc:
        raise CommandError(f"Coordinates file not found: {path}") from exc
    except (KeyError, TypeError, ValueError, AttributeError, csv.Error) as exc:
        raise CommandError(f"{path} is not a valid city,state,latitude,longitude file") from exc
