import os, struct, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from msc7401 import FrameError, build_request, checksum, parse_reply, read_measurement

# Reply example from the manual (A4.4.4): 0.88 V unscaled, scaled 0.
MANUAL_REPLY = bytes.fromhex("680b0b68017e08ae47613f000000001c16")


def make_reply(unscaled, scaled, da=0x7E, sa=0x01):
    body = bytes([sa, da, 0x08]) + struct.pack("<ff", unscaled, scaled)
    return bytes([0x68, 0x0B, 0x0B, 0x68]) + body + bytes([checksum(body), 0x16])


class FakePort:
    def __init__(self, reply):
        self.reply, self.written = reply, b""
    def reset_input_buffer(self): pass
    def write(self, data): self.written += data
    def read(self, n): return self.reply[:n]


class Tests(unittest.TestCase):
    def test_request_matches_manual(self):
        self.assertEqual(build_request(0x7E).hex(), "107e014ccb16")

    def test_request_rejects_bad_addresses(self):
        for addr in (0, 127, 1):
            with self.assertRaises(ValueError):
                build_request(addr)

    def test_manual_reply(self):
        u, s = parse_reply(MANUAL_REPLY, 0x7E)
        self.assertAlmostEqual(u, 0.88, places=5)
        self.assertEqual(s, 0.0)

    def test_scaled_value_and_nonzero(self):
        u, s = parse_reply(make_reply(1.5, -2.25), 0x7E)
        self.assertAlmostEqual(u, 1.5); self.assertAlmostEqual(s, -2.25)

    def test_checksum_mismatch(self):
        bad = bytearray(MANUAL_REPLY); bad[15] ^= 0xFF
        with self.assertRaisesRegex(FrameError, "checksum"):
            parse_reply(bytes(bad), 0x7E)

    def test_corrupt_data_byte_detected(self):
        bad = bytearray(MANUAL_REPLY); bad[8] ^= 0x01
        with self.assertRaises(FrameError):
            parse_reply(bytes(bad), 0x7E)

    def test_wrong_controller_address(self):
        with self.assertRaisesRegex(FrameError, "addresses"):
            parse_reply(MANUAL_REPLY, 0x7D)

    def test_wrong_master_address(self):
        with self.assertRaisesRegex(FrameError, "addresses"):
            parse_reply(make_reply(1, 2, sa=0x02), 0x7E)

    def test_partial_and_empty_reads(self):
        for n in (0, 1, 5, 16):
            with self.assertRaisesRegex(FrameError, "bytes"):
                parse_reply(MANUAL_REPLY[:n], 0x7E)

    def test_too_long(self):
        with self.assertRaises(FrameError):
            parse_reply(MANUAL_REPLY + b"\x00", 0x7E)

    def test_bad_header_and_end(self):
        for i in (0, 1, 2, 3, 16):
            bad = bytearray(MANUAL_REPLY); bad[i] ^= 0xFF
            with self.assertRaises(FrameError):
                parse_reply(bytes(bad), 0x7E)

    def test_read_measurement_sends_request_and_parses(self):
        port = FakePort(MANUAL_REPLY)
        u, _ = read_measurement(port, 0x7E)
        self.assertEqual(port.written.hex(), "107e014ccb16")
        self.assertAlmostEqual(u, 0.88, places=5)

    def test_read_measurement_timeout(self):
        with self.assertRaises(FrameError):
            read_measurement(FakePort(b""), 0x7E)


class CliTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

    def test_address_required_and_validated(self):
        import read_measurements as rm
        for argv in (["COM1"], ["COM1", "--address", "0"], ["COM1", "--address", "127"],
                     ["COM1", "--address", "3", "--seconds", "0"], ["COM1", "--address", "3", "--seconds", "-1"]):
            with self.assertRaises(SystemExit):
                rm.main(argv)

    def test_port_closed_on_error(self):
        import types, read_measurements as rm, tempfile
        events = []
        class P(FakePort):
            def __enter__(self): return self
            def __exit__(self, *a): events.append("closed"); return False
            def read(self, n): raise RuntimeError("boom")
        fake = types.SimpleNamespace(Serial=lambda *a, **k: P(b""), PARITY_EVEN="E")
        orig = rm.serial; rm.serial = fake
        try:
            with tempfile.TemporaryDirectory() as d, self.assertRaises(RuntimeError):
                rm.main(["COM1", "--address", "3", "--out", os.path.join(d, "o.csv")])
        finally:
            rm.serial = orig
        self.assertEqual(events, ["closed"])


if __name__ == "__main__":
    unittest.main()
