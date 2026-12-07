# Fuel Route Optimizer

A Django REST API that plans a road trip in the USA. Give it a start and a finish and it fetches
the driving route, picks where to refuel so the trip costs the least, and returns the route,
the fuel stops and the total fuel cost. The vehicle has a 500-mile range and gets 10 MPG.

**Stack:** Python, Django 6.1, Django REST Framework, PostgreSQL, Redis, NumPy/SciPy, Docker.
**External services:** OSRM (routing) and Nominatim (geocoding), both free with no API key.

## Quick start

With Docker (PostgreSQL + Redis + app):

```bash
docker compose up --build
open "http://localhost:8000/"
```

Compose runs the migrations and imports the fuel prices on start. The home page has a form that
opens the plan on a map, and links to the JSON API.

Locally (Python 3.12+, SQLite and an in-process cache, no other services needed):

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env && set -a && source .env && set +a
python manage.py migrate
python manage.py import_fuel_prices
python manage.py runserver
```

**Postman:** import `postman/fuel-route-optimizer.postman_collection.json`. It has a few trips and
the error cases, each with assertions. Open the **Visualize** tab on a 200 response to see the map.

## API

`GET /api/v1/route/?start=...&finish=...`

`start` and `finish` take a place (`Dallas, TX`) or coordinates (`32.7767,-96.7970`).
Coordinates skip geocoding.

```bash
curl -G "http://localhost:8000/api/v1/route/" \
  --data-urlencode "start=41.8781,-87.6298" --data-urlencode "finish=29.7604,-95.3698"
```

```jsonc
{
  "start":  { "label": "41.8781,-87.6298", "lat": 41.8781, "lng": -87.6298 },
  "finish": { "label": "29.7604,-95.3698", "lat": 29.7604, "lng": -95.3698 },
  "route": { "distance_miles": 1086.4, "duration_hours": 19.9,
             "geometry": { "type": "LineString", "coordinates": ["..."] } },
  "vehicle": { "range_miles": 500, "reserve_miles": 20.0, "mpg": 10, "tank_gallons": 50.0,
               "starts_with_full_tank": true },
  "fuel_stops": [
    {
      "station": { "opis_id": 69861, "name": "HUCKS FOOD & FUEL #379", "address": "I-57, EXIT 53",
                   "city": "Marion", "state": "IL", "lat": 37.73061, "lng": -88.93313 },
      "mile": 316.7, "distance_from_route_miles": 1.4,
      "price_per_gallon": 2.929, "gallons": 31.42, "cost": 92.03
    }
    // ... 4 more stops
  ],
  "summary": {
    "fuel_stops": 5,
    "total_fuel_cost": 337.81,
    "en_route_fuel_cost": 174.73,
    "starting_fuel_cost": 163.08,
    "starting_fuel_price_per_gallon": 3.399,
    "gallons_purchased": 60.66,
    "gallons_used": 108.64,
    "stations_considered": 187
  },
  "map_url": "http://localhost:8000/api/v1/route/map/?start=41.8781%2C-87.6298&finish=29.7604%2C-95.3698"
}
```

`total_fuel_cost` is all the fuel the trip burns at 10 MPG. The car leaves with a full tank, so it
splits into what the stops charge (`en_route_fuel_cost`) and the fuel used from the starting tank
(`starting_fuel_cost`), priced at the first station on the route.

`GET /api/v1/route/map/?start=...&finish=...` shows the same plan on a Leaflet map.

| Status | `code` | When |
|---|---|---|
| 400 | (field errors) | Missing or invalid input, or start equals finish |
| 422 | `location_not_found` | The place couldn't be found in the USA or Canada |
| 422 | `no_route` | No drivable route between the two points |
| 422 | `no_feasible_fuel_plan` | Part of the route has no station within range. The message says where. |
| 429 | | Rate limit (60 requests a minute per IP by default) |
| 503 | `upstream_unavailable` | OSRM or Nominatim failed or timed out |
| 503 | `no_fuel_data` | No fuel prices are loaded |

## How it works

1. **Route.** Nominatim turns each place into coordinates and OSRM returns the road route. That's
   3 external calls (1 if you pass coordinates, 2 more only if OSRM has to be retried). Results
   are cached in Redis, so repeating a trip makes no external calls.
2. **Stations along the route.** The CSV has no coordinates, so `scripts/build_city_coordinates.py`
   matched each station's city to the GeoNames gazetteer offline, once. Cities it couldn't place
   with confidence (for example two small towns with the same name in one state) are skipped. One
   database query loads the stations near the route, and a KD-tree finds those within 10 miles
   of it and their mile marker.
3. **Choosing the stops** (`planner/optimizer.py`). At any stop, the cheapest plan only ever does
   one of three things: fill the tank, buy just enough to reach the next stop, or buy just enough
   to finish. A dynamic program over the stations in mile order uses that to find the exact
   cheapest plan in a few milliseconds.

A cached coast-to-coast plan (2,794 miles, 459 candidate stations) returns in about 30 ms.

## Assumptions

- The car starts with a full tank and plans to keep 20 miles of fuel in reserve, because stations
  are placed at their city's centre rather than their exact exit. So it plans with 480 miles.
- The default is the cheapest plan. Set `FUEL_STOP_PENALTY_USD` to trade a little fuel cost for
  fewer stops (New York to Los Angeles: 16 stops for $700.59 at $0, or 6 stops for $707.60 at $15).
- Duplicate stations in the CSV keep their cheapest price.
- Some areas have no stations in the data (California has only 8, Alaska none), so trips like San
  Francisco to Miami return a 422 that says where the gap is.
- The public OSRM and Nominatim servers are demo services. Point `OSRM_BASE_URL` and
  `NOMINATIM_BASE_URL` at your own instances in production.

## Configuration

Production (`DJANGO_DEBUG=false`) needs `DJANGO_SECRET_KEY`, `DATABASE_URL` and `REDIS_URL`.
Other settings: `FUEL_STOP_PENALTY_USD` (0), `FUEL_RESERVE_MILES` (20), `ROUTE_CORRIDOR_MILES`
(10), `API_RATE_LIMIT` (60/minute), `TRUSTED_PROXY_COUNT` (0). See `config/settings.py`.

## Tests

```bash
pytest
ruff check . && ruff format --check .
```

72 test functions (502 cases with the generated ones), with no network access. The optimizer is checked against a brute-force search on 300
randomly generated routes, and 100 more random plans are replayed to confirm the tank never runs
dry or overflows.
