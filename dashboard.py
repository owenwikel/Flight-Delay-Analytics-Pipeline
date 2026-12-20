"""
dashboard.py - A Streamlit page that predicts the delay risk of one flight.

What this page does, in order:
  1. Load models/lookups.json (from build_lookups.py) for the airline and
     airport dropdowns and the route distances, and models/model_info.json
     (from train_model.py) for the average delay rate.
  2. Let the user pick an airline, origin, destination, flight date and
     scheduled departure hour, in plain words (names, not codes).
  3. Work out the model's inputs from those choices:
       - day_of_week and is_holiday from the date, the same way dim_date does
         in 04_build_schema.ipynb
       - distance from the route, or typed in by the user if the route never
         appeared in the data
  4. Send them to the running FastAPI app (POST /predict) and show the answer
     as a percentage, next to the average delay rate for context.

The page never opens the database: everything it needs is in the two JSON
files, so it runs on any machine that has them.

Start the API first (see Readme.md), then run this page from a terminal with:
    streamlit run dashboard.py
To point it at an API somewhere else, set API_URL first, e.g. in PowerShell:
    $env:API_URL = "http://127.0.0.1:8080"
"""

# --- Imports -----------------------------------------------------------------
import datetime            # the date picker gives back a datetime.date
import json                # reads lookups.json and model_info.json
import os                  # reads the API_URL environment variable
from pathlib import Path   # handles file paths so they work on Windows and Mac/Linux

import pandas as pd        # only for USFederalHolidayCalendar, the same calendar 04 uses
import requests            # sends the flight to the API
import streamlit as st     # draws the page
from pandas.tseries.holiday import USFederalHolidayCalendar

# --- Settings you can change --------------------------------------------------
# Where the FastAPI app is running. The default matches the port in the Dockerfile.
# rstrip("/") so "http://host:8080/" and "http://host:8080" both work.
API_URL = os.environ.get("API_URL", "http://127.0.0.1:8080").rstrip("/")

# How long to wait for the API before giving up, in seconds. One prediction
# takes a few milliseconds, so anything slower means the API is not answering.
API_TIMEOUT = 10

# The flight the page starts on, so it shows something sensible on first load.
# Any of these that isn't in lookups.json is simply ignored.
DEFAULT_CARRIER = "AA"
DEFAULT_ORIGIN = "ORD"
DEFAULT_DEST = "LGA"
DEFAULT_HOUR = 17

# --- Fixed settings -------------------------------------------------------------
# Path(__file__).parent is the folder this script is saved in (the repo root).
# Building paths from it means the page works no matter which folder you
# start it from.
REPO_ROOT = Path(__file__).parent
LOOKUPS_PATH = REPO_ROOT / "models" / "lookups.json"
INFO_PATH = REPO_ROOT / "models" / "model_info.json"


# --- Loading the lookup files ---------------------------------------------------
# @st.cache_data: Streamlit re-runs this whole script every time the user changes
# a widget. Caching means each file is read once, not on every click.
@st.cache_data
def load_json(path):
    """Read one JSON file, or return None if it doesn't exist."""
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def airport_label(airport):
    """Turn one airport from lookups.json into dropdown text.

    Example: "ORD  -  Chicago, IL: Chicago O'Hare International"
    city and state are missing for the rare airport 04 couldn't parse, so the
    label then falls back to just the code and the name.
    """
    if airport["city"] and airport["state"]:
        return f"{airport['code']}  -  {airport['city']}, {airport['state']}: {airport['name']}"
    return f"{airport['code']}  -  {airport['name']}"


def hour_label(hour):
    """Dropdown text for a departure hour. Example: 17 -> "17:00-17:59 (5 PM)"."""
    # 12-hour clock as well, for anyone who doesn't read 24-hour times.
    twelve = hour % 12 or 12            # 0 -> 12, 13 -> 1, ...
    am_pm = "AM" if hour < 12 else "PM"
    return f"{hour:02d}:00-{hour:02d}:59 ({twelve} {am_pm})"


