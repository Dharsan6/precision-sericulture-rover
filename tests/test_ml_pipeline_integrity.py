"""
Batch 3 regression tests: ML pipeline + database integrity.

Guarantees locked in here:
1. Synthetic generation (seed_synthetic_data) is APPEND-ONLY and IDEMPOTENT —
   it never deletes or overwrites SENSOR/IMPORTED/legacy rows.
2. Training (run_full_ml_pipeline) is a pure CONSUMER: observations, missions,
   analyses and prescriptions survive repeated training runs unchanged; only
   the spatial_predictions grid of the model being retrained is replaced.
3. reset_synthetic=True removes ONLY SYNTHETIC-tagged rows.
4. run_idempotent_migrations adds soil_observations.source to legacy databases
   without touching existing rows and is safe to run repeatedly.

All tests run against an isolated temporary SQLite database with legacy-format
marker rows (source=NULL) mirroring pre-migration production data.
"""
import sys
import sqlite3
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.database import connection as db_connection
from backend.app.database.models import (
    Base, MissionModel, SoilObservationModel, SoilAnalysisModel,
    SpatialPredictionModel, FertilizerPrescriptionModel,
)
from backend.app.database.connection import run_idempotent_migrations
import ml.pipeline as pipeline
from ml.pipeline import seed_synthetic_data, run_full_ml_pipeline
from datetime import datetime


