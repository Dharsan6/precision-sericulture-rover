"""Field intelligence API: explicitly separates simulated and reported live telemetry.

Map coordinates are observations, not proof that a physical robot visited a place.
Recommendations are exploratory and require field/lab validation.
"""
import math
import csv
import io
import os
import secrets
from collections import deque
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Float, Integer, String, Boolean, UniqueConstraint
from sqlalchemy.orm import Session

from backend.app.database.connection import Base, engine, get_db, run_idempotent_migrations
from backend.app.database.models import SoilObservationModel, MissionModel, SoilAnalysisModel, SOURCE_SYNTHETIC
from backend.app.services.agronomy_service import agronomy_engine
from backend.app.schemas.telemetry import SoilTelemetryBase, SoilTelemetryCreate
from backend.app.services.modbus_decoder import ZTS3002ModbusDecoder
from sqlalchemy.exc import IntegrityError
from backend.app.api.simulator_api import sim_instance

router = APIRouter(prefix="/api/field", tags=["Field Intelligence"])


def _ensure_field_schema(db: Session):
    """Ensure field_* tables and migrated columns exist for the active database bind."""
    bind = db.get_bind() or engine
    Base.metadata.create_all(bind=bind)
    if bind is engine:
        run_idempotent_migrations()


class FieldPositionModel(Base):
    """Separate authenticated reported-position history from demonstration navigation."""
    __tablename__ = "field_position_events"
    id = Column(Integer, primary_key=True)
    mission_id = Column(String, index=True, nullable=False)
    timestamp = Column(DateTime, index=True, nullable=False, default=datetime.utcnow)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    heading_deg = Column(Float, default=0)
    speed_mps = Column(Float, default=0)
    battery_soc = Column(Float, nullable=True)
    gps_fix = Column(String, nullable=True)
    horizontal_accuracy_m = Column(Float, nullable=True)


class FieldPositionInput(BaseModel):
    mission_id: str = Field(min_length=1, max_length=100)
    timestamp: Optional[datetime] = None
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    heading_deg: float = Field(default=0, ge=0, le=360)
    speed_mps: float = Field(default=0, ge=0)
    battery_soc: Optional[float] = Field(default=None, ge=0, le=100)
    gps_fix: Literal["3D_FIX", "RTK_FIX"]
    horizontal_accuracy_m: float = Field(ge=0, le=25)




class FieldCheckpointModel(Base):
    __tablename__ = "field_checkpoints"
    id = Column(Integer, primary_key=True)
    mission_id = Column(String, nullable=False, index=True)
    checkpoint_id = Column(String, nullable=False)
    sequence = Column(Integer, nullable=False)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    description = Column(String, nullable=False, default="Field checkpoint")
    gps_accuracy_m = Column(Float, nullable=True)
    origin = Column(String, nullable=False, default="USER")
    validation_status = Column(String, nullable=False, default="UNVALIDATED")
    __table_args__ = (UniqueConstraint("mission_id", "checkpoint_id", name="uq_field_checkpoint"),)


class FieldSampleEvidence(Base):
    """An authenticated submitted sample, distinct from unauthenticated SENSOR rows."""
    __tablename__ = "field_sample_evidence"
    id = Column(Integer, primary_key=True)
    sample_id = Column(String, nullable=False, unique=True, index=True)
    mission_id = Column(String, nullable=False, index=True)
    checkpoint_id = Column(String, nullable=True)
    gps_fix = Column(String, nullable=False)
    received_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class CheckpointInput(BaseModel):
    mission_id: str = Field(min_length=1, max_length=100)
    checkpoint_id: str = Field(min_length=1, max_length=80)
    sequence: int = Field(ge=1, le=500)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    description: str = Field(default="Field checkpoint", max_length=200)
    gps_accuracy_m: Optional[float] = Field(default=None, ge=0, le=1000)


class LiveMeasurementInput(SoilTelemetryCreate):
    checkpoint_id: Optional[str] = None
    gps_fix: Literal["2D_FIX", "3D_FIX", "RTK_FIX"]
    gps_accuracy_m: float = Field(ge=0, le=50)


def _authorize_rover_token(token: Optional[str]):
    configured = os.getenv("TERRAX_ROVER_INGEST_TOKEN", "")
    if not configured:
        raise HTTPException(status_code=503, detail="Hardware ingest disabled: set TERRAX_ROVER_INGEST_TOKEN")
    if not token or not secrets.compare_digest(token, configured):
        raise HTTPException(status_code=401, detail="Invalid rover token")


def _check_recent_timestamp(t: datetime) -> datetime:
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    normalized = t.astimezone(timezone.utc)
    if abs((datetime.now(timezone.utc) - normalized).total_seconds()) > 120:
        raise HTTPException(status_code=422, detail="Measurement timestamp is stale or in the future")
    return normalized.replace(tzinfo=None)


