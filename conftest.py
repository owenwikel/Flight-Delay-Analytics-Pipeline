# conftest.py - shared test setup. pytest loads this file automatically before the tests.
#
# The real model (models/flight_delay_gb.joblib) is gitignored and built from the
# 7-million-row database, so CI doesn't have it. Instead, every test runs against
# a small stand-in: the same pipeline as train_model.py (same encoder, same model
# type, same 7 columns), fitted on a few hundred made-up flights. The tests check
# the API's logic (input checks, output shape), not how good the real model is.
import numpy as np
import pandas as pd
import pytest

import app as app_module            # the module, so we can replace its `model`
from train_model import FEATURES, build_pipeline

N_ROWS = 300
CARRIERS = ["AA", "DL", "UA", "WN"]
AIRPORTS = ["ATL", "CLT", "DEN", "LAX", "ORD"]


def make_synthetic_flights(n_rows, seed=42):
    """Made-up flights with the same columns and types the real training data has."""
    rng = np.random.default_rng(seed)    # fixed seed: the same rows every run
    flights = pd.DataFrame({
        "carrier_code": rng.choice(CARRIERS, n_rows),
        "origin_airport": rng.choice(AIRPORTS, n_rows),
        "dest_airport": rng.choice(AIRPORTS, n_rows),
        "dep_hour": rng.integers(0, 24, n_rows),
        "distance": rng.uniform(100, 2500, n_rows),
        "day_of_week": rng.integers(1, 8, n_rows),     # 1 = Monday ... 7 = Sunday, like dim_date
        "is_holiday": rng.random(n_rows) < 0.05,
    })
    # Later departures are delayed more often, so the model has a real pattern to learn
    # and its probabilities aren't all identical.
    delayed = (rng.random(n_rows) < 0.1 + 0.02 * flights["dep_hour"]).astype(int)
    return flights[FEATURES], delayed


@pytest.fixture(scope="session")
def small_model():
    """Fit the stand-in pipeline once for the whole test run (it takes about a second)."""
    X, y = make_synthetic_flights(N_ROWS)
    return build_pipeline().fit(X, y)


@pytest.fixture(autouse=True)
def use_small_model(monkeypatch, small_model):
    """Before every test, put the stand-in in place of app.model.

    autouse=True means every test gets this without asking for it. monkeypatch
    puts the original value back after each test.
    """
    monkeypatch.setattr(app_module, "model", small_model)
