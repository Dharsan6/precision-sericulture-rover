import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import json
import logging
from datetime import datetime
import pandas as pd
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.database.connection import engine, SessionLocal, Base, run_idempotent_migrations
from backend.app.database.models import (
    MissionModel, SoilObservationModel, SoilAnalysisModel,
    SpatialPredictionModel, FertilizerPrescriptionModel,
    SOURCE_SENSOR, SOURCE_SYNTHETIC
)
from backend.app.services.agronomy_service import agronomy_engine
from backend.app.schemas.telemetry import SoilTelemetryBase
from ml.synthetic_generator import SyntheticPlantationGenerator
from ml.spatial_idw import SpatialIDWInterpolator
from ml.baseline_model import SpatialRandomForestBaseline
from ml.efficientnet_model import EfficientNetPipeline

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("ml_pipeline")

# ---------------------------------------------------------------------------
# Artifact locations (module constants so tests/CI can redirect them to a
# sandbox without touching the repository's tracked artifacts).
# ---------------------------------------------------------------------------
SYNTHETIC_CSV_PATH = "data/raw/synthetic_plantation_samples.csv"
RF_MODEL_PATH = "models/baseline/rf_nutrient_model.pkl"
EFF_MODEL_PATH = "models/efficientnet/spatial_regression.pt"
METRICS_SUMMARY_PATH = "models/metrics_summary.json"


