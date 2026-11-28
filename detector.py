"""Pattern-based fault detection for the foil thickness signal.

Looks at the "handwriting" of each known fault in the raw samples:
  Vibration       - regular shaking: one clear frequency in the FFT
  Spike           - a single short jump (a few ms), then back to normal
  Excessive Noise - signal gets jittery: high std, no structure
  Coating Defect  - thickness below the lower limit
  Offset          - level jumped once and stays there
  Thermal Drift   - level creeps up slowly and steadily
Anything that looks different (STUMPY score) but matches none of these is
Unknown. Unknown for too long on a sensor becomes a Störung.

No cause interpretation: we only name the pattern.
"""
import numpy as np

# Categories shown in the dashboard
NORMAL = "Normal"
TOLERATED = "Normal toleriert"
PATTERN = "Fehlermuster"
UNKNOWN = "Unknown"
DISTURBANCE = "Störung"

DETECT_CONFIG = {
    "window_s": 1.0,              # analysis window for shape features
    "vib_band_hz": (10.0, 200.0),  # where machine vibrations show up
    "vib_min_amp_um": 1.0,         # amplitude of the dominant frequency
    "vib_purity": 0.6,             # peak amplitude / (std * sqrt 2); 1.0 = pure sine
    "spike_min_um": 8.0,           # deviation from the median
    "spike_max_ms": 10.0,          # longer than this is no spike
    "noise_min_std_um": 1.0,
    "noise_max_autocorr": 0.3,     # white noise has no memory
    "level_tolerated_um": 1.5,     # deviation that is still fine but noted
    "jump_um": 2.5,                # step between 0.1 s blocks = offset
    "drift_min_slope_um_s": 0.15,  # steady rise over the last seconds
    "drift_window_s": 8.0,
    "unknown_to_disturbance_s": 5.0,
}


def _block_means(x, rate, block_s=0.1):
  n = int(rate * block_s)
  k = len(x) // n
  return x[len(x) - k * n:].reshape(k, n).mean(axis=1) if k else np.array([])


def _inside(mask, margin):
  hits = np.flatnonzero(mask)
  return len(hits) > 0 and hits[0] >= margin and hits[-1] < len(mask) - margin


def features(window, rate):
  """Shape features of the last analysis window."""
  w = np.asarray(window, dtype=float)
  med = float(np.median(w))
  dev = np.abs(w - med)
  centered = w - w.mean()
  std = float(w.std())
  spec = np.abs(np.fft.rfft(centered)) * 2 / len(w)
  freqs = np.fft.rfftfreq(len(w), 1 / rate)
  lo, hi = DETECT_CONFIG["vib_band_hz"]
  band = (freqs >= lo) & (freqs <= hi)
  i = int(np.argmax(np.where(band, spec, 0)))
  ac = float(np.corrcoef(centered[:-1], centered[1:])[0, 1]) if std > 0 else 0.0
  return {
      "mean": float(w.mean()),
      "median": med,
      "std": std,
      "max_dev": float(dev.max()),
      "max_dev_value": float(w[int(np.argmax(dev))]),
      "spike_ms": float((dev > DETECT_CONFIG["spike_min_um"]).sum() / rate * 1000),
      # a spike must start and end inside the window (else it is a step at the edge)
      "spike_inside": bool(_inside(dev > DETECT_CONFIG["spike_min_um"], int(0.02 * rate))),
      "peak_hz": float(freqs[i]),
      "peak_amp": float(spec[i]),
      "autocorr": ac,
  }


def level_history(history, rate, target):
  """Was the level reached by a jump (offset) or by a slow rise (drift)?"""
  blocks = _block_means(np.asarray(history, dtype=float), rate)
  if len(blocks) < 5:
    return {"jump": None, "slope": 0.0, "departed": False}
  near = np.where(np.abs(blocks - target) < 1.0)[0]
  departed = len(near) > 0
  since = blocks[near[-1]:] if departed else blocks
  jump = float(np.max(np.abs(np.diff(since)))) if len(since) > 1 else 0.0
  n = int(DETECT_CONFIG["drift_window_s"] / 0.1)
  recent = blocks[-n:]
  t = np.arange(len(recent)) * 0.1
  slope = float(np.polyfit(t, recent, 1)[0]) if len(recent) > 3 else 0.0
  return {"jump": jump, "slope": slope, "departed": departed}


