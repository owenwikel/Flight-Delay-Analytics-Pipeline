# Flight Delay Prediction Pipeline

[![tests](https://github.com/owenwikel/Flight-Delay-Analytics-Pipeline/actions/workflows/tests.yml/badge.svg)](https://github.com/owenwikel/Flight-Delay-Analytics-Pipeline/actions/workflows/tests.yml)

An end-to-end project on 12 months of US domestic flight records (August 2025 to July 2026, about 7 million flights). It downloads the raw government data, loads it into a DuckDB star schema, analyzes delay patterns in SQL, and trains a model to predict whether a flight will arrive more than 15 minutes late, using only what is known before departure. It also measures how much airport weather would add. The final model is served by a FastAPI app in Docker, with a Streamlit page where anyone can pick a flight and see its delay risk.

## Data

- **Flights:** US Bureau of Transportation Statistics (BTS), *Reporting Carrier On-Time Performance*, August 2025 to July 2026: 7,043,858 flights, 14 airlines, 359 airports. Lookup tables `L_UNIQUE_CARRIERS` and `L_AIRPORT` supply airline and airport names.
- **Weather (Phase 4 only):** NOAA NCEI Local Climatological Data (LCD v2), hourly visibility, wind speed and precipitation at the 30 busiest origin airports.
- **Target:** `delayed` = arrived more than 15 minutes late. Cancelled and diverted flights have no arrival time, so they are left out of the model (6,895,510 flights remain, overall delay rate 21.7%).

The raw data is not included in this repo. The scripts below download it.

## Pipeline

1. **Phase 1, a one-month sample** (notebooks 01 to 03): a 50,000-flight sample of July 2026, cleaned in pandas, loaded into DuckDB and explored with SQL and plots. My `delayed` flag came out at 27.4%, against 28.3% for BTS's own flag on the full month (a sample, and BTS uses 15+ minutes where I use more than 15).
2. **Phase 2, a full year in a star schema** (`download.py`, notebooks 04 and 05): a cached download of all 12 months, then a DuckDB star schema (`fact_flights` with `dim_date`, `dim_carrier`, `dim_airport`) built straight from the CSVs, with key-uniqueness and orphan checks that stop the notebook if they fail. The SQL analysis covers delay and cancellation rates by airline, season, holiday and route. A Welch's t-test found no significant holiday effect (p = 0.75), and an index benchmark showed no speedup, so the index was dropped.
3. **Phase 3, modeling** (notebook 06): seven pre-departure features (airline, origin, destination, scheduled departure hour, distance, day of week, federal holiday). Logistic regression and gradient boosting (scikit-learn `HistGradientBoostingClassifier`), both compared under time-ordered cross-validation so a model never trains on flights from after the ones it is scored on. Jun to Jul 2026 was held out and scored once.
4. **Phase 4, does weather help?** (`weather_download.py`, notebook 07): hourly NOAA readings joined to flights at the 30 busiest origin airports. Flight times follow daylight saving time and LCD times don't, so they were aligned first. Then the same model was compared with and without three weather columns, on exactly the same rows.
5. **Phase 5, serving** (`train_model.py`, `app.py`, `Dockerfile`, `build_lookups.py`, `dashboard.py`): the Phase 3 gradient boosting pipeline is retrained by a script and saved with joblib, served by a FastAPI `POST /predict` endpoint in Docker, and used by a Streamlit dashboard. The dashboard turns names and a date into the model's inputs and calls the API.

## Results

All figures are from notebook outputs or `models/model_info.json`. AUC is ROC AUC: the chance the model scores a random delayed flight above a random on-time one (0.5 = guessing). **Precision at a 10% flag rate** means: flag the 10% riskiest flights, then check what share of them were really delayed. Compare it with the base rate.

### Phase 3: all airports, no weather

Training data: Aug 2025 to May 2026, 5,688,277 flights. Time-ordered CV uses 5 `TimeSeriesSplit` folds.

| Model | Mean CV AUC | SD |
|---|---:|---:|
| Logistic regression | 0.640 | 0.015 |
| Gradient boosting | 0.655 | 0.016 |

Gradient boosting beat logistic regression in all 5 folds, but only by 0.013 to 0.020 AUC per fold. Random (not time-ordered) CV gave logistic regression 0.652, which is slightly optimistic because the model could train on later flights.

| Gradient boosting | Validation (trained Aug–Mar, scored Apr–May) | Held-out test (trained Aug–May, scored Jun–Jul) |
|---|---:|---:|
| AUC | 0.668 | **0.701** |
| Precision at 10% flag rate | 37.8% | **52.2%** |
| Base rate | 20.1% | 26.3% |
| Lift | 1.9× | 2.0× |

**Top delay drivers** (logistic regression coefficients):
- Departure hour has the strongest effect. Flights at 5 to 8 AM are the least likely to be delayed, which fits delays building up through the day. On its own, departure hour scores AUC 0.613 on the training months and 0.659 on the test months.
- Busy hubs as origin or destination raise the risk: ORD, LGA and SFO.
- Some small airports also have large positive weights (EGE, HDN), but they have few flights, so those weights are noisy.

### Phase 4: 30 busiest airports, with vs. without weather

Both models used the same 4,426,815 flights: 3,656,545 for training (Aug–May) and 770,270 for testing (Jun–Jul). The 0.76% of flights with no matching weather reading were dropped. These numbers are not directly comparable to Phase 3, which covers all airports.

| | Without weather | With weather |
|---|---:|---:|
| Mean time-ordered CV AUC (5 folds) | 0.648 | 0.669 |
| Held-out test AUC (Jun–Jul) | 0.693 | 0.705 |
| Precision at 10% flag rate (test) | 53.9% | 57.4% |
| Base rate (test) | 28.5% | 28.5% |

Weather improved every fold and the test set. The largest gain was in the late-December to February fold (+0.032 AUC), the season the no-weather model handled worst.

**This is an upper bound.** The model used the weather *observed* at the departure hour. A real prediction made in advance would only have a forecast, which is less accurate. Only origin-airport weather was used.

### Phase 5: the served model

The API serves the **no-weather** gradient boosting model from Phase 3, retrained by `train_model.py` on Aug 2025 to May 2026 (5,688,277 flights). Its held-out Jun–Jul test AUC is 0.701, the same as in the notebook.

I didn't serve the weather model because it needs the weather at departure time, and this project has no live weather or forecast feed to supply that when a prediction is requested. Serving it would mean either feeding it observed weather it can't have in advance, or using forecasts it was never trained or tested on.

## How to run

Requires Python 3.14 (the version in the Dockerfile) and, for step 4, Docker. Run every command from `Main/`.

```bash
# 0. Install the pipeline dependencies (API packages + notebooks/scripts)
pip install -r requirements.txt duckdb pyarrow matplotlib scipy numpy jupyter

# 1. Download 12 months of BTS data and the lookup tables into data/raw/ (re-runs skip finished files)
python download.py

# 2. Build the star schema: run 04_build_schema.ipynb (05 is the SQL analysis, optional)

# 3. Train and save the model -> models/flight_delay_gb.joblib, models/model_info.json
python train_model.py

# 4. Build and run the API in Docker (the image copies models/, so run step 3 first)
docker build -t flight-delay-api .
docker run --rm -p 8080:8080 flight-delay-api

# 5. In a second terminal: build the dashboard's lookup file, then start the dashboard
python build_lookups.py
pip install -r requirements-dashboard.txt
streamlit run dashboard.py
```

The dashboard looks for the API at `http://127.0.0.1:8080`. Set `API_URL` to use a different address. A quick check that the API works:

```bash
curl -X POST http://127.0.0.1:8080/predict -H "Content-Type: application/json" \
  -d '{"carrier_code":"AA","origin_airport":"ORD","dest_airport":"LGA","dep_hour":17,"distance":733,"day_of_week":6,"is_holiday":false}'
# -> {"p_delayed":0.39249701902165796}
```

Optional:
- **Phase 1:** put the BTS July 2026 CSV in `data/`, then run notebooks 01 to 03.
- **Phase 4:** `python weather_download.py`, then run `07_weather.ipynb`.

DuckDB allows only one writer at a time, so close other notebook kernels connected to `data/flights.duckdb` before running notebook 04. The scripts open it read-only.

## Tests

`test_app.py` has 6 tests for the `/predict` endpoint, using FastAPI's `TestClient`:

- A valid flight returns 200 and a `p_delayed` probability between 0 and 1.
- A request with a missing field is rejected with 422.
- A field of the wrong type (`dep_hour: "abc"`) is rejected with 422.
- An airport the model never saw (`XYZ`) still returns 200 with a probability.
- The same flight sent twice gets exactly the same answer.
- `GET /predict` is refused with 405, since the endpoint only accepts POST.

GitHub Actions runs them on every push and pull request (`.github/workflows/tests.yml`). The tests don't use the real model: `conftest.py` fits a small model with the same pipeline as `train_model.py` on a few hundred synthetic flights and swaps it in. So CI needs no data and no model file, and the tests check the API's logic, not the model's accuracy.

To run them locally:

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
```

## Project layout

```text
Main/
  01_explore.ipynb          Phase 1: inspect the raw July 2026 CSV
  02_clean.ipynb            Phase 1: cleaning and the delayed flag
  03_sql.ipynb              Phase 1: DuckDB, SQL queries, plots
  download.py               Phase 2: download 12 months of BTS data + lookup tables, with caching
  04_build_schema.ipynb     Phase 2: build the DuckDB star schema, integrity checks
  05_sql_full.ipynb         Phase 2: full-year SQL analysis, holiday t-test, index benchmark
  06_model.ipynb            Phase 3: logistic regression vs. gradient boosting, held-out test
  weather_download.py       Phase 4: match airports to NOAA stations, download hourly weather
  07_weather.ipynb          Phase 4: weather join and with/without comparison
  train_model.py            Phase 5: retrain and save the served model
  app.py                    Phase 5: FastAPI app, POST /predict
  Dockerfile                Phase 5: container for the API
  requirements.txt          API dependencies (pinned)
  build_lookups.py          Phase 5: airline/airport names and route distances -> models/lookups.json
  dashboard.py              Phase 5: Streamlit page that calls the API
  requirements-dashboard.txt  dashboard dependencies (pinned), kept out of the API image
  test_app.py               tests for the API's /predict endpoint
  conftest.py               test setup: swaps in a small model fitted on synthetic flights
  requirements-dev.txt      test dependencies (pinned)
  .github/workflows/        GitHub Actions workflow that runs the tests (tests.yml)
  plots/                    Phase 1 figures
  data/                     CSVs, Parquet and flights.duckdb (not tracked)
  models/                   saved model, model_info.json, lookups.json (not tracked; rebuilt by the scripts)
```

## Limitations

- **Modest accuracy.** A test AUC of 0.70 ranks flights clearly better than chance, but almost half the flights in the top 10% still arrived on time. The features leave out most real causes of delay: weather, air-traffic congestion, and whether the incoming aircraft is already late.
- **One year of data.** Each season appears only once, and the held-out test covers summer only (Jun–Jul), when the base rate is higher (26.3% vs. 20.7% in training).
- **Arrived flights only.** The model predicts delay for flights that operate. It says nothing about cancellations or diversions.
- **The weather result is an upper bound.** It used observed origin weather at the 30 busiest airports, not forecasts, destination weather or all airports.
- **The holiday flag is narrow.** It marks only the federal holiday itself (observed date), not the busy travel days around it.
- **No drift handling.** The model is trained once on Aug 2025 to May 2026 and isn't retrained as new months come out. Airports or airlines it never saw are encoded as "unknown".

## Next steps

- **Deployment:** host the API and dashboard, add input validation (for example, `dep_hour` between 0 and 23), and add a health endpoint.
- **Better features:** a month or season feature, the delay of the incoming aircraft, and weather forecasts (not observed weather).
