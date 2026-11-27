"""Held-out clustering check on the TU Dresden laser triangulation vs temperature recordings.

Data: Zenodo 7178305 (CC BY 4.0), Baumer OM20 laser triangulation sensors, not Micro-Epsilon.
Question: do clusters fitted on one recording follow the documented temperature conditions
of another recording? Fixed design, no sensor selection, exploratory.
Raw CSV files are not part of this repository, see docs/dresden-experiment.md.
"""
import argparse
import os

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score

WINDOW_S = 300          # 1 Hz data, 5 minute windows
REFERENCE_S = 1800      # per-sensor reference: median of the first 30 minutes of the same file
HOLD_TOL_C = 1.5        # window mean within this of a documented level, and window range below it

# Documentation.pdf, table of experiments: nominal initial distance (mm) of LTS1..LTS6.
DISTANCES_MM = {
    "00": [17, 17, 21, 21, 25, 25],
    "01": [25, 25, 17, 17, 21, 21],
    "02": [21, 21, 25, 25, 17, 17],
    "03": [21, 21, 25, 25, 17, 17],
}
# Temperature levels (C) read from the recordings, not from the documentation: the nine
# documented holds contain seven distinct temperatures. File 00 sits a few C lower.
LEVELS_C = {
    "00": [-13.5, -2.5, 8.5, 18.5, 28.5, 39.0, 48.5],
    "01": [-10, 0, 10, 20, 30, 40, 50],
    "02": [-10, 0, 10, 20, 30, 40, 50],
    "03": [-10, 0, 10, 20, 30, 40, 50],
}
FILENAMES = {
    "00": "00RawData_LTS_1m.csv",
    "01": "01RawData_LTS_1m_SwitchedDistances.csv",
    "02": "02RawData_LTS_1m_SwitchedDistances2.csv",
    "03": "03RawData_LTS_1m_OnlySensor.csv",
}


def distance_matched_channels(train, test):
    """For each training channel, the test channel with the same nominal distance (0-based).

    This swaps physical sensors, so it is a different test from using the same channel index.
    """
    src, dst = DISTANCES_MM[train], DISTANCES_MM[test]
    used, out = set(), []
    for d in src:
        j = next(i for i, x in enumerate(dst) if x == d and i not in used)
        used.add(j)
        out.append(j)
    return out


def load_recording(path):
    """CSV with tab separator and decimal comma: Date, PT100, six distance channels (mm)."""
    df = pd.read_csv(path, sep="\t", decimal=",")
    channels = [c for c in df.columns if c.startswith("L")]
    if len(channels) != 6:
        raise ValueError(f"expected 6 distance channels, found {channels}")
    return df["PT100"].to_numpy(float), df[channels].to_numpy(float)


def hold_windows(temp, dist, levels, window=WINDOW_S, reference=REFERENCE_S, tol=HOLD_TOL_C):
    """Mean distance change (micrometre) per window, only for windows inside a temperature hold."""
    base = np.median(dist[:reference], axis=0)
    n = len(temp) // window
    t = temp[: n * window].reshape(n, window)
    x = dist[: n * window].reshape(n, window, -1).mean(1)
    x = (x - base) * 1000.0
    lv = np.argmin(np.abs(t.mean(1)[:, None] - np.asarray(levels)[None]), axis=1)
    ok = (np.abs(np.asarray(levels)[lv] - t.mean(1)) < tol) & ((t.max(1) - t.min(1)) < tol)
    return x[ok], lv[ok]


def fit_frozen(x_train, y_train, k=7, seed=0):
    mu, sd = x_train.mean(0), x_train.std(0) + 1e-9
    km = KMeans(k, n_init=20, random_state=seed).fit((x_train - mu) / sd)
    # cluster name = most common documented level among its training windows
    names = {c: int(np.bincount(y_train[km.labels_ == c], minlength=k).argmax()) for c in range(k)}
    return {"mu": mu, "sd": sd, "km": km, "names": names}


def evaluate(model, x_test, y_test):
    clusters = model["km"].predict((x_test - model["mu"]) / model["sd"])
    predicted = np.array([model["names"][c] for c in clusters])
    return {
        "n_windows": int(len(y_test)),
        "exact_level": float((predicted == y_test).mean()),
        "within_one_level": float((np.abs(predicted - y_test) <= 1).mean()),
        "ari": float(adjusted_rand_score(y_test, clusters)),
        "majority_baseline": float(np.bincount(y_test).max() / len(y_test)),
    }


def run(data_dir, train="00", tests=("02", "01", "03")):
    temp, dist = load_recording(os.path.join(data_dir, FILENAMES[train]))
    xtr, ytr = hold_windows(temp, dist, LEVELS_C[train])
    rows = []
    for test in tests:
        t2, d2 = load_recording(os.path.join(data_dir, FILENAMES[test]))
        xte, yte = hold_windows(t2, d2, LEVELS_C[test])
        for mapping in ("same_channel_index", "distance_matched"):
            perm = list(range(6)) if mapping == "same_channel_index" else distance_matched_channels(train, test)
            for name, cols in [(f"ch{i + 1}", [i]) for i in range(6)] + [("all6", list(range(6)))]:
                model = fit_frozen(xtr[:, cols], ytr)
                res = evaluate(model, xte[:, [perm[c] for c in cols]], yte)
                rows.append({"train": train, "test": test, "mapping": mapping, "features": name, **res})
    return pd.DataFrame(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("data_dir", help="folder with the Dresden CSV files (not included in this repository)")
    p.add_argument("--out", default="results/dresden_heldout.csv")
    a = p.parse_args()
    df = run(a.data_dir)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    df.round(3).to_csv(a.out, index=False)
    print(df.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
