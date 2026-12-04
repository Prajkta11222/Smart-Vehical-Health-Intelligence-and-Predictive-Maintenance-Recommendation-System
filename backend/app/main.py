from contextlib import asynccontextmanager
from pathlib import Path
import json
import logging
import math
import os
from typing import Any

import joblib
import numpy as np
import pandas as pd
import shap
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field
from sklearn.model_selection import train_test_split
from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("vehicle-health")

from .db.database import DATABASE_URL, engine, initialize_database, session_scope
from .db.models import Prediction


def configured_path(name: str, default: Path) -> Path:
    value = os.getenv(name, "").strip()
    if not value:
        return default
    path = Path(value).expanduser()
    return path if path.is_absolute() else ROOT / path


DEFAULT_MODEL_DIR = ROOT / "drive-download-20260820T190522Z-1-001"
MODEL_DIR = configured_path("MODEL_DIR", DEFAULT_MODEL_DIR)
DEFAULT_DATASET_PATH = ROOT / "flex_fuel_predictive_maintenance_dataset_augmented.csv"
DATASET_PATH = configured_path("DATASET_PATH", DEFAULT_DATASET_PATH)

NUMERIC_FEATURES = [
    "Vehicle_Age_years", "Engine_Size_cc", "Ambient_Temperature_C", "Humidity_Pct", "Altitude_m",
    "Ethanol_Content_Pct", "Fuel_Consumption_Rate_L_100km", "Fuel_Rail_Pressure_kPa", "Injector_Duty_Cycle_Pct",
    "Fuel_Water_Contamination_ppm", "LTFT_Pct", "STFT_Pct", "Oil_Pressure_psi", "Oil_Temperature_C",
    "Coolant_Temperature_C", "Vibration_Level_mm_s", "Knock_Sensor_Level", "Exhaust_Gas_Temperature_C",
    "RPM_Avg", "Idle_RPM_StdDev", "AFR_Lambda", "MAP_kPa", "Engine_Load_Pct", "Compression_Ratio_Change_Pct",
    "Total_Mileage_km", "Engine_Run_Hours", "Idle_Time_Pct", "Avg_Load_Pct", "Harsh_Event_Count_per_trip",
    "Blend_Switch_Frequency_per_month", "Avg_Trip_Length_km", "Injector_Flow_Drift_Pct", "Misfire_Count_per_1000rev",
    "Spark_Plug_Wear_mm", "Fuel_Pump_Current_A", "Fuel_Pump_Pressure_Decay_kPa_min", "Catalytic_Converter_Efficiency_Pct",
    "Fuel_System_Corrosion_Score", "O2_Sensor_Response_ms", "Cold_Start_Duration_s", "Cranking_Voltage_V",
    "Time_Since_Last_Service_days", "Time_Since_Injector_Replacement_km", "Time_Since_SparkPlug_Replacement_km",
]
CATEGORICAL_FEATURES = [
    "Vehicle_Model", "Fuel_System_Material_Compatibility", "Climate_Region", "Fuel_Vapor_Pressure_Class",
    "Towing_Flag", "Driving_Pattern", "Fuel_Line_Seal_Condition",
]
RAW_FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES

class VehicleParameters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    Vehicle_Model: str = "Car"
    Fuel_System_Material_Compatibility: str = "Standard"
    Climate_Region: str = "Temperate"
    Fuel_Vapor_Pressure_Class: str = "Class 2"
    Towing_Flag: bool = False
    Driving_Pattern: str = "Mixed"
    Fuel_Line_Seal_Condition: str = "Pass"
    values: dict[str, float | None] = Field(default_factory=dict)

class PredictionRequest(VehicleParameters):
    vehicle_id: str | None = None