# ---------------------------------------------------------------------------
# DATA GENERATION / IMPORT (explicit operation — append-only by default)
# ---------------------------------------------------------------------------
# Reference zone prescriptions shipped with the SYNTHETIC demo dataset.
# Upserted idempotently by zone_id as part of seeding; never written or
# deleted by training.
ZONE_PRESCRIPTIONS = [
    {
        "id": "Zone A",
        "name": "North-West (Nitrogen Deficient Sector)",
        "lat": 11.3927, "lon": 77.7336,
        "n": 105.0, "p": 12.0, "k": 15.0,
        "ph": 6.85, "ec": 0.65, "health": 68.0,
        "prio": "HIGH",
        "urea": 228.0, "ssp": 75.0, "mop": 25.0,
        "amend": "Apply 20 t/ha Farmyard Manure (FYM). Soil organic carbon is depressed.",
        "sched": "Split 1 (Basal): 50% Urea + 100% SSP + 50% MOP after pruning. Split 2 (Top Dress): 50% Urea + 50% MOP at 30 days.",
        "note": "Severe Nitrogen Shortfall (>100 kg/ha). Stunting shoot elongation and chlorophyll synthesis in Morus alba. Inoculate with Azotobacter chroococcum."
    },
    {
        "id": "Zone B",
        "name": "North-East (Phosphorus Deficient Sector)",
        "lat": 11.3927, "lon": 77.7348,
        "n": 18.0, "p": 58.0, "k": 12.0,
        "ph": 7.05, "ec": 0.62, "health": 74.0,
        "prio": "HIGH",
        "urea": 40.0, "ssp": 362.0, "mop": 20.0,
        "amend": "Band placement of Single Super Phosphate (SSP) near root feeding zone (15-20cm depth).",
        "sched": "100% SSP applied at bottom of furrow during intercultural operations after crown pruning.",
        "note": "Phosphorus deficiency observed. Hinders root establishment and secondary shoot vigor. Apply Phosphobacteria (PSB) @ 10kg/ha."
    },
    {
        "id": "Zone C",
        "name": "South-East (Potassium Deficient Sector)",
        "lat": 11.3915, "lon": 77.7348,
        "n": 12.0, "p": 14.0, "k": 52.0,
        "ph": 6.90, "ec": 0.60, "health": 76.0,
        "prio": "MODERATE",
        "urea": 26.0, "ssp": 88.0, "mop": 86.0,
        "amend": "Foliar spray of 1% Potassium Nitrate (KNO3) during dry spells to maintain leaf moisture retention for late-age silkworms.",
        "sched": "50% MOP at basal application, 50% at 28-30 days post pruning.",
        "note": "Potassium shortfall reduces drought resilience and succulent leaf moisture content critical for 5th instar silkworms."
    },
    {
        "id": "Zone D",
        "name": "South-West (Saline / High EC Sector)",
        "lat": 11.3915, "lon": 77.7336,
        "n": 22.0, "p": 10.0, "k": 14.0,
        "ph": 7.85, "ec": 1.75, "health": 59.0,
        "prio": "HIGH",
        "urea": 48.0, "ssp": 62.0, "mop": 23.0,
        "amend": "Apply 1.5 t/ha Mineral Gypsum (CaSO4.2H2O) + deep irrigation leaching to flush accumulated salts below root zone.",
        "sched": "Gypsum application 3 weeks before pruning; organic green manure mulching (Crotalaria juncea).",
        "note": "Electrical Conductivity exceeds critical threshold (>1.0 dS/m). Osmotic stress inhibits Mulberry root water absorption."
    },
    {
        "id": "Zone E",
        "name": "Center-West (Acidic Soil Patch)",
        "lat": 11.3921, "lon": 77.7338,
        "n": 28.0, "p": 22.0, "k": 18.0,
        "ph": 5.45, "ec": 0.58, "health": 64.0,
        "prio": "HIGH",
        "urea": 60.0, "ssp": 138.0, "mop": 30.0,
        "amend": "Apply 2.0 t/ha Agricultural Lime (CaCO3) or Dolomite to raise soil pH to 6.8.",
        "sched": "Broadcast agricultural lime evenly and incorporate 4 weeks prior to pruning.",
        "note": "Low pH (<5.8) induces Phosphorus fixation and potential micro-nutrient toxicity. Lime amendment restores nutrient availability."
    },
    {
        "id": "Zone F",
        "name": "Center-East (Optimal High-Yield Benchmark)",
        "lat": 11.3921, "lon": 77.7345,
        "n": 0.0, "p": 0.0, "k": 0.0,
        "ph": 6.95, "ec": 0.55, "health": 94.0,
        "prio": "LOW",
        "urea": 0.0, "ssp": 0.0, "mop": 0.0,
        "amend": "Maintain standard maintenance dosage: 20 t/ha FYM annually.",
        "sched": "Standard maintenance fertilization program.",
        "note": "Soil chemical and biological parameters meet prime CSRTI standards. Leaf yield potential > 55 MT/ha/yr."
    },
    {
        "id": "Zone G",
        "name": "South Central (Drainage Depression)",
        "lat": 11.3913, "lon": 77.7342,
        "n": 15.0, "p": 12.0, "k": 10.0,
        "ph": 6.75, "ec": 0.52, "health": 78.0,
        "prio": "MODERATE",
        "urea": 32.0, "ssp": 75.0, "mop": 16.0,
        "amend": "Construct subsurface ridge-and-furrow drainage channels to alleviate anaerobic root waterlogging.",
        "sched": "Drainage excavation prior to South-West monsoon onset.",
        "note": "Depression retains excess moisture (>65%). High risk of root rot (*Fusarium solani*). Drench with Trichoderma harzianum."
    }
]


def _observation_values_from_row(row: pd.Series) -> dict:
    """Maps one generator/CSV row onto SoilObservationModel column values
    (without `sample_id`, which the caller handles for upsert logic)."""
    return dict(
        mission_id=row["mission_id"],
        mission_name=row.get("mission_name", f"Mission {row['mission_id']}"),
        timestamp=datetime.fromisoformat(row["timestamp"]),
        latitude=row["latitude"],
        longitude=row["longitude"],
        altitude=row["altitude"],
        ph=row["ph"],
        ec=row["ec"],
        moisture=row["moisture"],
        temperature=row.get("temperature", 26.5),
        nitrogen=row["nitrogen"],
        phosphorus=row["phosphorus"],
        potassium=row["potassium"],
        organic_carbon=row.get("organic_carbon", 0.72),
        soil_health_index=row.get("soil_health_index", 80.0),
        soil_texture=row.get("soil_texture", "Red Sandy Loam"),
        mulberry_variety=row.get("mulberry_variety", "V1 (Victory-1)"),
        probe_depth_cm=row.get("probe_depth_cm", 15.0),
        battery_soc=row.get("battery_soc", 95.0),
        raw_modbus_hex=row.get("raw_modbus_hex"),
        rover_state=row["rover_state"],
        is_valid=True,
        source=SOURCE_SYNTHETIC,
    )


