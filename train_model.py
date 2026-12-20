"""
train_model.py - Train and save the flight delay model for the FastAPI app.

What this script does, in order:
  1. Load every flight with a known delay outcome from data/flights.duckdb,
     using the same query as 06_model.ipynb.
  2. Split it by date, like 06_model.ipynb:
       - training: Aug 2025 through May 2026 (flight_date before 2026-06-01)
       - test:     Jun 2026 through Jul 2026 (held out, scored once)
  3. Fit the same gradient boosting pipeline as 06's pipe_gb on the training
     months and score it once on the test months (ROC AUC).
  4. Save the fitted pipeline to models/flight_delay_gb.joblib, and a small
     models/model_info.json describing it (features, dates, rows, AUC, ...).
  5. Load the saved file back and check it gives exactly the same predictions
     as the model still in memory, for 5 test flights.

The saved file is the whole pipeline (encoder + model), so the app can pass in
the raw 7 feature columns and get a delay probability back.

Run it from a terminal with:   python train_model.py
"""

# --- Imports -----------------------------------------------------------------
import json                # writes model_info.json
from pathlib import Path   # handles file paths so they work on Windows and Mac/Linux

import duckdb              # reads the flights database
import joblib              # saves / loads the fitted pipeline to a file
import numpy as np         # compares the before/after predictions
import pandas as pd        # the query result comes back as a pandas DataFrame
import sklearn             # only used here to record the version number
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OrdinalEncoder

# --- Fixed settings -------------------------------------------------------------
# Path(__file__).parent is the folder this script is saved in (the repo root).
# Building paths from it means the script works no matter which folder you
# run it from.
REPO_ROOT = Path(__file__).parent
DB_PATH = REPO_ROOT / "data" / "flights.duckdb"
MODELS_DIR = REPO_ROOT / "models"
MODEL_PATH = MODELS_DIR / "flight_delay_gb.joblib"
INFO_PATH = MODELS_DIR / "model_info.json"

# Flights on or after this date are the held-out test months (Jun-Jul 2026).
TEST_START = pd.Timestamp("2026-06-01")

# The columns the model uses, in this exact order. The app must send them in
# the same order. The first 3 are text and get turned into numbers by the
# OrdinalEncoder; the other 4 are already numbers and pass straight through.
TEXT_COLS = ["carrier_code", "origin_airport", "dest_airport"]
PASSTHROUGH_COLS = ["dep_hour", "distance", "day_of_week", "is_holiday"]
FEATURES = TEXT_COLS + PASSTHROUGH_COLS
TARGET = "delayed"

# Same query as 06_model.ipynb, copied word for word. Only flights with a known
# outcome (delayed IS NOT NULL) are kept. The ORDER BY starts with flight_date,
# so the rows come back sorted by date.
QUERY = '''SELECT flight_date, carrier_code, origin_airport, dest_airport, dep_hour, distance, day_of_week, is_weekend, is_holiday, delayed FROM fact_flights
 LEFT JOIN dim_date ON flight_date = date WHERE delayed IS NOT NULL ORDER BY flight_date, carrier_code, origin_airport, dest_airport, dep_hour, distance, day_of_week, is_weekend, is_holiday, delayed '''


def load_flights():
    """Run the 06_model.ipynb query and return the result as a DataFrame."""
    # read_only=True: this script never changes the database, and it means the
    # file can still be open in a notebook while this runs.
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        return con.execute(QUERY).df()
    finally:
        con.close()


def build_pipeline():
    """Return a fresh, unfitted copy of 06's pipe_gb."""
    transformer = ColumnTransformer([
        # Text columns -> whole numbers (0, 1, 2, ...). An airport or airline
        # the model never saw in training becomes -1 instead of an error.
        # max_categories=255 is the most HistGradientBoosting can handle.
        ("Text Columns",
         OrdinalEncoder(handle_unknown="use_encoded_value", unknown_value=-1, max_categories=255),
         TEXT_COLS),
        ("passthrough columns", "passthrough", PASSTHROUGH_COLS),
    ])
    # categorical_features=[0, 1, 2]: the first 3 columns coming out of the
    # transformer (the encoded text columns) are categories, not amounts.
    # random_state=42 makes the result the same every run.
    model = HistGradientBoostingClassifier(categorical_features=[0, 1, 2], random_state=42)
    return Pipeline([("preperation", transformer), ("model", model)])


def main():
    # --- 1. Load ----------------------------------------------------------------
    print("Loading flights from", DB_PATH)
    flights = load_flights()
    flights["flight_date"] = pd.to_datetime(flights["flight_date"])

    # --- 2. Split by date -----------------------------------------------------------
    training_data = flights[flights["flight_date"] < TEST_START]
    testing_data = flights[flights["flight_date"] >= TEST_START]
    assert len(training_data) + len(testing_data) == len(flights)
    assert training_data["flight_date"].is_monotonic_increasing, "training rows not sorted by date"

    X_train, y_train = training_data[FEATURES], training_data[TARGET]
    X_test, y_test = testing_data[FEATURES], testing_data[TARGET]

    train_start = training_data["flight_date"].min().date()
    train_end = training_data["flight_date"].max().date()
    print(f"Training: {len(X_train):,} flights, {train_start} to {train_end}, "
          f"delay rate {y_train.mean():.4f}")
    print(f"Test:     {len(X_test):,} flights, "
          f"{testing_data['flight_date'].min().date()} to {testing_data['flight_date'].max().date()}")

    # --- 3. Fit and score once on the held-out months -----------------------------
    print("Fitting model...")
    pipe = build_pipeline()
    pipe.fit(X_train, y_train)

    test_auc = roc_auc_score(y_test, pipe.predict_proba(X_test)[:, 1])
    print(f"Held-out test AUC (Jun-Jul 2026): {test_auc:.4f}")

    # --- 4. Save ------------------------------------------------------------------
    MODELS_DIR.mkdir(exist_ok=True)
    joblib.dump(pipe, MODEL_PATH)

    info = {
        "features": FEATURES,          # the order the app must send them in
        "target": TARGET,
        "train_start": str(train_start),
        "train_end": str(train_end),
        "train_rows": int(len(X_train)),
        "train_delay_rate": float(y_train.mean()),
        "test_start": str(testing_data["flight_date"].min().date()),
        "test_end": str(testing_data["flight_date"].max().date()),
        "test_rows": int(len(X_test)),
        "test_auc": float(test_auc),
        "sklearn_version": sklearn.__version__,  # load the model with this same version
    }
    INFO_PATH.write_text(json.dumps(info, indent=2))
    print("Saved", MODEL_PATH, f"({MODEL_PATH.stat().st_size / 1024:,.0f} KB)")
    print("Saved", INFO_PATH)

    # --- 5. Check the saved file -------------------------------------------------------
    # Load the file back and make sure it predicts exactly what the in-memory
    # model predicts, so we know nothing was lost in saving.
    reloaded = joblib.load(MODEL_PATH)
    sample = X_test.sample(5, random_state=42)
    before = pipe.predict_proba(sample)[:, 1]
    after = reloaded.predict_proba(sample)[:, 1]
    assert np.array_equal(before, after), "reloaded model gives different predictions"
    print("Reload check passed. Delay probabilities for 5 test flights:")
    print(sample.assign(p_delayed=after.round(4)).to_string())


if __name__ == "__main__":
    main()
