"""PDF report for the simulator dashboard.

Numbers (counts, durations, times, deviations) are calculated here from the
recorded events. The written parts (explanation, what is still unknown, next
check) come from Groq when GROQ_API_KEY is set in the server environment. The
key is read from the environment only. If it is missing, the call fails, or the
text contains a number that is not in the calculated facts, the field says so
instead of showing invented text.
"""
import bisect
import collections
import hashlib
import io
import json
import os
import re
import threading
import time
import urllib.request
from datetime import datetime

from reportlab.graphics.shapes import Drawing, Line, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, Paragraph, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
NA = "nicht verfügbar"
SHIFTS = [("Früh (6 bis 14 Uhr)", 6, 14), ("Spät (14 bis 22 Uhr)", 14, 22), ("Nacht (22 bis 6 Uhr)", 22, 6)]

_lock = threading.Lock()
_cache = {}  # facts hash -> (time, narrative)
CACHE_S = 600
MIN_GAP_S = 15
_last_call = 0.0


def _dt(ts):
  return datetime.fromtimestamp(ts).strftime("%d.%m. %H:%M:%S")


def _shift(ts):
  h = datetime.fromtimestamp(ts).hour
  for name, a, b in SHIFTS:
    if (a <= h < b) or (a > b and (h >= a or h < b)):
      return name
  return NA


def _dur(s):
  s = float(s)
  return f"{s:.0f} s" if s < 120 else f"{s / 60:.1f} min"


def find_gaps(seconds, since, now, min_gap=60):
  """Stretches of at least min_gap seconds with no recorded second."""
  have = {r[0] for r in seconds if since <= r[0] <= now}
  gaps, run_start = [], None
  for s in range(int(since), int(now) + 1):
    if s not in have:
      run_start = s if run_start is None else run_start
    elif run_start is not None:
      if s - run_start >= min_gap:
        gaps.append((run_start, s))
      run_start = None
  if run_start is not None and int(now) + 1 - run_start >= min_gap:
    gaps.append((run_start, int(now) + 1))
  return gaps


