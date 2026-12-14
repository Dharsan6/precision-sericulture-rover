"""Field Intelligence API tests: isolated in-memory DB and no hardware dependencies."""
import os
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.app.main import app
from backend.app.database.connection import Base, get_db
from backend.app.services.state_machine import RoverStateMachine


@pytest.fixture
def context(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    def override():
        with Session() as session:
            yield session
    app.dependency_overrides[get_db] = override
    monkeypatch.setenv("TERRAX_ROVER_INGEST_TOKEN", "integration-test-key")
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    engine.dispose()


def wp(mission="FIELD_TEST"):
    return {"mission_id": mission, "checkpoint_id": "CP-01", "sequence": 1,
            "latitude": 11.3921, "longitude": 77.7342, "description": "Initial sample"}


def sensor(sample="FIELD-001", mission="FIELD_TEST"):
    return {
        "sample_id": sample, "mission_id": mission,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "latitude": 11.3921, "longitude": 77.7342,
        "ph": 6.8, "ec": 0.7, "moisture": 45,
        "nitrogen": 280, "phosphorus": 110, "potassium": 120,
        "rover_state": "INTERROGATION", "gps_fix": "3D_FIX",
        "gps_accuracy_m": 3, "checkpoint_id": "CP-01",
    }


def test_no_credential_disables_ingestion(context, monkeypatch):
    monkeypatch.delenv("TERRAX_ROVER_INGEST_TOKEN")
    result = context.post("/api/field/checkpoints", json=wp())
    assert result.status_code == 503


def test_checkpoint_requires_auth_and_is_mission_specific(context):
    assert context.post("/api/field/checkpoints", json=wp()).status_code == 401
    headers = {"X-Rover-Token": "integration-test-key"}
    created = context.post("/api/field/checkpoints", json=wp(), headers=headers)
    assert created.status_code == 201, created.text
    assert context.post("/api/field/checkpoints", json=wp(), headers=headers).status_code == 409
    overview = context.get("/api/field/overview?mission_id=FIELD_TEST&mode=LIVE").json()
    assert overview["waypoints"][0]["id"] == "CP-01"
    assert overview["waypoints"][0]["status"] == "PENDING"


def test_measurement_diagnosis_and_provenance(context):
    headers = {"X-Rover-Token": "integration-test-key"}
    assert context.post("/api/field/checkpoints", json=wp(), headers=headers).status_code == 201
    result = context.post("/api/field/measurements", json=sensor(), headers=headers)
    assert result.status_code == 201, result.text
    assert result.json()["calibration"] == "NOT_VALIDATED"
    overview = context.get("/api/field/overview?mission_id=FIELD_TEST&mode=LIVE").json()
    assert overview["summary"]["checkpoints_completed"] == 1
    assert overview["waypoints"][0]["source"] == "AUTHENTICATED_SENSOR_REPORT_UNVERIFIED"
    diagnosis = context.get("/api/field/checkpoints/FIELD-001")
    assert diagnosis.status_code == 200
    data = diagnosis.json()
    assert data["measured"]["ph"] == 6.8
    assert data["analysis"]["n_deficiency"] > 0
    assert data["recommendations"]["pesticides"] == []
    assert data["recommendations"]["pesticide_status"] == "NOT_ASSESSED"
    assert context.post("/api/field/measurements", json=sensor(), headers=headers).status_code == 409


def test_sensor_rejects_missing_auth_and_stale_or_invalid_positions(context):
    headers = {"X-Rover-Token": "integration-test-key"}
    context.post("/api/field/checkpoints", json=wp(), headers=headers)
    assert context.post("/api/field/measurements", json=sensor()).status_code == 401
    stale = sensor()
    stale["timestamp"] = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    assert context.post("/api/field/measurements", json=stale, headers=headers).status_code == 422
    distant = sensor()
    distant["latitude"] += 0.005
    assert context.post("/api/field/measurements", json=distant, headers=headers).status_code == 422
    bad_state = sensor()
    bad_state["rover_state"] = "TRANSIT"
    assert context.post("/api/field/measurements", json=bad_state, headers=headers).status_code == 422


def test_live_position_stale_is_visible(context):
    headers = {"X-Rover-Token": "integration-test-key"}
    body = {"mission_id": "FIELD_TEST", "latitude": 11.3921, "longitude": 77.7342, "gps_fix": "3D_FIX", "horizontal_accuracy_m": 3}
    assert context.post("/api/field/position", json=body, headers=headers).status_code == 201
    assert context.post("/api/field/position", json={**body, "gps_fix": "NO_FIX"}, headers=headers).status_code == 422
    res = context.get("/api/field/overview?mission_id=FIELD_TEST&mode=LIVE")
    assert res.status_code == 200
    assert res.json()["connection"] == "REPORTED_RECENTLY"


def test_pesticide_proposal_requires_diagnosis(context):
    response = context.get("/api/field/pest-guidance")
    assert response.status_code == 200
    assert response.json()["pesticide_dose"] is None


def test_full_eight_checkpoint_simulator_cycle():
    machine = RoverStateMachine(stabilization_seconds=0)
    visited = set()
    for _ in range(800):
        state = machine.step()
        latest = state.get("latest_telemetry")
        if latest:
            visited.add(latest["sample_id"])
        if len(visited) >= 8:
            break
    assert len(visited) == 8
    assert not machine.hardware.estop



def test_one_click_full_mission_and_report(context):
    context.post("/api/simulator/reset")
    response = context.post("/api/simulator/run_mission")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["completed"], result["reason"]
    assert len(result["samples"]) == 8
    overview = context.get("/api/field/overview?mission_id=M001&mode=SIMULATED").json()
    assert overview["summary"]["checkpoints_completed"] == 8
    export = context.get("/api/field/report.csv?mission_id=M001&mode=SIMULATED")
    assert export.status_code == 200
    assert "text/csv" in export.headers["content-type"]
    assert "UNVALIDATED" in export.text
    assert "S_ROV_" in export.text
    # Existing samples survive a simulator reset.
    context.post("/api/simulator/reset")
    assert context.get("/api/field/overview?mission_id=M001&mode=SIMULATED").json()["summary"]["sample_count"] == 8


def test_pest_observation_is_non_prescriptive(context):
    headers = {"X-Rover-Token": "integration-test-key"}
    context.post("/api/field/checkpoints", json=wp(), headers=headers)
    data = {"mission_id": "FIELD_TEST", "checkpoint_id": "CP-01",
            "crop_stage": "young shoots", "symptoms": "spots on mulberry leaves",
            "suspected_pest": "unknown"}
    resp = context.post("/api/field/pest-observations", json=data, headers=headers)
    assert resp.status_code == 201, resp.text
    assert resp.json()["pesticide_dose"] is None
    listed = context.get("/api/field/pest-observations?mission_id=FIELD_TEST")
    assert listed.status_code == 200
    assert listed.json()[0]["diagnosis_verified"] is False
