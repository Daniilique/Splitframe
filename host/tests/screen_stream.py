#!/usr/bin/env python3
"""End-to-end test of real screen capture on a Mac: starts the host, connects like a tablet twice, and checks
that the video has the right size, enough frames and a real picture, and that the virtual monitor goes away.

  sh host/mac/build.sh && python3 host/tests/screen_stream.py

It adds a virtual monitor for a few seconds. Needs ffmpeg, and permission to record the screen.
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

HELPER = os.path.join(os.path.dirname(os.path.abspath(smoke_stream.HOST_SCRIPT)), "mac", "out", "splitframe-mac")
SECONDS = 6


def receive(sock, seconds: int) -> tuple[bytes, list[int], float]:
    """(the H.264 stream, its frames in each second after the first one, the longest gap after 1 s)"""
    video, times = bytearray(), []
    sock.settimeout(40)  # the first picture can take a while
    while not times or time.monotonic() < times[0] + seconds:
        ptype, _flags, length = struct.unpack(">BBI", smoke_stream.recv_exact(sock, 6))
        payload = smoke_stream.recv_exact(sock, length)
        if ptype in (1, 2):
            video += payload
        if ptype == 2:
            times.append(time.monotonic())
    return (bytes(video), [sum(i <= t - times[0] < i + 1 for t in times) for i in range(seconds)],
            max(b - a for a, b in zip(times, times[1:]) if a > times[0] + 1))


def check_picture(ffmpeg: str, video: bytes, width: int, height: int) -> list[str]:
    """Decodes the video and looks at its last picture."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "last.pgm")  # overwritten by each picture; its header has the size
        r = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "h264", "-i", "pipe:0",
                            "-pix_fmt", "gray", "-f", "image2", "-update", "1", path], input=video,
                           capture_output=True, timeout=60, check=False)
        if r.returncode or not os.path.isfile(path):
            return ["the video can't be decoded: " + r.stderr.decode(errors="replace")[-300:]]
        with open(path, "rb") as f:
            _kind, size, _levels, last = f.read().split(b"\n", 3)
    if size.split() != [str(width).encode(), str(height).encode()]:
        return [f"the video is {size.decode()}, not {width} {height}"]
    print(f"  last picture: brightness {min(last)} to {max(last)}, {len(set(last))} levels", flush=True)
    return [] if max(last) - min(last) > 40 else ["the picture is empty (all one brightness)"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--encoder", default="auto")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args()
    port = smoke_stream.PORT = 8797
    host = subprocess.Popen(
        [sys.executable, smoke_stream.HOST_SCRIPT, "--port", str(port), "--no-adb", "--no-discovery", "-v",
         "--encoder", args.encoder, "--ffmpeg", args.ffmpeg],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        env=dict(os.environ, LOCALAPPDATA=tempfile.mkdtemp(prefix="splitframe-data-")))
    problems, secret = [], None
    try:
        smoke_stream.wait_for_port(port, 60)
        # A tablet, then the same one again, held upright, and at 60 fps. Something moves on its screen.
        for width, height, fps in ((2560, 1600, 30), (1200, 1920, 30), (1920, 1200, 60)):
            moving = subprocess.Popen([HELPER, "move", "--seconds", "20"])
            sock, reply, _ = smoke_stream.connect(secret, None, width=width, height=height, fps=fps, audio=False)
            secret = reply.get("secret", secret)
            started = time.monotonic()
            video, seconds, gap = receive(sock, SECONDS)
            sock.close()
            moving.kill()
            moving.wait()
            rate = sum(seconds[1:]) / (SECONDS - 1)  # (the first one is the encoder's start-up)
            print(f"{width}x{height} at {fps}: {rate:.1f} frames a second {seconds}, longest gap {gap * 1000:.0f} ms, "
                  f"{time.monotonic() - started - SECONDS:.1f} s until the first", flush=True)
            if rate < fps * 0.85:
                problems.append(f"{width}x{height}: only {rate:.1f} frames a second instead of {fps}")
            problems += check_picture(args.ffmpeg, video, width, height)
            for _ in range(50):
                left = subprocess.run(["pgrep", "-f", "splitframe-mac stream"], capture_output=True, check=False).stdout
                if not left:
                    break
                time.sleep(0.1)
            else:
                problems.append("the virtual monitor was still there 5 s after the tablet disconnected")
    except (OSError, EOFError, TimeoutError) as e:
        problems.append(f"the stream failed: {e!r}")
    finally:
        host.terminate()
        try:
            out, _ = host.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            host.kill()
            out, _ = host.communicate()
        print("---- host output ----\n" + out.strip())
    print("FAILED:\n  " + "\n  ".join(problems) if problems else "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