NUM_SYNTHETIC = 60  # small enough for fast RF/torch training in tests


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory):
    """Isolated DB + artifact sandbox. Patches the pipeline module's engine,
    SessionLocal and artifact paths; mirrors legacy rows (source=NULL)."""
    tmp = tmp_path_factory.mktemp("ml_integrity")
    db_url = f"sqlite:///{tmp / 'test.db'}"
    engine = create_engine(
        db_url, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(bind=engine)

    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = Session()
    # Legacy-format pre-existing "rover" records (source is NULL, as in the
    # real database before Batch 3's migration).
    db.add(MissionModel(mission_id="M_TEST", mission_name="Manual Validation Mission",
                        status="COMPLETED", started_at=datetime(2026, 1, 5, 9, 0, 0)))
    db.add(SoilObservationModel(
        sample_id="S_TEST_0001", mission_id="M_TEST", mission_name="Manual Validation Mission",
        timestamp=datetime(2026, 1, 5, 9, 15, 0),
        latitude=11.39210, longitude=77.73420, altitude=320.0,
        ph=6.91, ec=0.58, moisture=44.2, temperature=26.4,
        nitrogen=332.0, phosphorus=138.0, potassium=129.0,
        organic_carbon=0.74, soil_health_index=88.0,
        soil_texture="Red Sandy Loam", mulberry_variety="V1 (Victory-1)",
        probe_depth_cm=15.0, battery_soc=91.0, raw_modbus_hex="01 03 0E ...",
        rover_state="INTERROGATION", is_valid=True,
        source=None,  # legacy row: inserted before the source column existed
    ))
    db.add(SoilAnalysisModel(
        sample_id="S_TEST_0001", ph_status="OPTIMAL", ec_status="OPTIMAL",
        n_deficiency=18.0, p_deficiency=2.0, k_deficiency=11.0,
        urea_requirement=39.0, ssp_requirement=12.5, mop_requirement=18.3,
        lime_gypsum_requirement=0.0, fym_requirement=20.0,
        overall_soil_status="HEALTHY",
    ))
    # A rover record whose sample_id collides with the generator's id space:
    # generation must SKIP it, never overwrite it.
    db.add(SoilObservationModel(
        sample_id="S0001", mission_id="M_TEST", mission_name="Manual Validation Mission",
        timestamp=datetime(2026, 1, 5, 9, 16, 0),
        latitude=11.39211, longitude=77.73421, altitude=320.0,
        ph=6.90, ec=0.57, moisture=44.0, temperature=26.4,
        nitrogen=999.0, phosphorus=138.0, potassium=129.0,
        rover_state="INTERROGATION", is_valid=True,
        source=None,  # legacy row: inserted before the source column existed
    ))
    db.commit()
    db.close()

    # Patch the pipeline module to the sandbox.
    (tmp / "artifacts").mkdir()
    pipeline.engine = engine
    pipeline.SessionLocal = Session
    pipeline.run_idempotent_migrations = lambda: None
    pipeline.SYNTHETIC_CSV_PATH = str(tmp / "artifacts" / "synthetic.csv")
    pipeline.RF_MODEL_PATH = str(tmp / "artifacts" / "rf.pkl")
    pipeline.EFF_MODEL_PATH = str(tmp / "artifacts" / "eff.pt")
    pipeline.METRICS_SUMMARY_PATH = str(tmp / "artifacts" / "metrics.json")

    yield {"engine": engine, "Session": Session, "tmp": tmp}
    engine.dispose()


def _counts(Session):
    db = Session()
    try:
        return {
            "missions": db.query(MissionModel).count(),
            "observations": db.query(SoilObservationModel).count(),
            "analyses": db.query(SoilAnalysisModel).count(),
            "predictions": db.query(SpatialPredictionModel).count(),
            "prescriptions": db.query(FertilizerPrescriptionModel).count(),
            "synthetic_obs": db.query(SoilObservationModel)
                .filter(SoilObservationModel.source == "SYNTHETIC").count(),
        }
    finally:
        db.close()


def _marker(Session):
    db = Session()
    try:
        row = db.query(SoilObservationModel).filter(
            SoilObservationModel.sample_id == "S_TEST_0001").one()
        coll = db.query(SoilObservationModel).filter(
            SoilObservationModel.sample_id == "S0001").one()
        ana = db.query(SoilAnalysisModel).filter(
            SoilAnalysisModel.sample_id == "S_TEST_0001").one()
        return (row.nitrogen, row.source, row.ph, ana.overall_soil_status,
                coll.nitrogen, coll.source)
    finally:
        db.close()


def test_generation_is_append_only_and_idempotent(sandbox):
    Session = sandbox["Session"]
    before = _counts(Session)
    assert before["observations"] == 2  # legacy markers only

    df = seed_synthetic_data(num_samples=NUM_SYNTHETIC)
    assert len(df) == NUM_SYNTHETIC

    after_first = _counts(Session)
    # Added: synthetic observations + their analyses + generator missions + 7 zones.
    # S0001 collides with the legacy rover row -> SKIPPED, so NUM_SYNTHETIC - 1
    # synthetic rows are actually imported.
    expected_synthetic = NUM_SYNTHETIC - 1
    assert after_first["observations"] == before["observations"] + expected_synthetic
    assert after_first["synthetic_obs"] == expected_synthetic
    assert after_first["analyses"] == before["analyses"] + expected_synthetic
    assert after_first["prescriptions"] == 7
    assert after_first["missions"] == before["missions"] + 10

    # Historical records preserved untouched (ORM default tags legacy rows
    # 'SENSOR'; truly-NULL legacy rows are covered by the raw-SQL migration test).
    nitrogen, source, ph, status, coll_n, coll_src = _marker(Session)
    assert nitrogen == 332.0  # S_TEST_0001 marker row unchanged
    assert coll_n == 999.0 and coll_src != "SYNTHETIC"  # colliding rover row: never overwritten
    assert source != "SYNTHETIC" and ph == 6.91 and status == "HEALTHY"
    # Exactly one row for the colliding sample_id (skip, not duplicate).
    db = Session()
    assert db.query(SoilObservationModel).filter(
        SoilObservationModel.sample_id == "S0001").count() == 1
    db.close()

    # Idempotency: identical seeded generation changes nothing.
    seed_synthetic_data(num_samples=NUM_SYNTHETIC)
    after_second = _counts(Session)
    assert after_second == after_first

    # And the colliding rover row STILL survived the second run.
    nitrogen, source, ph, status, coll_n, coll_src = _marker(Session)
    assert coll_n == 999.0


def test_training_preserves_history_and_scopes_predictions(sandbox):
    Session = sandbox["Session"]
    seed_synthetic_data(num_samples=NUM_SYNTHETIC)
    baseline = _counts(Session)

    # Train twice with small budgets (fast) and a small grid.
    for _ in range(2):
        metrics = run_full_ml_pipeline(
            seed_synthetic_if_empty=False, rf_estimators=10, eff_epochs=2, grid_size=10
        )

    after = _counts(Session)
    # Historical tables: byte-for-byte identical COUNTS after two training runs.
    for key in ("observations", "missions", "analyses", "prescriptions"):
        assert after[key] == baseline[key], f"{key} was mutated by training!"

    # Predictions: replaced per model_type, not appended.
    assert after["predictions"] == 3 * 100  # IDW + RandomForest + EfficientNet grids
    db = Session()
    for mt in ("IDW", "RandomForest", "EfficientNet"):
        assert db.query(SpatialPredictionModel).filter(
            SpatialPredictionModel.model_type == mt).count() == 100
    db.close()

    # Artifacts produced.
    for p in (pipeline.RF_MODEL_PATH, pipeline.EFF_MODEL_PATH,
              pipeline.METRICS_SUMMARY_PATH, pipeline.SYNTHETIC_CSV_PATH):
        assert Path(p).exists(), f"artifact missing: {p}"
    assert "baseline_random_forest" in metrics and "efficientnet_spatial_regressor" in metrics
    assert metrics["dataset_statistics"]["total_samples"] == baseline["observations"]

    # Historical records still intact after training.
    nitrogen, source, ph, status, coll_n, coll_src = _marker(Session)
    assert coll_n == 999.0 and source != "SYNTHETIC" and ph == 6.91


def test_reset_synthetic_only_removes_synthetic(sandbox):
    Session = sandbox["Session"]
    # Self-sufficient: ensure the synthetic dataset exists (no-op if already
    # seeded by earlier tests in this module — generation is idempotent).
    seed_synthetic_data(num_samples=NUM_SYNTHETIC)
    before = _counts(Session)
    assert before["synthetic_obs"] == NUM_SYNTHETIC - 1  # S0001 skipped (collision)

    seed_synthetic_data(num_samples=NUM_SYNTHETIC, reset_synthetic=True)

    after = _counts(Session)
    assert after["synthetic_obs"] == NUM_SYNTHETIC - 1  # replaced, skip preserved
    # Legacy marker rows and reference prescriptions untouched.
    nitrogen, source, ph, status, coll_n, coll_src = _marker(Session)
    assert coll_n == 999.0 and source != "SYNTHETIC" and ph == 6.91
    assert after["prescriptions"] == 7


def test_source_migration_is_idempotent_and_preserves_rows(tmp_path):
    # Simulate a legacy database: soil_observations WITHOUT the source column.
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db)
    conn.execute("CREATE TABLE soil_observations (id INTEGER PRIMARY KEY, "
                 "sample_id VARCHAR NOT NULL, ph FLOAT)")
    conn.execute("INSERT INTO soil_observations (sample_id, ph) VALUES ('LEGACY_1', 6.9)")
    conn.commit()
    conn.close()

    # Point the connection module at the legacy file and run the migration.
    original_engine = db_connection.engine
    legacy_engine = create_engine(f"sqlite:///{legacy_db}",
                                  connect_args={"check_same_thread": False})
    try:
        db_connection.engine = legacy_engine
        run_idempotent_migrations()
        run_idempotent_migrations()  # second run must be a no-op

        check = sqlite3.connect(legacy_db)
        cols = [r[1] for r in check.execute("PRAGMA table_info(soil_observations)")]
        rows = check.execute("SELECT sample_id, ph, source FROM soil_observations").fetchall()
        check.close()
        assert "source" in cols
        assert rows == [("LEGACY_1", 6.9, None)]  # existing row preserved
    finally:
        db_connection.engine = original_engine
        legacy_engine.dispose()


def test_empty_db_training_can_be_forced_to_fail(sandbox):
    """Training without data and with seed_synthetic_if_empty=False must raise,
    never silently wipe-and-seed."""
    # Sandbox still has data, so verify the guard via a truly empty DB.
    tmp = sandbox["tmp"] / "empty"
    tmp.mkdir()
    engine = create_engine(f"sqlite:///{tmp / 'empty.db'}",
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    pipeline.engine = engine
    pipeline.SessionLocal = Session
    try:
        with pytest.raises(RuntimeError):
            run_full_ml_pipeline(seed_synthetic_if_empty=False, rf_estimators=10,
                                 eff_epochs=1, grid_size=5)
    finally:
        # Restore the main sandbox for any later tests.
        pipeline.engine = sandbox["engine"]
        pipeline.SessionLocal = sandbox["Session"]
        engine.dispose()