def default_index(options, wanted):
    """Position of `wanted` in `options`, or 0 if it isn't there."""
    return options.index(wanted) if wanted in options else 0


# --- Date features (same rules as dim_date in 04_build_schema.ipynb) ------------
def day_of_week(date):
    """1 = Monday ... 7 = Sunday, the same numbering as dim_date and BTS.

    pandas counts 0 = Monday, so 1 is added, exactly as 04 does.
    """
    return pd.Timestamp(date).day_of_week + 1


@st.cache_data
def federal_holidays(year):
    """Every US federal holiday (observed date) from the year before to the year after.

    Same calendar as 04: when a holiday falls on a weekend, the observed weekday
    is marked instead (July 4, 2026 is a Saturday, so Friday July 3 is marked).
    The range covers three years because an observed date can fall in the year
    before the holiday itself: Jan 1, 2028 is a Saturday, so it is observed on
    Friday Dec 31, 2027.
    """
    return USFederalHolidayCalendar().holidays(
        start=f"{year - 1}-01-01", end=f"{year + 1}-12-31"
    )


def is_holiday(date):
    """True if `date` is a US federal holiday (observed date), like dim_date's is_holiday."""
    return pd.Timestamp(date) in federal_holidays(date.year)


# --- Calling the API -------------------------------------------------------------
def predict(flight):
    """Send one flight to the API and return the delay probability (0 to 1).

    Raises requests.ConnectionError / requests.Timeout if the API can't be
    reached, and requests.HTTPError if it answers with an error (e.g. 422 when
    an input has the wrong type).
    """
    response = requests.post(f"{API_URL}/predict", json=flight, timeout=API_TIMEOUT)
    response.raise_for_status()   # turns a 4xx/5xx answer into an HTTPError
    answer = response.json()
    # app.py names the field "p_delayed". Older builds of the API called it
    # "P-delayed", so that name is still accepted, e.g. from an old Docker image.
    for key in ("p_delayed", "P-delayed"):
        if key in answer:
            return float(answer[key])
    raise ValueError(f"API answer has no delay probability: {answer}")


# --- The page ------------------------------------------------------------------
st.set_page_config(page_title="Flight delay risk", page_icon=":airplane:")
st.title("Flight delay risk")
st.write(
    "Pick a US domestic flight to see the model's estimate of the chance it "
    "arrives **more than 15 minutes late**."
)

lookups = load_json(LOOKUPS_PATH)
model_info = load_json(INFO_PATH)   # optional: only used for the average delay rate

# Without the lookup file there are no dropdowns to show, so stop here with
# instructions instead of a stack trace.
if lookups is None:
    st.error(
        f"Can't find `{LOOKUPS_PATH.relative_to(REPO_ROOT)}`. Build it once with:\n\n"
        "```\npython build_lookups.py\n```"
    )
    st.stop()

# Code -> display text, used by the dropdowns' format_func. The dropdowns hold
# the codes (that's what the API needs) but show the names.
carrier_names = {c["code"]: f"{c['name']} ({c['code']})" for c in lookups["carriers"]}
airport_names = {a["code"]: airport_label(a) for a in lookups["airports"]}
carrier_codes = list(carrier_names)        # already sorted by name in build_lookups.py
airport_codes = list(airport_names)        # already sorted by code
routes = lookups["routes"]

# --- Inputs ------------------------------------------------------------------------
carrier = st.selectbox(
    "Airline",
    carrier_codes,
    index=default_index(carrier_codes, DEFAULT_CARRIER),
    format_func=carrier_names.get,
)

# Two columns side by side. Typing in a dropdown filters it, so "chicago" or
# "ORD" both find O'Hare.
left, right = st.columns(2)
with left:
    origin = st.selectbox(
        "From", airport_codes,
        index=default_index(airport_codes, DEFAULT_ORIGIN),
        format_func=airport_names.get,
    )
