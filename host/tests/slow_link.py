"""Lag over a link slower than the stream: it must stay bounded, not grow.

Starts the host with a test pattern, connects like a USB tablet, and reads at a fraction of the
bitrate (as a slow Wi-Fi link would), with a small receive buffer. For each frame it measures how
long ago the host stamped it, relative to the best case while reading at full speed (that also takes
out the clock difference: on some systems each process's monotonic clock starts at its own zero).

Without catching up, frames queue in socket buffers and the lag keeps growing; with it, the host
skips to a newer keyframe and the lag stays around a few hundred milliseconds.

With --auto the tablet leaves the bitrate on "auto": the host then lowers it until the link keeps up,
so by the second half no frames are skipped any more and the lag stays low.

    python tests/slow_link.py [--auto] [--rate 0.6] [--seconds 12] [--max-lag 700]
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

BITRATE = 8_000_000
FPS = 30
MEASURE_S = 2  # read at full speed this long, to learn the stream's real rate


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rate", type=float, default=0.6, help="link speed as a fraction of the stream's real rate")
    ap.add_argument("--seconds", type=float, default=12)
    ap.add_argument("--max-lag", type=float, default=700, help="ms; fail if the lag in the second half exceeds it")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--host-script", default=smoke_stream.HOST_SCRIPT)
    ap.add_argument("--encoder", default="libx264")
    ap.add_argument("--auto", action="store_true", help="automatic quality: expect the host to lower the bitrate")
    args = ap.parse_args()
    if args.auto and args.max_lag == ap.get_default("max_lag"):
        args.max_lag = 300

    port = smoke_stream.PORT = 8798
    cmd = [args.python, args.host_script, "--test-pattern", "--port", str(port), "--no-adb", "--no-audio",
           "--encoder", args.encoder, "--fps", str(FPS), "--bitrate", str(BITRATE), "-v"]
    env = dict(os.environ, LOCALAPPDATA=tempfile.mkdtemp(prefix="splitframe-data-"))
    host = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    lags = []  # (seconds since start, lag ms)
    try:
        smoke_stream.wait_for_port(port, 30)
        # A small receive buffer: a slow link's backlog builds up at the sender, not in the tablet.
        sock, reply, _ = smoke_stream.connect(None, None, receive_buffer=32 * 1024,
                                              bitrate=0 if args.auto else BITRATE)
        assert reply.get("status") == "paired", reply
        budget_rate = float("inf")  # bytes per second the "link" carries; measured first, below
        start = time.monotonic()
        allowed = 0.0
        last = start
        stamp = None
        total = 0
        report = [] if reply.get("lag_reports") else None  # lags since the last report, as the app sends
        last_report = start

        def read(n):
            nonlocal allowed, last
            data = b""
            while len(data) < n:
                now = time.monotonic()
                allowed = min(allowed + (now - last) * budget_rate, 16 * 1024.0)
                last = now
                if allowed < 1:
                    time.sleep(0.002)
                    continue
                chunk = sock.recv(int(min(n - len(data), allowed)))
                if not chunk:
                    raise EOFError
                allowed -= len(chunk)
                data += chunk
            return data

        while time.monotonic() - start < args.seconds:
            if budget_rate == float("inf") and time.monotonic() - start > MEASURE_S:
                stream_rate = total / (time.monotonic() - start)
                budget_rate = stream_rate * args.rate
                print(f"stream {stream_rate * 8 / 1e6:.2f} Mbit/s; link from now on {budget_rate * 8 / 1e6:.2f} Mbit/s")
            ptype, _flags, length = struct.unpack(">BBI", read(6))
            payload = read(length)
            total += 6 + length
            if ptype == 5:
                stamp = struct.unpack(">Q", payload)[0]
            elif ptype == 2 and stamp is not None:
                lag = int(time.monotonic() * 1000) - stamp
                lags.append((time.monotonic() - start, lag))
                stamp = None
                if report is not None:
                    report.append(lag)
                    if time.monotonic() - last_report >= 0.5:
                        average = max(-2**31, min(2**31 - 1, sum(report) // len(report)))
                        sock.sendall(struct.pack(">Bi", 8, average))
                        report.clear()
                        last_report = time.monotonic()
        sock.close()
    finally:
        host.terminate()
        try:
            out, _ = host.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            host.kill()
            out, _ = host.communicate()

    if not lags:
        print("FAILED: no frames\n" + out)
        return 1
    best = min(lag for t, lag in lags if t <= MEASURE_S)
    lags = [(t, lag - best) for t, lag in lags]
    for line in out.splitlines():
        if "skipped" in line or "behind" in line or "video quality" in line or "Stream:" in line:
            print("host:", line.strip())
    late = [lag for t, lag in lags if t > MEASURE_S + (args.seconds - MEASURE_S) / 2]
    for second in range(int(args.seconds)):
        window = [lag for t, lag in lags if second <= t < second + 1]
        if window:
            print(f"{second:2d}s  frames {len(window):3d}  lag {min(window):5d}..{max(window):5d} ms")
    if not late:
        print("FAILED: no frames arrived in the second half")
        return 1
    worst = max(late)
    print(f"link at {args.rate:.0%} of the bitrate: worst lag in the second half {worst} ms")
    if worst > args.max_lag:
        print(f"FAILED: lag kept growing (over {args.max_lag:.0f} ms)")
        return 1
    if args.auto:
        if "lowering: video quality" not in out:
            print("FAILED: the host never lowered the bitrate")
            return 1
        last = [lag for t, lag in lags if t > args.seconds - 3]
        fps = len(last) / 3
        print(f"last 3 s: {fps:.0f} fps")
        if fps < FPS * 0.8:
            print("FAILED: still skipping frames at the end: the bitrate didn't come down far enough")
            return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