@router.post("/checkpoints", status_code=201)
def create_checkpoint(payload: CheckpointInput, x_rover_token: Optional[str] = Header(default=None),
                      db: Session = Depends(get_db)):
    _authorize_rover_token(x_rover_token)
    if not db.query(MissionModel).filter(MissionModel.mission_id == payload.mission_id).first():
        db.add(MissionModel(mission_id=payload.mission_id, status="ACTIVE"))
        db.flush()
    if db.query(FieldCheckpointModel).filter(
        FieldCheckpointModel.mission_id == payload.mission_id,
        FieldCheckpointModel.checkpoint_id == payload.checkpoint_id,
    ).first():
        raise HTTPException(status_code=409, detail="Checkpoint ID already exists in mission")
    checkpoint = FieldCheckpointModel(
        mission_id=payload.mission_id, checkpoint_id=payload.checkpoint_id,
        sequence=payload.sequence, latitude=payload.latitude, longitude=payload.longitude,
        description=payload.description, gps_accuracy_m=payload.gps_accuracy_m,
    )
    db.add(checkpoint)
    db.commit()
    return {"mission_id": checkpoint.mission_id, "checkpoint_id": checkpoint.checkpoint_id, "status": "CREATED"}


@router.post("/measurements", status_code=201)
def receive_hardware_measurement(payload: LiveMeasurementInput,
                                 x_rover_token: Optional[str] = Header(default=None),
                                 db: Session = Depends(get_db)):
    """Accept authenticated sensor reports; hardware identity alone does not prove calibration."""
    _authorize_rover_token(x_rover_token)
    observed = _check_recent_timestamp(payload.timestamp)
    valid, reason = ZTS3002ModbusDecoder.validate_reading(payload.model_dump())
    if not valid:
        raise HTTPException(status_code=422, detail=reason)
    if payload.rover_state != "INTERROGATION":
        raise HTTPException(status_code=422, detail="Sampling allowed only in INTERROGATION")
    checkpoint = None
    if payload.checkpoint_id:
        checkpoint = db.query(FieldCheckpointModel).filter(
            FieldCheckpointModel.mission_id == payload.mission_id,
            FieldCheckpointModel.checkpoint_id == payload.checkpoint_id,
        ).first()
        if not checkpoint:
            raise HTTPException(status_code=404, detail="Checkpoint not defined for mission")
        if distance_m(payload.latitude, payload.longitude, checkpoint.latitude, checkpoint.longitude) > 20:
            raise HTTPException(status_code=422, detail="Reported position is too far from checkpoint")
    if db.query(SoilObservationModel).filter(SoilObservationModel.sample_id == payload.sample_id).first():
        raise HTTPException(status_code=409, detail="Sample ID already exists")
    if not db.query(MissionModel).filter(MissionModel.mission_id == payload.mission_id).first():
        db.add(MissionModel(mission_id=payload.mission_id, status="ACTIVE"))
        db.flush()
    record = SoilObservationModel(
        sample_id=payload.sample_id, mission_id=payload.mission_id,
        timestamp=observed, latitude=payload.latitude, longitude=payload.longitude,
        altitude=payload.altitude, ph=payload.ph, ec=payload.ec,
        moisture=payload.moisture, temperature=payload.temperature,
        nitrogen=payload.nitrogen, phosphorus=payload.phosphorus,
        potassium=payload.potassium, organic_carbon=payload.organic_carbon,
        soil_health_index=payload.soil_health_index,
        rover_state=payload.rover_state, source="SENSOR",
        is_valid=True, raw_modbus_hex=payload.raw_modbus_hex,
    )
    db.add(record)
    db.add(FieldSampleEvidence(sample_id=payload.sample_id, mission_id=payload.mission_id,
                               checkpoint_id=payload.checkpoint_id, gps_fix=payload.gps_fix))
    outcome = agronomy_engine.evaluate_sample(payload)
    db.add(SoilAnalysisModel(
        sample_id=payload.sample_id, ph_status=outcome.ph_status, ec_status=outcome.ec_status,
        n_deficiency=outcome.n_deficiency, p_deficiency=outcome.p_deficiency,
        k_deficiency=outcome.k_deficiency, urea_requirement=outcome.urea_requirement,
        ssp_requirement=outcome.ssp_requirement, mop_requirement=outcome.mop_requirement,
        lime_gypsum_requirement=outcome.lime_gypsum_requirement,
        fym_requirement=outcome.fym_requirement, bio_fertilizer_notes=outcome.bio_fertilizer_notes,
        overall_soil_status=outcome.overall_soil_status,
        sericulture_economic_impact=outcome.sericulture_economic_impact,
    ))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Sample already recorded")
    return {"sample_id": payload.sample_id, "status": "RECORDED",
            "source": "AUTHENTICATED_SENSOR_REPORT_UNVERIFIED",
            "calibration": "NOT_VALIDATED"}



class PestObservationModel(Base):
    __tablename__ = "field_pest_observations"
    id = Column(Integer, primary_key=True)
    mission_id = Column(String, nullable=False, index=True)
    checkpoint_id = Column(String, nullable=False)
    observed_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    crop_variety = Column(String, nullable=True)
    crop_stage = Column(String, nullable=False)
    symptoms = Column(String, nullable=False)
    suspected_pest = Column(String, nullable=True)
    photo_url = Column(String, nullable=True)
    diagnosis_status = Column(String, nullable=True, default="SUSPECTED_ISSUE")
    diagnosis_verified = Column(Boolean, nullable=False, default=False)
    agronomist_review = Column(String, nullable=True)
    jurisdiction = Column(String, nullable=True)
    label_requirements = Column(String, nullable=True)
    treatment_restrictions = Column(String, nullable=True)
    documented_dosage = Column(String, nullable=True)


