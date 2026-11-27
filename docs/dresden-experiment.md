# Dresden temperature recordings: held-out clustering check

Exploratory experiment. It asks whether clusters fitted on one recording follow the documented
temperature conditions of another recording. It does not test fault detection, and the sensors
are not Micro-Epsilon sensors.

## Data

- TU Dresden, laser triangulation sensors under temperature change. Zenodo record 7178305, https://zenodo.org/records/7178305 (CC BY 4.0). Documentation: https://zenodo.org/records/11657891/files/Documentation.pdf
- Baumer OM20 laser triangulation sensors (4 to 20 mA, 10 mm range), six channels LTS1 to LTS6, 1 Hz, with a PT100 temperature channel.
- Documented protocol: nine temperature holds of four hours between -10 and +50 C. These contain seven distinct temperatures, two of them visited twice.
- Files used: `00RawData_LTS_1m.csv` (whole system heated), `01...SwitchedDistances`, `02...SwitchedDistances2`, `03...OnlySensor`.
- The CSV files are not in this repository. Scripted downloads from some networks were refused (HTTP 403), so download them in a browser from the record page and put them in one folder. Format: tab separated, decimal comma.

## Design (fixed before the test results were looked at)

- Windows of 5 minutes, only inside temperature holds (window mean within 1.5 C of a level, range below 1.5 C). Ramps are excluded.
- Feature: window mean of a sensor minus the median of the first 30 minutes of the same file, in micrometre.
- Train on file 00 only. KMeans with k = 7, `random_state=0`, standardised with training statistics. Each cluster is named after the most common documented level among its training windows.
- Test files 02, 01 and 03 are only assigned to the nearest frozen centroid. Nothing is refitted.
- Every sensor is reported, no sensor is selected. Also reported: all six sensors together and the share of the most common level as a baseline.
- Two channel mappings: the same channel index, and "distance matched", which uses the test channel with the same nominal distance from the documentation table. Distance matching swaps the physical sensor, so the two mappings are different tests.
- Temperature levels differ between files: file 00 holds at about -13.5, -2.5, 8.5, 18.5, 28.5, 39 and 48.5 C, files 01 to 03 at about -10, 0, 10, 20, 30, 40 and 50 C. The levels in the code were read from the recordings.

## Results (all rows: `dresden-heldout-results.md`)

Share of test windows given the documented level, 7 levels, majority baseline about 0.24:

| Test file | Mapping | Single sensors, exact level (min / median / max) | All six sensors, exact | All six, within one level |
|---|---|---|---|---|
| 02 | same channel | 0.00 / 0.17 / 0.34 | 0.35 | 0.76 |
| 02 | distance matched | 0.10 / 0.21 / 0.55 | 0.35 | 1.00 |
| 01 | same channel | 0.12 / 0.18 / 0.46 | 0.28 | 0.86 |
| 01 | distance matched | 0.00 / 0.19 / 0.46 | 0.24 | 0.89 |
| 03 | same channel | 0.00 / 0.16 / 0.45 | 0.21 | 1.00 |
| 03 | distance matched | 0.10 / 0.14 / 0.49 | 0.35 | 1.00 |

The results file has every sensor, the within-one-level share and the adjusted Rand index for every row.

## What this shows and does not show

- Frozen clusters often fall in the right order along the temperature steps, but the exact documented level is mostly not recovered. Several single sensors are at or below the baseline.
- Sensors differ a lot. The best single sensor in a table row is not a recommendation: picking it would use the test outcome.
- The cause of the wrong level is not established. Level temperatures differ between file 00 and the test files, and physical sensors, distances and offsets differ, so these effects are mixed. No claim that recalibration would fix it.
- One lab, one set of sensors reused across files, one training recording. This does not show generalisation to new sensor units or to other sensors.
- The recordings contain no faults. Test file 03 heats only the sensors, which is a different operating regime, not a fault.

## Data checksums (SHA-256 of the files used in the reported results)

- `00RawData_LTS_1m.csv`: `2b9dcd6ff09c6d7c4046f1ad167a6fb30929d10dcb20059d96eeb2a1b1aff2bc`
- `01RawData_LTS_1m_SwitchedDistances.csv`: `15f7f8dd6288de4c25f7e3a510d385ce598ec80ce95bc18026a797fa726bc8d7`
- `02RawData_LTS_1m_SwitchedDistances2.csv`: `5db2c6d65b2b6cb120689ee32e906281dcd908188c4ebfa7af81934e9ba02e76`
- `03RawData_LTS_1m_OnlySensor.csv`: `cf4d2c6de732d25e0cbcacf823118e2c41eee8689dbcfaba42688a8b0244732d`

## Run

```
python -m pip install -r requirements.txt
python src/dresden_clustering.py PATH_TO_CSV_FOLDER --out results/dresden_heldout.csv  # local output, not committed
python -m unittest discover -s tests -v
```

Tests use synthetic data, not the Dresden files.
