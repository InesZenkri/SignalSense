import json, os, sys, tempfile, unittest, hashlib
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import dresden_timeline as tl
import dresden_clustering as dc


def write_csv(path, levels, hold=1500, drop_rows=0, seed=0):
    """Synthetic recording in the Dresden format (tab, decimal comma, 1 Hz)."""
    rng = np.random.default_rng(seed)
    temp = np.concatenate([np.full(hold, float(l)) for l in levels]) + rng.normal(0, 0.05, hold * len(levels))
    base = np.array([17, 17, 21, 21, 25, 25], float)
    dist = base[None] - 2e-3 * (temp[:, None] - temp[0]) + rng.normal(0, 2e-4, (len(temp), 6))
    t = pd.date_range("2022-04-04 10:00:00", periods=len(temp), freq="s")
    df = pd.DataFrame({"Date": t.strftime("%d.%m.%Y %H:%M:%S.0000"), "PT100": temp})
    for i in range(6):
        df[f"LTS{i + 1}"] = dist[:, i]
    keep = np.ones(len(df), bool)
    keep[2000:2000 + drop_rows] = False
    df[keep].to_csv(path, sep="\t", decimal=",", index=False)


class TimelineTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        lv = dc.LEVELS_C["00"]
        write_csv(os.path.join(self.d, dc.FILENAMES["00"]), lv)
        write_csv(os.path.join(self.d, dc.FILENAMES["02"]), dc.LEVELS_C["02"], drop_rows=30, seed=1)

    def test_windows_group_by_timestamp_not_row_count(self):
        df, ch = tl.read_recording(os.path.join(self.d, dc.FILENAMES["02"]))
        w = tl.windows(df, ch, dc.LEVELS_C["02"])
        self.assertEqual(len(df), 1500 * 7 - 30)
        self.assertEqual(len(w), int(df.sec.iloc[-1] // 300) + 1)
        self.assertEqual(w.n_samples.sum(), len(df))
        self.assertEqual(int(w.w.diff().dropna().max()), 1)

    def test_incomplete_window_not_clustered(self):
        df, ch = tl.read_recording(os.path.join(self.d, dc.FILENAMES["02"]))
        df = df[(df.sec < 1800 + 100) | (df.sec >= 1800 + 200)]   # remove 100 s inside one window
        w = tl.windows(df, ch, dc.LEVELS_C["02"])
        self.assertFalse(w.loc[w.w == 6, "stable"].item())
        self.assertLess(w.loc[w.w == 6, "n_samples"].item(), tl.MIN_SAMPLES)

    def test_long_gap_keeps_empty_windows(self):
        df, ch = tl.read_recording(os.path.join(self.d, dc.FILENAMES["02"]))
        df = df[(df.sec < 3000) | (df.sec >= 4200)]      # 1200 s gap = 4 windows
        w = tl.windows(df, ch, dc.LEVELS_C["02"])
        self.assertEqual(list(w.w), list(range(int(w.w.min()), int(w.w.max()) + 1)))
        empty = w[w.n_samples == 0]
        self.assertEqual(len(empty), 4)
        self.assertFalse(empty.stable.any())

    def test_build_output(self):
        data = tl.build(self.d, test="02")
        m, w = data["meta"], data["windows"]
        for key in ("train_sha256", "shown_sha256", "source", "license", "sensors", "model", "cluster_note", "attribution", "license_url"):
            self.assertIn(key, m)
        path = os.path.join(self.d, dc.FILENAMES["02"])
        with open(path, "rb") as f:
            self.assertEqual(m["shown_sha256"], hashlib.sha256(f.read()).hexdigest())
        self.assertIn("Bartels", m["attribution"])
        self.assertFalse(m["in_sample"])
        for r in w:
            self.assertEqual(len(r["um"]), 6)
            self.assertEqual(len(r["mm"]), 6)
            if r["stable"]:
                self.assertIn(r["cluster"], range(1, 8))
            else:
                self.assertIsNone(r["cluster"])
        self.assertTrue(any(r["stable"] for r in w))

    def test_write_html_is_self_contained(self):
        out = os.path.join(self.d, "out")
        tl.write(self.d, out)
        with open(os.path.join(out, "timeline.html")) as f:
            html = f.read()
        self.assertNotIn("__TIMELINE_DATA__", html)
        self.assertNotIn("http://cdn", html)
        with open(os.path.join(out, "timeline.json")) as f:
            self.assertEqual(json.load(f)["meta"]["shown_file"], dc.FILENAMES["02"])

    def test_channel_names_taken_by_position(self):
        path = os.path.join(self.d, dc.FILENAMES["03"])
        write_csv(path, dc.LEVELS_C["03"], seed=2)
        with open(path) as f:
            txt = f.read().replace("LTS", "LDS")
        with open(path, "w") as f:
            f.write(txt)
        data = tl.build(self.d, test="03")
        self.assertEqual(data["meta"]["channels"][0], "LDS1")
        self.assertTrue(any(r["stable"] for r in data["windows"]))

    def test_unexpected_columns_are_refused(self):
        src = os.path.join(self.d, dc.FILENAMES["02"])
        with open(src) as f:
            lines = f.read().split("\n")
        header = lines[0].split("\t")
        cases = {
            "reordered": [header[0], header[1]] + header[3:4] + header[2:3] + header[4:],
            "renamed": header[:7] + ["XYZ6"],
            "mixed": header[:7] + ["LDS6"],
            "missing": header[:7],
        }
        for name, h in cases.items():
            bad = os.path.join(self.d, f"bad_{name}.csv")
            with open(bad, "w") as f:
                f.write("\t".join(h) + "\n" + "\n".join(lines[1:50]))
            with self.assertRaises(ValueError, msg=name):
                tl.read_recording(bad)

    def test_page_offers_both_views(self):
        out = os.path.join(self.d, "out_views")
        tl.write(self.d, out)
        with open(os.path.join(out, "timeline.html")) as f:
            html = f.read()
        self.assertIn('<option value="tech">Technician</option>', html)
        self.assertIn('<option value="mgr">Area manager</option>', html)

    def test_in_sample_flag(self):
        self.assertTrue(tl.build(self.d, test="00")["meta"]["in_sample"])

    def test_model_id_is_stable_and_tied_to_the_model(self):
        a = tl.build(self.d, test="02")["meta"]["model_id"]
        b = tl.build(self.d, test="02")["meta"]["model_id"]
        self.assertEqual(a, b)
        self.assertEqual(len(a), 16)
        write_csv(os.path.join(self.d, dc.FILENAMES["00"]), dc.LEVELS_C["00"], seed=5)   # different training data
        self.assertNotEqual(a, tl.build(self.d, test="02")["meta"]["model_id"])


if __name__ == "__main__":
    unittest.main()
