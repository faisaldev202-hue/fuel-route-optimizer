"""Build data/city_coordinates.csv: one (city, state) -> (lat, lng) row per city in the fuel-price file.

The fuel-price dataset has no coordinates and its addresses are highway exits ("I-44, EXIT 283"),
which street geocoders resolve poorly. Geocoding every station against a live API would also take
thousands of calls. Instead we match each station's city and state against the GeoNames gazetteer
offline, once, and commit the result.

Usage (GeoNames dumps from https://download.geonames.org/export/dump/, CC BY 4.0):
    python scripts/build_city_coordinates.py data/fuel-prices.csv US.txt CA.txt \
        --output data/city_coordinates.csv
"""

import argparse
import csv
import math
import re
import sys
from collections import defaultdict

# GeoNames stores Canadian provinces as numeric admin1 codes; the fuel file uses postal abbreviations.
CANADA_ADMIN1 = {
    "01": "AB",
    "02": "BC",
    "03": "MB",
    "04": "NB",
    "05": "NL",
    "07": "NS",
    "08": "ON",
    "09": "PE",
    "10": "QC",
    "11": "SK",
    "12": "YT",
    "13": "NT",
    "14": "NU",
}

# Tried in order: populated places first, then admin areas (townships) and localities,
# which is where many rural truck stops are listed.
FEATURE_CLASS_PRIORITY = ("P", "A", "L")

ABBREVIATIONS = {
    "saint": "st",
    "sainte": "ste",
    "fort": "ft",
    "mount": "mt",
    "port": "pt",
    "n": "north",
    "s": "south",
    "e": "east",
    "w": "west",
}


def normalize(name: str) -> str:
    name = name.lower().replace(".", " ").replace("'", "").replace("-", " ")
    words = [ABBREVIATIONS.get(word, word) for word in re.split(r"\s+", name.strip())]
    # Joined without spaces so "Mc Lean" matches "McLean" and "Brookpark" matches "Brook Park".
    return "".join(words)


def load_gazetteer(paths):
    """Return {(normalized name, state): [(class rank, is alternate name, -population, lat, lng)]}."""
    index = defaultdict(list)
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                cols = line.rstrip("\n").split("\t")
                feature_class, country, admin1 = cols[6], cols[8], cols[10]
                if feature_class not in FEATURE_CLASS_PRIORITY:
                    continue
                state = CANADA_ADMIN1.get(admin1) if country == "CA" else admin1
                if not state:
                    continue
                rank = FEATURE_CLASS_PRIORITY.index(feature_class)
                lat, lng, population = float(cols[4]), float(cols[5]), int(cols[14] or 0)
                primary = {normalize(cols[1]), normalize(cols[2])}
                for name in primary:
                    index[(name, state)].append((rank, False, -population, lat, lng))
                if feature_class == "P":
                    for alt in cols[3].split(","):
                        alt_name = normalize(alt)
                        if alt_name and alt_name not in primary:
                            index[(alt_name, state)].append((rank, True, -population, lat, lng))
    return index


# Equally ranked places further apart than this are different towns, not one town listed twice.
SAME_PLACE_MILES = 15


def _miles_apart(a: tuple, b: tuple) -> float:
    (lat1, lng1), (lat2, lng2) = (map(math.radians, a[-2:]), map(math.radians, b[-2:]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * 3958.8 * math.asin(math.sqrt(h))


def pick(candidates: list[tuple]) -> tuple[float, float] | None:
    """The best-ranked candidate's (lat, lng), or None when nothing tells two far-apart places apart."""
    best = min(candidates)
    tied = [candidate for candidate in candidates if candidate[:3] == best[:3]]
    if any(_miles_apart(a, b) > SAME_PLACE_MILES for i, a in enumerate(tied) for b in tied[i + 1 :]):
        return None
    return best[-2], best[-1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("fuel_csv")
    parser.add_argument("geonames", nargs="+", help="GeoNames country dump(s), e.g. US.txt CA.txt")
    parser.add_argument("--output", default="data/city_coordinates.csv")
    args = parser.parse_args()

    with open(args.fuel_csv, newline="", encoding="utf-8") as fh:
        cities = sorted({(row["City"].strip(), row["State"].strip()) for row in csv.DictReader(fh)})

    gazetteer = load_gazetteer(args.geonames)
    matched, unmatched = [], []
    for city, state in cities:
        location = pick(gazetteer[key]) if (key := (normalize(city), state)) in gazetteer else None
        if location:
            matched.append((city, state, round(location[0], 5), round(location[1], 5)))
        else:
            unmatched.append((city, state))

    with open(args.output, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["city", "state", "latitude", "longitude"])
        writer.writerows(matched)

    print(f"matched {len(matched)}/{len(cities)} cities -> {args.output}")
    if unmatched:
        print(f"{len(unmatched)} unmatched (their stations are skipped on import):")
        for city, state in unmatched:
            print(f"  {city}, {state}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