class ArtifactStore:
    model: Any = None
    preprocessor: Any = None
    shap_explainer: Any = None
    health: pd.DataFrame | None = None
    recommendations: pd.DataFrame | None = None
    shap_global: pd.DataFrame | None = None
    shap_sample: np.ndarray | None = None
    shap_values_class1: np.ndarray | None = None
    model_comparison: pd.DataFrame | None = None
    raw_data: pd.DataFrame | None = None
    raw_data_indexed: pd.DataFrame | None = None
    vehicles_df: pd.DataFrame | None = None
    metadata: dict[str, Any] = {}
    preprocessing_metadata: dict[str, Any] = {}
    error: str | None = None
    vehicle_mapping_error: str | None = None
    database_ready: bool = False
    database_error: str | None = None

store = ArtifactStore()

def load_artifacts() -> None:
    store.error = None
    store.vehicle_mapping_error = None
    store.model = None
    store.preprocessor = None
    store.shap_explainer = None
    store.health = None
    store.recommendations = None
    store.shap_global = None
    store.shap_sample = None
    store.shap_values_class1 = None
    store.model_comparison = None
    store.raw_data = None
    store.raw_data_indexed = None
    store.vehicles_df = None
    store.metadata = {}
    store.preprocessing_metadata = {}

    try:
        model_path = MODEL_DIR / "final_selected_model.joblib"
        preprocessor_path = MODEL_DIR / "rf_xgb_preprocessor.joblib"
        if not model_path.exists() or not preprocessor_path.exists():
            raise FileNotFoundError("final_selected_model.joblib and rf_xgb_preprocessor.joblib are required in MODEL_DIR")
        store.model = joblib.load(model_path)
        store.preprocessor = joblib.load(preprocessor_path)
        store.shap_explainer = shap.TreeExplainer(store.model)

        for name, attr in [
            ("vehicle_health_scores.joblib", "health"),
            ("vehicle_recommendations.joblib", "recommendations"),
            ("shap_feature_importance.joblib", "shap_global"),
            ("shap_sample_dense.joblib", "shap_sample"),
            ("shap_values_class1.joblib", "shap_values_class1"),
        ]:
            path = MODEL_DIR / name
            if path.exists():
                setattr(store, attr, joblib.load(path))

        artifact_dirs = [
            MODEL_DIR,
            ROOT / "drive-download-20260820T191405Z-1-001",
            ROOT / "drive-download-20260820T190522Z-1-001",
        ]
        metadata_paths = [directory / "model_information.json" for directory in artifact_dirs]
        loaded_json_meta = False
        for mp in metadata_paths:
            if mp.exists():
                try:
                    store.metadata = json.loads(mp.read_text(encoding="utf-8"))
                    loaded_json_meta = True
                    break
                except (OSError, json.JSONDecodeError):
                    logger.exception("Could not read model metadata from %s", mp)

        if not loaded_json_meta:
            metadata_path = next(
                (directory / "final_model_metadata.joblib" for directory in artifact_dirs
                 if (directory / "final_model_metadata.joblib").exists()),
                None,
            )
            if metadata_path:
                raw_meta = joblib.load(metadata_path)
                if isinstance(raw_meta, dict):
                    for key, value in raw_meta.items():
                        normalized = value.item() if hasattr(value, "item") else value
                        store.metadata[key] = normalized
                        store.metadata[key.lower().replace(" ", "_").replace("-", "_")] = normalized
                else:
                    store.metadata = {"final_model": str(raw_meta)}

        comparison_path = next(
            (directory / "stage5_final_model_comparison.joblib" for directory in artifact_dirs
             if (directory / "stage5_final_model_comparison.joblib").exists()),
            None,
        )
        if comparison_path:
            store.model_comparison = joblib.load(comparison_path)

        preprocessing_path = next(
            (directory / "preprocessing_metadata.json" for directory in artifact_dirs
             if (directory / "preprocessing_metadata.json").exists()),
            None,
        )
        if preprocessing_path:
            store.preprocessing_metadata = json.loads(preprocessing_path.read_text(encoding="utf-8"))

        if DATASET_PATH.exists():
            store.raw_data = pd.read_csv(DATASET_PATH)
            if "Vehicle_ID" in store.raw_data.columns:
                store.raw_data_indexed = store.raw_data.set_index("Vehicle_ID", drop=False)

        if store.health is not None:
            try:
                if store.raw_data is None or "Need_Maintenance" not in store.raw_data or "Vehicle_ID" not in store.raw_data:
                    raise ValueError("DATASET_PATH must include Vehicle_ID and Need_Maintenance to map saved health scores")

                indices = store.raw_data.index.to_numpy()
                labels = store.raw_data["Need_Maintenance"].to_numpy()
                _, test_indices, _, _ = train_test_split(
                    indices,
                    labels,
                    test_size=float(store.preprocessing_metadata.get("test_size", 0.2)),
                    random_state=int(store.preprocessing_metadata.get("random_state", 42)),
                    stratify=labels,
                )
                if len(test_indices) != len(store.health):
                    raise ValueError(
                        f"Dataset test split has {len(test_indices)} rows but health artifact has {len(store.health)}"
                    )

                raw_test = store.raw_data.iloc[test_indices].reset_index(drop=True)
                health = store.health.copy()
                if health["Vehicle_Index"].duplicated().any() or set(health["Vehicle_Index"]) != set(range(len(health))):
                    raise ValueError("Health artifact Vehicle_Index values are not a contiguous test-set index")

                raw_test["Vehicle_Index"] = range(len(raw_test))
                raw_columns = [
                    column for column in ("Vehicle_Index", "Vehicle_ID", "Vehicle_Model", "Vehicle_Age_years", "Total_Mileage_km")
                    if column in raw_test.columns or column == "Vehicle_Index"
                ]
                store.vehicles_df = health.merge(
                    raw_test[raw_columns],
                    on="Vehicle_Index",
                    how="left",
                    validate="one_to_one",
                )
                if store.vehicles_df["Vehicle_ID"].isna().any():
                    raise ValueError("Some saved health scores could not be matched to dataset vehicle IDs")
            except Exception as exc:
                store.vehicle_mapping_error = str(exc)
                logger.exception("Could not map saved health scores to raw dataset vehicles")

        logger.info("Loaded ML artifacts from %s", MODEL_DIR)
    except Exception as exc:
        store.error = str(exc)
        logger.exception("ML artifacts unavailable")

