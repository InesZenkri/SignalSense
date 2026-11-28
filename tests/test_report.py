import json, os, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
try:
    import report
except ImportError as e:          # dashboard dependencies are optional for the rest of the repository
    report = None

NOW = 1_800_000_000.0


def ev(i, label, start, dur, **kw):
    d = {"id": i, "label": label, "category": "Fehlermuster", "reason": "r", "start_ts": start,
         "duration_s": dur, "prefilled": True}
    d.update(kw)
    return d


def facts():
    events = [ev(1, "Vibration", NOW - 3000, 60), ev(2, "Vibration", NOW - 1000, 120),
              ev(3, "Offset", NOW - 500, 30), ev(4, "Vibration", NOW - 100, 10)]
    secs = [(s, "Normal", 1.0) for s in range(int(NOW - 3600), int(NOW))]
    return report.build_facts(NOW, 1, events, [], secs, ("M", "S"), 150.0, 5.0, "µm", None)


@unittest.skipIf(report is None, "reportlab not installed")
class ReportTest(unittest.TestCase):
    def setUp(self):
        report._cache.clear()
        report._last_call = 0.0

    def test_ranking_counts_and_missing_fields(self):
        f = facts()
        self.assertEqual([t["label"] for t in f["top"]], ["Vibration", "Offset"])
        self.assertEqual(f["top"][0]["count"], 3)
        self.assertEqual(f["top"][0]["total_s"], 190.0)
        self.assertIsNone(f["top"][0]["deviation"])      # prefilled history has no signal
        self.assertEqual(f["gaps"], [])

    def test_overlapping_section_is_clipped_to_period(self):
        events = [ev(1, "Offset", NOW - 4000, 700)]   # ends 3300 s before NOW, period starts 3600 s before
        f = report.build_facts(NOW, 1, events, [], [(s, "Normal", 1.0) for s in range(int(NOW - 3600), int(NOW))],
                               ("M", "S"), 150.0, 5.0, "µm", None)
        self.assertEqual(f["top"][0]["total_s"], 300.0)
        self.assertEqual(f["clipped"], 1)

    def test_coverage_counts_live_and_simulated(self):
        log = [{"ts": NOW - 100 + i, "value": 150.0} for i in range(100)]
        secs = [(s, "Normal", 1.0) for s in range(int(NOW - 1800), int(NOW))]
        f = report.build_facts(NOW, 1, [], log, secs, ("M", "S"), 150.0, 5.0, "µm", None)
        c = f["coverage"]
        self.assertEqual((c["total_s"], c["recorded_s"], c["missing_s"]), (3600, 1800, 1800))
        self.assertEqual(c["live_s"], 100)
        self.assertEqual(c["simulated_s"], 1700)

    def test_deviation_beyond_tolerance_from_live_signal(self):
        ts0 = NOW - 60
        log = [{"ts": ts0 + i * 0.05, "value": 150.0 + (9.0 if 200 <= i < 300 else 0.0)} for i in range(600)]
        e = ev(1, "Offset", ts0 + 10, 5, prefilled=False, max_ptp=1.0, avg_dist=159.0)
        f = report.build_facts(NOW, 1, [e], log, [(s, "Normal", 1.0) for s in range(int(NOW - 3600), int(NOW))],
                               ("M", "S"), 150.0, 5.0, "µm", None)
        d = f["top"][0]["deviation"]
        self.assertEqual((d["max_dev"], d["over_tol"]), (9.0, 4.0))

    def test_gap_detection(self):
        secs = [(s, "Normal", 1.0) for s in list(range(0, 100)) + list(range(300, 400))]
        self.assertEqual(report.find_gaps(secs, 0, 399), [(100, 300)])

    def test_pdf_is_created_without_key(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GROQ_API_KEY", None)
            f = facts()
            narr, note = report.narrative(f)
        self.assertIsNone(narr)
        self.assertIn("GROQ_API_KEY", note)
        pdf = report.render_pdf(f, narr, note)
        self.assertTrue(pdf.startswith(b"%PDF"))

    def _answer(self, payload):
        class R:
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def read(s): return json.dumps({"choices": [{"message": {"content": json.dumps(payload)}}]}).encode()
        return R()

    def test_text_with_unknown_numbers_is_dropped(self):
        f = facts()
        payload = {"zusammenfassung": "3 Ereignisse im Zeitraum.",
                   "muster": [{"rank": 1, "begruendung": "Kam 999 mal vor.", "unbekannt": "Ursache.",
                               "pruefschritt": "Sensor prüfen."}]}
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "test-placeholder"}), \
             mock.patch("urllib.request.urlopen", return_value=self._answer(payload)) as m:
            narr, note = report.narrative(f)
        self.assertEqual(narr["zusammenfassung"], "3 Ereignisse im Zeitraum.")
        self.assertNotIn("begruendung", narr["muster"][1])
        self.assertEqual(narr["muster"][1]["pruefschritt"], "Sensor prüfen.")
        self.assertIn("verworfen", note)
        req = m.call_args[0][0]
        self.assertEqual(req.get_header("Authorization"), "Bearer test-placeholder")

    def test_equipment_words_and_timing_claims_in_summary_are_dropped(self):
        f = facts()
        payload = {"zusammenfassung": "Beide Muster traten in der zweiten Hälfte auf.",
                   "muster": [{"rank": 1, "begruendung": "Häufig.", "unbekannt": "Ursache unbekannt.",
                               "pruefschritt": "Kühl- und Heizschleifen prüfen."}]}
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "test-placeholder"}), \
             mock.patch("urllib.request.urlopen", return_value=self._answer(payload)):
            narr, note = report.narrative(f)
        self.assertIsNone(narr["zusammenfassung"])
        self.assertNotIn("pruefschritt", narr["muster"][1])
        self.assertEqual(narr["muster"][1]["begruendung"], "Häufig.")

    def test_second_call_uses_cache(self):
        f = facts()
        payload = {"zusammenfassung": "Kurz.", "muster": []}
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "test-placeholder"}), \
             mock.patch("urllib.request.urlopen", return_value=self._answer(payload)) as m:
            report.narrative(f)
            report.narrative(f)
        self.assertEqual(m.call_count, 1)

    def test_non_breaking_hyphen_does_not_break_the_pdf_text(self):
        f = facts()
        narr = {"zusammenfassung": "Unknown\u2011Muster.", "muster": {}}
        pdf = report.render_pdf(f, narr, "")
        self.assertTrue(pdf.startswith(b"%PDF"))

    def test_free_limit_exhausted_gives_no_text_and_no_fallback(self):
        import urllib.error
        err = urllib.error.HTTPError("u", 429, "Too Many", {}, None)
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "test-placeholder"}), \
             mock.patch("urllib.request.urlopen", side_effect=err) as m:
            narr, note = report.narrative(facts())
        self.assertIsNone(narr)
        self.assertIn("erschöpft", note)
        self.assertEqual(m.call_count, 1)

    def test_failure_does_not_leak_key(self):
        f = facts()
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "secret-xyz"}), \
             mock.patch("urllib.request.urlopen", side_effect=OSError("secret-xyz boom")):
            narr, note = report.narrative(f)
        self.assertIsNone(narr)
        self.assertNotIn("secret-xyz", note)


if __name__ == "__main__":
    unittest.main()
