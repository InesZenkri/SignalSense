import asyncio
import collections
from contextlib import asynccontextmanager
import csv
from datetime import datetime
import io
import os
import time

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
import numpy as np
from pydantic import BaseModel
import stumpy

import detector
import overview
import report

USE_MOCK = os.getenv("USE_MOCK", "1") == "1"
if USE_MOCK:
  from mock_medaqlib import MockMEDAQLib as MEDAQLib, FAULTS, SIM_CONFIG, RANDOM_CONFIG
else:
  import MEDAQLib
  FAULTS, SIM_CONFIG, RANDOM_CONFIG = {}, {}, {}

clients: set = set()
sensor = None

# --- Core State (Muss 1, 2, 3) ---
MACHINE_ID = "MASCHINE-01"
SENSOR_ID = "ILD1420-SN18100760"
UNIT = "µm" if USE_MOCK else "mm"
RATE_HZ = SIM_CONFIG.get("rate_hz", 1000)
TARGET = SIM_CONFIG.get("target_um", 150.0)
TOLERANCE = 5.0  # ± µm around TARGET (demo scenario)
machine_state = "läuft"  # "läuft" | "steht" | "rüstet"
sensor_running = True  # Sensor Start/Stopp
operating_seconds = 0.0  # Betriebszeit
sample_count = 0  # samples received so far (x axis of the chart)

# --- Pattern detection (detector.py) ---
NOT_A_FAULT = (detector.NORMAL, detector.TOLERATED)
history = collections.deque(maxlen=20 * RATE_HZ)  # last 20 s of raw samples
DETECT_EVERY_TICKS = 5  # classify every ~250 ms
tick = 0
unknown_timer = detector.UnknownTimer()
smoother = detector.LabelSmoother()
detection = {"category": detector.NORMAL, "label": "Normal",
             "reason": "Warte auf Daten …"}

# --- Random faults (simulator only) ---
auto_random = USE_MOCK  # simulator starts a random fault now and then
next_random_at = None
START_CALM_S = (5.0, 8.0)  # after start / opening the page: normal line first, then the first fault
live_since_x = 0.0         # live chart shows only sections detected after this point

# --- Overview (overview.py) and room data ---
recorder = overview.StateRecorder()
PREFILL_HOURS = 7 * 24  # simulated past so the overview is not empty in a demo
CHART_WINDOW_S = 60
state_since = time.time()
room = {"temp_c": 24.0, "humidity": 41.0}

active_fault = None
fault_history = []
fault_counter = 0
run_log = []  # Protokoll für CSV-Export
signal_archive = collections.deque(maxlen=300000)  # bounded min/max excerpts, ~1 hour

# --- STUMPY Streaming Matrix Profile ---
# Each loop tick (~50 ms) gives one chunk of samples. Two streams watch it:
#  - chunk mean: catches level changes (offset, coating defect, unknown)
#  - chunk std:  catches shape changes (vibration, spike, noise)
# normalize=False keeps the real physical deviation in µm.
# Score = matrix profile value / threshold, so 1.0 is the alarm line.
WINDOW_SIZE = 10
MEAN_THRESHOLD = 0.4  # µm
STD_THRESHOLD = 0.4  # µm
ANOMALY_THRESHOLD = 1.0  # on the combined score
BUCKET = 25  # samples per min/max point sent to the chart (25 ms at 1 kHz)


def _init_stream(level, spread):
  init = np.full(60, level) + np.random.normal(0, spread, 60)
  return stumpy.stumpi(init, m=WINDOW_SIZE, egress=True, normalize=False)


noise = SIM_CONFIG.get("noise_std_um", 0.3)
mp_mean = _init_stream(TARGET, noise / np.sqrt(50))
mp_std = _init_stream(noise, 0.03)