def build_facts(now, hours, events, run_log, seconds, ids, target, tolerance, unit, active_id):
  since = now - hours * 3600
  # every section that overlaps the period; a section cut by the period start is shortened to it
  evs, clipped = [], 0
  for e in events:
    end = min(now, e["start_ts"] + e["duration_s"])
    if e["start_ts"] <= now and end >= since:
      cut = max(e["start_ts"], since)
      d = dict(e, duration_s=round(end - cut, 1), orig_start=e["start_ts"])
      d["start_ts"] = cut
      if cut > e["start_ts"]:
        clipped += 1
      evs.append(d)
  log_ts = [r["ts"] for r in run_log if r.get("ts")]
  groups = collections.defaultdict(list)
  for e in evs:
    groups[(e["label"], e["category"])].append(e)
  # Unknown remains a priority even after its category escalates to Störung.
  ranked = sorted(groups.items(), key=lambda kv: (
      not any(str(v).casefold() == "unknown" for v in kv[0]),
      -len(kv[1]), -sum(x["duration_s"] for x in kv[1])))
  mid = since + (now - since) / 2
  out = []
  rank_of = {k: i for i, (k, _) in enumerate(ranked[:3], 1)}
  timeline = [(e["start_ts"], e["duration_s"], rank_of.get((e["label"], e["category"]), 0)) for e in evs]
  for rank, ((label, cat), items) in enumerate(ranked[:3], 1):
    items = sorted(items, key=lambda e: e["start_ts"])
    durs = [x["duration_s"] for x in items]
    first_half = sum(1 for x in items if x["start_ts"] < mid)
    second_half = len(items) - first_half
    trend = ("mehr in der zweiten Hälfte" if second_half > first_half
             else "weniger in der zweiten Hälfte" if second_half < first_half else "gleich verteilt")
    hours_hist = collections.Counter(datetime.fromtimestamp(x["start_ts"]).hour for x in items)
    top_hour, top_n = hours_hist.most_common(1)[0]
    shifts = collections.Counter(_shift(x["start_ts"]) for x in items)
    live = [x for x in items if not x.get("prefilled") and x.get("max_ptp") is not None]
    dev = None
    if live:
      worst = 0.0
      for x in live:
        i, j = bisect.bisect_left(log_ts, x["start_ts"]), bisect.bisect_right(log_ts, x["start_ts"] + x["duration_s"])
        for r in run_log[i:j]:
          worst = max(worst, abs(r["value"] - target))
      dev = {"max_ptp": max(x["max_ptp"] for x in live), "max_dev": round(worst, 2),
             "over_tol": round(max(0.0, worst - tolerance), 2), "n_live": len(live)}
    # room values and an excerpt only exist for events seen live in this run
    excerpt, room = None, None
    if live:
      ev = max(live, key=lambda x: x["duration_s"])
      t0, t1 = ev["start_ts"] - 5, ev["start_ts"] + ev["duration_s"] + 5
      rows = [r for r in run_log if r.get("ts") and t0 <= r["ts"] <= t1]
      if len(rows) >= 5:
        excerpt = [(r["ts"] - t0, r["value"]) for r in rows[::max(1, len(rows) // 200)]]
        mark = (5.0, 5.0 + ev["duration_s"])
        excerpt = {"points": excerpt, "mark": mark}
      near = [r for r in run_log if r.get("ts") and abs(r["ts"] - ev["start_ts"]) < 2]
      if near and near[0].get("room"):
        room = near[0]["room"]
    out.append({
        "rank": rank, "label": label, "category": cat,
        "reason": items[-1].get("reason", ""),
        "count": len(items), "total_s": round(sum(durs), 1), "max_s": round(max(durs), 1),
        "mean_s": round(sum(durs) / len(durs), 1),
        "first": _dt(items[0]["start_ts"]), "last": _dt(items[-1]["start_ts"]),
        "trend": trend, "count_first_half": first_half, "count_second_half": second_half,
        "top_hour": f"{top_hour:02d} bis {top_hour + 1:02d} Uhr", "top_hour_n": top_n,
        "shifts": dict(shifts), "deviation": dev, "excerpt": excerpt, "room": room,
        "simulated_history_only": not live,
        "times": [datetime.fromtimestamp(x["start_ts"]).strftime("%H:%M") for x in items],
    })
  gaps = find_gaps(seconds, since, now)
  total_s = int(now) - int(since)
  have = [r[0] for r in seconds if since <= r[0] <= now]
  live_since = log_ts[0] if log_ts else None
  live_s = sum(1 for sec in have if live_since is not None and sec >= live_since)
  coverage = {"total_s": total_s, "recorded_s": len(have), "live_s": live_s,
              "simulated_s": len(have) - live_s, "missing_s": max(0, total_s - len(have)),
              "live_since": _dt(live_since) if live_since else None}
  return {
      "coverage": coverage, "clipped": clipped,
      "period_from": _dt(since), "period_to": _dt(now), "hours": hours,
      "machine": ids[0], "sensor": ids[1], "unit": unit, "target": target, "tolerance": tolerance,
      "events_total": len(evs), "patterns_total": len(groups),
      "open_now": sum(1 for e in evs if e["id"] == active_id),
      "gaps": [(_dt(a), _dt(b), b - a) for a, b in gaps],
      "top": out, "timeline": timeline, "since_ts": since, "now_ts": now,
  }


# words that name equipment or causes; the prompt forbids them, this catches a model that ignores that
BLOCKED_WORDS = ("motor", "lager", "förderband", "kühl", "heiz", "schleife", "isolier", "befestigung",
                 "pumpe", "getriebe", "riemen", "kabel", "leitung", "netzteil", "lüft", "walze")


def _text_ok(text, allowed, summary=False):
  low = text.lower()
  if any(w in low for w in BLOCKED_WORDS):
    return False
  if summary and ("hälfte" in low or "trend" in low or "zeitraum auftrat" in low):
    return False      # the summary may not make claims about timing; those are in the table
  return _numbers_in(text) <= allowed


def _numbers_in(text):
  return set(re.findall(r"\d+(?:[.,]\d+)?", text))


def _fact_numbers(facts):
  s = json.dumps({k: v for k, v in facts.items() if k != "top"}, ensure_ascii=False, default=str)
  for t in facts["top"]:
    s += json.dumps({k: v for k, v in t.items() if k != "excerpt"}, ensure_ascii=False, default=str)
  nums = _numbers_in(s)
  return nums | {n.replace(".", ",") for n in nums} | {n.replace(",", ".") for n in nums}


def _prompt(facts):
  slim = {k: v for k, v in facts.items() if k != "top"}
  slim["hinweis"] = (f"Die Liste muster enthält nur die {len(facts['top'])} priorisierten Muster von insgesamt "
                     f"{facts['patterns_total']} verschiedenen Mustern im Zeitraum. Schreibe in der Zusammenfassung nicht, "
                     "dass es nur diese Muster gab.")
  slim["muster"] = [{k: v for k, v in t.items() if k not in ("excerpt",)} for t in facts["top"]]
  system = (
      "Du schreibst Textteile für einen Messbericht einer SIMULIERTEN Foliendickenmessung. "
      "Nutze nur die gelieferten Fakten. Erfinde keine Zahlen, Uhrzeiten, Ursachen oder Messwerte. "
      "Nenne keine Zahl, die nicht in den Fakten steht. Ein Feld mit null bedeutet: unbekannt. "
      "Sage nichts über Abweichung, Toleranz, Signalverlauf, Temperatur oder Feuchte, wenn das Feld null ist; "
      "schreibe dann höchstens, dass es unbekannt ist. Nenne keine Maschinenteile, Anlagen oder konkreten Ursachen. "
      "Prüfschritte sind allgemein: Daten, Sensor, Messaufbau, Zeitpunkte prüfen. Die Zusammenfassung nennt nur "
      "Zahl der Abschnitte, Zahl der Muster und die Namen der priorisierten Muster sowie den menschlichen Untersuchungsbedarf bei Unknown, nichts zu Trend, Zeitpunkt oder Verteilung. Schreibe kurz auf Deutsch, "
      "sachlich, höchstens zwei Sätze pro Feld. Antworte nur mit JSON: "
      '{"zusammenfassung": str, "muster": [{"rank": int, "begruendung": str, "unbekannt": str, '
      '"pruefschritt": str}]}. begruendung: warum das Muster im Bericht oben steht (nur nach '
      "Untersuchungsbedarf gerankt: Unknown zuerst, weil diese Muster nicht eingeordnet sind und menschlich untersucht werden müssen; danach Häufigkeit und Gesamtdauer, keine Bewertung von Auswirkung oder Aufwand). unbekannt: was "
      "aus den Daten nicht hervorgeht. pruefschritt: ein nächster Prüfschritt für einen Menschen."
  )
  return system, json.dumps(slim, ensure_ascii=False, default=str)


def narrative(facts):
  """Returns (dict or None, note). Never raises."""
  global _last_call
  key = os.environ.get("GROQ_API_KEY", "").strip()
  if not key:
    return None, "KI-Text nicht verfügbar: kein GROQ_API_KEY auf dem Server gesetzt."
  if not facts["top"]:
    return None, "Keine Muster im Zeitraum, daher kein KI-Text."
  h = hashlib.sha1(json.dumps(facts, sort_keys=True, default=str).encode()).hexdigest()
  with _lock:
    hit = _cache.get(h)
    if hit and time.time() - hit[0] < CACHE_S:
      return hit[1], ""
    if time.time() - _last_call < MIN_GAP_S:
      return None, "KI-Text nicht verfügbar: zu viele Berichte kurz hintereinander, bitte kurz warten."
    _last_call = time.time()
  system, user = _prompt(facts)
  body = json.dumps({"model": GROQ_MODEL, "temperature": 0.2, "max_tokens": 1500,
                     "reasoning_effort": "low", "response_format": {"type": "json_object"},
                     "messages": [{"role": "system", "content": system},
                                  {"role": "user", "content": user}]}).encode()
  req = urllib.request.Request(GROQ_URL, data=body, method="POST", headers={
      "Authorization": "Bearer " + key, "Content-Type": "application/json",
      "User-Agent": "signalsense-report/1.0"})
  try:
    with urllib.request.urlopen(req, timeout=25) as r:
      msg = json.loads(r.read())["choices"][0]["message"]["content"]
    data = json.loads(msg)
  except Exception as e:  # network, rate limit, bad JSON: no text, no key in the message
    code = getattr(e, "code", None)
    if code == 429:
      return None, "KI-Text nicht verfügbar: das kostenlose Groq-Kontingent ist gerade erschöpft. Es wird kein bezahlter Ersatz genutzt."
    return None, f"KI-Text nicht verfügbar ({'HTTP ' + str(code) if code else type(e).__name__})."
  allowed = _fact_numbers(facts)
  cleaned = {"zusammenfassung": None, "muster": {}}
  dropped = 0
  z = str(data.get("zusammenfassung") or "")
  if z and _text_ok(z, allowed, summary=True):
    cleaned["zusammenfassung"] = z
  elif z:
    dropped += 1
  for m in data.get("muster") or []:
    try:
      rank = int(m.get("rank"))
    except Exception:
      continue
    item = {}
    for f in ("begruendung", "unbekannt", "pruefschritt"):
      v = str(m.get(f) or "")
      if v and _text_ok(v, allowed):
        item[f] = v
      elif v:
        dropped += 1
    cleaned["muster"][rank] = item
  with _lock:
    _cache[h] = (time.time(), cleaned)
  return cleaned, (f"{dropped} KI-Text(e) verworfen, weil sie nicht belegte Zahlen, Anlagenteile oder Aussagen zum Zeitverlauf enthielten." if dropped else "")


def _chart(ex, target, tol, unit, w=170 * mm, h=45 * mm):
  d = Drawing(w, h)
  pts = ex["points"]
  vals = [v for _, v in pts] + [target - tol, target + tol]
  lo, hi = min(vals), max(vals)
  pad = (hi - lo) * 0.08 or 1
  lo, hi = lo - pad, hi + pad
  tmax = max(t for t, _ in pts) or 1
  L, B, W, H = 28, 14, w - 36, h - 22
  X = lambda t: L + W * t / tmax
  Y = lambda v: B + H * (v - lo) / (hi - lo)
  m0, m1 = ex["mark"]
  d.add(Rect(X(m0), B, max(1, X(min(m1, tmax)) - X(m0)), H, fillColor=colors.HexColor("#fde7f1"), strokeColor=None))
  d.add(Rect(L, B, W, H, fillColor=None, strokeColor=colors.HexColor("#94a3b8"), strokeWidth=0.5))
  for v, col in ((target + tol, "#ef4444"), (target - tol, "#ef4444"), (target, "#64748b")):
    d.add(Line(L, Y(v), L + W, Y(v), strokeColor=colors.HexColor(col), strokeWidth=0.5, strokeDashArray=[3, 2]))
  flat = []
  for t, v in pts:
    flat += [X(t), Y(v)]
  d.add(PolyLine(flat, strokeColor=colors.HexColor("#0284c7"), strokeWidth=0.7))
  d.add(String(2, B + H - 4, f"{hi:.0f}", fontSize=6))
  d.add(String(2, B, f"{lo:.0f}", fontSize=6))
  d.add(String(L, 3, f"Zeit in s, Einheit {unit}; rosa Bereich = erkannter Abschnitt; rot = Toleranz", fontSize=6))
  return d


def render_pdf(facts, narr, note):
  from reportlab.graphics import renderPDF
  from reportlab.pdfgen import canvas as cv
  buf = io.BytesIO()
  W, H = A4
  c = cv.Canvas(buf, pagesize=A4)
  c.setTitle("SignalSense Messbericht (Simulation)"); c.setAuthor("SignalSense")
  M = 14 * mm
  BG, NAVY, INK, MUTED, TEAL, LINE = (colors.HexColor(x) for x in ("#f4f2ec", "#14213d", "#14213d", "#64748b", "#0f766e", "#e5e1d8"))
  def clean(t):
    for a_, b_ in (("\u2011", "-"), ("\u2010", "-"), ("\u2013", "-"), ("\u2014", "-"), ("\u202f", " "), ("\u00a0", " "),
                   ("\u2192", "->"), ("\u2265", ">="), ("\u2264", "<=")):
      t = t.replace(a_, b_)
    return t.replace("&", "&amp;").replace("<", "&lt;")
  Y = lambda mm_: H - mm_ * mm   # y from the top edge, in mm
  c.setFillColor(BG); c.rect(0, 0, W, H, stroke=0, fill=1)

  def text(x, ytop, t, size=8, bold=False, color=INK, right=False):
    c.setFillColor(color); c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    (c.drawRightString if right else c.drawString)(x, Y(ytop), clean(t).replace("&amp;", "&").replace("&lt;", "<"))
  def para(x, ytop, w, h, t, size=7.6, color=INK, bold=False, minsize=5.8):
    """draw wrapped text in a box; shrink, then trim at a word, so it never leaves the box"""
    words = clean(t).split()
    while True:
      st = ParagraphStyle("p", fontName="Helvetica-Bold" if bold else "Helvetica", fontSize=size, leading=size * 1.28, textColor=color)
      p = Paragraph(" ".join(words), st); _, ph = p.wrap(w, 1000)
      if ph <= h * mm or (size <= minsize and len(words) <= 1):
        break
      if size > minsize:
        size = round(size - 0.3, 2)
      else:
        words = words[:-1]; words[-1] = words[-1].rstrip(".,;") + " ..."
    p.drawOn(c, x, Y(ytop) - ph)
  def box(x, ytop, w, h, fill=colors.white):
    c.setFillColor(fill); c.setStrokeColor(LINE); c.setLineWidth(0.6)
    c.roundRect(x, Y(ytop + h), w, h * mm, 2.2 * mm, stroke=1, fill=1)
  FW = W - 2 * M
  top = facts["top"]
  cov = facts["coverage"]
  live_pct = 100.0 * cov["live_s"] / cov["total_s"] if cov["total_s"] else 0.0
  AIs = (narr or {}).get("zusammenfassung")

  # title
  text(M, 15, "SignalSense Messbericht", 18, True)
  text(M, 21, f"{facts['machine']} / {facts['sensor']}  |  {facts['period_from']} bis {facts['period_to']} ({facts['hours']} h)", 8.5, False, MUTED)

  # banner
  c.setFillColor(NAVY); c.roundRect(M, Y(48), FW, 19 * mm, 2.2 * mm, stroke=0, fill=1)
  text(M + 5 * mm, 33.5, "Muster mit höchster Prüfpriorität", 7.5, False, colors.HexColor("#cbd5e1"))
  head = (f"{top[0]['label']}: {top[0]['count']}x, zusammen {_dur(top[0]['total_s'])}" if top else "Im Zeitraum wurden keine Muster erkannt")
  text(M + 5 * mm, 39.5, head, 13, True, colors.white)
  sub = AIs or (f"{facts['events_total']} Abschnitte in {facts['patterns_total']} verschiedenen Mustern. Unknown zuerst: menschliche Untersuchung erforderlich." if top else "")
  if sub:
    para(M + 5 * mm, 41.5, FW - 10 * mm, 6, sub + (" (KI)" if AIs else ""), 7.2, colors.HexColor("#cbd5e1"), minsize=6)

  # KPI cards
  kp = [(str(facts["events_total"]), "Erkannte Abschnitte", f"in {facts['patterns_total']} verschiedenen Mustern"),
        (str(facts["open_now"]), "Aktuell offen", "Vorbericht: nicht verfügbar"),
        (f"{live_pct:.1f} %", "Live gemessene Zeit", f"{cov['live_s']} s von {cov['total_s']} s, Rest Simulation"),
        (str(len(facts["gaps"])), "Datenlücken", "ab 60 s, nur in erfasster Zeit")]
  kw = (FW - 3 * 3 * mm) / 4
  for i, (v, l, sb) in enumerate(kp):
    x = M + i * (kw + 3 * mm)
    box(x, 52, kw, 22)
    text(x + 4 * mm, 58, l, 7.2, False, MUTED); text(x + 4 * mm, 66, v, 15, True); text(x + 4 * mm, 71.3, sb, 6.6, False, MUTED)

  # timeline
  box(M, 78, FW, 40)
  text(M + 4 * mm, 84, "Verlauf: erkannte Abschnitte", 9.5, True)
  text(M + 4 * mm, 88.2, "Zahl = Rang des Musters, grau = übrige Muster. Breite = Dauer, mindestens sichtbar gemacht.", 6.6, False, MUTED)
  x0, x1 = M + 8 * mm, M + FW - 8 * mm
  t0, t1 = facts.get("since_ts", 0), facts.get("now_ts", 1)
  span = max(1.0, t1 - t0)
  base = Y(108)
  c.setStrokeColor(colors.HexColor("#94a3b8")); c.setLineWidth(0.6); c.line(x0, base, x1, base)
  for k in range(7):
    xt = x0 + (x1 - x0) * k / 6
    c.line(xt, base, xt, base - 1.2 * mm)
    lab = datetime.fromtimestamp(t0 + span * k / 6).strftime("%H:%M")
    c.setFillColor(MUTED); c.setFont("Helvetica", 6.6); c.drawCentredString(xt, base - 4.6 * mm, lab)
  for ts_, d_, rk in facts.get("timeline", []):
    xa = x0 + (x1 - x0) * min(1.0, max(0.0, (ts_ - t0) / span))
    wd = max(1.6, (x1 - x0) * d_ / span)
    c.setFillColor(TEAL if rk else colors.HexColor("#94a3b8"))
    c.rect(xa, base + 0.4, wd, 8 * mm, stroke=0, fill=1)
    cx = min(max(xa + wd / 2, x0), x1)
    c.setFillColor(NAVY if rk else colors.HexColor("#cbd5e1")); c.circle(cx, base + 12.5 * mm, 2.2 * mm, stroke=0, fill=1)
    if rk:
      c.setFillColor(colors.white); c.setFont("Helvetica-Bold", 7); c.drawCentredString(cx, base + 12.5 * mm - 2.4, str(rk))

  # ranking
  text(M, 124, "Rangfolge", 11, True)
  CH, GAP = 29, 3
  nr_all = (narr or {}).get("muster", {})
  for i, t in enumerate(top):
    yt = 127 + i * (CH + GAP)
    box(M, yt, FW, CH)
    x = M + 4 * mm
    text(x, yt + 11, str(t["rank"]), 20, False, NAVY)
    cx = [x + 8 * mm, x + 46 * mm, x + 76 * mm, x + 111 * mm, x + 143 * mm]
    cw = [36 * mm, 27 * mm, 32 * mm, 29 * mm, 28 * mm]
    ih = CH - 6
    para(cx[0], yt + 4, cw[0], 6, t["label"], 9.5, INK, True)
    para(cx[0], yt + 9.5, cw[0], ih - 6, t["reason"] or "", 6.8, MUTED)
    text(cx[1], yt + 6, "Einordnung der Simulation", 6.4, False, MUTED)
    para(cx[1], yt + 7.5, cw[1], 8, t["category"], 8.5, INK, True)
    para(cx[2], yt + 4, cw[2], 5, f"{t['count']}x, zusammen {_dur(t['total_s'])}", 8.2, INK, True)
    para(cx[2], yt + 9, cw[2], ih - 5, f"Trend: {t['trend']} ({t['count_first_half']} zu {t['count_second_half']}). Ø {_dur(t['mean_s'])}, längstes {_dur(t['max_s'])}.", 6.6, MUTED)
    nr = nr_all.get(t["rank"], {})
    text(cx[3], yt + 6, "Warum dieser Rang" + ("  (KI)" if nr.get("begruendung") else ""), 6.6, True, INK)
    para(cx[3], yt + 7.5, cw[3], ih - 2, nr.get("begruendung") or "Unknown zuerst: menschliche Untersuchung erforderlich. Danach Häufigkeit und Gesamtdauer.", 6.7, MUTED)
    text(cx[4], yt + 6, "Nächster Prüfschritt" + ("  (KI)" if nr.get("pruefschritt") else ""), 6.6, True, INK)
    para(cx[4], yt + 7.5, cw[4], ih - 2, nr.get("pruefschritt") or NA + ". " + (note or ""), 6.7, MUTED)
  if not top:
    text(M + 4 * mm, 140, "Keine Muster im Zeitraum.", 9, False, MUTED)

  # bottom row: signal detail + conditions
  yb, hb = 226, 47
  lw = FW * 0.5 - 1.5 * mm
  box(M, yb, lw, hb)
  text(M + 4 * mm, yb + 7, f"Detail zu Rang 1: Signal" if top else "Detail: Signal", 9.5, True)
  if top and top[0]["excerpt"]:
    d = _chart(top[0]["excerpt"], facts["target"], facts["tolerance"], facts["unit"], w=lw - 8 * mm, h=29 * mm)
    renderPDF.draw(d, c, M + 4 * mm, Y(yb + hb - 3))
  else:
    text(M + 4 * mm, yb + 20, "Signalausschnitt: nicht verfügbar", 8, False, MUTED)
    para(M + 4 * mm, yb + 22, lw - 8 * mm, 12, "Das Muster stammt aus der simulierten Vorgeschichte, dort wird kein Signal gespeichert.", 7, MUTED)
  rx = M + lw + 3 * mm
  box(rx, yb, lw, hb)
  text(rx + 4 * mm, yb + 7, "Muster und Bedingungen", 9.5, True)
  rows = []
  if top:
    t = top[0]; dv = t["deviation"]
    nr1 = nr_all.get(1, {})
    rows = [("Auftreten", ", ".join(t["times"][:4]) + (" ..." if len(t["times"]) > 4 else "")),
            ("Prozessschritt", NA + ", wird nicht erfasst"),
            ("Temperatur", f"{t['room'].get('temp_c')} °C" if t["room"] else NA + ", nur live erfasst"),
            ("Luftfeuchtigkeit", f"{t['room'].get('humidity')} %" if t["room"] else NA + ", nur live erfasst"),
            ("Abweichung vom Soll", f"{dv['max_dev']} {facts['unit']} (50-ms-Mittel), Toleranz ± {facts['tolerance']:.0f}" if dv else NA),
            ("Noch unbekannt" + (" (KI)" if nr1.get("unbekannt") else ""), nr1.get("unbekannt") or NA)]
  yy = yb + 12.5
  for k, v in rows[:-1]:
    text(rx + 4 * mm, yy, k, 7, False, MUTED)
    c.setFillColor(INK); c.setFont("Helvetica", 7.2); c.drawRightString(rx + lw - 4 * mm, Y(yy), clean(v).replace("&amp;", "&")[:62])
    c.setStrokeColor(LINE); c.line(rx + 4 * mm, Y(yy + 1.8), rx + lw - 4 * mm, Y(yy + 1.8))
    yy += 4.9
  if rows:
    text(rx + 4 * mm, yy, rows[-1][0], 7, False, MUTED)
    para(rx + 4 * mm, yy + 1.5, lw - 8 * mm, yb + hb - yy - 2.5, rows[-1][1], 7, INK)

  # footnote
  para(M, 277, FW, 14,
       "So entsteht die Rangfolge: Unknown zuerst, weil unbekannte Muster menschlich untersucht werden müssen; danach Häufigkeit und Gesamtdauer. Es gibt keine Bewertung von Schwere, Auswirkung oder Aufwand. Zahlen, Zeiten und Dauern sind aus den Sensordaten berechnet. "
       "Mit (KI) markierte Texte schreibt Groq aus diesen berechneten Fakten, ohne Gewähr. "
       f"Simulationsdaten (Mock des ILD1420), keine echte Maschine. Erstellt am {datetime.now().strftime('%d.%m.%Y %H:%M')}." + (" " + note if note else ""),
       6.8, MUTED)
  c.showPage(); c.save()
  return buf.getvalue()


def _table(rows, P, bold, cols=None):
  if cols is None:
    cols = (40, 104, 30)
    data = [[P(a, bold), P(b), P(c)] for a, b, c in rows]
  else:
    data = [[P(a, bold), P(b), P(c), P(d)] for a, b, c, d in rows]
  tb = Table(data, colWidths=[c * mm for c in cols])
  tb.setStyle(TableStyle([
      ("VALIGN", (0, 0), (-1, -1), "TOP"),
      ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
      ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
  ]))
  return tb