def _analysis_record_from_row(row: pd.Series):
    t_base = SoilTelemetryBase(
        sample_id=row["sample_id"],
        mission_id=row["mission_id"],
        mission_name=row.get("mission_name", f"Mission {row['mission_id']}"),
        timestamp=datetime.fromisoformat(row["timestamp"]),
        latitude=row["latitude"],
        longitude=row["longitude"],
        ph=row["ph"],
        ec=row["ec"],
        moisture=row["moisture"],
        temperature=row.get("temperature", 26.5),
        nitrogen=row["nitrogen"],
        phosphorus=row["phosphorus"],
        potassium=row["potassium"],
        organic_carbon=row.get("organic_carbon", 0.72),
        soil_health_index=row.get("soil_health_index", 80.0),
        soil_texture=row.get("soil_texture", "Red Sandy Loam"),
        mulberry_variety=row.get("mulberry_variety", "V1 (Victory-1)"),
        rover_state=row["rover_state"]
    )
    res = agronomy_engine.evaluate_sample(t_base)
    return SoilAnalysisModel(
        sample_id=row["sample_id"],
        ph_status=res.ph_status,
        ec_status=res.ec_status,
        n_deficiency=res.n_deficiency,
        p_deficiency=res.p_deficiency,
        k_deficiency=res.k_deficiency,
        urea_requirement=res.urea_requirement,
        ssp_requirement=res.ssp_requirement,
        mop_requirement=res.mop_requirement,
        lime_gypsum_requirement=res.lime_gypsum_requirement,
        fym_requirement=res.fym_requirement,
        bio_fertilizer_notes=res.bio_fertilizer_notes,
        overall_soil_status=res.overall_soil_status,
        sericulture_economic_impact=res.sericulture_economic_impact
    )


def _upsert_synthetic_rows(db: Session, df: pd.DataFrame) -> int:
    """Insert/update SYNTHETIC-tagged observations + analyses, idempotently.

    Never touches rows of other sources (SENSOR/IMPORTED): a synthetic sample
    whose sample_id collides with a non-synthetic row is skipped, not clobbered.
    """
    existing_synthetic = {
        r[0]: r[1]
        for r in db.query(SoilObservationModel.sample_id, SoilObservationModel.id)
        .filter(SoilObservationModel.source == SOURCE_SYNTHETIC).all()
    }
    existing_any = {
        r[0] for r in db.query(SoilObservationModel.sample_id).all()
    }
    existing_analyses = {
        r[0] for r in db.query(SoilAnalysisModel.sample_id).all()
    }
    existing_missions = {
        r[0] for r in db.query(MissionModel.mission_id).all()
    }

    upserted = 0
    for _, row in df.iterrows():
        m_id = row["mission_id"]
        m_name = row.get("mission_name", f"Mission {m_id}")
        if m_id not in existing_missions:
            db.add(MissionModel(
                mission_id=m_id,
                mission_name=m_name,
                status="COMPLETED",
                started_at=datetime.fromisoformat(row["timestamp"]),
            ))
            existing_missions.add(m_id)

        sid = row["sample_id"]
        values = _observation_values_from_row(row)
        if sid in existing_synthetic:
            db.query(SoilObservationModel).filter(
                SoilObservationModel.id == existing_synthetic[sid]
            ).update(values)
            upserted += 1
        elif sid in existing_any:
            logger.warning(
                f"Skipping synthetic sample {sid}: sample_id already exists "
                f"with a different data source (never overwriting rover data)."
            )
            continue
        else:
            db.add(SoilObservationModel(sample_id=sid, **values))
            existing_any.add(sid)
            upserted += 1

        if sid in existing_analyses:
            new_analysis = _analysis_record_from_row(row)
            db.query(SoilAnalysisModel).filter(
                SoilAnalysisModel.sample_id == sid
            ).update({
                c: getattr(new_analysis, c)
                for c in (
                    "ph_status", "ec_status", "n_deficiency", "p_deficiency",
                    "k_deficiency", "urea_requirement", "ssp_requirement",
                    "mop_requirement", "lime_gypsum_requirement",
                    "fym_requirement", "bio_fertilizer_notes",
                    "overall_soil_status", "sericulture_economic_impact",
                )
            })
        else:
            db.add(_analysis_record_from_row(row))
            existing_analyses.add(sid)

    return upserted


