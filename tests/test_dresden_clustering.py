import os, sys, tempfile, unittest
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import dresden_clustering as dc


def synthetic(levels, seed, slope=-2.0, hold=1800, ramp=600):
    """Distance (mm) falls linearly with temperature, small noise. Holds and short ramps."""
    rng = np.random.default_rng(seed)
    temp = []
    for i, lv in enumerate(levels):
        if i:
            temp.append(np.linspace(levels[i - 1], lv, ramp))
        temp.append(np.full(hold, float(lv)))
    temp = np.concatenate(temp) + rng.normal(0, 0.05, sum(len(t) for t in temp))
    base = np.array([17, 17, 21, 21, 25, 25], float)
    dist = base[None] + slope * 1e-3 * (temp[:, None] - temp[0]) + rng.normal(0, 2e-4, (len(temp), 6))
    return temp, dist


class Tests(unittest.TestCase):
    def test_distance_matching_follows_documented_table(self):
        self.assertEqual(dc.distance_matched_channels("00", "01"), [2, 3, 4, 5, 0, 1])
        self.assertEqual(dc.distance_matched_channels("00", "02"), [4, 5, 0, 1, 2, 3])
        self.assertEqual(dc.distance_matched_channels("00", "00"), [0, 1, 2, 3, 4, 5])

    def test_hold_windows_skip_ramps(self):
        levels = [-10, 0, 10]
        temp, dist = synthetic(levels, 1)
        x, y = dc.hold_windows(temp, dist, levels)
        self.assertGreater(len(y), 6)
        self.assertEqual(set(y), {0, 1, 2})
        self.assertEqual(len(x), len(y))

    def test_reference_is_start_of_same_file(self):
        levels = [-10, 0, 10]
        temp, dist = synthetic(levels, 2)
        x, _ = dc.hold_windows(temp, dist + 5.0, levels)   # constant offset must not matter
        x0, _ = dc.hold_windows(temp, dist, levels)
        np.testing.assert_allclose(x, x0, atol=1e-6)

    def test_frozen_model_scores_held_out_synthetic_run(self):
        levels = [-10, 0, 10, 20, 30, 40, 50]
        t1, d1 = synthetic(levels, 3)
        t2, d2 = synthetic(levels, 4)
        xtr, ytr = dc.hold_windows(t1, d1, levels)
        xte, yte = dc.hold_windows(t2, d2, levels)
        res = dc.evaluate(dc.fit_frozen(xtr, ytr), xte, yte)
        self.assertGreater(res["exact_level"], 0.9)
        self.assertLess(res["majority_baseline"], 0.3)

    def test_fit_does_not_see_test_data(self):
        levels = [-10, 0, 10, 20, 30, 40, 50]
        t1, d1 = synthetic(levels, 5)
        xtr, ytr = dc.hold_windows(t1, d1, levels)
        m = dc.fit_frozen(xtr, ytr)
        before = m["km"].cluster_centers_.copy()
        dc.evaluate(m, xtr + 100.0, ytr)
        np.testing.assert_array_equal(before, m["km"].cluster_centers_)

    def test_loader_rejects_wrong_column_count(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.csv")
            with open(p, "w") as f:
                f.write("Date\tPT100\tLTS1\n1\t1,0\t2,0\n")
            with self.assertRaises(ValueError):
                dc.load_recording(p)

    def test_loader_reads_decimal_comma_format(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.csv")
            head = "Date\tPT100\t" + "\t".join(f"LTS{i}" for i in range(1, 7))
            row = "21.03.2022 15:08:28.0000\t9,12\t" + "\t".join(["17,5"] * 6)
            with open(p, "w") as f:
                f.write(head + "\n" + row + "\n")
            t, x = dc.load_recording(p)
            self.assertAlmostEqual(t[0], 9.12); self.assertEqual(x.shape, (1, 6))


if __name__ == "__main__":
    unittest.main()
