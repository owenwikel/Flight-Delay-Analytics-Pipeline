from fastapi import FastAPI
import joblib
import pandas as pd
from pydantic import BaseModel
from pathlib import Path

# Load the model if the file exists. models/ is gitignored, so in CI it doesn't,
# and the tests swap in their own small model (see conftest.py) instead.
MODEL_PATH = Path("models/flight_delay_gb.joblib")
model = joblib.load(MODEL_PATH) if MODEL_PATH.exists() else None

app = FastAPI()

class FlightRequest(BaseModel):
    carrier_code: str
    origin_airport: str
    dest_airport: str
    dep_hour: int
    distance: float
    day_of_week: int
    is_holiday: bool



@app.post("/predict")
async def predict(flight: FlightRequest):
    flight_df = pd.DataFrame([flight.model_dump()])
    return {"p_delayed": float(model.predict_proba(flight_df)[0, 1])}