def upsert_zone_prescriptions(db: Session) -> int:
    """Upserts the reference zone prescriptions (idempotent by zone_id)."""
    existing = {
        r[0]: r[1]
        for r in db.query(FertilizerPrescriptionModel.zone_id, FertilizerPrescriptionModel.id).all()
    }
    for z in ZONE_PRESCRIPTIONS:
        values = dict(
            zone_name=z["name"],
            center_lat=z["lat"],
            center_lon=z["lon"],
            n_deficiency=z["n"],
            p_deficiency=z["p"],
            k_deficiency=z["k"],
            avg_ph=z["ph"],
            avg_ec=z["ec"],
            avg_health_score=z["health"],
            priority=z["prio"],
            urea_kg_ha=z["urea"],
            ssp_kg_ha=z["ssp"],
            mop_kg_ha=z["mop"],
            amendment_note=z["amend"],
            application_schedule=z["sched"],
            recommendation_note=z["note"],
        )
        if z["id"] in existing:
            db.query(FertilizerPrescriptionModel).filter(
                FertilizerPrescriptionModel.id == existing[z["id"]]
            ).update(values)
        else:
            db.add(FertilizerPrescriptionModel(zone_id=z["id"], **values))
    db.commit()
    return len(ZONE_PRESCRIPTIONS)


def seed_synthetic_data(num_samples: int = 1000, reset_synthetic: bool = False) -> pd.DataFrame:
    """Explicitly generate a synthetic plantation dataset and import it.

    Contract:
    - APPEND-ONLY: SENSOR/IMPORTED observations, missions, analyses and
      prescriptions are never deleted or overwritten.
    - IDEMPOTENT: rows are upserted on sample_id (source=SYNTHETIC); running
      the same seeded generation twice leaves row counts unchanged.
    - reset_synthetic=True replaces only prior SYNTHETIC rows (still leaves
      every other source and every other table untouched).
    """
    logger.info("==================================================================")
    logger.info("  SYNTHETIC DATASET GENERATION (explicit, append-only import)      ")
    logger.info("==================================================================")

    generator = SyntheticPlantationGenerator()
    df = generator.generate_dataset(num_samples=num_samples)

    os.makedirs(os.path.dirname(SYNTHETIC_CSV_PATH), exist_ok=True)
    df.to_csv(SYNTHETIC_CSV_PATH, index=False)
    logger.info(f"Saved synthetic dataset to {SYNTHETIC_CSV_PATH}")

    Base.metadata.create_all(bind=engine)
    run_idempotent_migrations()
    db: Session = SessionLocal()
    try:
        if reset_synthetic:
            syn_ids = [
                r[0] for r in db.query(SoilObservationModel.sample_id)
                .filter(SoilObservationModel.source == SOURCE_SYNTHETIC).all()
            ]
            if syn_ids:
                db.query(SoilAnalysisModel).filter(
                    SoilAnalysisModel.sample_id.in_(syn_ids)
                ).delete(synchronize_session=False)
                deleted = (
                    db.query(SoilObservationModel)
                    .filter(SoilObservationModel.source == SOURCE_SYNTHETIC)
                    .delete(synchronize_session=False)
                )
                db.commit()
                logger.info(f"Replaced {deleted} prior SYNTHETIC observations (other sources untouched).")

        n = _upsert_synthetic_rows(db, df)
        db.commit()
        logger.info(f"Synthetic import complete: {n} SYNTHETIC observations written/updated (append-only).")

        n_zones = upsert_zone_prescriptions(db)
        logger.info(f"Reference zone prescriptions upserted: {n_zones} zones.")
    finally:
        db.close()

    return df


