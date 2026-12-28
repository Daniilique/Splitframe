"""Draws with the Linux host's virtual pen and checks what libinput, which desktops use, makes of it.

    sudo python3 host/tests/pen_device.py

Needs libinput-tools. Don't run it on a desktop you're using: the pen moves its pointer and draws there.
"""
import os
import re
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from splitframe_linux_pen import FULL, PEN_BARREL, PEN_CONTACT, PEN_ERASER, PEN_IN_RANGE, VirtualPen

NEAR, TOUCH = PEN_IN_RANGE, PEN_IN_RANGE | PEN_CONTACT


def main():
    pen = VirtualPen(2560, 1600)
    try:
        event = "/dev/input/" + pen.event_name()
        subprocess.run(["udevadm", "settle", "--timeout=10"], check=True)
        proc = subprocess.Popen(["libinput", "debug-events", "--device", event],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(1.5)
        for x, y, pressure, tilt, flags in (
                (10000, 10000, 0, 0, NEAR),
                (10100, 10000, 300, 20, TOUCH),  # a very light touch counts too
                (20000, 20000, FULL // 2, 30, TOUCH), (30000, 30000, FULL, 30, TOUCH),
                (30000, 30000, 0, 0, NEAR), (30000, 30000, 0, 0, NEAR | PEN_BARREL), (30000, 30000, 0, 0, NEAR),
                (31000, 30000, 0, 0, NEAR | PEN_ERASER), (32000, 30000, FULL, 0, TOUCH | PEN_ERASER),
                (32000, 30000, 0, 0, 0)):
            pen.update(x, y, pressure, tilt, 0, flags)
            time.sleep(0.03)
        time.sleep(0.5)
        proc.send_signal(signal.SIGINT)
        out = proc.communicate(timeout=10)[0]
    finally:
        pen.close()
    print(out)
    downs = [line for line in out.splitlines() if re.search(r"TABLET_TOOL_TIP.*\bdown\b", line)]
    pressures = [float(p) for p in re.findall(r"pressure:\s*([\d.]+)", out)]
    checks = {
        "seen as a drawing tablet": "DEVICE_ADDED" in out and re.search(r"cap:\S*T", out),
        "two strokes": len(downs) == 2,
        "pen and eraser": "eraser" in out and re.search(r"\bpen\b", out),
        "light, half and full pressure": any(p < 0.05 for p in pressures) and any(0.45 < p < 0.55 for p in pressures)
        and max(pressures, default=0) > 0.98,
        "tilt": re.search(r"tilt:\s*(29|30|31)", out),
        "side button": re.search(r"TABLET_TOOL_BUTTON.*pressed", out),
    }
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        sys.exit("FAILED: " + ", ".join(failed))
    print("OK")


if __name__ == "__main__":
    main()
