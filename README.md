# Smart Vehicle Health Intelligence

Local predictive-maintenance demonstration built around the saved Random Forest model, its matching preprocessing artifacts, and the project's vehicle dataset. FastAPI serves predictions, fleet health, recommendations, saved-model comparisons, and TreeSHAP explanations. The React interface also generates downloadable vehicle health reports.

This is a dataset/model demonstration, not live sensor or OBD telemetry.

## Local startup

After the one-time setup below, launch both services from the repository root:

```powershell
npm start
```

- Web app: <http://localhost:5173>
- FastAPI and interactive API docs: <http://localhost:8000/docs>
- API health: <http://localhost:8000/api/v1/health>

The launcher uses an installed project virtual environment when available (set `PYTHON` to an interpreter path to choose one explicitly), starts FastAPI bound to localhost on port 8000, and starts Vite on localhost on port 5173. It does not install packages on each start. Press **Ctrl+C** to stop both services.

## One-time setup (Windows PowerShell)

Prerequisites: Python 3.11–3.13, Node.js 20.19 or newer, and npm 10 or newer.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
npm install
npm --prefix frontend install
Copy-Item .env.example .env
npm start
```

The existing virtual environment can be reused instead. To select a particular interpreter:

```powershell
$env:PYTHON = "D:\path\to\environment\Scripts\python.exe"
npm start
```

The launcher only selects an interpreter that can import the required runtime packages. If Python reports missing packages, install `backend\requirements-dev.txt` into the intended environment and set `PYTHON` to that environment's interpreter.

The frontend API URL defaults to `http://localhost:8000/api/v1`. To override it, set `VITE_API_BASE_URL` in `frontend\.env.local` before starting Vite.

## Local configuration and data

Copy `.env.example` to `.env` to override backend settings. Backend reads this file from the repository root; relative artifact and dataset paths are resolved from that root.

| Variable | Local default / behavior |
| --- | --- |
| `MODEL_DIR` | `drive-download-20260820T190522Z-1-001` |
| `DATASET_PATH` | `flex_fuel_predictive_maintenance_dataset_augmented.csv` |
| `DATABASE_URL` | Blank means the existing `vehicle_health.db` SQLite database |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` |
| `LOG_LEVEL` | `INFO` |

SQLite is used without PostgreSQL, Render, Docker, or other cloud services. Prediction history is stored in `vehicle_health.db`; it is not recreated or cleared by startup. `DATABASE_URL=disabled` intentionally disables history persistence.

The configured model directory must contain the saved `final_selected_model.joblib` and matching `rf_xgb_preprocessor.joblib`. The health/recommendation, SHAP, comparison, and preprocessing artifacts are loaded from that directory. The raw dataset is needed for dataset statistics and for correctly associating saved test-set scores with actual vehicle IDs.

## Project structure

```text
.
├── backend/
│   ├── app/
│   │   ├── main.py                 FastAPI routes, artifact loading, prediction and report data
│   │   └── db/                     SQLAlchemy models and SQLite/PostgreSQL session handling
│   ├── requirements.txt            Runtime Python dependencies
│   ├── requirements-dev.txt        Runtime dependencies plus pytest/httpx
│   └── tests/                      API, model, scoring, SHAP and persistence tests
├── frontend/
│   ├── src/App.tsx                 React screens and API integration
│   ├── src/reportGenerator.ts     jsPDF vehicle-report generation
│   ├── src/translations.ts        English, Hindi and Marathi UI text
│   └── vite.config.ts             Vite development and production build settings
├── scripts/python-runner.cjs      Selects the Python environment for root npm scripts
├── drive-download-20260820T190522Z-1-001/
│   └── Saved Random Forest, preprocessing, SHAP, scores and comparison artifacts
├── drive-download-20260820T191405Z-1-001/
│   └── Deployment metadata and duplicate copies of selected saved artifacts
├── flex_fuel_predictive_maintenance_dataset_augmented.csv
├── vehicle_health.db              Local prediction history (ignored by Git)
├── package.json                   Root one-command startup and validation scripts
└── .env.example                   Backend local configuration template
```

The model is loaded from saved artifacts; startup does not retrain it. Health score is `100 - (maintenance_probability × 100)`, clamped to 0–100. The `/model/info` API and Model Information screen use the saved Random Forest, XGBoost, and CatBoost comparison results rather than rerunning training.

## API

All API responses use `{ success, data, error, meta }`. Main routes:

- `GET /api/v1/health`
- `GET /api/v1/dashboard/summary`
- `GET /api/v1/vehicles?page=1&page_size=25&search=`
- `GET /api/v1/vehicles/{vehicle_id}` and `GET /api/v1/vehicles/{vehicle_id}/health-score`
- `GET /api/v1/vehicles/{vehicle_id}/recommendations` and `GET /api/v1/vehicles/{vehicle_id}/shap`
- `POST /api/v1/predict`
- `GET /api/v1/predictions/history` and `/api/v1/predictions/history/{id}/report`
- `GET /api/v1/shap/global`, `/api/v1/shap/dependence`, and `/api/v1/model/info`
- `GET /api/v1/dataset/summary`

Prediction input includes all 44 numeric model fields under `values` plus the categorical fields at the top level. See `API.md` and `backend/app/main.py` for request fields and response details.

## Checks

```powershell
npm test
npm run build
```

The backend tests use and remove a uniquely named temporary SQLite database, so they do not write to the local prediction-history database.

## Troubleshooting

- **Port 8000 or 5173 is occupied:** stop the process using that port, then run `npm start` again. The local servers intentionally bind to localhost.
- **Backend says packages are missing:** install `backend\requirements-dev.txt` in the same environment selected with `PYTHON`.
- **API reports missing ML artifacts:** verify `MODEL_DIR` points to the matching saved model and preprocessor files; do not move or replace one without the other.
- **Vehicle or dataset endpoints report unavailable:** verify `DATASET_PATH` points to the original CSV and that its `Vehicle_ID` and `Need_Maintenance` columns are present.
- **Prediction history is unavailable:** check `DATABASE_URL`; blank selects local SQLite. The app does not require PostgreSQL for local use.
- **Frontend cannot reach the API:** verify both local URLs above, then check `CORS_ORIGINS` in `.env`.
- **PDF download does not appear:** allow downloads for `localhost` in the browser and retry from a vehicle or history report button.

## Optional container/deployment files

`docker-compose.yml`, the Dockerfiles, and `render.yaml` remain for existing deployment workflows. They are not used by `npm start` and are not required for a local college demonstration.
