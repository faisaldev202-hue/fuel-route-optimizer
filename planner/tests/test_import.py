from decimal import Decimal

import pytest
from django.core.management import CommandError, call_command

from planner.models import FuelStation

HEADER = "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"


@pytest.fixture
def coordinates_file(tmp_path):
    path = tmp_path / "city_coordinates.csv"
    path.write_text("city,state,latitude,longitude\nBig Cabin,OK,36.53787,-95.22136\nTomah,WI,43.97858,-90.50402\n")
    return path


def run_import(tmp_path, coordinates_file, rows: str):
    csv_path = tmp_path / "prices.csv"
    csv_path.write_text(HEADER + rows)
    call_command("import_fuel_prices", str(csv_path), coordinates=str(coordinates_file))


@pytest.mark.django_db
def test_imports_stations_with_coordinates_and_normalised_text(tmp_path, coordinates_file):
    run_import(
        tmp_path, coordinates_file, '7,WOODSHED  OF BIG CABIN,"I-44, EXIT 283 & US-69",Big Cabin   ,ok,307,3.00733333\n'
    )

    station = FuelStation.objects.get()
    assert (station.opis_id, station.name, station.city, station.state) == (
        7,
        "WOODSHED OF BIG CABIN",
        "Big Cabin",
        "OK",
    )
    assert station.retail_price == Decimal("3.00733333")
    assert (station.latitude, station.longitude) == (36.53787, -95.22136)


@pytest.mark.django_db
def test_keeps_the_cheapest_row_for_a_station_listed_twice(tmp_path, coordinates_file):
    run_import(tmp_path, coordinates_file, "9,KWIK TRIP,I-94,Tomah,WI,420,3.40\n9,KWIK TRIP,I-94,Tomah,WI,420,3.28\n")

    assert FuelStation.objects.get(opis_id=9).retail_price == Decimal("3.28")


@pytest.mark.django_db
def test_skips_rows_with_unknown_city_or_invalid_values(tmp_path, coordinates_file):
    run_import(
        tmp_path,
        coordinates_file,
        "1,A,I-1,Nowhere,ZZ,1,3.00\n"
        "2,B,I-1,Tomah,WI,1,not-a-price\n"
        "3,C,I-1,Tomah,WI,1,-1\n"
        "4,D,I-1,Tomah,WI,1,NaN\n"
        "5,E,I-1,Tomah,WI,1,3.10\n",
    )

    assert list(FuelStation.objects.values_list("opis_id", flat=True)) == [5]


@pytest.mark.django_db
def test_reimport_replaces_previous_data(tmp_path, coordinates_file):
    run_import(tmp_path, coordinates_file, "1,OLD,I-1,Tomah,WI,1,3.00\n")
    run_import(tmp_path, coordinates_file, "2,NEW,I-1,Tomah,WI,1,3.00\n")

    assert list(FuelStation.objects.values_list("name", flat=True)) == ["NEW"]


@pytest.mark.django_db
def test_refuses_a_file_without_valid_rows_and_keeps_existing_data(tmp_path, coordinates_file):
    run_import(tmp_path, coordinates_file, "1,KEEP,I-1,Tomah,WI,1,3.00\n")

    with pytest.raises(CommandError, match="No valid stations"):
        run_import(tmp_path, coordinates_file, "2,BAD,I-1,Nowhere,ZZ,1,3.00\n")

    assert list(FuelStation.objects.values_list("name", flat=True)) == ["KEEP"]


@pytest.mark.django_db
def test_rejects_a_file_with_missing_columns(tmp_path, coordinates_file):
    csv_path = tmp_path / "prices.csv"
    csv_path.write_text("id,name\n1,A\n")

    with pytest.raises(CommandError, match="missing columns"):
        call_command("import_fuel_prices", str(csv_path), coordinates=str(coordinates_file))


@pytest.mark.django_db
def test_skips_rows_a_database_or_the_optimizer_would_choke_on(tmp_path, coordinates_file):
    run_import(
        tmp_path,
        coordinates_file,
        "1,TOO DEAR,I-1,Tomah,WI,1,123.45\n"
        "2,FREE FUEL,I-1,Tomah,WI,1,0.000000001\n"
        "-3,NEGATIVE ID,I-1,Tomah,WI,1,3.00\n"
        "4,SHORT ROW,I-1,Tomah\n"
        "5,BAD STATE,I-1,Tomah,WIS,1,3.00\n"
        "2147483648,ID TOO BIG FOR POSTGRES,I-1,Tomah,WI,1,3.00\n"
        "7,RACK ID TOO BIG,I-1,Tomah,WI,2147483648,3.00\n"
        "6,FINE,,Tomah,WI,1,3.10\n",
    )

    assert list(FuelStation.objects.values_list("name", "address")) == [("FINE", "")]


@pytest.mark.parametrize(
    "content",
    [
        (HEADER + "1,CAF\xc9,I-1,Tomah,WI,1,3.00\n").encode("latin-1"),
        (HEADER + '1,"' + "X" * 200_000 + '",I-1,Tomah,WI,1,3.00\n').encode(),
    ],
    ids=["not-utf8", "field-over-csv-limit"],
)
@pytest.mark.django_db
def test_rejects_an_unreadable_file_and_keeps_existing_data(tmp_path, coordinates_file, content):
    run_import(tmp_path, coordinates_file, "1,KEEP,I-1,Tomah,WI,1,3.00\n")
    csv_path = tmp_path / "unreadable.csv"
    csv_path.write_bytes(content)

    with pytest.raises(CommandError, match="not a readable UTF-8 CSV"):
        call_command("import_fuel_prices", str(csv_path), coordinates=str(coordinates_file))

    assert list(FuelStation.objects.values_list("name", flat=True)) == ["KEEP"]


def test_rejects_a_malformed_coordinates_file(tmp_path):
    bad = tmp_path / "coords.csv"
    bad.write_text("town,lat\nTomah,43.9\n")
    prices = tmp_path / "prices.csv"
    prices.write_text(HEADER)

    with pytest.raises(CommandError, match="not a valid"):
        call_command("import_fuel_prices", str(prices), coordinates=str(bad))