class PestObservationInput(BaseModel):
    mission_id: str = Field(min_length=1, max_length=100)
    checkpoint_id: str = Field(min_length=1, max_length=80)
    crop_variety: Optional[str] = Field(default="Morus alba (V1)", max_length=100)
    crop_stage: str = Field(min_length=1, max_length=100)
    symptoms: str = Field(min_length=1, max_length=1200)
    suspected_pest: Optional[str] = Field(default=None, max_length=200)
    photo_url: Optional[str] = Field(default=None, max_length=512)
    diagnosis_status: Literal["NO_EVIDENCE", "SUSPECTED_ISSUE"] = "SUSPECTED_ISSUE"


@router.post("/pest-observations", status_code=201)
def add_pest_observation(payload: PestObservationInput,
                         x_rover_token: Optional[str] = Header(default=None),
                         db: Session = Depends(get_db)):
    _authorize_rover_token(x_rover_token)
    checkpoint = db.query(FieldCheckpointModel).filter(
        FieldCheckpointModel.mission_id == payload.mission_id,
        FieldCheckpointModel.checkpoint_id == payload.checkpoint_id,
    ).first()
    if not checkpoint:
        raise HTTPException(status_code=404, detail="Unknown checkpoint")
    item = PestObservationModel(
        mission_id=payload.mission_id, checkpoint_id=payload.checkpoint_id,
        crop_variety=payload.crop_variety,
        crop_stage=payload.crop_stage, symptoms=payload.symptoms,
        suspected_pest=payload.suspected_pest,
        photo_url=payload.photo_url,
        diagnosis_status=payload.diagnosis_status,
        diagnosis_verified=False,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"id": item.id, "status": "AWAITING_EXPERT_DIAGNOSIS",
            "diagnosis_status": item.diagnosis_status,
            "pesticide_dose": None}


@router.get("/pest-observations")
def list_pest_observations(mission_id: str = Query(min_length=1, max_length=100),
                           db: Session = Depends(get_db)):
    _ensure_field_schema(db)
    entries = (db.query(PestObservationModel)
               .filter(PestObservationModel.mission_id == mission_id)
               .order_by(PestObservationModel.observed_at.desc()).limit(200).all())
    return [
        {"id": p.id, "checkpoint_id": p.checkpoint_id,
         "observed_at": p.observed_at.isoformat() if p.observed_at else None,
         "crop_variety": p.crop_variety,
         "crop_stage": p.crop_stage, "symptoms": p.symptoms,
         "suspected_pest": p.suspected_pest,
         "photo_url": p.photo_url,
         "diagnosis_status": "VERIFIED_DIAGNOSIS" if p.diagnosis_verified else (p.diagnosis_status or "SUSPECTED_ISSUE"),
         "diagnosis_verified": p.diagnosis_verified,
         "agronomist_review": p.agronomist_review,
         "jurisdiction": p.jurisdiction,
         "label_requirements": p.label_requirements,
         "treatment_restrictions": p.treatment_restrictions,
         "documented_dosage": p.documented_dosage if p.diagnosis_verified else None,
         "pesticide_dose": p.documented_dosage if p.diagnosis_verified else None,
         "status": "AWAITING_EXPERT_DIAGNOSIS" if not p.diagnosis_verified else "EXPERT_REVIEWED"}
        for p in entries
    ]


class PestReviewInput(BaseModel):
    diagnosis_verified: bool
    agronomist_review: str = Field(min_length=3, max_length=1200)
    jurisdiction: Optional[str] = Field(default=None, max_length=200)
    label_requirements: Optional[str] = Field(default=None, max_length=500)
    treatment_restrictions: Optional[str] = Field(default=None, max_length=500)
    documented_dosage: Optional[str] = Field(default=None, max_length=255)


