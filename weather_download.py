"""
weather_download.py - Download NOAA hourly weather for the top 30 origin airports.

What this script does, in order:
  1. Reads the 30 busiest origin airports (by flight count) from fact_flights
     in data/flights.duckdb.
  2. Downloads two NOAA station lists and matches each airport to one weather
     station, using ICAO code = "K" + airport code (e.g. ORD -> KORD).
     Any airport with 0 or 2+ matching stations is printed and skipped.
  3. Downloads that station's Local Climatological Data (LCD) file for 2025
     and 2026 into data/raw/weather/. Our flights run Aug 2025 to Jul 2026,
     and NOAA stores one file per station per calendar year, so we need both.
  4. Saves the airport -> station table as data/raw/weather/station_map.csv
     so the notebook knows which file belongs to which airport.

Caching: a file already in data/raw/weather/ is skipped, so running the
script again only downloads what is missing.

Run it from a terminal with:   python weather_download.py
(Close any notebook connected to data/flights.duckdb first: DuckDB will not
let this script open the file while another program has it open for writing.)

---------------------------------------------------------------------------
Which NOAA dataset, and why (checked by hand in Dec 2026):

* The original LCD ("version 1", https://www.ncei.noaa.gov/data/local-climatological-data/)
  stops at 2025: the 2026 folder returns 404. So it can't cover Jan-Jul 2026.
* NOAA replaced it with LCD version 2 ("LCDv2"). Its documentation
  (https://www.ncei.noaa.gov/oa/local-climatological-data/v2/doc/lcdv2_DOCUMENTATION.pdf)
  gives the file address used below:  v2/access/<YYYY>/LCD_<station>_<YYYY>.csv
* Two differences from version 1 that matter for us:
    - Stations are named by GHCN ID (e.g. "USW00094846" for O'Hare), not WBAN.
      For US airports the last 5 digits are still the WBAN number.
    - The CSV files are in METRIC units: visibility in km, wind speed in m/s,
      precipitation in mm. (Version 1 used miles, mph and inches.)
  Times are still Local Standard Time with no daylight saving time.
* The LCDv2 station list (lcdv2-station-list.txt) has no ICAO column. The
  GHCNh (Global Historical Climatology Network hourly) station list, which
  LCDv2 is built from, does. So we match ICAO in the GHCNh list, then keep
  only stations that also appear in the LCDv2 list (i.e. have LCD files).
---------------------------------------------------------------------------
"""

# --- Imports -----------------------------------------------------------------
import csv             # reads the station list and writes station_map.csv
import shutil          # copies a download to disk in chunks
import urllib.error    # the error types urllib raises (e.g. "404 Not Found")
import urllib.request  # downloads a file from a URL
from pathlib import Path

import duckdb          # reads the flights database (already used by the notebooks)

# --- Settings you can change --------------------------------------------------
TOP_N = 30                 # how many of the busiest origin airports to cover
YEARS = [2025, 2026]       # calendar-year files needed for Aug 2025 - Jul 2026

# --- Fixed settings -------------------------------------------------------------
REPO_ROOT = Path(__file__).parent
DB_PATH = REPO_ROOT / "data" / "flights.duckdb"
WEATHER_DIR = REPO_ROOT / "data" / "raw" / "weather"

LCD_URL = "https://www.ncei.noaa.gov/oa/local-climatological-data/v2/access/{year}/LCD_{station}_{year}.csv"

# Station lists. Saved into data/raw/weather/ under these names (cached like the data files).
STATION_LISTS = {
    # Has an ICAO column. Columns: GHCN_ID, LATITUDE, LONGITUDE, ELEVATION, STATE, NAME, GSN,
    # (US)HCN_(US)CRN, WMO_ID, ICAO, ISO_CODE
    "ghcnh-station-list.csv":
        "https://www.ncei.noaa.gov/oa/global-historical-climatology-network/hourly/doc/ghcnh-station-list.csv",
    # Every station that has LCDv2 files. Fixed-width text; the first 11 characters are the GHCN ID.
    "lcdv2-station-list.txt":
        "https://www.ncei.noaa.gov/oa/local-climatological-data/v2/doc/lcdv2-station-list.txt",
}

# ICAO codes are "K" + the 3-letter code only in the lower 48 states. Alaska,
# Hawaii and the territories use other prefixes (e.g. HNL is PHNL), so the
# "K" rule doesn't apply there; those airports are reported instead of guessed.
NON_K_STATES = {"AK", "HI", "PR", "VI", "GU", "AS", "MP", "TT"}

HEADERS = {"User-Agent": "Mozilla/5.0 (flight-delay-pipeline weather download script)"}


def get_top_airports(n):
    """Return [(airport_code, state), ...] for the n busiest origin airports, busiest first."""
    # read_only=True: this script only reads, so it never changes the database.
    con = duckdb.connect(str(DB_PATH), read_only=True)
    rows = con.execute("""
        SELECT f.origin_airport, a.state, COUNT(*) AS n_flights
        FROM fact_flights AS f
        LEFT JOIN dim_airport AS a ON f.origin_airport = a.airport_code
        GROUP BY f.origin_airport, a.state
        ORDER BY n_flights DESC, f.origin_airport
        LIMIT ?
    """, [n]).fetchall()
    con.close()
    return [(code, state) for code, state, _ in rows]


