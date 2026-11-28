"""Overview for the dashboard: what happened in the last N minutes.

Keeps one entry per second (worst category in that second and the share of
samples inside the tolerance band) and builds the numbers for the overview:
share of time per category, state timeline, events, most frequent patterns.

At start the past hours can be pre-filled with simulated history, so the
overview is not empty in a short demo. Pre-filled entries are marked.
"""
import collections
from datetime import datetime, timedelta

import numpy as np

CATEGORIES = ["Normal", "Normal toleriert", "Fehlermuster", "Unknown", "Störung"]
SEVERITY = {c: i for i, c in enumerate(CATEGORIES)}
KEEP_HOURS = 7 * 24 + 1


def fmt(ts):
  return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


class StateRecorder:

  def __init__(self):
    self.seconds = collections.deque(maxlen=KEEP_HOURS * 3600)  # (sec, category, in_tol)
    self._sec = None
    self._worst = None
    self._in_tol = []

  def add(self, ts, category, in_tol_share):
    """Call every tick with the current category (Pausiert is skipped)."""
    if category not in SEVERITY:
      return
    sec = int(ts)
    if self._sec is not None and sec != self._sec:
      self.seconds.append((self._sec, self._worst, float(np.mean(self._in_tol))))
      self._worst, self._in_tol = None, []
    self._sec = sec
    if self._worst is None or SEVERITY[category] > SEVERITY[self._worst]:
      self._worst = category
    self._in_tol.append(in_tol_share)

  # --- demo history ---
  def prefill(self, now, hours, fault_names, rng=None, first_id=1):
    """Simulated past: mostly normal, random faults every few minutes, plus
    some patterns with their own rhythm (to show off the rhythm clock):
      Vibration     every 2 h at about :37
      Offset        shortly after each shift change (6, 14, 22 Uhr)
      Thermal Drift every afternoon at about 14:30 (hall gets warm)
    Returns the matching event entries (oldest first)."""
    rng = rng or np.random.default_rng(7)
    start, end = int(now - hours * 3600), int(now) - 1
    states = {}  # sec -> (category, in_tol)
    plan = []    # (start, dur, category, label)

    def add_regular(label, times_of_day_s, jitter_s, dur_s):
      """times_of_day_s: seconds after local midnight; repeated every day."""
      day0 = datetime.fromtimestamp(start).replace(hour=0, minute=0, second=0, microsecond=0)
      day = day0.timestamp()
      while day < end:
        for tod in times_of_day_s:
          st = int(day + tod + rng.uniform(-jitter_s, jitter_s))
          if start <= st < end:
            plan.append((st, int(rng.uniform(*dur_s)), "Fehlermuster", label))
        day = (datetime.fromtimestamp(day) + timedelta(days=1)).timestamp()

    add_regular("Vibration", [h * 3600 + 37 * 60 for h in range(0, 24, 2)], 150, (180, 420))
    add_regular("Offset", [h * 3600 + 6 * 60 for h in (6, 14, 22)], 120, (60, 240))
    add_regular("Thermal Drift", [14 * 3600 + 30 * 60], 600, (300, 900))
    regular = {"Vibration", "Offset", "Thermal Drift"}

    # random faults in between
    others = [n for n in fault_names if n not in regular]
    sec = start
    while sec < end:
      sec += int(rng.uniform(240, 900))
      r = rng.random()
      if r < 0.72:
        cat, label = "Fehlermuster", str(rng.choice(others))
        dur = 1 if label == "Spike" else int(rng.uniform(3, 90))
      elif r < 0.9:
        cat, label, dur = "Unknown", "Unknown", int(rng.uniform(2, 5))
      else:
        cat, label, dur = "Störung", "Unknown", int(rng.uniform(30, 180))
      if sec < end:
        plan.append((sec, dur, cat, label))
      sec += dur

    plan.sort()
    events, eid, busy_until = [], first_id, start
    for st, dur, cat, label in plan:
      st = max(st, busy_until)
      dur = min(dur, end - st)
      if dur <= 0:
        continue
      in_tol = 0.0 if label in ("Coating Defect", "Offset", "Thermal Drift") else (0.6 if label in ("Vibration", "Excessive Noise") else 1.0)
      for s in range(st, st + dur):
        states[s] = (cat, in_tol)
      events.append({
          "id": eid, "label": label, "category": cat,
          "reason": "Aus simuliertem Verlauf (Demo-Vorbefüllung)",
          "start_ts": float(st), "start_str": fmt(st),
          "end_str": fmt(st + dur), "duration_s": float(dur),
          "max_mp_score": None, "prefilled": True,
      })
      eid += 1
      busy_until = st + dur + 1

    for s in range(start, end):
      cat, in_tol = states.get(s, ("Normal", 1.0))
      self.seconds.append((s, cat, in_tol))
    return events

  # --- numbers for the dashboard ---
  def summary(self, now, minutes, events, bins=120):
    since = now - minutes * 60
    rows = [r for r in self.seconds if r[0] >= since]
    total = len(rows)
    counts = collections.Counter(r[1] for r in rows)
    shares = {c: (100.0 * counts[c] / total if total else 0.0) for c in CATEGORIES}
    in_tol = 100.0 * np.mean([r[2] for r in rows]) if rows else 100.0

    # timeline: worst category per bin, None where no data
    width = minutes * 60 / bins
    timeline = [None] * bins
    for s, cat, _ in rows:
      i = min(bins - 1, int((s - since) / width))
      if timeline[i] is None or SEVERITY[cat] > SEVERITY[timeline[i]]:
        timeline[i] = cat

    recent = [e for e in events if e["start_ts"] >= since]
    by_cat = collections.Counter(e["category"] for e in recent)
    patterns = collections.Counter(e["label"] for e in recent if e["category"] == "Fehlermuster")
    disturbances = [e for e in events if e["category"] == "Störung"]
    last_dist = max(disturbances, key=lambda e: e["start_ts"]) if disturbances else None
    return {
        "minutes": minutes,
        "shares": shares,
        "not_normal": round(100.0 - shares["Normal"] - shares["Normal toleriert"], 1),
        "in_tolerance": round(in_tol, 1),
        "timeline": timeline,
        "events_total": len(recent),
        "events_by_category": dict(by_cat),
        "top_patterns": patterns.most_common(5),
        "last_events": [
            {k: e.get(k) for k in ("start_str", "category", "label", "duration_s", "reason")}
            for e in sorted(recent, key=lambda e: -e["start_ts"])[:5]
        ],
        "last_disturbance": (
            {"ago_s": round(now - last_dist["start_ts"]), "duration_s": last_dist["duration_s"],
             "start_str": last_dist["start_str"]} if last_dist else None
        ),
    }


