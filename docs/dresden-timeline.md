# Dresden timeline viewer

The page itself keeps the dataset out of the main view (title "Sensor timeline", one subtitle line, and an "About this view" section with the source link, CC BY 4.0 attribution, file hashes and model settings). Shows one TU Dresden recording (Zenodo 7178305, CC BY 4.0, Baumer OM20 sensors, not Micro-Epsilon) as distance change and PT100 temperature on one time axis, with the exploratory cluster of each 5 minute window as a coloured band.

Run: `python src/dresden_timeline.py <data_dir> [--test 02] --out-dir results/timeline`, then open `results/timeline/timeline.html`. The CSV files are not in the repository (see `dresden-experiment.md`).

- Clusters: KMeans with k = 7, fitted on recording 00 as in `dresden-experiment.md`, then applied to the shown recording. Cluster numbers are display order by mean training temperature. They are not state labels, and not normal or abnormal. The viewer calls clusters "Pattern 1" to "Pattern 7" and lists the typical temperature and distance change of the windows in each pattern; these are descriptions of the shown data, not names or limits. Grey windows (ramps, temperature spread, fewer than 270 of 300 samples, no data) get no cluster. Grey is "excluded", not "unknown".
- Distance panel: window mean minus the median of the first 30 minutes of the same file, in micrometre. The tooltip also gives the raw window mean in mm. Default channel LTS1, the others are in the selector.
- Windows are grouped by timestamp (`floor(seconds / 300)`). The experiment in `dresden_clustering.py` groups by row count (`rows // 300`). Recording 02 has 3 gaps of about 31 s (30 rows missing), so after the first gap the window boundaries here differ slightly from that experiment, and this view is not a replay of its tables. Recording 00 is regular, so the two agree there. A gap longer than a window shows as empty windows.
- The page shows the SHA-256 of the shown file (full hashes of both files are in `timeline.json`) and says whether the clusters were fitted on the shown file (in-sample) or on another one.
- Attribution (CC BY 4.0) is shown in the About section and stored in `timeline.json`: Bartels, J.-H. (2022), Institute of Concrete Structures, TU Dresden, https://doi.org/10.5281/zenodo.7178305, with a note that the shown values are computed from the data.

## Views

The View menu switches between two presentations of the same data. Technician (default) is the chart with sensor values and the pattern review panel. Area manager shows only the pattern timeline and, for each pattern, its share of the recording and any saved note, read-only. It is a presentation choice, not a login: nothing is restricted, and the choice is kept in the page address (`#area-manager`).

## Pattern review

Click a window in the chart or the coloured band to inspect it: raw mean distance (mm), change (um) and PT100 temperature of that window are shown together, and all windows of its pattern are shaded. A name and a note can be saved for that pattern; they then appear in the legend, the table and the tooltip.

- A name is a note written by a person. It does not retrain or change the model, and the patterns stay numbered groups. Windows not assigned to a pattern cannot be named.
- Names are saved in the browser's local storage (this browser only), under a key made from the SHA-256 of the shown file, the SHA-256 of the training file and a short model id (`model_id` in `timeline.json`, a hash of the rounded cluster centres and scaling). A different recording, different training file or regenerated model that changes the centres starts with no names, so a name cannot appear on patterns it was not written for.
- Export writes the names to a JSON file with that key; Import accepts only a file with the same key. If browser storage is unavailable the page says so and Export is the way to keep the names.
- Not included: shared storage between people, user accounts, access control, or any use of the names by the model.