# ---------------------------------------------------------------------------
# TRAINING (consumer of whatever data is already stored — never destructive)
# ---------------------------------------------------------------------------

def _observations_to_dataframe(rows) -> pd.DataFrame:
    records = []
    for r in rows:
        records.append({
            "sample_id": r.sample_id,
            "mission_id": r.mission_id,
            "latitude": float(r.latitude),
            "longitude": float(r.longitude),
            "ph": float(r.ph),
            "ec": float(r.ec),
            "moisture": float(r.moisture),
            "temperature": float(r.temperature) if r.temperature is not None else 26.5,
            "nitrogen": float(r.nitrogen),
            "phosphorus": float(r.phosphorus),
            "potassium": float(r.potassium),
            "organic_carbon": float(r.organic_carbon) if r.organic_carbon is not None else 0.72,
            "soil_health_index": float(r.soil_health_index) if r.soil_health_index is not None else 80.0,
        })
    return pd.DataFrame(records)


def _replace_prediction_grid(db: Session, model_type: str, points) -> int:
    """A trained model owns exactly its own grid rows (keyed by model_type).
    Replacing them never touches other models' grids or any other table."""
    db.query(SpatialPredictionModel).filter(
        SpatialPredictionModel.model_type == model_type
    ).delete(synchronize_session=False)
    for pt in points:
        db.add(SpatialPredictionModel(model_type=model_type, **pt))
    db.commit()
    return len(points)


