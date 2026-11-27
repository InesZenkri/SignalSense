# Dresden temperature recordings: unknown-condition check

Exploratory. It asks whether a model fitted on some temperature conditions scores a condition it
never saw differently from conditions it did see. "Unknown" means an unseen temperature condition.
It is not a fault test, there are no fault labels, and the sensors are Baumer OM20, not Micro-Epsilon.
Data and file description: see `dresden-experiment.md` (Zenodo record 7178305, CC BY 4.0). Raw data are not in this repository.

## Design (fixed before the results were looked at, except the hold definition below)

- Recording 00 only, windows and feature as in `dresden-experiment.md` (5 minute windows, change vs own first 30 minutes, micrometre), all six sensors together as one feature vector. No sensor selection.
- One of the 7 temperature levels is left out per round. Both visits of a repeated level (-2.5 and 8.5 C) are left out together.
- Each remaining hold is split by time position: first 60% fit, one window dropped, next 20% calibration, one window dropped, last 20% familiar test. Windows are autocorrelated, so random splits would overstate familiarity. Only windows that pass the stable-hold mask are used inside each block.
- KMeans (k = 6, `random_state=0`) on fit blocks, standardised with fit statistics. Score = distance to the nearest centroid.
- Threshold = 95th percentile of the calibration scores. This is a nominal setting, not a guaranteed false-flag rate on the test blocks.
- Reported per round: flag rate on the left-out level, flag rate on familiar test blocks, AUROC (familiar test vs left-out).
- Control: the left-out level restricted to the same time position and mask as the familiar test block (last 20% of the hold), because left-out holds otherwise include the settling period at the start of the hold. No retuning.
- Deviation from the first plan: with the stable-hold mask only 250 of 475 windows of file 00 pass, so holds are defined as runs of at least 20 consecutive windows whose nearest level is the same (9 holds), then masked inside blocks.

## Results

Counts are windows. Threshold and flag rates from `python src/dresden_novelty.py <data_dir> --plot docs/dresden-novelty.png`.

| Left out (C) | fit | cal | test | left-out (all) | left-out (control) | flagged, left-out all | flagged, left-out control | flagged, familiar test | AUROC all | AUROC control |
|---|---|---|---|---|---|---|---|---|---|---|
| -13.5 | 125 | 51 | 26 | 41 | 6 | 1.00 | 1.00 | 0.08 | 1.00 | 1.00 |
| -2.5 | 137 | 53 | 29 | 24 | 3 | 0.62 | 0.67 | 0.00 | 0.99 | 0.99 |
| 8.5 | 132 | 48 | 30 | 33 | 2 | 0.58 | 0.50 | 0.10 | 0.86 | 0.90 |
| 18.5 | 133 | 53 | 28 | 31 | 4 | 0.84 | 1.00 | 0.00 | 0.99 | 1.00 |
| 28.5 | 136 | 52 | 29 | 27 | 3 | 0.63 | 1.00 | 0.07 | 0.95 | 1.00 |
| 39 | 123 | 48 | 26 | 48 | 6 | 0.88 | 1.00 | 0.08 | 0.97 | 1.00 |
| 48.5 | 126 | 49 | 24 | 46 | 8 | 0.98 | 1.00 | 0.08 | 0.99 | 1.00 |

![results](dresden-novelty.png)

In every round the left-out level was flagged more often than the familiar test blocks, and the control did not remove that.

## Limits

- One recording and one setup. About one hold per level (two for the repeated levels), so no confidence intervals.
- Windows inside a hold are autocorrelated, so the effective sample size is much smaller than the window counts. The control has only 2 to 8 windows per level, so its per-level rates are anecdotal.
- A left-out level also differs in temperature from every fitted level, which is the intended effect. A sensor-specific offset at that level cannot be separated from it here.
- Not run: per-sensor results, a test on other recordings (different distances and levels), other cluster counts or scores.
- Not a validated detector, not fault detection, and no claim about Micro-Epsilon sensors.
