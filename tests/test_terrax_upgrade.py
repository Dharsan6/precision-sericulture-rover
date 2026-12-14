"""Tests for audited agronomy conversions, checkpoint history, pest review, and hardware bridge."""
from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.main import app
from backend.app.database.connection import Base, get_db
from backend.app.schemas.telemetry import SoilTelemetryBase
from backend.app.services.agronomy_service import AgronomyEngine
from backend.app.services.hardware_bridge import (
    GNSSFix,
    HardwareBridge,
    ZTS3002Reading,
    build_authenticated_telemetry_payload,
    modbus_crc16,
    parse_nmea_gga,
)
from backend.app.services.hardware_interface import RealGPS, RealModbusSoilSensor
from backend.app.services.modbus_decoder import ZTS3002ModbusDecoder


@pytest.fixture
def isolated_client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    def override():
        with Session() as session:
            yield session

    app.dependency_overrides[get_db] = override
    monkeypatch.setenv("TERRAX_ROVER_INGEST_TOKEN", "upgrade-test-token")
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    engine.dispose()


def test_agronomy_oxide_conversions():
    engine = AgronomyEngine()
    sample = SoilTelemetryBase(
        sample_id="S_OXIDE_1",
        mission_id="M001",
        timestamp=datetime.utcnow(),
        latitude=11.3921,
        longitude=77.7342,
        ph=6.8,
        ec=0.7,
        moisture=45.0,
        nitrogen=250.0,   # shortfall = 100 -> Urea = 100 / 0.46 = 217.4
        phosphorus=124.0, # shortfall = 16 -> SSP = (16 * 2.291) / 0.16 = 229.1
        potassium=80.0,   # shortfall = 60 -> MOP = (60 * 1.205) / 0.60 = 120.5
        rover_state="INTERROGATION",
    )
    res = engine.evaluate_sample(sample)
    assert res.urea_requirement == 217.4
    assert res.ssp_requirement == 229.1
    assert res.mop_requirement == 120.5


def test_history_and_pest_review_workflow(isolated_client):
    headers = {"X-Rover-Token": "upgrade-test-token"}
    # Run full 8-checkpoint simulation
    isolated_client.post("/api/simulator/reset")
    sim_res = isolated_client.post("/api/simulator/run_mission")
    assert sim_res.status_code == 200
    assert sim_res.json()["completed"] is True

    # Verify history returns 8 checkpoints with diagnoses
    hist = isolated_client.get("/api/field/history?mission_id=M001&mode=SIMULATED")
    assert hist.status_code == 200
    cps = hist.json()["checkpoints"]
    assert len(cps) == 8
    assert all(c["status"] == "SAMPLED" for c in cps)
    assert all(c["overall_soil_status"] is not None for c in cps)

    # Create checkpoint & pest observation + agronomist review
    wp_payload = {
        "mission_id": "FIELD_PEST",
        "checkpoint_id": "CP-P1",
        "sequence": 1,
        "latitude": 11.3921,
        "longitude": 77.7342,
        "description": "Leaf spot check",
    }
    assert isolated_client.post("/api/field/checkpoints", json=wp_payload, headers=headers).status_code == 201
    pest_res = isolated_client.post(
        "/api/field/pest-observations",
        json={
            "mission_id": "FIELD_PEST",
            "checkpoint_id": "CP-P1",
            "crop_stage": "vegetative",
            "symptoms": "powdery mildew patches on lower leaves",
            "suspected_pest": "Phyllactinia corylea",
        },
        headers=headers,
    )
    assert pest_res.status_code == 201
    obs_id = pest_res.json()["id"]

    review_res = isolated_client.patch(
        f"/api/field/pest-observations/{obs_id}/review",
        json={"diagnosis_verified": True, "agronomist_review": "Confirmed powdery mildew; follow CSRTI sulfur label."},
        headers=headers,
    )
    assert review_res.status_code == 200
    assert review_res.json()["status"] == "EXPERT_REVIEWED"


