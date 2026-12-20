# test_app.py - tests for the flight delay API (run with: python -m pytest)
# conftest.py swaps in a small stand-in model before each test, so these run
# without the database or the models/ folder.
import pytest
from fastapi.testclient import TestClient
from app import app

# A fake browser that calls the API in code, without starting uvicorn
client = TestClient(app)

# One valid flight, reused by the tests
VALID_FLIGHT = {
    "carrier_code": "AA",
    "origin_airport": "CLT",
    "dest_airport": "ORD",
    "dep_hour": 7,
    "distance": 599.0,
    "day_of_week": 2,
    "is_holiday": False,
}

# The name app.py gives the probability in its JSON answer.
PROB_KEY = "p_delayed"


def test_predict_returns_probability():
    # 1. Send VALID_FLIGHT to /predict with client.post(...)
    #    (hint: the json= argument sends a dict as the request body)
    response = client.post("/predict", json=VALID_FLIGHT)
    # 2. Assert the status code is 200
    assert response.status_code == 200
    # 3. Get p_delayed from the response's JSON
    #    and assert it's between 0 and 1
    data = response.json()
    p = data["p_delayed"]
    assert 0 <= p <= 1


def test_missing_field_is_rejected():
    # Every field in FlightRequest is required, so a request without one must be
    # turned away by FastAPI (422 = "Unprocessable Content") before the model runs.
    flight = VALID_FLIGHT.copy()
    del flight["dep_hour"]
    response = client.post("/predict", json=flight)
    assert response.status_code == 422


def test_wrong_type_is_rejected():
    # dep_hour must be an int. Text that can't be read as a number has to be
    # refused with 422, not passed on to the model where it would crash (500).
    flight = {**VALID_FLIGHT, "dep_hour": "abc"}
    response = client.post("/predict", json=flight)
    assert response.status_code == 422


def test_unknown_airport_still_predicts():
    # An airport the model never saw in training (XYZ) must not be an error:
    # the pipeline's OrdinalEncoder uses handle_unknown="use_encoded_value", so it
    # becomes "unknown" (-1) and the model still gives a probability.
    flight = {**VALID_FLIGHT, "origin_airport": "XYZ", "dest_airport": "XYZ"}
    response = client.post("/predict", json=flight)
    assert response.status_code == 200
    assert 0 <= response.json()[PROB_KEY] <= 1


def test_same_input_gives_same_output():
    # The model is fixed once loaded, so asking about the same flight twice must
    # give exactly the same answer (no randomness at prediction time).
    first = client.post("/predict", json=VALID_FLIGHT)
    second = client.post("/predict", json=VALID_FLIGHT)
    assert first.status_code == second.status_code == 200
    assert first.json()[PROB_KEY] == second.json()[PROB_KEY]


def test_get_is_not_allowed():
    # /predict only accepts POST (the flight goes in the request body). A GET
    # must be refused with 405 "Method Not Allowed", not 404 or 500.
    response = client.get("/predict")
    assert response.status_code == 405
