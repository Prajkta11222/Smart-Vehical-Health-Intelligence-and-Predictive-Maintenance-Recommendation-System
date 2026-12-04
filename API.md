# API

Base URL: `http://localhost:8000/api/v1`. Responses use `{ "success", "data", "error", "meta" }`.

## Routes

- `GET /health` — artifact, database, and vehicle-mapping readiness.
- `GET /dashboard/summary` — aggregate values from the saved health-score artifact.
- `GET /vehicles?page=1&page_size=25&search=` — paginated saved evaluation vehicles.
- `GET /vehicles/{vehicle_id}` — saved health result plus raw dataset inputs.
- `GET /vehicles/{vehicle_id}/health-score` — score and status for one vehicle.
- `GET /vehicles/{vehicle_id}/recommendations` — saved recommendation for one vehicle.
- `GET /vehicles/{vehicle_id}/shap` — TreeSHAP explanation computed for the vehicle's raw data.
- `POST /predict` — saved Random Forest inference, local TreeSHAP explanation, score, recommendation, and history persistence status.
- `GET /predictions/history?page=1&page_size=25` — persisted prediction history.
- `GET /predictions/history/{id}/report` — report inputs and a local explanation for a saved prediction.
- `GET /predictions` — compatibility alias for prediction history.
- `GET /shap/global` — saved global SHAP feature-importance values.
- `GET /shap/dependence?feature=<preprocessor-feature-name>` — saved SHAP sample points for one feature; without `feature`, returns the five highest-ranked global features.
- `GET /model/info` — saved model metadata and Random Forest/XGBoost/CatBoost evaluation results.
- `GET /dataset/summary` — counts derived from the configured raw dataset.

## Prediction request

The `values` object must include all 44 numeric model features. The seven categorical values are top-level fields; `vehicle_id` is optional.

```json
{
  "vehicle_id": "FFV2-043642",
  "Vehicle_Model": "Truck",
  "Fuel_System_Material_Compatibility": "Standard",
  "Climate_Region": "Temperate",
  "Fuel_Vapor_Pressure_Class": "Class 2",
  "Towing_Flag": false,
  "Driving_Pattern": "Mixed",
  "Fuel_Line_Seal_Condition": "Pass",
  "values": {
    "Vehicle_Age_years": 5.0,
    "Engine_Size_cc": 2985
  }
}
```

The example shows the payload shape only; include every numeric feature from `NUMERIC_FEATURES` in `backend/app/main.py` for an actual request. Responses include `prediction`, `probability_yes`, `health_score`, `health_status`, `explanation`, `recommendations`, and `history_saved`. The health score is `100 - probability_yes * 100`, clamped to 0–100.

Vehicle IDs in the health artifact represent rows from the stratified test split. The API recreates that split using the saved preprocessing metadata and dataset target; it does not fabricate IDs from the row number.