def download_file(url, destination):
    """Download `url` to `destination`, writing "<name>.part" first and renaming
    it only when finished, so a half-finished download never looks cached."""
    temp_path = destination.with_name(destination.name + ".part")
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=300) as response, open(temp_path, "wb") as out_file:
        shutil.copyfileobj(response, out_file, length=1024 * 1024)
    temp_path.replace(destination)


def get_cached(url, destination, check_start):
    """Download unless already present. `check_start` is the text the file must
    begin with (its header), so an error page is never saved as data.
    Returns True if the file is ready."""
    if destination.exists():
        print(f"[skip] {destination.name}: already downloaded")
        return True
    print(f"[download] {destination.name}: {url}")
    try:
        download_file(url, destination)
    except urllib.error.HTTPError as error:
        print(f"[ERROR] {destination.name}: NOAA returned HTTP {error.code} ({error.reason}).")
        return False
    except urllib.error.URLError as error:
        print(f"[ERROR] {destination.name}: could not reach NOAA ({error.reason}).")
        return False
    with open(destination, encoding="utf-8", errors="replace") as f:
        first = f.read(len(check_start))
    if first != check_start:
        print(f"[ERROR] {destination.name}: doesn't start with the expected header. Deleted.")
        destination.unlink()
        return False
    size_mb = destination.stat().st_size / 1_000_000
    print(f"[done] {destination.name} ({size_mb:.1f} MB)")
    return True


def match_stations(airports):
    """Match each airport to exactly one LCDv2 station by ICAO code.

    Returns a list of dicts (one per matched airport) and prints every airport
    that had 0 or 2+ matches.
    """
    # 1. GHCN IDs that have LCDv2 files.
    lcd_path = WEATHER_DIR / "lcdv2-station-list.txt"
    with open(lcd_path, encoding="utf-8", errors="replace") as f:
        lcd_ids = {line[:11] for line in f if line.strip()}

    # 2. ICAO -> list of GHCNh stations with that ICAO that also have LCD files.
    by_icao = {}
    with open(WEATHER_DIR / "ghcnh-station-list.csv", encoding="utf-8", errors="replace", newline="") as f:
        for row in csv.DictReader(f):
            icao = row["ICAO"].strip()
            if icao and row["GHCN_ID"] in lcd_ids:
                by_icao.setdefault(icao, []).append(row)

    matched, problems = [], []
    for code, state in airports:
        if state in NON_K_STATES:
            problems.append(f"{code} ({state}): ICAO isn't 'K' + code here, so not matched")
            continue
        icao = "K" + code
        hits = by_icao.get(icao, [])
        if len(hits) != 1:
            names = ", ".join(f"{h['GHCN_ID']} {h['NAME']}" for h in hits) or "none"
            problems.append(f"{code}: {len(hits)} stations with ICAO {icao} ({names})")
            continue
        h = hits[0]
        matched.append({"airport_code": code, "icao": icao, "station": h["GHCN_ID"],
                        "station_name": h["NAME"].strip(),
                        "latitude": h["LATITUDE"], "longitude": h["LONGITUDE"]})

    print(f"\nMatched {len(matched)} of {len(airports)} airports to exactly one station.")
    if problems:
        print("Airports with 0 or 2+ matches (skipped):")
        for p in problems:
            print("  -", p)
    else:
        print("No airport had 0 or 2+ matches.")
    return matched


def run(airports):
    """Everything after choosing the airports (kept separate so it can be tested on its own)."""
    WEATHER_DIR.mkdir(parents=True, exist_ok=True)
    failed = []

    print("Station lists:")
    for file_name, url in STATION_LISTS.items():
        check = "GHCN_ID," if file_name.endswith(".csv") else ""
        if not get_cached(url, WEATHER_DIR / file_name, check):
            failed.append(file_name)
    if failed:
        print("Can't match stations without both station lists. Stopping.")
        return

    matched = match_stations(airports)

    # Save the airport -> station table for the notebook.
    map_path = WEATHER_DIR / "station_map.csv"
    with open(map_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(matched[0].keys()))
        writer.writeheader()
        writer.writerows(matched)
    print(f"Saved {map_path.name} ({len(matched)} rows)\n")

    print("LCD files:")
    jobs = [(m, y) for m in matched for y in YEARS]
    for i, (m, year) in enumerate(jobs, start=1):
        print(f"({i}/{len(jobs)}) {m['airport_code']} ", end="")
        file_name = f"LCD_{m['station']}_{year}.csv"
        url = LCD_URL.format(station=m["station"], year=year)
        if not get_cached(url, WEATHER_DIR / file_name, '"STATION","DATE"'):
            failed.append(file_name)

    print()
    if failed:
        print(f"Finished with problems. Not downloaded: {', '.join(failed)}")
    else:
        print(f"Finished. {len(jobs)} LCD files are in data/raw/weather/.")


def main():
    airports = get_top_airports(TOP_N)
    print(f"Top {len(airports)} origin airports: {' '.join(code for code, _ in airports)}\n")
    run(airports)


if __name__ == "__main__":
    main()
