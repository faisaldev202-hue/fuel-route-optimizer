"""The offline builder that gives each dataset city a coordinate."""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_city_coordinates.py"
spec = importlib.util.spec_from_file_location("build_city_coordinates", SCRIPT)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

# (feature class rank, is alternate name, -population, lat, lng), as load_gazetteer stores them.
WILDWOOD_DADE = (0, False, 0, 34.98, -85.43)
WILDWOOD_COAST = (0, False, 0, 31.82, -81.62)


def test_a_single_candidate_is_used():
    assert builder.pick([WILDWOOD_DADE]) == (34.98, -85.43)


def test_equally_ranked_places_far_apart_are_left_unmatched():
    # Nothing tells the two apart, so either pick could put stations hundreds of miles off.
    assert builder.pick([WILDWOOD_DADE, WILDWOOD_COAST]) is None


def test_population_breaks_the_tie():
    populated = (0, False, -5000, 31.82, -81.62)

    assert builder.pick([WILDWOOD_DADE, populated]) == (31.82, -81.62)


def test_equally_ranked_places_close_together_are_the_same_town():
    nearby = (0, False, 0, 35.0, -85.45)

    assert builder.pick([WILDWOOD_DADE, nearby]) in {(34.98, -85.43), (35.0, -85.45)}


def test_a_far_tie_behind_a_near_duplicate_still_counts():
    nearby = (0, False, 0, 35.0, -85.45)
    far_north = (0, False, 0, 37.2, -85.43)  # sorts after both, about 150 miles away

    assert builder.pick([WILDWOOD_DADE, nearby, far_north]) is None


def test_tied_places_that_are_each_close_to_the_first_but_far_apart_are_left_unmatched():
    # Both about 11 miles from the best-ranked one, but 17 miles from each other.
    first, north_west, north_east = (0, False, 0, 35.0, -85.4), (0, False, 0, 35.1, -85.55), (0, False, 0, 35.1, -85.25)

    assert builder.pick([north_west, first, north_east]) is None