def format_ts(ts: float) -> str:
  return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def envelope(arr: np.ndarray, start_n: int):
  """Min and max of every BUCKET samples, so short spikes stay visible."""
  points = []
  for i in range(0, len(arr), BUCKET):
    b = arr[i:i + BUCKET]
    t = round((start_n + i) / RATE_HZ, 3)
    lo, hi = int(np.argmin(b)), int(np.argmax(b))
    first, second = (lo, hi) if lo <= hi else (hi, lo)
    points.append([t, round(float(b[first]), 3)])
    points.append([round(t + (BUCKET / 2) / RATE_HZ, 3), round(float(b[second]), 3)])
  return points


async def sensor_stream_loop():
  global operating_seconds, active_fault, fault_counter, sample_count, tick, detection, state_since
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
        arr = np.array(raw, dtype=float)
        start_n = sample_count
        sample_count += len(arr)
        current_val = float(arr.mean())
        peak_to_peak = float(np.ptp(arr))

        # STUMPY Live-Update
        mp_mean.update(current_val)
        mp_std.update(float(arr.std()))
        mp_score = max(float(mp_mean.P_[-1]) / MEAN_THRESHOLD,
                       float(mp_std.P_[-1]) / STD_THRESHOLD)

        # Mustererkennung auf den Rohdaten
        history.extend(arr)
        tick += 1
        if tick % DETECT_EVERY_TICKS == 0 and len(history) >= RATE_HZ:
          if machine_state == "läuft":
            before = detection["category"]
            raw_result = detector.classify(np.asarray(history), RATE_HZ, TARGET, TOLERANCE,
                                           stumpy_score=mp_score,
                                           prev_label=detection.get("label"))
            raw_result = unknown_timer.apply(raw_result, now)
            detection = smoother.apply(raw_result)
            if detection["category"] != before:
              state_since = now
          else:
            detection = {"category": "Pausiert", "label": "Pausiert",
                         "reason": f"Maschine {machine_state}: keine Erkennung"}

        # Muss 3: Störungen nur erkennen, wenn Maschine "läuft"
        is_fault = (machine_state == "läuft") and detection["category"] not in NOT_A_FAULT \
            and detection["category"] != "Pausiert"

        # Muss 2: Beginn, Ende & Dauer automatisch protokollieren
        # Ein Eintrag pro erkanntem Muster; wechselt das Muster, beginnt ein neuer.
        # Unknown that turns into a Störung stays one section (it is upgraded)
        if active_fault is not None and is_fault and active_fault["label"] == detection["label"] \
            and active_fault["category"] == detector.UNKNOWN and detection["category"] == detector.DISTURBANCE:
          active_fault["category"] = detector.DISTURBANCE
        if active_fault is not None and (not is_fault or active_fault["label"] != detection["label"]
                                         or active_fault["category"] != detection["category"]):
          active_fault["end_str"] = format_ts(now)
          active_fault["duration_s"] = round(now - active_fault["start_ts"], 2)
          # detection lags ~0.75 s behind the signal; shift the end back
          active_fault["end_x"] = round(max(active_fault["start_x"] + 0.05,
                                            sample_count / RATE_HZ - 0.75), 3)
          fault_history.insert(0, active_fault)
          active_fault = None
        if is_fault and active_fault is None:
          fault_counter += 1
          active_fault = {
              "id": fault_counter,
              "machine_id": MACHINE_ID,
              "sensor_id": SENSOR_ID,
              "label": detection["label"],
              "category": detection["category"],
              "reason": detection["reason"],
              "start_ts": now,
              "start_x": round(max(0, sample_count - 0.5 * RATE_HZ) / RATE_HZ, 3),
              "end_x": None,
              "start_str": format_ts(now),
              "end_str": None,
              "duration_s": 0.0,
              "max_ptp": round(peak_to_peak, 3),
              "max_mp_score": round(mp_score, 3),
              "avg_dist": round(current_val, 3),
          }
        elif is_fault:
          # keep the reason from the fully developed pattern, not from its fading end
          if now - active_fault["start_ts"] < 2.0 or detection["label"] == "Thermal Drift" \
              or detection["category"] == detector.DISTURBANCE:
            active_fault["reason"] = detection["reason"]
          active_fault["max_ptp"] = max(active_fault["max_ptp"], round(peak_to_peak, 3))
          active_fault["max_mp_score"] = max(active_fault["max_mp_score"], round(mp_score, 3))
          active_fault["duration_s"] = round(now - active_fault["start_ts"], 2)

        if USE_MOCK:
          random_fault_step(now)

        # Überblick: Zustand pro Sekunde mitschreiben
        in_tol = float(np.mean(np.abs(arr - TARGET) <= TOLERANCE)) if UNIT == "µm" else 1.0
        if machine_state == "läuft":
          recorder.add(now, detection["category"], in_tol)
        update_room(dt)

        simulated = sensor.active_fault() if USE_MOCK else None
        payload = {
            "timestamp": format_ts(now),
            "machine_id": MACHINE_ID,
            "sensor_id": SENSOR_ID,
            "machine_state": machine_state,
            "operating_seconds": round(operating_seconds, 1),
            "unit": UNIT,
            "target": TARGET,
            "tolerance": TOLERANCE,
            "distance_mm": round(current_val, 3),  # name kept for compatibility
            "value": round(current_val, 3),
            "peak_to_peak": round(peak_to_peak, 3),
            "mp_score": round(mp_score, 3),
            "defect": is_fault,
            "fault_count": len(fault_history),
            "detection": {k: detection[k] for k in ("category", "label", "reason")},
            "active_fault_id": active_fault["id"] if active_fault else None,
            "auto_random": auto_random,
            "state_since_s": round(now - state_since, 1),
            "now_x": round(sample_count / RATE_HZ, 3),
            "segments": chart_segments(sample_count / RATE_HZ),
            "room": {k: round(v, 1) for k, v in room.items()},
            "simulated": simulated,
            "samples": envelope(arr, start_n),
            "mode": "MOCK" if USE_MOCK else "HARDWARE",
        }
        log_row = {k: v for k, v in payload.items() if k != "samples"}
        log_row["ts"] = now
        run_log.append(log_row)
        signal_archive.extend((now + x - sample_count / RATE_HZ, y)
                              for x, y in payload["samples"])

        for ws in list(clients):
          try:
            await ws.send_json(payload)
          except Exception:
            clients.discard(ws)

    await asyncio.sleep(0.05)


