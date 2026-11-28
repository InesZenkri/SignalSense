"""Fake sensor that mimics the MEDAQLib interface.

Simulates the thickness of an anode foil in EV battery production, measured
by two laser triangulation sensors at 1 kHz. Values are in micrometres (µm).
The numbers come from the team's own example scenario (battery production
PDF) and are illustrative, not real factory data. Change them in SIM_CONFIG
and FAULTS below.
"""
import time

import numpy as np

# --- Normal signal -----------------------------------------------------------
SIM_CONFIG = {
    "rate_hz": 1000,        # samples per second
    "target_um": 150.0,     # nominal foil thickness
    "noise_std_um": 0.3,    # normal measurement noise
}

# --- Fault patterns ----------------------------------------------------------
# Each fault can be switched on and off from the dashboard. duration_s is how
# long it lasts when the simulator starts it by itself (random mode); for the
# drift it is the time to rise by end_offset_um. Demo time is sped up.
FAULTS = {
    "vibration": {"name": "Vibration", "duration_s": 6.0,
                  "freq_hz": 25.0, "amplitude_um": 4.0},
    "spike": {"name": "Spike", "duration_s": 0.003, "height_um": 15.0},
    "drift": {"name": "Thermal Drift", "duration_s": 15.0, "end_offset_um": 8.0,
              "max_offset_um": 12.0},
    "offset": {"name": "Offset", "duration_s": 8.0, "offset_um": 8.0},
    "noise": {"name": "Excessive Noise", "duration_s": 6.0, "noise_std_um": 2.0},
    "coating": {"name": "Coating Defect", "duration_s": 4.0, "drop_um": 10.0},
    "unknown": {"name": "Unknown", "duration_s": 10.0, "wander_um": 3.0},
}

# Random mode: the simulator starts a random fault by itself now and then.
RANDOM_CONFIG = {
    "pause_min_s": 12.0,   # normal operation between two faults
    "pause_max_s": 25.0,
}


class MockSensorInstance:

  def __init__(self, sensor_name: str):
    self.sensor_name = sensor_name
    self.params = {}
    self.is_open = False
    self.rate = SIM_CONFIG["rate_hz"]
    self.n = 0                    # samples produced so far
    self.start_time = time.time()
    self.rng = np.random.default_rng()
    self.fault = None             # {"kind", "start_n", "end_n"}
    self.wander = 0.0             # state of the "unknown" random walk

  # --- MEDAQLib-like interface ---
  def SetParameters(self, param_block: str):
    for line in param_block.strip().splitlines():
      if "=" in line:
        k, v = line.strip().split("=", 1)
        self.params[k] = v

  def SetParameterDouble(self, key: str, val: float):
    self.params[key] = val

  def ExecSCmd(self, cmd: str):
    return 0

  def OpenSensor(self):
    self.is_open = True
    self.start_time = time.time()
    self.n = 0
    return 0

  def DataAvail(self) -> int:
    if not self.is_open:
      return 0
    due = int((time.time() - self.start_time) * self.rate)
    return max(0, due - self.n)

  def TransferData(self, count: int):
    count = min(count, self.rate)  # at most 1 s per call
    idx = np.arange(self.n, self.n + count)
    t = idx / self.rate
    y = SIM_CONFIG["target_um"] + self.rng.normal(0, SIM_CONFIG["noise_std_um"], count)
    y += self._fault_signal(idx, t)
    self.n += count
    return y.tolist()

  def CloseSensor(self):
    self.is_open = False

  def ReleaseSensorInstance(self):
    pass

  # --- Simulation controls ---
  def inject_fault(self, kind: str, duration_s=None):
    """Start a fault. duration_s=None: runs until stop_fault() is called.
    A spike is always a single short burst."""
    cfg = FAULTS[kind]
    if kind == "spike":
      duration_s = cfg["duration_s"]
    start = self.n
    end = float("inf") if duration_s is None else start + max(1, int(round(duration_s * self.rate)))
    self.fault = {"kind": kind, "start_n": start, "end_n": end}
    self.wander = 0.0

  def stop_fault(self):
    self.fault = None

  def active_fault(self):
    """Name and remaining seconds of the injected fault (ground truth)."""
    if self.fault is None or self.n >= self.fault["end_n"]:
      return None
    end = self.fault["end_n"]
    remaining = None if end == float("inf") else round((end - self.n) / self.rate, 1)
    return {"kind": self.fault["kind"], "name": FAULTS[self.fault["kind"]]["name"],
            "remaining_s": remaining}

  def _fault_signal(self, idx, t):
    out = np.zeros(len(idx))
    if self.fault is None:
      return out
    f = self.fault
    on = (idx >= f["start_n"]) & (idx < f["end_n"])
    if not on.any():
      if idx[0] >= f["end_n"]:
        self.fault = None
      return out
    cfg = FAULTS[f["kind"]]
    kind = f["kind"]
    elapsed_s = (idx - f["start_n"]) / self.rate
    if kind == "vibration":
      out = cfg["amplitude_um"] * np.sin(2 * np.pi * cfg["freq_hz"] * t)
    elif kind == "spike":
      out = np.full(len(idx), cfg["height_um"])
    elif kind == "drift":
      # rises at end_offset_um per duration_s, levels off at max_offset_um
      rate = cfg["end_offset_um"] / cfg["duration_s"]
      out = np.minimum(rate * elapsed_s, cfg["max_offset_um"])
    elif kind == "offset":
      out = np.full(len(idx), cfg["offset_um"])
    elif kind == "noise":
      extra = np.sqrt(cfg["noise_std_um"] ** 2 - SIM_CONFIG["noise_std_um"] ** 2)
      out = self.rng.normal(0, extra, len(idx))
    elif kind == "coating":
      out = np.full(len(idx), -cfg["drop_um"])
    elif kind == "unknown":
      # irregular wandering: no clear frequency, no steady trend, not white
      steps = self.rng.normal(0, 0.08, len(idx))
      walk = self.wander + np.cumsum(steps)
      walk = np.clip(walk, -cfg["wander_um"], cfg["wander_um"])
      self.wander = float(walk[-1])
      # slowly correlated jitter (AR(1), ~50 ms memory)
      e = self.rng.normal(0, 1.5 * np.sqrt(1 - 0.98 ** 2), len(idx))
      jit = np.empty(len(idx))
      prev = getattr(self, "_jit", 0.0)
      for j in range(len(idx)):
        prev = 0.98 * prev + e[j]
        jit[j] = prev
      self._jit = prev
      out = walk + jit + 2.0 * np.sign(np.sin(2 * np.pi * 1.7 * t + 3 * np.sin(2 * np.pi * 0.4 * t)))
    return np.where(on, out, 0.0)


class MockMEDAQLib:

  @staticmethod
  def CreateSensorInstByName(name: str):
    return MockSensorInstance(name)