@router.patch("/pest-observations/{obs_id}/review")
def review_pest_observation(obs_id: int, payload: PestReviewInput,
                            x_rover_token: Optional[str] = Header(default=None),
                            db: Session = Depends(get_db)):
    _authorize_rover_token(x_rover_token)
    item = db.query(PestObservationModel).filter(PestObservationModel.id == obs_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Pest observation not found")
    item.diagnosis_verified = payload.diagnosis_verified
    item.diagnosis_status = "VERIFIED_DIAGNOSIS" if payload.diagnosis_verified else "SUSPECTED_ISSUE"
    item.agronomist_review = payload.agronomist_review
    item.jurisdiction = payload.jurisdiction
    item.label_requirements = payload.label_requirements
    item.treatment_restrictions = payload.treatment_restrictions
    item.documented_dosage = payload.documented_dosage if payload.diagnosis_verified else None
    db.commit()
    return {
        "id": item.id,
        "diagnosis_verified": item.diagnosis_verified,
        "diagnosis_status": item.diagnosis_status,
        "agronomist_review": item.agronomist_review,
        "jurisdiction": item.jurisdiction,
        "label_requirements": item.label_requirements,
        "treatment_restrictions": item.treatment_restrictions,
        "documented_dosage": item.documented_dosage,
        "status": "EXPERT_REVIEWED" if item.diagnosis_verified else "AWAITING_EXPERT_DIAGNOSIS",
    }


@router.get("/pest-guidance")
def pest_guidance():
    return {
        "status": "NO_RECOMMENDATION_WITHOUT_VERIFIED_DIAGNOSIS",
        "pesticide_dose": None,
        "reason": "Soil pH, EC and NPK cannot identify pest species, resistance, disease or label-approved application rates.",
        "required": ["confirmed pest/crop diagnosis", "crop stage", "local pesticide registration",
                     "label-reviewed dose and application interval", "qualified agronomic review"],
    }


def distance_m(a, b, c, d):
    r1, r2 = math.radians(a), math.radians(c)
    dl, dn = r2-r1, math.radians(d-b)
    h = math.sin(dl/2)**2 + math.cos(r1)*math.cos(r2)*math.sin(dn/2)**2
    return 6371000 * 2 * math.asin(min(1.0, math.sqrt(h)))


def provenance(sample):
    if sample.sample_id.startswith("S_ROV_"):
        return "SIMULATED"
    if sample.source == SOURCE_SYNTHETIC:
        return "SYNTHETIC"
    return "REPORTED_SENSOR_UNVERIFIED" if sample.source == "SENSOR" else "IMPORTED_OR_LEGACY"


def as_point(row):
    return {
        "sample_id": row.sample_id,
        "mission_id": row.mission_id,
        "latitude": row.latitude,
        "longitude": row.longitude,
        "timestamp": row.timestamp.isoformat() if row.timestamp else None,
        "ph": row.ph, "ec": row.ec,
        "nitrogen": row.nitrogen, "phosphorus": row.phosphorus,
        "potassium": row.potassium,
        "source": provenance(row),
    }


_demo_trace = deque(maxlen=500)


@router.get("/overview")
def field_overview(
    mission_id: str = Query(default="M001", max_length=100),
    mode: Literal["SIMULATED", "LIVE"] = "SIMULATED",
    db: Session = Depends(get_db),
):
    _ensure_field_schema(db)
    persisted = (db.query(FieldCheckpointModel)
                 .filter(FieldCheckpointModel.mission_id == mission_id)
                 .order_by(FieldCheckpointModel.sequence).all())
    waypoints = ([{"id": cp.checkpoint_id, "desc": cp.description,
                   "lat": cp.latitude, "lon": cp.longitude} for cp in persisted]
                 if persisted else (sim_instance.waypoints if mission_id == sim_instance.mission_id and mode == "SIMULATED" else []))
    rows = (db.query(SoilObservationModel)
            .filter(SoilObservationModel.mission_id == mission_id)
            .order_by(SoilObservationModel.timestamp.desc()).limit(300).all())
    # Synthetic field generation is not an observation by the physical rover.
    verified_evidence = db.query(FieldSampleEvidence).filter(FieldSampleEvidence.mission_id == mission_id).all()
    verified_ids = {e.sample_id for e in verified_evidence}
    # LIVE never includes legacy unauthenticated observations or simulated readings.
    # Authenticated ingestion is still not proof of physical calibration.
    rows = [r for r in rows if (r.sample_id in verified_ids if mode == "LIVE"
                                else r.source != SOURCE_SYNTHETIC and r.sample_id not in verified_ids)]
    def origin(row):
        return "AUTHENTICATED_SENSOR_REPORT_UNVERIFIED" if row.sample_id in verified_ids else provenance(row)
    observations = [{**as_point(r), "source": origin(r)} for r in reversed(rows)]
    checkpoints = []
    for idx, wp in enumerate(waypoints, start=1):
        explicit_ids = {e.sample_id for e in verified_evidence if e.checkpoint_id == wp["id"]}
        matches = [r for r in rows if (r.sample_id in explicit_ids if mode == "LIVE"
                   else distance_m(r.latitude, r.longitude, wp["lat"], wp["lon"]) <= 20)]
        match = max(matches, key=lambda r: r.timestamp or datetime.min) if matches else None
        checkpoints.append({
            "id": wp["id"], "sequence": wp.get("sequence", idx), "description": wp["desc"],
            "latitude": wp["lat"], "longitude": wp["lon"],
            "sample_id": match.sample_id if match else None,
            "timestamp": match.timestamp.isoformat() if match and match.timestamp else None,
            "source": origin(match) if match else None,
            "status": "SAMPLED" if match else "PENDING",
        })

    rover = None
    track = []
    logs = []
    active_waypoint_id = None
    connection = "SIMULATION" if mode == "SIMULATED" else "NOT_CONNECTED"
    if mode == "SIMULATED" and mission_id == sim_instance.mission_id:
        status = sim_instance.get_status()
        gps = status["gps"]
        active_waypoint_id = status["current_waypoint"]["id"] if status.get("current_waypoint") else None
        logs = status.get("logs", [])
        rover = {
            "latitude": gps["latitude"], "longitude": gps["longitude"],
            "heading_deg": gps.get("heading_deg", 0.0),
            "speed_mps": gps.get("speed_mps", 0.0),
            "gps_fix": gps.get("fix", "SIMULATED_3D"),
            "horizontal_accuracy_m": None,
            "rover_state": status["rover_state"],
            "waypoint_index": status["waypoint_index"],
            "active_waypoint_id": active_waypoint_id,
            "battery_soc": status["hardware"]["battery_soc"],
            "timestamp": status.get("timestamp"),
            "source": "SIMULATED",
        }
        position = (gps["latitude"], gps["longitude"])
        if not _demo_trace or distance_m(*_demo_trace[-1], *position) >= 0.1:
            _demo_trace.append(position)
        track = [{"latitude": a, "longitude": b} for a, b in _demo_trace]
    elif mode == "LIVE":
        positions = (db.query(FieldPositionModel)
                     .filter(FieldPositionModel.mission_id == mission_id)
                     .order_by(FieldPositionModel.timestamp.desc()).limit(500).all())
        if positions:
            latest = positions[0]
            age = (datetime.now(timezone.utc) -
                   latest.timestamp.replace(tzinfo=timezone.utc)).total_seconds()
            connection = "REPORTED_RECENTLY" if 0 <= age <= 20 else "STALE"
            rover = {
                "latitude": latest.latitude, "longitude": latest.longitude,
                "heading_deg": latest.heading_deg or 0.0,
                "speed_mps": latest.speed_mps or 0.0,
                "gps_fix": latest.gps_fix or "REPORTED_FIX",
                "horizontal_accuracy_m": latest.horizontal_accuracy_m,
                "rover_state": "REPORTED_POSITION",
                "waypoint_index": None,
                "battery_soc": latest.battery_soc,
                "timestamp": latest.timestamp.isoformat(),
                "last_seen_age_s": round(max(0.0, age), 1),
                "source": "AUTHENTICATED_POSITION_REPORT",
            }
            track = [{"latitude": p.latitude, "longitude": p.longitude}
                     for p in reversed(positions)]

    completed_count = sum(c["status"] == "SAMPLED" for c in checkpoints)
    total_count = len(checkpoints)
    field_boundary = None
    if mode == "SIMULATED" and mission_id == sim_instance.mission_id and checkpoints:
        lats = [c["latitude"] for c in checkpoints]
        lons = [c["longitude"] for c in checkpoints]
        pad = 0.00022
        field_boundary = {
            "label": "Simulated Demonstration Plantation Boundary (Not Surveyed)",
            "source": "SIMULATED",
            "polygon": [
                [min(lats) - pad, min(lons) - pad],
                [max(lats) + pad, min(lons) - pad],
                [max(lats) + pad, max(lons) + pad],
                [min(lats) - pad, max(lons) + pad],
            ],
        }
    return {
        "mission_id": mission_id, "mode": mode, "connection": connection,
        "rover": rover, "track": track, "logs": logs,
        "active_waypoint_id": active_waypoint_id,
        "field_boundary": field_boundary,
        "waypoints": checkpoints, "observations": observations,
        "targets": agronomy_engine.targets,
        "summary": {
            "sample_count": len(rows),
            "checkpoints_completed": completed_count,
            "checkpoints_total": total_count,
            "progress_pct": round((completed_count / total_count) * 100.0, 1) if total_count else 0.0,
        },
    }




@router.get("/report.csv")
def export_checkpoint_report(
    mission_id: str = Query(default="M001", max_length=100),
    mode: Literal["SIMULATED", "LIVE"] = "SIMULATED",
    db: Session = Depends(get_db),
):
    """Download checkpoint-level observations with their provenance and comparison targets."""
    overview = field_overview(mission_id=mission_id, mode=mode, db=db)
    samples = {row.sample_id: row for row in db.query(SoilObservationModel).filter(
        SoilObservationModel.mission_id == mission_id).all()}
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "mission_id", "mode", "checkpoint_id", "status", "sample_id",
        "data_origin", "timestamp", "latitude", "longitude", "pH",
        "pH_target_min", "pH_target_max", "EC_dS_m", "EC_target_max_dS_m",
        "moisture_percent", "temperature_C", "N_reported", "P_reported",
        "K_reported", "N_target_configured", "P_target_configured",
        "K_target_configured", "calibration_status"
    ])
    targets = overview["targets"]
    for cp in overview["waypoints"]:
        obs = samples.get(cp["sample_id"])
        writer.writerow([
            mission_id, mode, cp["id"], cp["status"],
            obs.sample_id if obs else "", cp["source"] or "",
            obs.timestamp.isoformat() if obs and obs.timestamp else "",
            cp["latitude"], cp["longitude"],
            obs.ph if obs else "", targets["ph_min"], targets["ph_max"],
            obs.ec if obs else "", targets["ec_max"],
            obs.moisture if obs else "", obs.temperature if obs else "",
            obs.nitrogen if obs else "", obs.phosphorus if obs else "",
            obs.potassium if obs else "", targets["n"], targets["p"], targets["k"],
            "UNVALIDATED - research demonstration only"
        ])
    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="terra_x_field_report.csv"'},
    )

