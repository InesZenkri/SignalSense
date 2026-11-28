import os, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["USE_MOCK"] = "1"
os.environ.pop("RANDOM_FAULTS", None)
try:
    import main
except ImportError as e:          # dashboard dependencies are optional for the rest of the repository
    main = None
    SKIP = str(e)


@unittest.skipIf(main is None, "dashboard dependencies (fastapi, stumpy) not installed")
class StartupTest(unittest.TestCase):
    def test_random_faults_are_off_at_start(self):
        self.assertFalse(main.auto_random)

    def test_no_fault_is_started_while_random_faults_are_off(self):
        class Sensor:
            started = []

            def active_fault(self):
                return None

            def inject_fault(self, kind, duration):
                self.started.append(kind)

        main.sensor = Sensor()
        main.machine_state = "läuft"
        for now in (0.0, 30.0, 3600.0):          # well past the 12 to 25 s pause
            main.random_fault_step(now)
        self.assertEqual(Sensor.started, [])

    def test_random_faults_start_when_switched_on(self):
        class Sensor:
            started = []

            def active_fault(self):
                return None

            def inject_fault(self, kind, duration):
                self.started.append(kind)

        main.sensor = Sensor()
        main.machine_state = "läuft"
        main.auto_random = True
        try:
            main.next_random_at = None
            main.random_fault_step(0.0)
            main.random_fault_step(3600.0)
        finally:
            main.auto_random = False
            main.next_random_at = None
        self.assertEqual(len(Sensor.started), 1)


if __name__ == "__main__":
    unittest.main()