def test_hardware_bridge_safety_and_modbus_crc():
    bridge = HardwareBridge(watchdog_timeout_s=5.0)
    assert bridge.enabled is False
    assert bridge.is_safe_to_operate() is False

    fix = GNSSFix(latitude=11.3921, longitude=77.7342, fix_quality=1, satellites=8, hdop=1.1, timestamp=datetime.now(timezone.utc))
    assert fix.is_valid() is True
    bad_fix = GNSSFix(latitude=11.3921, longitude=77.7342, fix_quality=0, satellites=2, hdop=9.9, timestamp=datetime.now(timezone.utc))
    assert bad_fix.is_valid() is False

    # Construct valid 7-register ZTS-3002 Modbus frame
    # regs: moisture=450 (45.0%), temp=265 (26.5C), ec=650 (0.65 dS/m), ph=68 (6.8), N=240, P=100, K=120
    regs = [450, 265, 650, 68, 240, 100, 120]
    body = bytes([0x01, 0x03, 14]) + b"".join(r.to_bytes(2, "big") for r in regs)
    frame = body + modbus_crc16(body).to_bytes(2, "little")
    reading = ZTS3002Reading.from_modbus_frame(frame)
    assert reading.moisture == 45.0
    assert reading.temperature == 26.5
    assert reading.ec == 0.65
    assert reading.ph == 6.8
    assert reading.nitrogen == 240.0

    # Corrupt Modbus hex must raise ValueError instead of returning fake defaults
    decoder = ZTS3002ModbusDecoder()
    with pytest.raises(ValueError):
        decoder.decode_hex_payload("01 03 0E 01C2 0109 02EE 0044 0118 006E 0078 DEAD")

    # Real hardware placeholders must refuse to emit fake data when disabled
    with pytest.raises(RuntimeError):
        RealGPS().read_coordinates()
    with pytest.raises(RuntimeError):
        RealModbusSoilSensor().read_soil_parameters(11.39, 77.73)


def test_nmea_gga_parser_and_authenticated_payload():
    raw_body = "GPGGA,123519,1123.5260,N,07744.0520,E,1,08,1.1,320.0,M,0.0,M,,"
    chk = 0
    for ch in raw_body:
        chk ^= ord(ch)
    sentence = f"${raw_body}*{chk:02X}"
    fix = parse_nmea_gga(sentence, timestamp=datetime.now(timezone.utc))
    assert fix.is_valid() is True
    assert 11.39 < fix.latitude < 11.40
    assert 77.73 < fix.longitude < 77.74

    regs = [450, 265, 650, 68, 240, 100, 120]
    body = bytes([0x01, 0x03, 14]) + b"".join(r.to_bytes(2, "big") for r in regs)
    frame = body + modbus_crc16(body).to_bytes(2, "little")
    payload = build_authenticated_telemetry_payload("M_LIVE", "S_LIVE_1", "CP-01", fix, frame)
    assert payload["gps_fix"] == "3D_FIX"
    assert payload["ph"] == 6.8


def test_calibration_query_and_pytorch_mlp_alias(isolated_client):
    isolated_client.post("/api/simulator/reset")
    sim_res = isolated_client.post("/api/simulator/run_mission").json()
    sample_id = sim_res["samples"][0]

    uncal = isolated_client.get(f"/api/field/checkpoints/{sample_id}").json()
    assert uncal["recommendations"]["dosage_basis"] == "UNCALIBRATED_RESEARCH_ESTIMATE"
    assert uncal["calibrated_npk"] is None

    cal = isolated_client.get(
        f"/api/field/checkpoints/{sample_id}?bulk_density_g_cm3=1.35&sample_depth_cm=15"
    ).json()
    assert cal["recommendations"]["dosage_basis"] == "CALIBRATED_DERIVED"
    assert cal["calibrated_npk"]["conversion_factor"] == 2.025

    mlp_res = isolated_client.get("/api/predictions?model_type=PyTorchMLP")
    assert mlp_res.status_code == 200
    assert "predictions" in mlp_res.json()


def test_field_overview_boundary_and_diagnosis_summary(isolated_client):
    isolated_client.post("/api/simulator/reset")
    isolated_client.post("/api/simulator/run_mission")
    ov = isolated_client.get("/api/field/overview?mission_id=M001&mode=SIMULATED").json()
    assert ov["field_boundary"] is not None
    assert len(ov["field_boundary"]["polygon"]) == 4
    assert ov["summary"]["progress_pct"] == 100.0
    assert isinstance(ov["logs"], list) and len(ov["logs"]) > 0

    sample_id = ov["waypoints"][0]["sample_id"]
    diag = isolated_client.get(f"/api/field/checkpoints/{sample_id}").json()
    assert "diagnosis_summary" in diag
    assert len(diag["amendment_recommendations"]) == 6
    assert any(r["amendment"].startswith("pH Amendment") for r in diag["amendment_recommendations"])