def fresh_start():
  """Start the live view in normal state: stop a running simulated fault,
  forget the live sections and wait a few seconds before the first random
  fault. The history (overview, rhythm clock, events) stays."""
  global active_fault, detection, next_random_at, live_since_x, state_since
  now = time.time()
  if USE_MOCK and sensor is not None and sensor.active_fault() is not None:
    sensor.stop_fault()
  if active_fault is not None:
    active_fault["end_str"] = format_ts(now)
    active_fault["duration_s"] = round(now - active_fault["start_ts"], 2)
    active_fault["end_x"] = round(sample_count / RATE_HZ, 3)
    fault_history.insert(0, active_fault)
    active_fault = None
  history.clear()
  unknown_timer.since = unknown_timer.last_unknown = None
  smoother.current, smoother.candidate, smoother.count = None, None, 0
  detection = {"category": detector.NORMAL, "label": "Normal", "reason": "Werte stabil im Sollbereich"}
  state_since = now
  live_since_x = sample_count / RATE_HZ
  next_random_at = now + np.random.uniform(*START_CALM_S) if auto_random else None


def chart_segments(now_x):
  """Detected sections inside the live chart window (for the coloured bands)."""
  out = []
  for f in ([active_fault] if active_fault else []) + fault_history[:30]:
    if f.get("start_x") is None or f["start_x"] < live_since_x:
      continue
    end_x = f["end_x"] if f["end_x"] is not None else now_x
    if end_x < now_x - CHART_WINDOW_S:
      break
    out.append({"id": f["id"], "label": f["label"], "category": f["category"],
                "start_x": f["start_x"], "end_x": end_x, "open": f["end_x"] is None,
                "reason": f["reason"], "start_str": f["start_str"],
                "duration_s": f["duration_s"]})
  return out


