from fastapi import FastAPI
import joblib
import pandas as pd
from pydantic import BaseModel
model = joblib.load("models/flight_delay_gb.joblib")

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
    return {"P-delayed": float(model.predict_proba(flight_df)[0, 1])}