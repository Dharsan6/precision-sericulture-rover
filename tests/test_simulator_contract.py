"""
Contract tests for the canonical rover simulator status schema.

Locks the GET/POST /api/simulator/* responses to the exact shape documented in
backend/app/schemas/telemetry.py -> RoverSimulatorStatusResponse and mirrored by
frontend/src/types/telemetry.ts -> RoverSimulatorStatus. If either side drifts,
these tests fail.

Canonical rules enforced here:
  * E-stop is represented ONLY by rover_state == "EMERGENCY_STOP" and
    hardware.estop (never a separate is_estop flag).
  * Waypoint coordinates are lat/lon (never latitude/longitude).
  * Actuator/limit-switch data lives in `hardware` (top_limit/bottom_limit),
    never in a separate `actuator` block; no `step_index` exists.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from backend.app.main import app

client = TestClient(app)

CANONICAL_TOP_LEVEL_KEYS = {
    "rover_state",
    "mission_id",
    "current_waypoint",
    "waypoint_index",
    "total_waypoints",
    "gps",
    "hardware",
    "latest_telemetry",
    "logs",
}

CANONICAL_HARDWARE_KEYS = {
    "linear_vel",
    "angular_vel",
    "heading_deg",
    "actuator_position",
    "probe_depth_cm",
    "top_limit",
    "bottom_limit",
    "estop",
    "battery_soc",
    "motor_current_ma",
    "actuator_current_ma",
    "wifi_rssi_dbm",
}

CANONICAL_WAYPOINT_KEYS = {"id", "lat", "lon", "desc"}
CANONICAL_GPS_KEYS = {"latitude", "longitude", "altitude", "fix", "satellites"}
CANONICAL_LOG_KEYS = {"time", "message", "level", "state"}

FORBIDDEN_LEGACY_KEYS = {"step_index", "is_estop", "actuator"}


def _assert_canonical_contract(payload: dict) -> None:
    assert set(payload.keys()) == CANONICAL_TOP_LEVEL_KEYS, (
        f"top-level contract drift: missing={CANONICAL_TOP_LEVEL_KEYS - set(payload.keys())}, "
        f"unexpected={set(payload.keys()) - CANONICAL_TOP_LEVEL_KEYS}"
    )
    assert set(payload["current_waypoint"].keys()) == CANONICAL_WAYPOINT_KEYS
    assert set(payload["gps"].keys()) == CANONICAL_GPS_KEYS
    assert set(payload["hardware"].keys()) == CANONICAL_HARDWARE_KEYS

    for log_entry in payload["logs"]:
        assert set(log_entry.keys()) == CANONICAL_LOG_KEYS

    for legacy in FORBIDDEN_LEGACY_KEYS:
        assert legacy not in payload, f"legacy field '{legacy}' must not return"


def test_status_endpoint_exact_contract():
    res = client.get("/api/simulator/status")
    assert res.status_code == 200
    body = res.json()
    _assert_canonical_contract(body)

    # E-stop consistency: single authoritative representation only.
    assert (body["hardware"]["estop"]) == (body["rover_state"] == "EMERGENCY_STOP")


def test_step_endpoint_contract():
    res = client.post("/api/simulator/step")
    assert res.status_code == 200
    body = res.json()
    _assert_canonical_contract(body)
    assert body["rover_state"] in {
        "TRANSIT",
        "DEPLOYMENT",
        "INTERROGATION",
        "RETRACTION",
        "EMERGENCY_STOP",
    }


def test_estop_semantics_are_authoritative():
    # Trigger E-stop.
    res = client.post("/api/simulator/estop")
    assert res.status_code == 200

    status = client.get("/api/simulator/status").json()
    _assert_canonical_contract(status)
    assert status["rover_state"] == "EMERGENCY_STOP"
    assert status["hardware"]["estop"] is True

    # Stepping while in E-stop must NOT change the authoritative state.
    after_step = client.post("/api/simulator/step").json()
    _assert_canonical_contract(after_step)
    assert after_step["rover_state"] == "EMERGENCY_STOP"
    assert after_step["hardware"]["estop"] is True


def test_reset_clears_estop_and_returns_to_transit():
    client.post("/api/simulator/estop")

    res = client.post("/api/simulator/reset")
    assert res.status_code == 200

    status = client.get("/api/simulator/status").json()
    _assert_canonical_contract(status)
    assert status["rover_state"] == "TRANSIT"
    assert status["hardware"]["estop"] is False
    # Probe must be stowed (up) after reset: safety interlock preserved.
    assert status["hardware"]["actuator_position"] == "TOP"
    assert status["hardware"]["top_limit"] is True
    assert status["hardware"]["bottom_limit"] is False