def health_status(score: float) -> str:
    return "Excellent" if score >= 80 else "Good" if score >= 60 else "Fair" if score >= 40 else "Poor" if score >= 20 else "Critical"


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.ndarray):
        return [_json_safe(item) for item in value.tolist()]
    if isinstance(value, np.generic):
        return _json_safe(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if pd.isna(value):
        return None
    return value


def _positive_class_index() -> int:
    classes = list(store.model.classes_)
    if 1 not in classes:
        raise ValueError("Loaded model does not expose the expected positive class label 1")
    return classes.index(1)


def _explain_transformed(transformed: Any, probability_yes: float) -> dict[str, Any]:
    explanation_input = transformed.toarray() if hasattr(transformed, "toarray") else transformed
    explanation_input = np.asarray(explanation_input, dtype=np.float64)
    values = store.shap_explainer.shap_values(explanation_input)
    class_index = _positive_class_index()
    if isinstance(values, list):
        contributions = np.asarray(values[class_index], dtype=float)[0]
    else:
        values_array = np.asarray(values, dtype=float)
        if values_array.ndim == 3:
            contributions = values_array[0, :, class_index]
        elif values_array.ndim == 2:
            contributions = values_array[0]
        else:
            raise ValueError(f"Unexpected SHAP output shape: {values_array.shape}")

    expected = np.asarray(store.shap_explainer.expected_value, dtype=float).reshape(-1)
    base_value = float(expected[class_index] if expected.size > 1 else expected[0])
    feature_names = list(store.preprocessor.get_feature_names_out())
    if len(feature_names) != len(contributions):
        raise ValueError("SHAP output does not match the preprocessor feature names")

    features = [
        {
            "Feature": feature_names[index],
            "SHAP_Value": float(contributions[index]),
            "Absolute_SHAP": abs(float(contributions[index])),
        }
        for index in range(len(feature_names))
    ]
    features.sort(key=lambda item: item["Absolute_SHAP"], reverse=True)
    return {
        "base_value": base_value,
        "probability_yes": probability_yes,
        "features": features[:20],
    }


def _recommendation_for(score: float, probability: float) -> dict[str, Any]:
    if score < 20:
        priority, action, recommendation = (
            "URGENT",
            "Immediate inspection and maintenance required.",
            "Do not delay maintenance. Perform a comprehensive vehicle inspection and address the most critical engine, fuel, sensor, and mechanical issues.",
        )
    elif score < 40:
        priority, action, recommendation = (
            "HIGH",
            "Schedule maintenance as soon as possible.",
            "Vehicle condition indicates elevated maintenance risk. Schedule a detailed inspection and service before continuing extended or heavy usage.",
        )
    elif score < 60:
        priority, action, recommendation = (
            "MEDIUM",
            "Plan preventive maintenance.",
            "Vehicle shows moderate maintenance risk. Inspect important wear-related components and follow the preventive maintenance schedule.",
        )
    elif score < 80:
        priority, action, recommendation = (
            "LOW",
            "Continue monitoring.",
            "Vehicle condition is generally good. Continue routine servicing and monitor vehicle health indicators.",
        )
    else:
        priority, action, recommendation = (
            "ROUTINE",
            "Continue normal preventive maintenance.",
            "Vehicle health is excellent. Continue regular servicing, inspections, and monitoring.",
        )

    risk_level = (
        "Very High" if probability >= 0.80 else
        "High" if probability >= 0.60 else
        "Moderate" if probability >= 0.40 else
        "Low" if probability >= 0.20 else
        "Very Low"
    )
    return {
        "Priority": priority,
        "Recommended_Action": action,
        "Recommendation": recommendation,
        "Risk_Level": risk_level,
    }


def frame_from_request(request: PredictionRequest) -> pd.DataFrame:
    missing = [feature for feature in NUMERIC_FEATURES if feature not in request.values]
    if missing:
        raise ValueError(f"Missing raw numeric features: {', '.join(missing)}")
    row = {feature: request.values[feature] for feature in NUMERIC_FEATURES}
    row.update({feature: getattr(request, feature) for feature in CATEGORICAL_FEATURES})
    return pd.DataFrame([row], columns=RAW_FEATURES)

def envelope(data: Any = None, error: dict | None = None, meta: dict | None = None) -> dict:
    return {"success": error is None, "data": data, "error": error, "meta": meta or {}}

@asynccontextmanager
async def lifespan(_: FastAPI):
    load_artifacts()
    store.database_ready = False
    store.database_error = None
    if engine is not None:
        try:
            initialize_database()
            store.database_ready = True
        except Exception as exc:
            store.database_error = str(exc)
            logger.exception("Database unavailable; continuing without persistence")
    yield

app = FastAPI(title="Smart Vehicle Health Intelligence API", version="1.0.0", lifespan=lifespan)
origins = [item.strip().rstrip("/") for item in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174").split(",") if item.strip()]
frontend_url = os.getenv("FRONTEND_URL", "").strip().rstrip("/")
if frontend_url and frontend_url not in origins:
    origins.append(frontend_url)
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.get("/api/v1/health")
def api_health():
    db_status = "connected" if store.database_ready else "unavailable" if engine is not None else "disabled"
    db_type = "postgresql" if "postgres" in (DATABASE_URL or "") else "sqlite" if "sqlite" in (DATABASE_URL or "") else "disabled"
    degraded = bool(
        store.error
        or store.database_error
        or store.vehicle_mapping_error
        or (engine is not None and not store.database_ready)
    )
    return envelope({
        "status": "degraded" if degraded else "healthy",
        "artifacts_loaded": store.error is None,
        "database": db_status,
        "database_type": db_type,
        "model": store.metadata.get("final_model", "Random Forest"),
        "vehicle_mapping_available": store.vehicles_df is not None,
    })

@app.get("/api/v1/dashboard/summary")
def dashboard_summary():
    if store.health is None:
        raise HTTPException(503, detail="Health score artifact is unavailable")
    frame = store.health
    counts = frame["Health_Status"].value_counts().to_dict()
    return envelope({
        "total_vehicles": len(frame),
        "average_health_score": round(float(frame.Vehicle_Health_Score.mean()), 2),
        "maintenance_required": int(frame.Predicted_Need_Maintenance.sum()),
        "health_distribution": counts,
        "model": store.metadata.get("final_model", "Random Forest"),
    })

@app.get("/api/v1/vehicles")
def vehicles(page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100), search: str = Query("", max_length=100)):
    if store.vehicles_df is None:
        detail = store.vehicle_mapping_error or "Vehicle artifact is unavailable"
        raise HTTPException(503, detail=detail)
    frame = store.vehicles_df
    if search:
        frame = frame[frame.Vehicle_ID.str.contains(search, case=False, regex=False, na=False)]
    start = (page - 1) * page_size
    total_count = len(frame)
    records = frame.iloc[start:start + page_size].to_dict(orient="records")
    return envelope(_json_safe(records), meta={"page": page, "page_size": page_size, "total": total_count})

@app.post("/api/v1/predict")
def predict(request: PredictionRequest):
    if store.error or store.model is None or store.preprocessor is None:
        raise HTTPException(503, detail="ML artifacts are unavailable; configure MODEL_DIR with the matching model and preprocessor")
    try:
        transformed = store.preprocessor.transform(frame_from_request(request))
        probabilities = store.model.predict_proba(transformed)[0]
        probability = float(probabilities[_positive_class_index()])
        explanation = _explain_transformed(transformed, probability)
        score = max(0.0, min(100.0, (1.0 - probability) * 100.0))
        result = {
            "prediction": "Yes" if probability >= 0.5 else "No",
            "probability_yes": probability,
            "confidence": max(probability, 1 - probability),
            "health_score": round(score, 2),
            "health_status": health_status(score),
            "explanation": explanation,
            "recommendations": [_recommendation_for(score, probability)],
        }
    except Exception as exc:
        logger.exception("Prediction failed")
        raise HTTPException(422, detail="The supplied vehicle parameters could not be evaluated") from exc

    try:
        with session_scope() as session:
            if session is not None:
                session.add(Prediction(vehicle_id=request.vehicle_id, prediction_status=result["prediction"], probability_yes=probability, health_score=score, input_parameters=request.model_dump()))
                result["history_saved"] = True
            else:
                result["history_saved"] = False
    except Exception as exc:
        logger.exception("Prediction succeeded but could not be saved to history")
        raise HTTPException(503, detail="Prediction completed, but prediction history could not be saved") from exc
    return envelope(result)

@app.get("/api/v1/shap/global")
def shap_global():
    if store.shap_global is None:
        raise HTTPException(503, detail="SHAP artifact is unavailable")
    data = store.shap_global.to_dict(orient="records") if isinstance(store.shap_global, pd.DataFrame) else store.shap_global
    return envelope(_json_safe(data))

@app.get("/api/v1/shap/dependence")
def shap_dependence(feature: str = Query("", max_length=150)):
    if store.shap_sample is None or store.shap_values_class1 is None:
        raise HTTPException(503, detail="Saved SHAP dependence samples are unavailable")
    feature_names = list(store.preprocessor.get_feature_names_out())
    if store.shap_sample.shape != store.shap_values_class1.shape or store.shap_sample.shape[1] != len(feature_names):
        raise HTTPException(503, detail="Saved SHAP dependence artifacts do not match the model features")

    if feature:
        if feature not in feature_names:
            raise HTTPException(404, detail="Feature not found in the saved SHAP artifact")
        selected_features = [feature]
    else:
        global_data = (
            store.shap_global.to_dict(orient="records")
            if isinstance(store.shap_global, pd.DataFrame)
            else store.shap_global
        )
        selected_features = [row["Feature"] for row in global_data[:5]]

    data = []
    for selected_feature in selected_features:
        feature_index = feature_names.index(selected_feature)
        data.extend(
            {
                "Feature": selected_feature,
                "Feature_Value": float(store.shap_sample[row_index, feature_index]),
                "SHAP_Value": float(store.shap_values_class1[row_index, feature_index]),
            }
            for row_index in range(len(store.shap_sample))
        )
    return envelope(_json_safe(data), meta={"features": selected_features, "sample_size": len(store.shap_sample)})


def _vehicle_record(vehicle_id: str) -> dict[str, Any]:
    if store.vehicles_df is None:
        detail = store.vehicle_mapping_error or "Vehicle artifact is unavailable"
        raise HTTPException(503, detail=detail)

    match = store.vehicles_df[store.vehicles_df["Vehicle_ID"] == vehicle_id]
    if match.empty:
        raise HTTPException(404, detail="Vehicle not found")

    result = match.iloc[0].to_dict()
    if store.raw_data_indexed is not None and vehicle_id in store.raw_data_indexed.index:
        raw_entry = store.raw_data_indexed.loc[vehicle_id]
        if isinstance(raw_entry, pd.DataFrame):
            raw_entry = raw_entry.iloc[0]
        result["raw_values"] = {
            feature: raw_entry[feature]
            for feature in NUMERIC_FEATURES
            if feature in raw_entry
        }
        result["raw_categories"] = {
            feature: raw_entry[feature]
            for feature in CATEGORICAL_FEATURES
            if feature in raw_entry
        }
    else:
        raise HTTPException(503, detail="Raw vehicle parameters are unavailable for this vehicle")
    return _json_safe(result)

@app.get("/api/v1/vehicles/{vehicle_id}/health-score")
def vehicle_health_score(vehicle_id: str):
    result = _vehicle_record(vehicle_id)
    return envelope({
        "vehicle_id": vehicle_id,
        "health_score": result["Vehicle_Health_Score"],
        "health_status": result["Health_Status"],
    })

@app.get("/api/v1/vehicles/{vehicle_id}/shap")
def vehicle_shap(vehicle_id: str):
    if store.error or store.model is None or store.preprocessor is None or store.shap_explainer is None:
        raise HTTPException(503, detail="ML or SHAP artifacts are unavailable")
    record = _vehicle_record(vehicle_id)
    raw = {**record["raw_categories"], **record["raw_values"]}
    frame = pd.DataFrame([{feature: raw.get(feature) for feature in RAW_FEATURES}], columns=RAW_FEATURES)
    try:
        transformed = store.preprocessor.transform(frame)
        probability = float(store.model.predict_proba(transformed)[0][_positive_class_index()])
        return envelope(_explain_transformed(transformed, probability))
    except Exception as exc:
        logger.exception("Vehicle SHAP explanation failed for %s", vehicle_id)
        raise HTTPException(422, detail="The vehicle could not be explained by the loaded model") from exc

@app.get("/api/v1/predictions/history")
def prediction_history(page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100)):
    with session_scope() as session:
        if session is None:
            return envelope([], meta={"page": page, "page_size": page_size, "total": 0, "persistence": "disabled"})
        total_count = session.scalar(select(func.count(Prediction.id))) or 0
        rows = session.scalars(select(Prediction).order_by(Prediction.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
        data = [{
            "id": row.id,
            "vehicle_id": row.vehicle_id,
            "prediction": row.prediction_status,
            "probability_yes": row.probability_yes,
            "health_score": row.health_score,
            "health_status": health_status(row.health_score),
            "created_at": row.created_at.isoformat(),
        } for row in rows]
        return envelope(_json_safe(data), meta={"page": page, "page_size": page_size, "total": total_count})

@app.get("/api/v1/predictions")
def predictions(page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100)):
    return prediction_history(page, page_size)

@app.get("/api/v1/predictions/history/{prediction_id}/report")
def prediction_report(prediction_id: int):
    if store.error or store.model is None or store.preprocessor is None or store.shap_explainer is None:
        raise HTTPException(503, detail="ML or SHAP artifacts are unavailable")
    with session_scope() as session:
        if session is None:
            raise HTTPException(503, detail="Prediction history is disabled")
        prediction_row = session.get(Prediction, prediction_id)
        if prediction_row is None:
            raise HTTPException(404, detail="Prediction history entry not found")
        saved_parameters = prediction_row.input_parameters
        prediction_data = {
            "vehicle_id": prediction_row.vehicle_id,
            "prediction": prediction_row.prediction_status,
            "probability_yes": prediction_row.probability_yes,
            "health_score": prediction_row.health_score,
            "created_at": prediction_row.created_at.isoformat(),
        }

    try:
        request = PredictionRequest.model_validate(saved_parameters)
        transformed = store.preprocessor.transform(frame_from_request(request))
        explanation = _explain_transformed(transformed, prediction_data["probability_yes"])
    except Exception as exc:
        logger.exception("Could not prepare report for prediction %s", prediction_id)
        raise HTTPException(422, detail="Saved prediction inputs could not be explained") from exc

    return envelope({
        "vehicle_id": prediction_data["vehicle_id"],
        "vehicle_model": request.Vehicle_Model,
        "mileage": request.values.get("Total_Mileage_km"),
        "prediction": prediction_data["prediction"],
        "probability_yes": prediction_data["probability_yes"],
        "health_score": prediction_data["health_score"],
        "health_status": health_status(prediction_data["health_score"]),
        "created_at": prediction_data["created_at"],
        "explanation": explanation,
        "recommendations": [_recommendation_for(prediction_data["health_score"], prediction_data["probability_yes"])],
    })

@app.get("/api/v1/model/info")
def model_info():
    metadata = dict(store.metadata)
    if store.model_comparison is not None:
        comparison = (
            store.model_comparison.to_dict(orient="records")
            if isinstance(store.model_comparison, pd.DataFrame)
            else store.model_comparison
        )
        metadata["model_comparison"] = _json_safe(comparison)
    return envelope(_json_safe(metadata))

@app.get("/api/v1/dataset/summary")
def dataset_summary():
    if store.raw_data is None:
        raise HTTPException(503, detail="Dataset is unavailable; configure DATASET_PATH")
    if "Need_Maintenance" not in store.raw_data:
        raise HTTPException(503, detail="Dataset does not contain Need_Maintenance target values")
    target_counts = store.raw_data["Need_Maintenance"].value_counts().to_dict()
    return envelope({
        "records": int(len(store.raw_data)),
        "original_features": int(len(store.raw_data.columns)),
        "numeric_features": int(len(store.raw_data.select_dtypes(include=np.number).columns)),
        "categorical_features": int(len(store.raw_data.select_dtypes(exclude=np.number).columns)),
        "duplicates": int(store.raw_data.duplicated().sum()),
        "target": {
            "No": int(target_counts.get("No", 0)),
            "Yes": int(target_counts.get("Yes", 0)),
        },
    })

@app.get("/api/v1/vehicles/{vehicle_id}")
def vehicle(vehicle_id: str):
    return envelope(_vehicle_record(vehicle_id))

@app.get("/api/v1/vehicles/{vehicle_id}/recommendations")
def vehicle_recommendations(vehicle_id: str):
    if store.recommendations is None:
        raise HTTPException(503, detail="Recommendation artifact is unavailable")
    index = _vehicle_record(vehicle_id)["Vehicle_Index"]
    match = store.recommendations[store.recommendations.Vehicle_Index == index]
    return envelope(_json_safe(match.to_dict(orient="records")))
