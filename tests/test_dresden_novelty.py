import os, sys, unittest
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import dresden_novelty as dn


def synthetic(levels=5, per=60, shift=0.6, seed=0):
    """Windows of 6 sensors; level i has mean i*shift (standardised units) plus noise."""
    rng = np.random.default_rng(seed)
    x = np.concatenate([rng.normal(i * shift, 0.1, (per, 6)) + i * shift for i in range(levels)])
    lv = np.repeat(np.arange(levels), per)
    return x, lv, np.ones(len(lv), bool)


class NoveltyTest(unittest.TestCase):
    def test_find_holds(self):
        _, lv, _ = synthetic()
        self.assertEqual([h[0] for h in dn.find_holds(lv)], [0, 1, 2, 3, 4])

    def test_split_nonempty_disjoint_with_gap(self):
        _, lv, ok = synthetic()
        for _, idx in dn.find_holds(lv):
            f, c, t = dn.split_hold(idx, ok)
            self.assertTrue(len(f) and len(c) and len(t))
            self.assertLess(f.max() + 1, c.min())
            self.assertLess(c.max() + 1, t.min())

    def test_mask_applied(self):
        _, lv, ok = synthetic()
        ok[::2] = False
        for _, idx in dn.find_holds(lv):
            for block in dn.split_hold(idx, ok):
                self.assertTrue(ok[block].all())

    def test_left_out_level_never_in_fit(self):
        x, lv, ok = synthetic()
        holds = dn.find_holds(lv)
        r = dn.novelty_round(x, holds, ok, 2)
        self.assertEqual(r["n_heldout"], 60)
        total = sum(len(i) for l, i in holds if l != 2)
        self.assertLess(r["n_fit"] + r["n_cal"] + r["n_test"], total)

    def test_shifted_level_flagged_familiar_not(self):
        x, lv, ok = synthetic(levels=5, shift=3.0)
        r = dn.novelty_round(x, dn.find_holds(lv), ok, 4)   # extrapolation, far from the rest
        self.assertGreater(r["detect_all"], 0.9)
        self.assertLess(r["false_flag_test"], 0.3)
        self.assertGreater(r["auroc_all"], 0.9)

    def test_threshold_from_calibration_only(self):
        x, lv, ok = synthetic(shift=3.0)
        holds = dn.find_holds(lv)
        a = dn.novelty_round(x, holds, ok, 4)["threshold"]
        x2 = x.copy(); x2[lv == 4] += 100          # change only the left-out level
        b = dn.novelty_round(x2, holds, ok, 4)["threshold"]
        self.assertAlmostEqual(a, b)

    def test_empty_block_raises(self):
        x, lv, ok = synthetic()
        ok[lv == 1] = False
        with self.assertRaises(ValueError):
            dn.novelty_round(x, dn.find_holds(lv), ok, 0)


if __name__ == "__main__":
    unittest.main()
