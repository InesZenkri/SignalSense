"""Leave-one-temperature-level-out novelty check on the TU Dresden recording 00.

Exploratory. A model is fitted on time-ordered blocks of the other levels, a threshold is set on
a separate calibration block, and the left-out level is scored against familiar test blocks.
"Novel" here means an unseen temperature condition, not a fault.
"""
import argparse
import os

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import roc_auc_score

from dresden_clustering import (FILENAMES, HOLD_TOL_C, LEVELS_C, REFERENCE_S, WINDOW_S,
                                load_recording)

MIN_RUN = 20      # a hold is a run of at least this many consecutive windows of one level
GAP = 1           # windows dropped between blocks, windows are autocorrelated
FIT_FRAC, CAL_FRAC = 0.6, 0.2
PERCENTILE = 95   # nominal threshold on calibration scores, not a guaranteed test false-flag rate


def window_table(temp, dist, levels, window=WINDOW_S, reference=REFERENCE_S, tol=HOLD_TOL_C):
    """All windows (micrometre change vs own first 30 min), nearest level, and the stable-hold mask."""
    base = np.median(dist[:reference], axis=0)
    n = len(temp) // window
    t = temp[: n * window].reshape(n, window)
    x = (dist[: n * window].reshape(n, window, -1).mean(1) - base) * 1000.0
    lv = np.argmin(np.abs(t.mean(1)[:, None] - np.asarray(levels)[None]), axis=1)
    ok = (np.abs(np.asarray(levels)[lv] - t.mean(1)) < tol) & ((t.max(1) - t.min(1)) < tol)
    return x, lv, ok


def find_holds(lv, min_run=MIN_RUN):
    """Runs of consecutive windows with the same nearest level: list of (level, window indices)."""
    holds, i, n = [], 0, len(lv)
    while i < n:
        j = i
        while j + 1 < n and lv[j + 1] == lv[i]:
            j += 1
        if j - i + 1 >= min_run:
            holds.append((int(lv[i]), np.arange(i, j + 1)))
        i = j + 1
    return holds


def split_hold(idx, ok, gap=GAP):
    """Fit / calibration / test blocks by time position, gaps between them, stable windows only."""
    m = len(idx)
    a, b = int(round(FIT_FRAC * m)), int(round(CAL_FRAC * m))
    pick = lambda lo, hi: np.array([k for k in idx[lo:hi] if ok[k]], dtype=int)
    return pick(0, a), pick(a + gap, a + gap + b), pick(a + gap + b + gap, m)


def novelty_round(x, holds, ok, left_out, seed=0):
    """One round: fit without `left_out`, return per-level result row."""
    fit, cal, test, held, held_ctrl = [], [], [], [], []
    for level, idx in holds:
        if level == left_out:
            held += [k for k in idx if ok[k]]
            held_ctrl += list(split_hold(idx, ok)[2])   # same time position as the familiar test block
            continue
        f, c, t = split_hold(idx, ok)
        if not (len(f) and len(c) and len(t)):
            raise ValueError(f"empty block in hold of level {level}")
        fit += list(f); cal += list(c); test += list(t)
    fit, cal, test, held, held_ctrl = (np.array(v, dtype=int) for v in (fit, cal, test, held, held_ctrl))
    if set(fit) & set(cal) or set(cal) & set(test) or set(fit) & set(test):
        raise ValueError("blocks overlap")
    mu, sd = x[fit].mean(0), x[fit].std(0) + 1e-9
    z = lambda a: (x[a] - mu) / sd
    n_levels = len({level for level, _ in holds}) - 1
    km = KMeans(n_levels, n_init=20, random_state=seed).fit(z(fit))
    score = lambda a: km.transform(z(a)).min(1)
    s_cal, s_test, s_held, s_ctrl = score(cal), score(test), score(held), score(held_ctrl)
    thr = float(np.percentile(s_cal, PERCENTILE))
    auc = lambda s: float(roc_auc_score(np.r_[np.zeros(len(s_test)), np.ones(len(s))], np.r_[s_test, s])) if len(s) else float("nan")
    return {
        "n_fit": len(fit), "n_cal": len(cal), "n_test": len(test),
        "n_heldout": len(held), "n_heldout_ctrl": len(held_ctrl),
        "threshold": thr,
        "flag_cal": float((s_cal > thr).mean()),
        "false_flag_test": float((s_test > thr).mean()),
        "detect_all": float((s_held > thr).mean()), "auroc_all": auc(s_held),
        "detect_ctrl": float((s_ctrl > thr).mean()) if len(s_ctrl) else float("nan"), "auroc_ctrl": auc(s_ctrl),
    }


def run(data_dir):
    temp, dist = load_recording(os.path.join(data_dir, FILENAMES["00"]))
    x, lv, ok = window_table(temp, dist, LEVELS_C["00"])
    holds = find_holds(lv)
    rows = []
    for level in sorted({h[0] for h in holds}):
        rows.append({"held_out_C": LEVELS_C["00"][level], **novelty_round(x, holds, ok, level)})
    return pd.DataFrame(rows)


def plot(df, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 2, figsize=(10, 4))
    x = np.arange(len(df))
    ax[0].bar(x - .27, df.detect_all, .26, label="held-out, all windows")
    ax[0].bar(x, df.detect_ctrl, .26, label="held-out, control (test-block position)")
    ax[0].bar(x + .27, df.false_flag_test, .26, label="familiar test blocks")
    ax[0].axhline(.05, ls="--", c="k", lw=.8)
    ax[0].set_ylim(0, 1.4); ax[0].set_ylabel("fraction of windows flagged")
    ax[1].bar(x - .2, df.auroc_all, .4, label="all windows")
    ax[1].bar(x + .2, df.auroc_ctrl, .4, label="control")
    ax[1].axhline(.5, ls="--", c="k"); ax[1].set_ylim(0, 1.25); ax[1].set_ylabel("AUROC (0.5 = chance)")
    for a in ax:
        a.set_xticks(x); a.set_xticklabels(df.held_out_C); a.set_xlabel("held-out level (C)"); a.legend(fontsize=7)
    fig.suptitle("Leave-one-level-out novelty check, TU Dresden file 00, all six sensors", fontsize=9)
    plt.tight_layout(); plt.savefig(path, dpi=130)


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("data_dir", help="folder with the Dresden CSV files (not included in this repository)")
    p.add_argument("--out", default="results/dresden_novelty.csv")
    p.add_argument("--plot", default=None, help="optional PNG path (needs matplotlib)")
    a = p.parse_args()
    df = run(a.data_dir)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    df.round(3).to_csv(a.out, index=False)
    print(df.round(2).to_string(index=False))
    if a.plot:
        plot(df, a.plot)


if __name__ == "__main__":
    main()