@router.get("/checkpoints/{sample_id}")
def checkpoint_diagnosis(
    sample_id: str,
    bulk_density_g_cm3: Optional[float] = Query(default=None, ge=0.8, le=2.2),
    sample_depth_cm: Optional[float] = Query(default=None, ge=5.0, le=50.0),
    db: Session = Depends(get_db),
):
    sample = db.query(SoilObservationModel).filter(
        SoilObservationModel.sample_id == sample_id).first()
    if not sample:
        raise HTTPException(status_code=404, detail="Checkpoint sample not found")
    calibrated_npk = None
    eval_n, eval_p, eval_k = sample.nitrogen, sample.phosphorus, sample.potassium
    if bulk_density_g_cm3 is not None and sample_depth_cm is not None:
        factor = bulk_density_g_cm3 * sample_depth_cm * 0.1
        eval_n = round(sample.nitrogen * factor, 2)
        eval_p = round(sample.phosphorus * factor, 2)
        eval_k = round(sample.potassium * factor, 2)
        calibrated_npk = {
            "bulk_density_g_cm3": bulk_density_g_cm3,
            "sample_depth_cm": sample_depth_cm,
            "conversion_factor": round(factor, 3),
            "nitrogen_kg_ha": eval_n,
            "phosphorus_kg_ha": eval_p,
            "potassium_kg_ha": eval_k,
            "status": "CALIBRATED_DERIVED",
        }
    payload = SoilTelemetryBase(
        sample_id=sample.sample_id, mission_id=sample.mission_id,
        timestamp=sample.timestamp or datetime.utcnow(),
        latitude=sample.latitude, longitude=sample.longitude,
        ph=sample.ph, ec=sample.ec, moisture=sample.moisture,
        temperature=sample.temperature if sample.temperature is not None else 26.5,
        nitrogen=eval_n, phosphorus=eval_p,
        potassium=eval_k,
        organic_carbon=sample.organic_carbon if sample.organic_carbon is not None else 0.72,
        soil_health_index=sample.soil_health_index if sample.soil_health_index is not None else 80,
        rover_state=sample.rover_state or "INTERROGATION",
    )
    analysis = agronomy_engine.evaluate_sample(payload)
    evidence = db.query(FieldSampleEvidence).filter(FieldSampleEvidence.sample_id == sample_id).first()
    measured = {
        "ph": sample.ph, "ec": sample.ec, "moisture": sample.moisture,
        "temperature": sample.temperature, "nitrogen": sample.nitrogen,
        "phosphorus": sample.phosphorus, "potassium": sample.potassium,
        "organic_carbon": sample.organic_carbon,
    }
    missing_fields = [k for k, v in measured.items() if v is None]
    findings = []
    if analysis.ph_status == "LOW":
        findings.append(f"Acidic soil (pH {sample.ph:.2f} < {agronomy_engine.targets['ph_min']}). Optimal mulberry range is {agronomy_engine.targets['ph_min']}–{agronomy_engine.targets['ph_max']}.")
    elif analysis.ph_status == "HIGH":
        findings.append(f"Alkaline soil (pH {sample.ph:.2f} > {agronomy_engine.targets['ph_max']}). Optimal mulberry range is {agronomy_engine.targets['ph_min']}–{agronomy_engine.targets['ph_max']}.")
    else:
        findings.append(f"Soil pH ({sample.ph:.2f}) is within the optimal mulberry range.")
    if analysis.ec_status == "HIGH":
        findings.append(f"Elevated salinity (EC {sample.ec:.2f} dS/m >= {agronomy_engine.targets['ec_max']} dS/m).")
    else:
        findings.append(f"Electrical conductivity ({sample.ec:.2f} dS/m) is within normal threshold.")
    if analysis.n_deficiency > 0:
        findings.append(f"Nitrogen shortfall of {analysis.n_deficiency:.1f} against configured target ({agronomy_engine.targets['n']}).")
    if analysis.p_deficiency > 0:
        findings.append(f"Phosphorus shortfall of {analysis.p_deficiency:.1f} against configured target ({agronomy_engine.targets['p']}).")
    if analysis.k_deficiency > 0:
        findings.append(f"Potassium shortfall of {analysis.k_deficiency:.1f} against configured target ({agronomy_engine.targets['k']}).")
    if missing_fields:
        findings.append(f"Unmeasured sensor fields (no mock substitution displayed): {', '.join(missing_fields)}.")
    attention_params = []
    if analysis.ph_status != "OPTIMAL":
        attention_params.append(f"pH ({analysis.ph_status})")
    if analysis.ec_status == "HIGH":
        attention_params.append("EC (HIGH salinity)")
    if analysis.n_deficiency > 0:
        attention_params.append("Nitrogen deficit")
    if analysis.p_deficiency > 0:
        attention_params.append("Phosphorus deficit")
    if analysis.k_deficiency > 0:
        attention_params.append("Potassium deficit")

    diagnosis_summary = {
        "overall_condition": analysis.overall_soil_status,
        "attention_parameters": attention_params or ["All configured thresholds met"],
        "implications": (
            "Optimal baseline parameters for Morus alba growth under configured targets."
            if not attention_params else
            "Nutrient shortfalls or pH/EC imbalances may limit mulberry leaf biomass and nutrient uptake."
        ),
        "priority": "HIGH" if analysis.overall_soil_status == "SEVERE_DEFICIENCY" else ("MODERATE" if attention_params else "LOW"),
        "next_step": "Verify with composite laboratory soil analysis and agronomist review before applying amendments." if attention_params else "Continue routine checkpoint monitoring.",
        "confidence_note": "Algorithmic interpretation from recorded sensor/simulated values; not a laboratory-confirmed diagnosis.",
    }

    dosage_status = "CALIBRATED_DERIVED" if calibrated_npk else "PRELIMINARY_RESEARCH_ESTIMATE"
    amendment_rows = [
        {
            "amendment": "Urea (46% N)",
            "condition": f"N shortfall {analysis.n_deficiency:.1f}" if analysis.n_deficiency > 0 else "N sufficient",
            "treatment": "Split nitrogen top-dressing if deficiency confirmed" if analysis.n_deficiency > 0 else "No Urea needed",
            "quantity": f"{analysis.urea_requirement:.1f} kg/ha" if (calibrated_npk and analysis.urea_requirement > 0) else ("0.0 kg/ha" if analysis.urea_requirement == 0 else f"~{analysis.urea_requirement:.1f} kg/ha (uncalibrated)"),
            "basis": "N_shortfall / 0.46" + (" (calibrated mg/kg->kg/ha)" if calibrated_npk else " (raw reading vs kg/ha target)"),
            "validation_status": dosage_status if analysis.urea_requirement > 0 else "NOT_REQUIRED",
        },
        {
            "amendment": "SSP (16% P2O5)",
            "condition": f"P shortfall {analysis.p_deficiency:.1f}" if analysis.p_deficiency > 0 else "P sufficient",
            "treatment": "Basal phosphorus application if confirmed" if analysis.p_deficiency > 0 else "No SSP needed",
            "quantity": f"{analysis.ssp_requirement:.1f} kg/ha" if (calibrated_npk and analysis.ssp_requirement > 0) else ("0.0 kg/ha" if analysis.ssp_requirement == 0 else f"~{analysis.ssp_requirement:.1f} kg/ha (uncalibrated)"),
            "basis": "(P_shortfall * 2.291) / 0.16 (elemental P->P2O5)",
            "validation_status": dosage_status if analysis.ssp_requirement > 0 else "NOT_REQUIRED",
        },
        {
            "amendment": "MOP (60% K2O)",
            "condition": f"K shortfall {analysis.k_deficiency:.1f}" if analysis.k_deficiency > 0 else "K sufficient",
            "treatment": "Potash application if confirmed" if analysis.k_deficiency > 0 else "No MOP needed",
            "quantity": f"{analysis.mop_requirement:.1f} kg/ha" if (calibrated_npk and analysis.mop_requirement > 0) else ("0.0 kg/ha" if analysis.mop_requirement == 0 else f"~{analysis.mop_requirement:.1f} kg/ha (uncalibrated)"),
            "basis": "(K_shortfall * 1.205) / 0.60 (elemental K->K2O)",
            "validation_status": dosage_status if analysis.mop_requirement > 0 else "NOT_REQUIRED",
        },
        {
            "amendment": "Farmyard Manure (FYM)",
            "condition": f"Organic carbon: {sample.organic_carbon:.2f}%" if sample.organic_carbon is not None else "Organic carbon not measured",
            "treatment": "Incorporate composted FYM to support soil organic matter",
            "quantity": f"{analysis.fym_requirement:.1f} t/ha (baseline guide)" if sample.organic_carbon is not None else "Unavailable pending OC lab test",
            "basis": "Mulberry organic matter baseline; requires lab OC verification",
            "validation_status": "REQUIRES_LAB_VALIDATION",
        },
        {
            "amendment": "pH Amendment (Lime / Gypsum)",
            "condition": f"pH {sample.ph:.2f} ({analysis.ph_status})",
            "treatment": "Agricultural Lime (CaCO3)" if analysis.ph_status == "LOW" else ("Gypsum + drainage flushing" if analysis.ph_status == "HIGH" else "No pH amendment needed"),
            "quantity": "Unavailable (buffer pH / ESP test required)" if analysis.ph_status != "OPTIMAL" else "0.0 t/ha",
            "basis": "pH alone cannot safely determine lime or gypsum tonnage",
            "validation_status": "REQUIRES_LAB_BUFFER_TEST" if analysis.ph_status != "OPTIMAL" else "NOT_REQUIRED",
        },
        {
            "amendment": "Biofertilizers (Azotobacter + PSB)",
            "condition": "Microbial nutrient mobilization support",
            "treatment": analysis.bio_fertilizer_notes,
            "quantity": "Standard CSRTI carrier mix (confirm locally)",
            "basis": "CSRTI Morus alba bio-inoculant practice",
            "validation_status": "AGRONOMIST_REVIEW",
        },
    ]

    return {
        "sample_id": sample_id, "mission_id": sample.mission_id,
        "timestamp": sample.timestamp.isoformat() if sample.timestamp else None,
        "coordinates": {"latitude": sample.latitude, "longitude": sample.longitude},
        "source": "AUTHENTICATED_SENSOR_REPORT_UNVERIFIED" if evidence else provenance(sample),
        "measured": measured,
        "missing_fields": missing_fields,
        "calibrated_npk": calibrated_npk,
        "soil_health_index": sample.soil_health_index,
        "soil_health_methodology": "Weighted 0-100 index: NPK adequacy (40 pts) + pH optimality 6.5-7.5 (20 pts) + EC <0.9 dS/m (15 pts) + Moisture 40-55% (15 pts) + Organic Carbon (10 pts).",
        "targets": agronomy_engine.targets,
        "findings": findings,
        "diagnosis_summary": diagnosis_summary,
        "amendment_recommendations": amendment_rows,
        "analysis": analysis.model_dump(mode="json"),
        "recommendations": {
            "nutrients": [
                {"name": "Urea (46% N)", "amount_kg_ha": analysis.urea_requirement},
                {"name": "SSP (16% P2O5)", "amount_kg_ha": analysis.ssp_requirement},
                {"name": "MOP (60% K2O)", "amount_kg_ha": analysis.mop_requirement},
            ],
            "dosage_basis": "CALIBRATED_DERIVED" if calibrated_npk else "UNCALIBRATED_RESEARCH_ESTIMATE",
            "pesticides": [],
            "pesticide_status": "NOT_ASSESSED",
            "pesticide_reason": "Soil pH, EC and NPK do not identify pests or disease. A verified pest diagnosis, crop stage, local registration and label instructions are required before any pesticide dose can be recommended.",
            "warning": (
                "Derived from user-supplied bulk density and sampling depth (elemental P->P2O5 x2.291, K->K2O x1.205). Verify with lab soil test and agronomist review."
                if calibrated_npk else
                "Indicative research calculation only (elemental P->P2O5 x2.291 and K->K2O x1.205 applied). ZTS-3002 readings in mg/kg are not directly equivalent to kg/ha targets without site-specific bulk-density and depth calibration. Require laboratory calibration and agronomist review before field application."
            ),
        },
    }


