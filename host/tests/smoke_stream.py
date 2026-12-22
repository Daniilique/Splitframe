"""End-to-end smoke test: runs the real host with --test-pattern and talks to it like the app does.

    python host/tests/smoke_stream.py [--encoder libx264]

Needs ffmpeg on PATH. Exits non-zero (with a reason) if anything is missing from the stream.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import struct
import subprocess
import sys
import time

HOST_SCRIPT = os.path.join(os.path.dirname(__file__), "..", "ultradisplay_host.py")
PORT = 8799


def recv_exact(sock: socket.socket, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise EOFError("host closed the connection")
        data += chunk
    return data


def wait_for_port(port: int, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return
        except OSError:
            time.sleep(0.3)
    raise TimeoutError(f"host didn't start listening on port {port}")


def check_discovery() -> dict:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(2)
        s.sendto(b"ULTRADISPLAY?", ("127.0.0.1", PORT + 1))
        data, _ = s.recvfrom(1024)
    reply = json.loads(data)
    assert reply.get("service") == "ultradisplay" and reply.get("port") == PORT, reply
    return reply


def check_stream(seconds: float) -> dict:
    sock = socket.create_connection(("127.0.0.1", PORT), timeout=10)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    hello = {"width": 1280, "height": 800, "dpi": 240, "name": "smoke test", "audio": True,
             "fps": 30, "bitrate": 4_000_000}
    sock.sendall((json.dumps(hello) + "\n").encode())
    sock.sendall(struct.pack(">BI", 7, 12345))  # ping
    sock.sendall(struct.pack(">BHH", 1, 32768, 32768) + struct.pack(">BH2x", 6, ord("x")))  # move + char

    counts: dict[int, int] = {}
    stamped_frames = 0
    pending_stamp = False
    audio_bytes = 0
    pong = None
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        ptype, _flags, length = struct.unpack(">BBI", recv_exact(sock, 6))
        payload = recv_exact(sock, length)
        counts[ptype] = counts.get(ptype, 0) + 1
        if ptype == 5:
            pending_stamp = True
        elif ptype == 2:
            stamped_frames += pending_stamp
            pending_stamp = False
        elif ptype == 4:
            audio_bytes += length
        elif ptype == 6:
            pong = struct.unpack(">IQ", payload)
        elif ptype == 3:
            fmt = json.loads(payload)
            assert fmt["rate"] > 0 and fmt["channels"] in (1, 2), fmt
    sock.close()

    frames = counts.get(2, 0)
    problems = []
    if counts.get(1, 0) < 1:
        problems.append("no SPS/PPS config packet")
    if frames < seconds * 30 * 0.5:
        problems.append(f"only {frames} video frames in {seconds:.0f}s at 30 fps")
    if stamped_frames != frames:
        problems.append(f"{frames - stamped_frames} frames had no timestamp packet")
    if pong is None or pong[0] != 12345:
        problems.append(f"no pong echoing the ping (got {pong})")
    if counts.get(3, 0) < 1 or audio_bytes < 48000 * 8 * (seconds - 1) * 0.5:
        problems.append(f"audio missing or short ({audio_bytes} bytes)")
    return {"counts": counts, "frames": frames, "audio_bytes": audio_bytes, "problems": problems}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--encoder", default="libx264")
    ap.add_argument("--seconds", type=float, default=4)
    args = ap.parse_args()

    cmd = [sys.executable, HOST_SCRIPT, "--test-pattern", "--port", str(PORT), "--no-adb",
           "--encoder", args.encoder, "-v"]
    print("starting:", " ".join(cmd), flush=True)
    host = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        wait_for_port(PORT, 30)
        print("discovery:", check_discovery(), flush=True)
        result = check_stream(args.seconds)
        print("stream:", {k: v for k, v in result.items() if k != "problems"}, flush=True)
    finally:
        host.terminate()
        try:
            out, _ = host.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            host.kill()
            out, _ = host.communicate()
        print("---- host output ----\n" + out.strip())

    if result["problems"]:
        print("FAILED:\n  " + "\n  ".join(result["problems"]))
        return 1
    if "input: char 'x'" not in out:
        print("FAILED: the host didn't log the test keystroke")
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
