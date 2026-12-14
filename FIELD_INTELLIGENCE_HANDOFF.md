# TERRA-X Field Intelligence – Antigravity Implementation & QA Handoff

Repository: https://github.com/Dharsan6/precision-sericulture-rover
Development branch: `feature/live-field-intelligence`
Draft PR: https://github.com/Dharsan6/precision-sericulture-rover/pull/1

## Aim
Extend the EXISTING TERRA-X ESP32 + FastAPI + SQLAlchemy + React/Vite + ML + agronomy system. Do not replace it, rewrite it, remove current modules, or silently invent "live" soil data.

## Already implemented on this branch
- `frontend/src/views/FieldIntelligenceView.tsx`: OSM/Leaflet map, planned checkpoints, rover path, simulation auto-run and emergency-stop buttons, checkpoint drilldown, values vs target and nutrient estimates.
- `backend/app/api/field_intelligence.py`: overview, diagnosis, authenticated rover-position report API.
- Linked new dashboard navigation and backend router.
- LIVE mode excludes `S_ROV_` simulator-generated samples. No real GPS/MODBUS integration is claimed.

## CRITICAL NEXT TASKS (perform autonomously in Antigravity)
1. Run backend tests, frontend `npm ci && npm run build && npm run lint`, inspect failure traces and fix all defects without deleting working functionality. Add pytest coverage for field APIs, zero-data states, auth, stale GPS, simulator source separation and diagnosis.
2. Move Leaflet from CDN to managed dependencies (leaflet/react-leaflet or native Leaflet with matching React typings), ensuring compatibility with React 19 and Vite 8. Add map error/loading states, container resize, responsive layout and sensible OSM tile attribution. Respect tile provider usage policy.
3. Wire mission selection to real `GET /api/missions` instead of a free-text-only mission selector. Add mission-specific persisted checkpoint definitions (create/update/complete only with proper authorization); checkpoint ID, order, GPS, sampling timestamp, origin, accuracy and validation status. Use DB migrations, do not delete SQLite or alter archived records.
4. Persist position events and planned routes; support route history, first-position auto-fit, live indicator, GPS fix, last-seen and stale/disconnected indicators. Prefer server-sent events or WebSocket for real-time stream if viable; efficient polling is acceptable fallback. Do not send movement commands to a physical rover when in simulation mode.
5. Implement an optional ESP32 GNSS and ZTS-3002 Modbus integration path using real hardware reads only when actual hardware is available. The existing RealGPS and RealModbusSoilSensor are placeholders; do not pretend otherwise. Require valid timestamp/GPS fix, register scaling/CRC, boundary checks, retry behavior, authenticated ingestion, hardware E-stop, disconnect-stop watchdog and physical safety validation. Keep this path disabled by default.
6. Ensure analysis displays per-checkpoint actually measured values and configured mulberry target ranges, plus units, source metadata, missing/invalid values and plain-language explanations. Keep already-implemented agronomy engine but audit it: the ZTS-3002 registers report nutrient values as mg/kg whereas fertilizer targets assume kg/ha; P/P2O5 and K/K2O are not interchangeable. Avoid prescriptive dosing pending verified conversions/soil calibration.
7. Pesticides: a soil pH/EC/NPK reading CANNOT diagnose pests or prescribe safe pesticide dose. Add optional pest observations (crop issue, photographic evidence, stage, affected plants and approved diagnosis), show "No pesticide recommendation without verified diagnosis"; support agronomist-reviewed recommendations tied to jurisdiction/label, not automated generic chemical application.
8. Make all data provenance explicit and unambiguous: LIVE (authenticated real sensor reports + identity verification), SIMULATED, SYNTHETIC, IMPORTED, INVALID, STALE. Existing `SENSOR` source field in DB does not prove physical sensor origin. Never silently fall back to mock while showing "live."
9. Complete tests: checkpoint click -> diagnosed sample -> values/targets -> nutrient caution; autonomous simulator loop until all waypoints; emergency stop; no connection; malformed requests; stale GPS; mobile browser. Include focused manual test checklist for physical rover only when connected. No claims about field validation without evidence.
10. Prepare README architecture and operator setup, an environment-variable template with no secrets, rollback instructions, safe CI checks, and screenshots. Produce change report and concise review-panel explanations.

## Safety/Scope guardrails
- Work only on the feature branch; do NOT force-push or merge until tests pass and user reviews.
- Preserve existing application, models, ML, Arduino firmware and data. Back up data before migrations.
- Avoid paid services, exposing credentials, hard-coded passwords, fabricated training metrics, synthetic data labeled as real, and deploying autonomous hazardous operation without physical safety testing.
- User wants automation, but real GNSS/soil sensor acquisition and validated prescriptions require actual hardware and agricultural expertise.

## Run locally
Backend (repo root): `python -m uvicorn backend.app.main:app --reload --port 8000`
Frontend: `cd frontend && npm ci && npm run dev`
Dashboard -> Field Map & Checkpoints.
For GPS report ingestion, set `TERRAX_ROVER_INGEST_TOKEN` securely on server (not browser or committed code) and POST to `/api/field/position` with header `X-Rover-Token`.
