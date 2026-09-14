import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

# Automatically detect .venv python executable if available
venv_python = BASE_DIR / ".venv" / "bin" / "python"
if os.name == "nt":
    venv_python = BASE_DIR / ".venv" / "Scripts" / "python.exe"

PY_EXEC = str(venv_python) if venv_python.exists() else sys.executable

import time
import subprocess
import webbrowser
import requests
import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s - [DEMO] - %(message)s")

def run_demo():
    logging.info("==================================================================")
    logging.info("  PRECISION SERICULTURE: AUTOMATED SOIL PROBING ROVER DEMO      ")
    logging.info("==================================================================")

    # 1. Data generation (explicit, append-only) then ML training (consumes DB)
    logging.info("STEP 1a: Generating/importing synthetic plantation dataset (append-only, existing records preserved)...")
    from ml.pipeline import seed_synthetic_data, run_full_ml_pipeline
    seed_synthetic_data(num_samples=1000)
    logging.info("STEP 1b: Training ML pipeline (IDW, RF Baseline & Spatial Regressor) on stored dataset...")
    metrics = run_full_ml_pipeline(seed_synthetic_if_empty=False)
    logging.info("ML Pipeline completed successfully!")

    # 2. Start FastAPI Backend in background
    logging.info("STEP 2: Launching FastAPI Backend on http://localhost:8000 ...")
    backend_process = subprocess.Popen(
        [PY_EXEC, "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", "8000"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE
    )

    # Wait for backend health
    backend_ready = False
    for attempt in range(15):
        try:
            resp = requests.get("http://localhost:8000/health", timeout=1.0)
            if resp.status_code == 200:
                backend_ready = True
                logging.info("FastAPI Backend is ONLINE!")
                break
        except Exception:
            pass
        time.sleep(1.0)

    if not backend_ready:
        logging.error("FastAPI Backend failed to respond within 15 seconds. (Continuing with React Mock Mode)")

    # 3. Simulate Rover State Machine Waypoint Steps
    logging.info("STEP 3: Running Rover State Machine Simulation (TRANSIT -> DEPLOYMENT -> INTERROGATION -> RETRACTION)...")
    try:
        from backend.app.services.state_machine import RoverStateMachine
        sm = RoverStateMachine(stabilization_seconds=1)
        for i in range(16):
            status = sm.step()
            state = status["rover_state"]
            wp = status["current_waypoint"]["id"]
            gps = status["gps"]
            logging.info(f"Step {i+1:02d}: Rover State = [{state}] | Target = {wp} | Lat = {gps['latitude']:.6f}, Lon = {gps['longitude']:.6f}")
            
            # Post telemetry to backend if available
            if status.get("latest_telemetry"):
                try:
                    requests.post("http://localhost:8000/api/telemetry", json=status["latest_telemetry"], timeout=1.0)
                except Exception:
                    pass
            time.sleep(0.3)
    except Exception as e:
        logging.warning(f"Simulator step execution warning: {e}")

    # 4. Launch React TypeScript Frontend Website
    logging.info("STEP 4: Launching Modern React TypeScript Website on http://localhost:5173 ...")
    frontend_dir = os.path.join(BASE_DIR, "frontend")
    frontend_process = subprocess.Popen(
        "npm run dev",
        cwd=frontend_dir,
        shell=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE
    )

    time.sleep(3.0)
    try:
        webbrowser.open("http://localhost:5173")
    except Exception:
        pass

    logging.info("==================================================================")
    logging.info("  PRECISION SERICULTURE PLATFORM RUNNING!                         ")
    logging.info("  Frontend UI: http://localhost:5173                              ")
    logging.info("  Backend API: http://localhost:8000/docs                         ")
    logging.info("  Press Ctrl+C in terminal to stop all services.                  ")
    logging.info("==================================================================")

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        logging.info("Shutting down demonstration services...")
        backend_process.terminate()
        frontend_process.terminate()
        logging.info("Demo stopped cleanly.")

if __name__ == "__main__":
    run_demo()
