"""Standalone timeline viewer data for the TU Dresden recordings.

Writes timeline.json and a self-contained timeline.html (open it in a browser, no server).
Clusters come from the exploratory model of dresden_clustering.py: KMeans, k = 7, fitted on
recording 00 and only applied to the shown recording. A cluster id is not a state label.
Windows are grouped by timestamp, so missing rows do not shift later windows; a gap longer than a window leaves empty windows.
"""
import argparse
import hashlib
import json
import os

import numpy as np
import pandas as pd

from dresden_clustering import (FILENAMES, HOLD_TOL_C, LEVELS_C, REFERENCE_S, WINDOW_S, fit_frozen)

MIN_SAMPLES = int(0.9 * WINDOW_S)   # a window with fewer samples is shown but never clustered
RECORD_URL = "https://zenodo.org/records/7178305"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


SCHEMAS = [["Date", "PT100"] + [f"{prefix}{i}" for i in range(1, 7)] for prefix in ("LTS", "LDS")]


def read_recording(path):
    """Tab separated, decimal comma. Returns DataFrame with seconds since start, PT100, six channels (mm).

    The header must be exactly Date, PT100, then LTS1..LTS6 (most files) or LDS1..LDS6 (recording 03), in
    that order. Anything else is refused instead of guessing which column is which sensor."""
    df = pd.read_csv(path, sep="\t", decimal=",")
    cols = [str(c).strip() for c in df.columns]
    if cols not in SCHEMAS:
        raise ValueError(f"unexpected columns {cols}; expected Date, PT100 and LTS1..6 or LDS1..6 in that order")
    df.columns = cols
    ch = cols[2:]
    t = pd.to_datetime(df["Date"], format="%d.%m.%Y %H:%M:%S.%f")
    if not t.is_monotonic_increasing:
        raise ValueError("timestamps are not increasing")
    out = pd.DataFrame({"time": t, "sec": (t - t.iloc[0]).dt.total_seconds().to_numpy(), "PT100": df["PT100"].to_numpy(float)})
    for c in ch:
        out[c] = df[c].to_numpy(float)
    return out, ch


