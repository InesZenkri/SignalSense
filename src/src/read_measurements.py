"""Poll an MSC7401 (via IF7001 USB/RS485) and write a CSV. Read-only.

    python src/read_measurements.py PORT --address ADDRESS [--seconds 10] [--out measurements.csv]

PORT is e.g. COM5 on Windows (see Device Manager). ADDRESS is the controller address set in
sensorTOOL (1..126); there is no default because the right value depends on the controller setup.
"""
import argparse, csv, time
import serial  # pyserial
from msc7401 import BAUD, FrameError, read_measurement


def positive_seconds(text):
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return value


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("port")
    ap.add_argument("--address", type=int, required=True, choices=range(1, 127), metavar="1..126")
    ap.add_argument("--seconds", type=positive_seconds, default=10)
    ap.add_argument("--out", default="measurements.csv")
    a = ap.parse_args(argv)

    ok = bad = 0
    t0 = time.time()
    with serial.Serial(a.port, BAUD, bytesize=8, parity=serial.PARITY_EVEN, stopbits=1, timeout=0.2) as port, \
            open(a.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t_s", "unscaled_V", "scaled"])
        while time.time() - t0 < a.seconds:
            try:
                u, s = read_measurement(port, a.address)
            except FrameError as e:
                bad += 1
                if bad <= 5:
                    print("bad reply:", e)
                time.sleep(0.05)
                continue
            w.writerow([round(time.time() - t0, 4), u, s])
            if ok < 10:
                print(f"unscaled={u:.4f} V  scaled={s:.4f}")
            ok += 1
            time.sleep(0.01)
    print(f"good replies: {ok}, bad/missing: {bad} -> {a.out}")
    if ok == 0:
        print("No valid reply: check port, address, baud/parity, wiring A/B and power.")


if __name__ == "__main__":
    main()
