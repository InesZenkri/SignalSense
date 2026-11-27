import asyncio
from contextlib import asynccontextmanager
import csv
from datetime import datetime
import io
import os
import time
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
import numpy as np
from pydantic import BaseModel
import stumpy
from fastapi import FastAPI, File, UploadFile, WebSocket, WebSocketDisconnect
import pandas as pd
USE_MOCK = os.getenv("USE_MOCK", "1") == "1"
if USE_MOCK:
  from mock_medaqlib import MockMEDAQLib as MEDAQLib
else:
  import MEDAQLib

clients: set[WebSocket] = set()
sensor = None

# --- Core State (Muss 1, 2, 3) ---
MACHINE_ID = "MASCHINE-01"
SENSOR_ID = "ILD1420-SN18100760"
machine_state = "läuft"  # "läuft" | "steht" | "rüstet"
sensor_running = True  # Sensor Start/Stopp
operating_seconds = 0.0  # Betriebszeit

active_fault = None
fault_history = []
fault_counter = 0
run_log = []  # Protokoll für CSV-Export

# --- STUMPY Streaming Matrix Profile ---
# normalize=False nutzt die echte physische Abweichung in mm (ideal für Abstandssensoren)
WINDOW_SIZE = 10
ANOMALY_THRESHOLD = 0.15  # Ab diesem Matrix-Profile-Wert gilt es als Störung
init_signal = np.full(60, 10.0) + np.random.normal(0, 0.002, 60)
mp_stream = stumpy.stumpi(
    init_signal, m=WINDOW_SIZE, egress=True, normalize=False
)


def format_ts(ts: float) -> str:
  return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


async def sensor_stream_loop():
  global operating_seconds, active_fault, fault_counter
  last_tick = time.time()

  while True:
    now = time.time()
    dt = now - last_tick
    last_tick = now

    # Muss 3: Betriebszeit nur zählen, wenn Sensor aktiv & Maschine läuft
    if sensor_running and machine_state == "läuft":
      operating_seconds += dt

    if sensor_running and sensor:
      avail = sensor.DataAvail()
      if avail > 0:
        raw = sensor.TransferData(avail)
        arr = np.array(raw)
        current_val = float(arr[-1])
        peak_to_peak = float(np.ptp(arr))

        # STUMPY Live-Update mit dem aktuellen Abstandswert
        mp_stream.update(current_val)
        mp_score = float(mp_stream.P_[-1])

        # Muss 3: Störungen nur erkennen, wenn Maschine "läuft"
        is_fault = (machine_state == "läuft") and (mp_score > ANOMALY_THRESHOLD)

        # Muss 2: Beginn, Ende & Dauer automatisch protokollieren
        if is_fault and active_fault is None:
          fault_counter += 1
          active_fault = {
              "id": fault_counter,
              "machine_id": MACHINE_ID,
              "sensor_id": SENSOR_ID,
              "label": "Unklassifiziert",
              "start_ts": now,
              "start_str": format_ts(now),
              "end_str": None,
              "duration_s": 0.0,
              "max_ptp": round(peak_to_peak, 4),
              "max_mp_score": round(mp_score, 4),
              "avg_dist": round(current_val, 4),
          }
        elif is_fault and active_fault is not None:
          active_fault["max_ptp"] = max(
              active_fault["max_ptp"], round(peak_to_peak, 4)
          )
          active_fault["max_mp_score"] = max(
              active_fault["max_mp_score"], round(mp_score, 4)
          )
          active_fault["duration_s"] = round(now - active_fault["start_ts"], 2)
        elif not is_fault and active_fault is not None:
          active_fault["end_str"] = format_ts(now)
          active_fault["duration_s"] = round(now - active_fault["start_ts"], 2)
          fault_history.insert(0, active_fault)
          active_fault = None

        payload = {
            "timestamp": format_ts(now),
            "machine_id": MACHINE_ID,
            "sensor_id": SENSOR_ID,
            "machine_state": machine_state,
            "operating_seconds": round(operating_seconds, 1),
            "distance_mm": round(current_val, 4),
            "peak_to_peak": round(peak_to_peak, 4),
            "mp_score": round(mp_score, 4),
            "defect": is_fault,
            "fault_count": len(fault_history),
            "mode": "MOCK" if USE_MOCK else "HARDWARE",
        }
        run_log.append(payload)

        for ws in list(clients):
          try:
            await ws.send_json(payload)
          except Exception:
            clients.discard(ws)

    await asyncio.sleep(0.05)