def windows(df, ch, levels, window=WINDOW_S, reference=REFERENCE_S, tol=HOLD_TOL_C):
    """One row per window by timestamp: raw mean (mm), change vs first 30 min (um), temperature, stable flag."""
    base = df.loc[df.sec < reference, ch].median().to_numpy()
    df = df.assign(w=(df.sec // window).astype(int))
    g = df.groupby("w")
    n = g.size()
    mean = g[ch].mean()
    temp = g.PT100.mean()
    rng = g.PT100.max() - g.PT100.min()
    lv = np.argmin(np.abs(temp.to_numpy()[:, None] - np.asarray(levels)[None]), axis=1)
    near = np.abs(np.asarray(levels)[lv] - temp.to_numpy()) < tol
    stable = near & (rng.to_numpy() < tol) & (n.to_numpy() >= MIN_SAMPLES)
    out = pd.DataFrame({
        "w": n.index.to_numpy(), "start": g.time.first().dt.strftime("%Y-%m-%dT%H:%M:%S").to_numpy(),
        "n_samples": n.to_numpy(), "temp": temp.to_numpy(), "level": lv, "stable": stable,
    }).join(pd.DataFrame(mean.to_numpy(), columns=[f"mm_{i}" for i in range(len(ch))])).join(
        pd.DataFrame((mean.to_numpy() - base) * 1000.0, columns=[f"um_{i}" for i in range(len(ch))]))
    # a gap longer than a window leaves empty windows: keep them as rows with no data, never skip them
    full = pd.DataFrame({"w": np.arange(int(out.w.min()), int(out.w.max()) + 1)})
    out = full.merge(out, on="w", how="left")
    out["n_samples"] = out.n_samples.fillna(0).astype(int)
    out["stable"] = out.stable.fillna(False).astype(bool)
    out["start"] = out.start.where(out.start.notna(), (pd.Timestamp(df.time.iloc[0]).floor("s") + pd.to_timedelta(out.w * window, unit="s")).dt.strftime("%Y-%m-%dT%H:%M:%S"))
    return out


def build(data_dir, test="02", train="00"):
    paths = {k: os.path.join(data_dir, FILENAMES[k]) for k in {train, test}}
    tr, ch = read_recording(paths[train])
    wt = windows(tr, ch, LEVELS_C[train])
    um = [f"um_{i}" for i in range(len(ch))]
    xtr, ytr = wt.loc[wt.stable, um].to_numpy(), wt.loc[wt.stable, "level"].to_numpy()
    model = fit_frozen(xtr, ytr)
    # display order only: cluster 1 is the one whose training windows had the lowest mean temperature
    cl_temp = [wt.loc[wt.stable, "temp"].to_numpy()[model["km"].labels_ == c].mean() for c in range(7)]
    order = {int(c): i + 1 for i, c in enumerate(np.argsort(cl_temp))}
    centers = np.round(model["km"].cluster_centers_[[c for c, _ in sorted(order.items(), key=lambda kv: kv[1])]], 3)
    model_id = hashlib.sha256(json.dumps({"centers": centers.tolist(), "mu": np.round(model["mu"], 3).tolist(),
                                          "sd": np.round(model["sd"], 3).tolist()}).encode()).hexdigest()[:16]
    te, ch2 = read_recording(paths[test]) if test != train else (tr, ch)
    w = wt if test == train else windows(te, ch2, LEVELS_C[test])
    cluster = [None] * len(w)
    st = w.stable.to_numpy()
    if st.any():
        lab = model["km"].predict((w.loc[st, um].to_numpy() - model["mu"]) / model["sd"])
        for i, c in zip(np.flatnonzero(st), lab):
            cluster[i] = order[int(c)]
    rows = []
    for i, r in w.iterrows():
        rows.append({"start": r.start, "n_samples": int(r.n_samples), "temp_C": None if pd.isna(r.temp) else round(float(r.temp), 3), "stable": bool(r.stable),
                     "cluster": cluster[i], "mm": [None if pd.isna(r[f"mm_{i}"]) else round(float(r[f"mm_{i}"]), 5) for i in range(len(ch2))],
                     "um": [None if pd.isna(r[f"um_{i}"]) else round(float(r[f"um_{i}"]), 2) for i in range(len(ch2))]})
    return {
        "meta": {
            "title": f"TU Dresden recording {test}, clusters fitted on recording {train}",
            "train_file": FILENAMES[train], "train_sha256": sha256(paths[train]),
            "shown_file": FILENAMES[test], "shown_sha256": sha256(paths[test]),
            "in_sample": test == train, "model_id": model_id,
            "source": RECORD_URL, "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "attribution": ("Bartels, J.-H. (2022). Raw Data for Evaluation of Measurement Uncertainty in Structural Health Monitoring "
                            "Systems Under Temperature Influence, version 1.0. Institute of Concrete Structures, TU Dresden. Zenodo. "
                            "https://doi.org/10.5281/zenodo.7178305. Window means, distance changes and patterns shown here were computed from the data."), "sensors": "Baumer OM20 laser triangulation, not Micro-Epsilon",
            "channels": ch2, "window_s": WINDOW_S, "reference_s": REFERENCE_S,
            "feature": "window mean distance minus median of the first 30 minutes of the same file, micrometre, all six channels",
            "model": "KMeans k=7, random_state=0, standardised with training statistics, exploratory",
            "cluster_note": "Cluster numbers are display order by mean training temperature. Patterns group windows with similar mean distance across the six channels. They are not state labels, and not normal/abnormal.",
            "unclustered_note": "Windows in ramps, with temperature spread, or with missing samples are drawn grey and get no cluster.",
        },
        "windows": rows,
    }


def write(data_dir, out_dir, test="02", train="00"):
    data = build(data_dir, test, train)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "timeline.json"), "w") as f:
        json.dump(data, f)
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "viewer", "timeline_template.html")) as f:
        tpl = f.read()
    blob = json.dumps(data).replace("</", "<\\/")
    with open(os.path.join(out_dir, "timeline.html"), "w") as f:
        f.write(tpl.replace("__TIMELINE_DATA__", blob))
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("data_dir", help="folder with the Dresden CSV files (not included in this repository)")
    p.add_argument("--test", default="02", choices=sorted(FILENAMES), help="recording to show (default 02)")
    p.add_argument("--out-dir", default="results/timeline")
    a = p.parse_args()
    d = write(a.data_dir, a.out_dir, a.test)
    print(f"{len(d['windows'])} windows, {sum(w['stable'] for w in d['windows'])} clustered -> {a.out_dir}/timeline.html")


if __name__ == "__main__":
    main()