with right:
    dest = st.selectbox(
        "To", airport_codes,
        index=default_index(airport_codes, DEFAULT_DEST),
        format_func=airport_names.get,
    )

left, right = st.columns(2)
with left:
    flight_date = st.date_input("Flight date", value=datetime.date.today(), format="YYYY-MM-DD")
with right:
    dep_hour = st.selectbox(
        "Scheduled departure (local time)", list(range(24)),
        index=DEFAULT_HOUR, format_func=hour_label,
    )

# Distance: looked up from the route. Same key format as build_lookups.route_key().
route_distance = routes.get(f"{origin}-{dest}")
if origin == dest:
    distance = None
elif route_distance is not None:
    distance = route_distance
    st.caption(f"Route distance: **{distance:,.0f} miles** (from the flight data).")
else:
    # The model can still score a route it never saw, as long as it gets a distance.
    st.info("This route isn't in the flight data, so please enter its distance.")
    distance = st.number_input("Distance (miles)", min_value=1.0, max_value=6000.0, value=500.0, step=10.0)

# Show the derived date features, so the user can see what the model is told.
dow = day_of_week(flight_date)
holiday = is_holiday(flight_date)
st.caption(
    f"{flight_date:%A}, day {dow} of the week (1 = Monday)"
    + (" - **US federal holiday**" if holiday else "")
)

# --- Prediction -----------------------------------------------------------------
if origin == dest:
    st.warning("Origin and destination are the same airport. Pick two different airports.")
    st.stop()

if st.button("Predict delay risk", type="primary"):
    # Field names and types must match FlightRequest in app.py.
    flight = {
        "carrier_code": carrier,
        "origin_airport": origin,
        "dest_airport": dest,
        "dep_hour": int(dep_hour),
        "distance": float(distance),
        "day_of_week": int(dow),
        "is_holiday": bool(holiday),
    }
    try:
        p_delayed = predict(flight)
    except (requests.ConnectionError, requests.Timeout):
        # Most likely cause by far: the API simply isn't running.
        st.error(
            f"Can't reach the prediction API at **{API_URL}**. Start it first, either with Docker:\n\n"
            "```\ndocker build -t flight-delay-api .\ndocker run --rm -p 8080:8080 flight-delay-api\n```\n"
            "or locally:\n\n"
            "```\nuvicorn app:app --port 8080\n```\n"
            "If it runs somewhere else, set the `API_URL` environment variable before starting this page."
        )
        st.stop()
    except (requests.HTTPError, ValueError) as error:
        # The API answered, but not with a probability: show what it said.
        st.error(f"The API returned an error: {error}")
        st.stop()

    left, right = st.columns(2)
    left.metric("Chance of arriving 15+ min late", f"{p_delayed:.0%}")
    if model_info is not None:
        average = model_info["train_delay_rate"]
        right.metric(
            "Average flight",
            f"{average:.0%}",
            help=(f"Share of flights delayed in the training data "
                  f"({model_info['train_start']} to {model_info['train_end']})."),
        )
        st.write(f"That is **{p_delayed / average:.1f}x** the average delay rate.")
    else:
        right.caption("Run `python train_model.py` to also see the average delay rate here.")

# --- About the model ---------------------------------------------------------------
with st.expander("About this estimate"):
    text = (
        "A gradient boosting model trained on US Bureau of Transportation Statistics "
        "on-time data. It only knows the airline, airports, route distance, departure "
        "hour, day of week and federal holidays. It does **not** know the weather, "
        "air traffic, or whether the incoming plane is late, so treat it as a rough "
        "baseline, not a forecast."
    )
    if model_info is not None:
        text += (
            f"\n\nTrained on {model_info['train_rows']:,} flights from "
            f"{model_info['train_start']} to {model_info['train_end']}; "
            f"ROC AUC {model_info['test_auc']:.2f} on held-out flights from "
            f"{model_info['test_start']} to {model_info['test_end']}."
        )
    st.markdown(text)
    st.caption(f"API: {API_URL}")