@asynccontextmanager
async def lifespan(app: FastAPI):
  global sensor
  sensor = MEDAQLib.CreateSensorInstByName("ILD1420")
  sensor.SetParameters("""
        IP_Interface=TCP/IP
        IP_RemoteAddr=169.254.168.150
        IP_AutomaticMode=3
        IP_EnableLogging=1
    """)
  sensor.OpenSensor()
  task = asyncio.create_task(sensor_stream_loop())
  yield
  task.cancel()
  sensor.CloseSensor()
  sensor.ReleaseSensorInstance()


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


# --- Control & Data Endpoints ---


@app.post("/api/state/{new_state}")
def set_machine_state(new_state: str):
  global machine_state
  if new_state in ["läuft", "steht", "rüstet"]:
    machine_state = new_state
    return {"status": "ok", "machine_state": machine_state}
  return {"status": "error", "detail": "Invalid state"}


@app.post("/api/sensor/toggle")
def toggle_sensor():
  global sensor_running
  sensor_running = not sensor_running
  return {"sensor_running": sensor_running}


@app.get("/api/export")
def export_run_csv():
  output = io.StringIO()
  writer = csv.writer(output, delimiter=";")
  writer.writerow([
      "Zeitstempel",
      "Maschine",
      "Sensor",
      "Zustand",
      "Abstand_mm",
      "Peak_to_Peak_mm",
      "STUMPY_Score",
      "Stoerung",
  ])
  for row in run_log:
    writer.writerow([
        row["timestamp"],
        row["machine_id"],
        row["sensor_id"],
        row["machine_state"],
        row["distance_mm"],
        row["peak_to_peak"],
        row["mp_score"],
        row["defect"],
    ])
  return Response(
      content=output.getvalue(),
      media_type="text/csv",
      headers={
          "Content-Disposition": "attachment; filename=ablauf_protokoll.csv"
      },
  )


@app.get("/api/faults")
def get_faults(label: str = ""):
  if label:
    return [f for f in fault_history if f["label"].lower() == label.lower()]
  return fault_history


class LabelUpdate(BaseModel):
  label: str


@app.post("/api/faults/{fault_id}/label")
def update_fault_label(fault_id: int, body: LabelUpdate):
  for f in fault_history:
    if f["id"] == fault_id:
      f["label"] = body.label
      return {"status": "ok", "fault": f}
  return {"status": "not_found"}


@app.post("/api/simulate-defect")
def simulate_defect():
  if USE_MOCK:
    sensor.inject_defect_until = time.time() + 1.5
    return {"status": "defect_injected"}
  return {"status": "ignored_in_hardware_mode"}


@app.post("/api/ai/analyze")
def local_stumpy_summary():
  """Lokale Auswertung ohne Cloud-API, damit der Button im Frontend weiter funktioniert."""
  if not fault_history:
    return {
        "analysis": "Keine Störungen erkannt. STUMPY Matrix Profile im Normalbereich."
    }
  total = len(fault_history)
  max_score = max(f["max_mp_score"] for f in fault_history)
  avg_dur = round(sum(f["duration_s"] for f in fault_history) / total, 2)
  return {
      "analysis": (
          f"Lokale STUMPY-Auswertung ({MACHINE_ID}):\n"
          f"- Erkannte Störungen: {total} (Ø Dauer: {avg_dur}s)\n"
          f"- Höchster Anomalie-Score (Matrix Profile): {max_score} (Schwelle: {ANOMALY_THRESHOLD})\n"
          f"- Empfehlung: Häufigkeit prüfen und Störungsarten im Protokoll labeln."
      )
  }

# might remove 
    


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
  await ws.accept()
  clients.add(ws)
  try:
    while True:
      await ws.receive_text()
  except WebSocketDisconnect:
    clients.discard(ws)


app.mount("/", StaticFiles(directory="static", html=True), name="static")