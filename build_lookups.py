"""
build_lookups.py - Build the small lookup file the Streamlit dashboard reads.

What this script does, in order:
  1. Open data/flights.duckdb read-only (this script never changes it).
  2. Read three lists out of the star schema built in 04_build_schema.ipynb:
       - carriers: every airline in dim_carrier, code + name    (e.g. "DL" -> "Delta Air Lines Inc.")
       - airports: every airport in dim_airport, code + city, state and name
       - routes:   the median distance in miles for every origin -> destination
                   pair that appears in fact_flights            (e.g. "ORD-LGA" -> 733)
  3. Save all three to models/lookups.json.

Why a separate file: the dashboard only needs these few thousand values, not
the 7-million-row database. Saving them once means the dashboard starts fast
and works on a machine that has no copy of data/flights.duckdb.

Run it from a terminal with:   python build_lookups.py
(Run 04_build_schema.ipynb first, so the database and its tables exist.)
"""

# --- Imports -----------------------------------------------------------------
import json                # writes lookups.json
from pathlib import Path   # handles file paths so they work on Windows and Mac/Linux

import duckdb              # reads the flights database

# --- Fixed settings -------------------------------------------------------------
# Path(__file__).parent is the folder this script is saved in (the repo root).
# Building paths from it means the script works no matter which folder you
# run it from.
REPO_ROOT = Path(__file__).parent
DB_PATH = REPO_ROOT / "data" / "flights.duckdb"
MODELS_DIR = REPO_ROOT / "models"
LOOKUPS_PATH = MODELS_DIR / "lookups.json"

# dim_carrier only holds airlines that appear in fact_flights (see 04), so every
# airline listed here is one the model was trained on.
CARRIERS_QUERY = """
    SELECT carrier_code, carrier_name
    FROM dim_carrier
    ORDER BY carrier_name
"""

# dim_airport also only holds airports that appear in fact_flights. city and
# state are NULL for the rare description that couldn't be parsed (see 04).
AIRPORTS_QUERY = """
    SELECT airport_code, city, state, airport_name
    FROM dim_airport
    ORDER BY airport_code
"""

# One row per route. Every flight on a route has the same distance in this data,
# so the median is simply that distance; MEDIAN just makes it safe if BTS ever
# reports two slightly different values for one route.
# All flights are used (cancelled and diverted too): distance is known for
# every scheduled flight, whatever happened to it.
ROUTES_QUERY = """
    SELECT origin_airport, dest_airport, MEDIAN(distance) AS distance
    FROM fact_flights
    GROUP BY origin_airport, dest_airport
    ORDER BY origin_airport, dest_airport
"""


def route_key(origin, dest):
    """Return the key one route is saved under, e.g. route_key("ORD", "LGA") -> "ORD-LGA".

    dashboard.py builds its keys the same way, so the two must stay in step.
    """
    return f"{origin}-{dest}"


def main():
    # read_only=True: this script never changes the database, and it means the
    # file can still be open in a notebook while this runs.
    print("Reading", DB_PATH)
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        # fetchall() returns a list of tuples, one per row.
        carrier_rows = con.execute(CARRIERS_QUERY).fetchall()
        airport_rows = con.execute(AIRPORTS_QUERY).fetchall()
        route_rows = con.execute(ROUTES_QUERY).fetchall()
    finally:
        con.close()

    lookups = {
        "carriers": [{"code": code, "name": name} for code, name in carrier_rows],
        "airports": [
            {"code": code, "city": city, "state": state, "name": name}
            for code, city, state, name in airport_rows
        ],
        # float(): DuckDB's MEDIAN can come back as a Decimal, which json can't write.
        "routes": {route_key(origin, dest): float(distance) for origin, dest, distance in route_rows},
    }

    # Quick checks so a broken database is caught here, not in the dashboard.
    assert lookups["carriers"], "no carriers found - was 04_build_schema.ipynb run?"
    assert lookups["airports"], "no airports found - was 04_build_schema.ipynb run?"
    assert all(d > 0 for d in lookups["routes"].values()), "a route has a distance of 0 or less"

    MODELS_DIR.mkdir(exist_ok=True)
    LOOKUPS_PATH.write_text(json.dumps(lookups, indent=1), encoding="utf-8")

    size_kb = LOOKUPS_PATH.stat().st_size / 1024
    print(f"Saved {LOOKUPS_PATH} ({size_kb:,.0f} KB): "
          f"{len(lookups['carriers'])} carriers, {len(lookups['airports'])} airports, "
          f"{len(lookups['routes']):,} routes")


# This block only runs when you start the file directly (python build_lookups.py),
# not when another file imports it.
if __name__ == "__main__":
    main()
