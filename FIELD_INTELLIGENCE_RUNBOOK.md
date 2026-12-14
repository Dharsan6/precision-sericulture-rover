# TERRA-X Field Intelligence – Operating Guide

This guide describes the **actual software** on the branch \`feature/field-intelligence-hardening\`.
The original \`main\` project is preserved. Pull request: https://github.com/Dharsan6/precision-sericulture-rover/pull/2

## 1. Start the existing stack

Run from repository root (install Python dependencies in a virtual environment first):

\`\`\`bash
python -m uvicorn backend.app.main:app --port 8000 --reload
\`\`\`

In another terminal:

\`\`\`bash
cd frontend
npm ci
npm run dev
\`\`\`

Visit the Vite URL shown in terminal, enter dashboard and select **Field Map & Checkpoints**.

**Database warning:** The application uses the repository-configured SQLite DB by default. Do not delete, overwrite, or reset the real project database for demos. Back up the database before schema changes. SQLAlchemy creates new \`field_checkpoints\`, \`field_position_events\`, \`field_sample_evidence\`, and \`field_pest_observations\` tables at startup when missing.

## 2. Demonstration mode (safe for presentations)

1. Select mission \`M001\` and **Simulation**.
2. Use **Run full 8-point mission** to perform the entire simulated state-machine sequence. It persists one soil sample per waypoint with source tracked as \`SIMULATED\`. The simulator's physical motor signals are mock operations only.
3. Click a checkpoint or select it from the side panel.
4. Inspect pH, EC, temperature, moisture and NPK readings against configured targets, explanatory soil status and *unvalidated* nutrient calculations.
5. Click **Export CSV** to download the field's checkpoint observations and their provenance.
6. Use Reset to return the simulator to its initial state without deleting historic soil samples. E-Stop stops simulation.

Automatic demonstration data is not evidence of an actual field visit, GNSS accuracy, soil calibration or commercially valid fertilizer dose.

## 3. Live reports (hardware attachment required)

The backend is a **receiver**. A real hardware bridge must be connected to a correctly wired ESP32/receiver and provide genuine, verifiable GNSS and Modbus readings; merely enabling an environment variable is not enough.

Set \`TERRAX_ROVER_INGEST_TOKEN\` as a random, private, long server-side secret. Never commit it or place it in Vite variables or a public browser.

Write positions with \`POST /api/field/position\`, header \`X-Rover-Token\`, and JSON body containing:

\`\`\`json
{
  "mission_id": "FIELD001",
  "timestamp": "2026-12-14T17:00:00Z",
  "latitude": 11.3921,
  "longitude": 77.7342,
  "gps_fix": "3D_FIX",
  "horizontal_accuracy_m": 3.0,
  "heading_deg": 0,
  "speed_mps": 0,
  "battery_soc": 95
}
\`\`\`

Use the **actual current time** in the request: timestamps more than 120 seconds from backend clock are rejected. The API accepts only 3D_FIX / RTK_FIX with horizontal accuracy <=25 m.

Create mission checkpoints with \`POST /api/field/checkpoints\`, authenticating with the same header. Request format:

\`\`\`json
{
  "mission_id": "FIELD001",
  "checkpoint_id": "CP01",
  "sequence": 1,
  "latitude": 11.3921,
  "longitude": 77.7342,
  "description": "Northern soil probe",
  "gps_accuracy_m": 3
}
\`\`\`

Post soil samples to \`POST /api/field/measurements\` with authenticated header. Fields include the standard soil telemetry payload (\`sample_id\`, \`mission_id\`, timestamp, GPS position, pH, EC, moisture, temperature, N, P, K, \`rover_state="INTERROGATION"\`) plus \`checkpoint_id\`, \`gps_fix\`, and \`gps_accuracy_m\`. The current backend requires physical GPS proximity within 20 m of checkpoint.

Set the dashboard to **Live GPS reports**, choose the same mission ID, and it will show authenticated sample and position reports. An authenticated source is **not** a scientifically calibrated sensor. In contrast, raw \`/api/telemetry\` ingests and simulation observations do not qualify for the authenticated live view.

**Live physical movement control is not implemented here.** This application only receives hardware reports. Physically driving the ESP32 still requires actual firmware/hardware integration with an independent emergency stop, collision safeguards and electrical testing.

## 4. Pest observations

Use authenticated \`POST /api/field/pest-observations\` with \`mission_id\`, \`checkpoint_id\`, \`crop_stage\`, \`symptoms\` and optional \`suspected_pest\`. The API records the observation for review, but explicitly returns **no pesticide dose**.

A sensor measuring soil pH, conductivity and nutrient values cannot identify pest species or establish safe pesticide quantity. Any pesticide application recommendation requires a genuine diagnosis, local legal approval and qualified assessment of the specific label.

## 5. Important agronomic limitations

- ZTS-3002 NPK register outputs are often **mg/kg**, but existing comparison targets and fertilizer calculations use **kg/ha**. Without measured bulk density, soil depth and a validated soil-testing method, treating them as equivalent is not defensible.
- SSP/P₂O₅ and MOP/K₂O are oxide-based fertilizer grades; P/K elemental units need correct conversions.
- Lime and gypsum requirements cannot be reliably determined from pH or EC alone; actual requirements depend on soil buffering, exchangeable sodium and other lab analysis.
- The repo's \`organic_carbon\`, soil texture and soil-health defaults are often filled or synthesized, not measured by the 7-register sensor. Keep them visibly separate from real sensor values.
- An indicative calculation is not a dose instruction for farmers. Require field sampling and agronomist review.

## 6. Quality assurance and rollback

CI workflow: \`.github/workflows/field-intelligence-ci.yml\` runs Python syntax, test suite, React build and lint. Locally:

\`\`\`bash
PYTHONPATH=. python -m pytest tests -q
cd frontend && npm ci && npm run build && npm run lint
\`\`\`

The focused test suite covers authenticated ingestion, bad fixes, stale samples, checkpoint matching, simulated vs live provenance, pest safety, complete 8-checkpoint run, and CSV download. Perform a manual browser test and actual field hardware tests before presenting hardware functionality as completed.

To roll back this work, use GitHub PR #2's source branch as the unit of change. No changes to \`main\` are needed unless and until the PR is explicitly merged.

## 7. Review-panel explanation

"Our platform has two clearly separated modes. In simulation we can automatically drive through eight checkpoints, collect simulated soil samples, perform agronomic comparisons and visualize the results on a georeferenced field map. The backend additionally provides authenticated APIs for receiving actual GNSS locations and soil measurements. We have implemented those software interfaces, but the live ESP32-to-backend hardware link and field calibration still require physical validation. Pesticide advice is restricted to verified pest observations rather than inferred from soil readings."
