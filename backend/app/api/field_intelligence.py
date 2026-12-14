"""Field intelligence API: explicitly separates simulated and reported live telemetry.

Map coordinates are observations, not proof that a physical robot visited a place.
Recommendations are exploratory and require field/lab validation.
"""
import math
import os
import secrets
from collections import deque
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Float, Integer, String
from sqlalchemy.orm import Session

from backend.app.database.connection import Base, get_db
from backend.app.database.models import SoilObservationModel, SOURCE_SYNTHETIC
from backend.app.services.agronomy_service import agronomy_engine
from backend.app.schemas.telemetry import SoilTelemetryBase
from backend.app.api.simulator_api import sim_instance

router = APIRouter(prefix="/api/field", tags=["Field Intelligence"])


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


class FieldPositionInput(BaseModel):
    mission_id: str = Field(min_length=1, max_length=100)
    timestamp: Optional[datetime] = None
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    heading_deg: float = Field(default=0, ge=0, le=360)
    speed_mps: float = Field(default=0, ge=0)
    battery_soc: Optional[float] = Field(default=None, ge=0, le=100)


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
    waypoints = sim_instance.waypoints if mission_id == sim_instance.mission_id else []
    rows = (db.query(SoilObservationModel)
            .filter(SoilObservationModel.mission_id == mission_id)
            .order_by(SoilObservationModel.timestamp.desc()).limit(300).all())
    # Synthetic field generation is not an observation by the physical rover.
    rows = [r for r in rows if r.source != SOURCE_SYNTHETIC and (mode == "SIMULATED" or not r.sample_id.startswith("S_ROV_"))]
    observations = [as_point(r) for r in reversed(rows)]
    checkpoints = []
    for wp in waypoints:
        matches = [r for r in rows if distance_m(r.latitude, r.longitude, wp["lat"], wp["lon"]) <= 20]
        match = max(matches, key=lambda r: r.timestamp or datetime.min) if matches else None
        checkpoints.append({
            "id": wp["id"], "description": wp["desc"],
            "latitude": wp["lat"], "longitude": wp["lon"],
            "sample_id": match.sample_id if match else None,
            "source": provenance(match) if match else None,
            "status": "SAMPLED" if match else "PENDING",
        })

    rover = None
    track = []
    connection = "SIMULATION" if mode == "SIMULATED" else "NOT_CONNECTED"
    if mode == "SIMULATED" and mission_id == sim_instance.mission_id:
        status = sim_instance.get_status()
        gps = status["gps"]
        rover = {
            "latitude": gps["latitude"], "longitude": gps["longitude"],
            "rover_state": status["rover_state"],
            "waypoint_index": status["waypoint_index"],
            "battery_soc": status["hardware"]["battery_soc"],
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
                "rover_state": "REPORTED_POSITION",
                "waypoint_index": None,
                "battery_soc": latest.battery_soc,
                "timestamp": latest.timestamp.isoformat(),
                "source": "AUTHENTICATED_POSITION_REPORT",
            }
            track = [{"latitude": p.latitude, "longitude": p.longitude}
                     for p in reversed(positions)]

    return {
        "mission_id": mission_id, "mode": mode, "connection": connection,
        "rover": rover, "track": track,
        "waypoints": checkpoints, "observations": observations,
        "targets": agronomy_engine.targets,
        "summary": {
            "sample_count": len(rows),
            "checkpoints_completed": sum(c["status"] == "SAMPLED" for c in checkpoints),
            "checkpoints_total": len(checkpoints),
        },
    }


@router.get("/checkpoints/{sample_id}")
def checkpoint_diagnosis(sample_id: str, db: Session = Depends(get_db)):
    sample = db.query(SoilObservationModel).filter(
        SoilObservationModel.sample_id == sample_id).first()
    if not sample:
        raise HTTPException(status_code=404, detail="Checkpoint sample not found")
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
    analysis = agronomy_engine.evaluate_sample(payload)
    return {
        "sample_id": sample_id, "mission_id": sample.mission_id,
        "timestamp": sample.timestamp.isoformat() if sample.timestamp else None,
        "source": provenance(sample),
        "measured": {
            "ph": sample.ph, "ec": sample.ec, "moisture": sample.moisture,
            "temperature": sample.temperature, "nitrogen": sample.nitrogen,
            "phosphorus": sample.phosphorus, "potassium": sample.potassium,
            "organic_carbon": sample.organic_carbon,
        },
        "targets": agronomy_engine.targets,
        "analysis": analysis.model_dump(mode="json"),
        "recommendations": {
            "nutrients": [
                {"name": "Urea", "amount_kg_ha": analysis.urea_requirement},
                {"name": "SSP", "amount_kg_ha": analysis.ssp_requirement},
                {"name": "MOP", "amount_kg_ha": analysis.mop_requirement},
            ],
            "pesticides": [],
            "pesticide_status": "NOT_ASSESSED",
            "pesticide_reason": "Soil pH, EC and NPK do not identify pests or disease. A verified pest diagnosis, crop stage, local registration and label instructions are required before any pesticide dose can be recommended.",
            "warning": "Indicative research calculation only. The original code assumes soil nutrient readings are directly comparable to kg/ha fertilizer targets, and SSP/MOP oxide versus elemental nutrient conversions require correction. Do not apply these amounts without calibrated soil testing and agronomist review.",
        },
    }


@router.post("/position", status_code=201)
def receive_live_position(
    payload: FieldPositionInput,
    x_rover_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """GPS ingestion adapter. Requires real external hardware to POST positions."""
    configured = os.getenv("TERRAX_ROVER_INGEST_TOKEN", "")
    if not configured:
        raise HTTPException(status_code=503, detail="Hardware position ingestion not configured")
    if not x_rover_token or not secrets.compare_digest(x_rover_token, configured):
        raise HTTPException(status_code=401, detail="Invalid rover token")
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
    )
    db.add(event)
    db.commit()
    return {"status": "accepted", "mission_id": payload.mission_id}