@router.get("/history")
def checkpoint_history(
    mission_id: str = Query(default="M001", max_length=100),
    mode: Literal["SIMULATED", "LIVE"] = "SIMULATED",
    db: Session = Depends(get_db),
):
    """Return diagnosed checkpoint history for a mission and mode."""
    overview = field_overview(mission_id=mission_id, mode=mode, db=db)
    samples = {
        row.sample_id: row
        for row in db.query(SoilObservationModel).filter(SoilObservationModel.mission_id == mission_id).all()
    }
    history = []
    for cp in overview["waypoints"]:
        sample = samples.get(cp["sample_id"]) if cp["sample_id"] else None
        if not sample:
            history.append({
                "checkpoint_id": cp["id"],
                "description": cp["description"],
                "status": cp["status"],
                "sample_id": None,
                "source": cp["source"],
                "timestamp": None,
                "latitude": cp["latitude"],
                "longitude": cp["longitude"],
                "overall_soil_status": None,
                "ph": None,
                "ec": None,
                "nitrogen": None,
                "phosphorus": None,
                "potassium": None,
            })
            continue
        payload = SoilTelemetryBase(
            sample_id=sample.sample_id, mission_id=sample.mission_id,
            timestamp=sample.timestamp or datetime.utcnow(),
            latitude=sample.latitude, longitude=sample.longitude,
            ph=sample.ph, ec=sample.ec, moisture=sample.moisture,
            temperature=sample.temperature if sample.temperature is not None else 26.5,
            nitrogen=sample.nitrogen, phosphorus=sample.phosphorus,
            potassium=sample.potassium,
            organic_carbon=sample.organic_carbon if sample.organic_carbon is not None else 0.72,
            soil_health_index=sample.soil_health_index if sample.soil_health_index is not None else 80,
            rover_state=sample.rover_state or "INTERROGATION",
        )
        res = agronomy_engine.evaluate_sample(payload)
        history.append({
            "checkpoint_id": cp["id"],
            "description": cp["description"],
            "status": cp["status"],
            "sample_id": sample.sample_id,
            "source": cp["source"],
            "timestamp": sample.timestamp.isoformat() if sample.timestamp else None,
            "latitude": sample.latitude,
            "longitude": sample.longitude,
            "overall_soil_status": res.overall_soil_status,
            "ph": sample.ph,
            "ec": sample.ec,
            "moisture": sample.moisture,
            "temperature": sample.temperature,
            "nitrogen": sample.nitrogen,
            "phosphorus": sample.phosphorus,
            "potassium": sample.potassium,
            "soil_health_index": sample.soil_health_index,
            "n_deficiency": res.n_deficiency,
            "p_deficiency": res.p_deficiency,
            "k_deficiency": res.k_deficiency,
        })
    return {"mission_id": mission_id, "mode": mode, "checkpoints": history}


@router.post("/position", status_code=201)
def receive_live_position(
    payload: FieldPositionInput,
    x_rover_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """GPS ingestion adapter. Requires real external hardware to POST positions."""
    _authorize_rover_token(x_rover_token)
    now = datetime.now(timezone.utc)
    timestamp = payload.timestamp or now
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    if abs((now - timestamp.astimezone(timezone.utc)).total_seconds()) > 120:
        raise HTTPException(status_code=422, detail="Position timestamp too far from server time")
    event = FieldPositionModel(
        mission_id=payload.mission_id,
        timestamp=timestamp.astimezone(timezone.utc).replace(tzinfo=None),
        latitude=payload.latitude, longitude=payload.longitude,
        heading_deg=payload.heading_deg, speed_mps=payload.speed_mps,
        battery_soc=payload.battery_soc,
        gps_fix=payload.gps_fix,
        horizontal_accuracy_m=payload.horizontal_accuracy_m,
    )
    db.add(event)
    db.commit()
    return {"status": "accepted", "mission_id": payload.mission_id}