def update_room(dt):
  """Simulated hall climate. A thermal drift warms the hall a little."""
  sim = sensor.active_fault() if USE_MOCK and sensor else None
  target_t = 24.0 + (5.0 if sim and sim["kind"] == "drift" else 0.0)
  room["temp_c"] += (target_t - room["temp_c"]) * min(1.0, dt / 8.0) + np.random.normal(0, 0.01)
  room["humidity"] += (41.0 - room["humidity"]) * min(1.0, dt / 20.0) + np.random.normal(0, 0.03)


def random_fault_step(now):
  """In random mode, start a random fault after a pause of normal operation."""
  global next_random_at
  if not auto_random or machine_state != "läuft":
    next_random_at = None
    return
  if sensor.active_fault() is not None:
    next_random_at = None
    return
  if next_random_at is None:
    next_random_at = now + np.random.uniform(RANDOM_CONFIG["pause_min_s"], RANDOM_CONFIG["pause_max_s"])
  elif now >= next_random_at:
    kind = str(np.random.choice(list(FAULTS)))
    sensor.inject_fault(kind, FAULTS[kind]["duration_s"])
    next_random_at = None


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
  fresh_start()
  if USE_MOCK and PREFILL_HOURS:
    global fault_counter
    names = [v["name"] for k, v in FAULTS.items() if k != "unknown"]
    past = recorder.prefill(time.time(), PREFILL_HOURS, names)
    fault_history[:0] = list(reversed(past))
    fault_counter = len(past)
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
      f"Messwert_{UNIT}",
      f"Peak_to_Peak_{UNIT}",
      "STUMPY_Score",
      "Stoerung",
      "Kategorie",
      "Muster",
      "Begruendung",
      "Simulierter_Fehler",
  ])
  for row in run_log:
    sim = row.get("simulated")
    writer.writerow([
        row["timestamp"],
        row["machine_id"],
        row["sensor_id"],
        row["machine_state"],
        row["value"],
        row["peak_to_peak"],
        row["mp_score"],
        row["defect"],
        row["detection"]["category"],
        row["detection"]["label"],
        row["detection"]["reason"],
        sim["name"] if sim else "",
    ])
  return Response(
      content=output.getvalue(),
      media_type="text/csv",
      headers={
          "Content-Disposition": "attachment; filename=ablauf_protokoll.csv"
      },
  )


@app.get("/api/report.pdf")
def report_pdf(hours: int = 24):
  """PDF report of the last hours (1 to 168)."""
  hours = max(1, min(hours, overview.KEEP_HOURS - 1))
  now = time.time()
  events = ([active_fault] if active_fault else []) + fault_history
  facts = report.build_facts(now, hours, events, run_log, recorder.seconds,
                             (MACHINE_ID, SENSOR_ID), TARGET, TOLERANCE, UNIT,
                             active_fault["id"] if active_fault else None)
  narr, note = report.narrative(facts)
  pdf = report.render_pdf(facts, narr, note)
  return Response(content=pdf, media_type="application/pdf", headers={
      "Content-Disposition": "attachment; filename=messbericht.pdf"})


@app.get("/api/faults")
def get_faults(label: str = ""):
  faults = ([active_fault] if active_fault else []) + fault_history
  if label:
    return [f for f in faults if f["label"].lower() == label.lower()]
  return faults


@app.get("/api/faults/{fault_id}/signal")
def fault_signal(fault_id: int):
  events = ([active_fault] if active_fault else []) + fault_history
  event = next((e for e in events if e["id"] == fault_id), None)
  if event is None:
    raise HTTPException(status_code=404, detail="Abschnitt nicht mehr verfügbar")
  start = event["start_ts"]
  end = start + event["duration_s"]
  rows = [] if event.get("prefilled") else [(t - start, v) for t, v in signal_archive
                                           if start - 2 <= t <= min(end + 2, start + 30)]
  return {"event": event, "points": rows, "target": TARGET, "tolerance": TOLERANCE,
          "unit": UNIT, "note": ("Signalausschnitt: maximal 30 Sekunden ab Beginn."
          if rows else "Kein gespeichertes Signal verfügbar. Simulierte Vorgeschichte enthält keine Messkurve.")}