def classify(history, rate, target, tolerance, stumpy_score=0.0, prev_label=None):
  """Return {category, label, reason} for the newest data.

  history: recent raw samples (oldest first), at least window_s long.
  """
  cfg = DETECT_CONFIG
  win = np.asarray(history[-int(cfg["window_s"] * rate):], dtype=float)
  f = features(win, rate)

  def result(category, label, reason):
    return {"category": category, "label": label, "reason": reason, "features": f}

  # --- shape patterns (in the last second) ---
  if 0 < f["spike_ms"] <= cfg["spike_max_ms"] and f["spike_inside"] and f["std"] < cfg["noise_min_std_um"]:
    return result(PATTERN, "Spike",
                  f"Kurzer Ausschlag auf {f['max_dev_value']:.0f} µm für ca. {f['spike_ms']:.0f} ms, danach wieder normal")
  purity = f["peak_amp"] / (f["std"] * np.sqrt(2)) if f["std"] > 0 else 0
  if f["peak_amp"] >= cfg["vib_min_amp_um"] and purity >= cfg["vib_purity"]:
    return result(PATTERN, "Vibration",
                  f"Gleichmäßige Schwingung mit {f['peak_hz']:.0f} Hz, Amplitude {f['peak_amp']:.1f} µm")
  if f["std"] >= cfg["noise_min_std_um"] and abs(f["autocorr"]) <= cfg["noise_max_autocorr"]:
    return result(PATTERN, "Excessive Noise",
                  f"Signal stark verrauscht (Streuung {f['std']:.1f} µm statt ca. 0,3 µm), kein Muster")
  # a single step (offset, coating) also raises the std: check the std
  # inside 0.1 s blocks, which a clean step does not change
  n = int(rate * 0.1)
  k = len(win) // n
  resid_std = float(np.median(win[len(win) - k * n:].reshape(k, n).std(axis=1))) if k else f["std"]
  jumps = int((np.abs(np.diff(_block_means(win, rate))) >= cfg["jump_um"]).sum())
  if f["std"] >= cfg["noise_min_std_um"] and (resid_std >= 0.6 * cfg["noise_min_std_um"] or jumps >= 3):
    return result(UNKNOWN, "Unknown",
                  f"Unruhiges Signal mit Struktur (Streuung {f['std']:.1f} µm), passt zu keinem bekannten Muster")

  # --- level patterns ---
  level = float(np.mean(win[-int(0.25 * rate):]))  # newest level
  dev = level - target
  if level < target - tolerance:
    return result(PATTERN, "Coating Defect",
                  f"Dicke {level:.1f} µm unter der Grenze von {target - tolerance:.0f} µm")
  if abs(dev) > cfg["level_tolerated_um"]:
    h = level_history(history, rate, target)
    if h["jump"] is not None and h["jump"] >= cfg["jump_um"]:
      return result(PATTERN, "Offset",
                    f"Sprung im Mittelwert um {dev:+.1f} µm, Wert bleibt konstant")
    if h["slope"] >= cfg["drift_min_slope_um_s"] or prev_label == "Thermal Drift" or not h["departed"]:
      if prev_label == "Offset" and not h["departed"]:
        return result(PATTERN, "Offset", f"Versatz von {dev:+.1f} µm hält an")
      if h["slope"] >= cfg["drift_min_slope_um_s"]:
        why = f"Langsamer, stetiger Anstieg ({h['slope'] * 60:+.0f} µm/min), jetzt {dev:+.1f} µm über Soll"
      else:
        why = f"Langsam angestiegen ohne Sprung, jetzt {dev:+.1f} µm über Soll"
      return result(PATTERN, "Thermal Drift", why)
    return result(TOLERATED, "Normal toleriert",
                  f"Abweichung {dev:+.1f} µm, noch innerhalb der Toleranz ±{tolerance:.0f} µm")

  # --- nothing known, but STUMPY says it looks different ---
  if stumpy_score > 1.0:
    r = result(UNKNOWN, "Unknown",
               f"Verlauf weicht vom Normalbetrieb ab (STUMPY-Score {stumpy_score:.1f}), kein bekanntes Muster")
    r["source"] = "stumpy"
    return r
  return result(NORMAL, "Normal", "Werte stabil im Sollbereich")


class UnknownTimer:
  """Turns a long Unknown into a Störung. Short gaps (< grace_s) of another
  category do not reset the timer."""

  def __init__(self, limit_s=None, grace_s=1.0):
    self.limit_s = limit_s or DETECT_CONFIG["unknown_to_disturbance_s"]
    self.grace_s = grace_s
    self.since = None
    self.last_unknown = None

  def apply(self, result, now):
    if result["category"] != UNKNOWN:
      if self.last_unknown is None or now - self.last_unknown > self.grace_s:
        self.since = None
      return result
    if self.since is None:
      self.since = now
    self.last_unknown = now
    lasting = now - self.since
    if lasting >= self.limit_s:
      result = dict(result)
      result["category"] = DISTURBANCE
      result["reason"] = f"Seit {lasting:.0f} s unbekanntes Verhalten: Sensor/Linie prüfen. " + result["reason"]
    return result


class LabelSmoother:
  """A new label must show up twice in a row before it is taken over,
  so single odd windows do not make the display flicker. An Unknown seen only
  by STUMPY (no rule) needs 4 in a row (~1 s), because STUMPY also reacts
  briefly when a known fault ends."""

  def __init__(self, confirm=2):
    self.confirm = confirm
    self.current = None
    self.candidate = None
    self.count = 0

  def apply(self, result):
    key = (result["category"], result["label"])
    if self.current is None or key == (self.current["category"], self.current["label"]):
      self.current = result
      self.candidate, self.count = None, 0
      return result
    if self.candidate == key:
      self.count += 1
    else:
      self.candidate, self.count = key, 1
    need = 4 if result.get("source") == "stumpy" else self.confirm
    if self.count >= need or result["label"] == "Spike":
      self.current = result
      self.candidate, self.count = None, 0
    return self.current