def run_full_ml_pipeline(
    num_samples: int = 1000,
    seed_synthetic_if_empty: bool = True,
    rf_estimators: int = 100,
    eff_epochs: int = 35,
    grid_size: int = 50,
) -> dict:
    """Train IDW / Random Forest / PyTorch models on the data ALREADY in the DB.

    The pipeline is a CONSUMER of stored data:
        existing data -> load training dataset -> train models
        -> save artifacts/metrics -> replace only its own prediction grids

    It never deletes or overwrites observations, missions, analyses or
    prescriptions. Only `spatial_predictions` rows of the model being
    retrained are replaced (scoped by model_type).

    If the database contains no usable observations (fresh checkout) and
    `seed_synthetic_if_empty` is True, synthetic data is imported explicitly
    first via seed_synthetic_data() so the platform still boots with a
    demonstrable dataset.
    """
    logger.info("==================================================================")
    logger.info("  ML TRAINING PIPELINE (consumer mode — no data is destroyed)     ")
    logger.info("==================================================================")

    # 1. Ensure DB tables exist (and pre-existing DBs get new columns), then load the dataset.
    Base.metadata.create_all(bind=engine)
    run_idempotent_migrations()
    db: Session = SessionLocal()
    try:
        rows = db.query(SoilObservationModel).filter(SoilObservationModel.is_valid == True).all()  # noqa: E712
        source_counts = dict(
            db.query(SoilObservationModel.source, func.count(SoilObservationModel.id))
            .group_by(SoilObservationModel.source).all()
        )
    finally:
        db.close()

    if not rows:
        if not seed_synthetic_if_empty:
            raise RuntimeError(
                "No soil observations in the database. Run seed_synthetic_data() "
                "(or record rover samples) before training with "
                "seed_synthetic_if_empty=False."
            )
        logger.info("Database has no observations; explicitly seeding synthetic dataset (append-only).")
        df = seed_synthetic_data(num_samples=num_samples)
        source_counts = {SOURCE_SYNTHETIC: len(df)}
    else:
        df = _observations_to_dataframe(rows)
        logger.info(
            f"Loaded {len(df)} existing observations from database "
            f"({df['mission_id'].nunique()} missions, sources={source_counts}). "
            f"Training consumes existing data; nothing is deleted."
        )

    # 2. Spatial Interpolation Grid (IDW Baseline)
    logger.info("Generating IDW Spatial Interpolation Grid...")
    idw = SpatialIDWInterpolator()
    idw_grid_points = idw.fit_predict_grid(df, grid_size=grid_size)

    db: Session = SessionLocal()
    try:
        n_idw = _replace_prediction_grid(db, "IDW", idw_grid_points)
        logger.info(f"Saved {n_idw} IDW spatial grid points to database.")
    finally:
        db.close()

    # 3. Traditional ML Baseline (Random Forest)
    logger.info("Training Traditional ML Baseline (Random Forest)...")
    rf_baseline = SpatialRandomForestBaseline(n_estimators=rf_estimators)
    rf_metrics = rf_baseline.train_and_evaluate(df)
    os.makedirs(os.path.dirname(RF_MODEL_PATH), exist_ok=True)
    rf_baseline.save(RF_MODEL_PATH)
    logger.info(f"Random Forest Baseline Metrics: {json.dumps(rf_metrics, indent=2)}")

    rf_grid_points = rf_baseline.predict_grid(grid_size=grid_size)
    db: Session = SessionLocal()
    try:
        n_rf = _replace_prediction_grid(db, "RandomForest", rf_grid_points)
        logger.info(f"Saved {n_rf} Random Forest spatial grid points to database.")
    finally:
        db.close()

    # 4. PyTorch Spatial Regression Network
    logger.info("Training PyTorch Spatial Regression Network...")
    eff_pipeline = EfficientNetPipeline(epochs=eff_epochs)
    eff_metrics = eff_pipeline.train_and_evaluate(df)
    os.makedirs(os.path.dirname(EFF_MODEL_PATH), exist_ok=True)
    eff_pipeline.save(EFF_MODEL_PATH)
    logger.info(f"Spatial Regressor Metrics: {json.dumps(eff_metrics, indent=2)}")

    eff_grid_points = eff_pipeline.predict_grid(grid_size=grid_size)
    db: Session = SessionLocal()
    try:
        n_eff = _replace_prediction_grid(db, "EfficientNet", eff_grid_points)
        logger.info(f"Saved {n_eff} EfficientNet spatial grid points to database.")
    finally:
        db.close()

    # 5. Metrics summary artifact
    os.makedirs(os.path.dirname(METRICS_SUMMARY_PATH), exist_ok=True)
    summary_metrics = {
        "timestamp": datetime.utcnow().isoformat(),
        "baseline_random_forest": rf_metrics,
        "efficientnet_spatial_regressor": eff_metrics,
        "dataset_statistics": {
            "total_samples": int(len(df)),
            "total_missions": int(df["mission_id"].nunique()),
            "avg_ph": round(float(df["ph"].mean()), 2),
            "avg_ec": round(float(df["ec"].mean()), 2),
            "avg_soil_health": round(float(df["soil_health_index"].mean()), 1),
            "data_sources": {str(k): int(v) for k, v in source_counts.items()},
        }
    }
    with open(METRICS_SUMMARY_PATH, "w") as f:
        json.dump(summary_metrics, f, indent=2)

    logger.info("==================================================================")
    logger.info("  ML TRAINING COMPLETED (existing data preserved)                 ")
    logger.info("==================================================================")
    return summary_metrics


if __name__ == "__main__":
    # Explicit two-step CLI: generate/import (append-only) is separate from training.
    seed_synthetic_data(num_samples=1000)
    run_full_ml_pipeline(seed_synthetic_if_empty=False)
