import collections, os, sys, unittest
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import detector
from mock_medaqlib import MockSensorInstance

RATE, TARGET, TOL = 1000, 150.0, 5.0


def run(kind, seconds):
    """Feed the simulator with one fault through the detector; count labels."""
    np.random.seed(0)
    s = MockSensorInstance("test")
    s.rng = np.random.default_rng(1)
    s.OpenSensor()
    hist = collections.deque(maxlen=20 * RATE)
    hist.extend(s.TransferData(3 * RATE))
    if kind:
        s.inject_fault(kind)
    labels, prev = collections.Counter(), None
    for _ in range(int(seconds * 4)):
        hist.extend(s.TransferData(RATE // 4))
        r = detector.classify(np.asarray(hist), RATE, TARGET, TOL, prev_label=prev)
        prev = r["label"]
        labels[r["label"]] += 1
    return labels


class DetectorTest(unittest.TestCase):
    def assertMostly(self, labels, label, share=0.8):
        self.assertGreaterEqual(labels[label] / sum(labels.values()), share, labels)

    def test_normal(self):
        self.assertMostly(run(None, 30), "Normal", 1.0)

    def test_vibration(self):
        self.assertMostly(run("vibration", 10), "Vibration")

    def test_spike(self):
        self.assertGreaterEqual(run("spike", 3)["Spike"], 2)

    def test_offset(self):
        self.assertMostly(run("offset", 30), "Offset", 0.95)

    def test_drift(self):
        # the first seconds of a drift are still inside the normal band
        self.assertMostly(run("drift", 40), "Thermal Drift")

    def test_noise(self):
        self.assertMostly(run("noise", 10), "Excessive Noise")

    def test_coating(self):
        self.assertMostly(run("coating", 10), "Coating Defect", 0.95)

    def test_unknown(self):
        self.assertMostly(run("unknown", 10), "Unknown")

    def test_unknown_timer_turns_into_disturbance(self):
        t = detector.UnknownTimer(limit_s=5)
        unk = {"category": detector.UNKNOWN, "label": "Unknown", "reason": "x"}
        self.assertEqual(t.apply(unk, 0)["category"], detector.UNKNOWN)
        self.assertEqual(t.apply(unk, 4.9)["category"], detector.UNKNOWN)
        self.assertEqual(t.apply(unk, 5.0)["category"], detector.DISTURBANCE)
        t.apply({"category": detector.NORMAL, "label": "Normal", "reason": ""}, 7.0)
        self.assertEqual(t.apply(unk, 7.25)["category"], detector.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