def matches(event, label):
  """label: a pattern name, "Alle" (every non-normal event) or "Störung"."""
  if label in (None, "", "Alle"):
    return True
  if label == "Störung":
    return event["category"] == "Störung"
  return event["label"] == label


def rhythm(now, events, label, cycle_min):
  """Occurrences of one pattern for the rhythm clock, plus a plain check
  whether it comes back regularly. No cause, only the timing."""
  cycle_s = cycle_min * 60
  # at most 24 rings; the daily cycle shows the whole week (7 rings)
  hours = 7 * 24.0 if cycle_min >= 1440 else min(24.0, cycle_min * 24 / 60)
  since = now - hours * 3600
  occ = sorted((e for e in events if e["start_ts"] >= since and matches(e, label)),
               key=lambda e: e["start_ts"])
  points = [{"id": e["id"], "ts": e["start_ts"], "start_str": e["start_str"], "duration_s": e["duration_s"],
             "label": e["label"], "category": e["category"], "live": not e.get("prefilled", False)}
            for e in occ]

  # merge occurrences closer than 2 min (one "appearance")
  starts = []
  for e in occ:
    if not starts or e["start_ts"] - starts[-1] > 120:
      starts.append(e["start_ts"])
  finding = None
  if len(starts) >= 4:
    gaps = np.diff(starts)
    med = float(np.median(gaps))
    spread = float(np.median(np.abs(gaps - med)))
    if med > 0 and spread / med < 0.12:
      finding = {"type": "regular", "every_s": med, "spread_s": spread, "count": len(starts)}
  if finding is None and len(starts) >= 4:
    # clustering inside the chosen cycle (circular mean of the phase)
    local = [datetime.fromtimestamp(t) for t in starts]
    secs = np.array([d.hour * 3600 + d.minute * 60 + d.second for d in local], dtype=float)
    ang = 2 * np.pi * (secs % cycle_s) / cycle_s
    R = float(np.hypot(np.cos(ang).mean(), np.sin(ang).mean()))
    if R > 0.7:
      mean_phase = (np.arctan2(np.sin(ang).mean(), np.cos(ang).mean()) % (2 * np.pi)) / (2 * np.pi) * cycle_s
      finding = {"type": "cluster", "phase_s": float(mean_phase), "strength": R, "count": len(starts)}
  if finding is None:
    finding = {"type": "none", "count": len(starts)}
  return {"label": label or "Alle", "cycle_min": cycle_min, "hours": hours,
          "now": now, "points": points, "finding": finding}