class LabelUpdate(BaseModel):
  label: str


@app.post("/api/faults/{fault_id}/label")
def update_fault_label(fault_id: int, body: LabelUpdate):
  for f in fault_history:
    if f["id"] == fault_id:
      f["label"] = body.label
      f["label_manual"] = True
      return {"status": "ok", "fault": f}
  return {"status": "not_found"}


@app.get("/api/overview")
def get_overview(minutes: int = 60):
  """Numbers for the overview: last 5 min, 1 hour or a shift (480 min)."""
  minutes = max(1, min(minutes, overview.KEEP_HOURS * 60))
  now = time.time()
  events = ([active_fault] if active_fault else []) + fault_history
  data = recorder.summary(now, minutes, events)
  data["now"] = {"category": detection["category"], "label": detection["label"],
                 "since_s": round(now - state_since, 1)}
  return data


@app.get("/api/rhythm")
def get_rhythm(label: str = "Alle", cycle: int = 60):
  """Occurrences of one pattern for the rhythm clock (cycle in minutes)."""
  cycle = max(1, min(cycle, 24 * 60))
  events = ([active_fault] if active_fault else []) + fault_history
  return overview.rhythm(time.time(), events, label, cycle)


@app.get("/api/simulate/types")
def simulate_types():
  """Fault patterns the simulator can produce (for the buttons)."""
  return [{"kind": k, "name": v["name"], "duration_s": v["duration_s"]}
          for k, v in FAULTS.items()]


@app.post("/api/simulate/random")
def toggle_random():
  """Switch random faults on/off."""
  global auto_random, next_random_at
  auto_random = not auto_random
  next_random_at = None
  return {"auto_random": auto_random}


@app.post("/api/simulate/{kind}")
def simulate_fault(kind: str):
  """Toggle: first click starts the fault, second click on the same one stops it."""
  global next_random_at
  if not USE_MOCK:
    return {"status": "ignored_in_hardware_mode"}
  if kind not in FAULTS:
    raise HTTPException(status_code=404, detail=f"Unbekannter Fehler: {kind}")
  running = sensor.active_fault()
  next_random_at = None
  if running and running["kind"] == kind and kind != "spike":
    sensor.stop_fault()
    return {"status": "fault_stopped", "kind": kind}
  sensor.inject_fault(kind)
  return {"status": "fault_started", "kind": kind, "name": FAULTS[kind]["name"]}


@app.post("/api/simulate-defect")
def simulate_defect():
  """Old button: kept so nothing breaks. Triggers an unknown pattern."""
  if USE_MOCK:
    sensor.inject_fault("unknown", FAULTS["unknown"]["duration_s"])
  return {"status": "defect_injected"}


@app.post("/api/ai/analyze")
def local_stumpy_summary():
  """Lokale Auswertung ohne Cloud-API, damit der Button im Frontend weiter funktioniert."""
  if not fault_history:
    return {
        "analysis": "Keine Störungen erkannt. STUMPY Matrix Profile im Normalbereich."
    }
  total = len(fault_history)
  scores = [f["max_mp_score"] for f in fault_history if f.get("max_mp_score") is not None]
  max_score = max(scores) if scores else 0
  by_label = collections.Counter(f["label"] for f in fault_history)
  lines = "\n".join(
      f"  - {label}: {n}x, zusammen {sum(f['duration_s'] for f in fault_history if f['label'] == label):.1f} s"
      for label, n in by_label.most_common())
  return {
      "analysis": (
          f"Auswertung ({MACHINE_ID}): {total} erkannte Abschnitte (inkl. simulierter Vorgeschichte)\n{lines}\n"
          f"- Höchster STUMPY-Score: {max_score} (Schwelle: {ANOMALY_THRESHOLD})"
      )
  }


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
  await ws.accept()
  fresh_start()  # every new viewer starts with the normal line
  clients.add(ws)
  try:
    while True:
      await ws.receive_text()
  except WebSocketDisconnect:
    clients.discard(ws)


app.mount("/", StaticFiles(directory="static", html=True), name="static")
