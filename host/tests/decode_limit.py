"""Automatic frame rate: the PC streams no faster than the tablet can decode.

Starts the host with a 60 fps test pattern and connects like an app with the frame rate on auto, which
remembers decoding 30 fps at this size ("max_fps"): the stream must start at 30 fps. Then it reports
that its decoder only managed 25 fps (client message 9): the PC must switch to 20 fps, without a gap.

    python tests/decode_limit.py
"""

from __future__ import annotations

import argparse
import os
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_stream


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--host-script", default=smoke_stream.HOST_SCRIPT)
    ap.add_argument("--encoder", default="libx264")
    args = ap.parse_args()

    port = smoke_stream.PORT = 8799
    cmd = [args.python, args.host_script, "--test-pattern", "--port", str(port), "--no-adb", "--no-audio",
           "--encoder", args.encoder, "--fps", "60", "--bitrate", "4M"]
    env = dict(os.environ, LOCALAPPDATA=tempfile.mkdtemp(prefix="splitframe-data-"))
    host = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    frames = []  # arrival times
    gaps = []
    try:
        smoke_stream.wait_for_port(port, 30)
        sock, reply, _ = smoke_stream.connect(None, None, bitrate=0, fps=0, refresh=60, max_fps=30)
        assert reply.get("status") == "paired", reply
        if not reply.get("decode_reports"):
            print("FAILED: the host doesn't take decode reports")
            return 1
        start = time.monotonic()
        reported = False
        while time.monotonic() - start < 10:
            ptype, _flags, length = struct.unpack(">BBI", smoke_stream.recv_exact(sock, 6))
            smoke_stream.recv_exact(sock, length)
            if ptype == 2:
                now = time.monotonic() - start
                if frames and now > 1:
                    gaps.append((now, now - frames[-1]))
                frames.append(now)
            if not reported and time.monotonic() - start > 3:
                sock.sendall(struct.pack(">BH2x", 9, 25))  # "my decoder managed 25 fps"
                reported = True
        sock.close()
    finally:
        host.terminate()
        try:
            out, _ = host.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            host.kill()
            out, _ = host.communicate()

    def fps(a, b):
        return sum(1 for t in frames if a <= t < b) / (b - a)

    before, after = fps(1, 3), fps(6, 10)
    worst = max((g for t, g in gaps if 3 <= t < 6), default=0)
    for line in out.splitlines():
        if "fps" in line.lower() and ("Frame rate" in line or "decodes" in line or "Stream:" in line):
            print("host:", line.strip())
    print(f"before the report: {before:.1f} fps; after: {after:.1f} fps; longest gap while switching: "
          f"{worst * 1000:.0f} ms")
    ok = True
    if not 27 <= before <= 33:
        print("FAILED: expected about 30 fps at first (the remembered limit)")
        ok = False
    if not 18 <= after <= 22:
        print("FAILED: expected about 20 fps after the report")
        ok = False
    if worst > 0.25:
        print("FAILED: the picture paused while switching")
        ok = False
    print("OK" if ok else "")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
