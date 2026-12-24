"""Shared clipboard, end to end: text copied on the PC reaches the tablet, and the other way round.

Starts the host with a text file standing in for the PC's clipboard (--clipboard-file) and connects like
an app that shares the clipboard. "Copies" on the PC by writing the file, and on the tablet by sending
client message 10. Also checks that the tablet's text isn't sent back to it, and that a tablet that
doesn't ask for the clipboard gets none.

    python tests/clipboard_share.py
"""

from __future__ import annotations

import argparse
import os
import select
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke_stream

TYPE_CLIPBOARD = 10


def clipboard_packets(sock, seconds):
    """The clipboard texts the host sends within `seconds`."""
    texts = []
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        # TLS may already hold decrypted bytes, which select() doesn't see.
        if not sock.pending() and not select.select([sock], [], [], max(0.0, end - time.monotonic()))[0]:
            continue
        ptype, _flags, length = struct.unpack(">BBI", smoke_stream.recv_exact(sock, 6))
        payload = smoke_stream.recv_exact(sock, length)
        if ptype == TYPE_CLIPBOARD:
            texts.append(payload.decode("utf-8"))
    return texts


def copy_on_pc(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--host-script", default=smoke_stream.HOST_SCRIPT)
    ap.add_argument("--encoder", default="libx264")
    args = ap.parse_args()

    data = tempfile.mkdtemp(prefix="splitframe-data-")
    clip = os.path.join(data, "clipboard.txt")
    copy_on_pc(clip, "copied before the host started")
    port = smoke_stream.PORT = 8798
    cmd = [args.python, args.host_script, "--test-pattern", "--port", str(port), "--no-adb", "--no-audio",
           "--no-discovery", "--encoder", args.encoder, "--fps", "15", "--bitrate", "1M", "--clipboard-file", clip]
    host = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            env=dict(os.environ, LOCALAPPDATA=data))
    problems = []
    try:
        smoke_stream.wait_for_port(port, 30)
        sock, reply, _ = smoke_stream.connect(None, None, clipboard=True)
        assert reply.get("status") == "paired", reply
        if not reply.get("clipboard"):
            problems.append("the host's answer doesn't offer the clipboard")

        got = clipboard_packets(sock, 1.5)
        if got:
            problems.append(f"sent what was copied before the host started: {got!r}")

        copy_on_pc(clip, "from the PC: ü 🙂\r\nline 2")
        got = clipboard_packets(sock, 1.5)
        if got != ["from the PC: ü 🙂\nline 2"]:
            problems.append(f"PC -> tablet: expected the copied text once, with \\n, got {got!r}")

        text = "from the tablet: 日本\nline 2".encode()
        sock.sendall(struct.pack(">BI", TYPE_CLIPBOARD, len(text)) + text)
        got = clipboard_packets(sock, 1.5)
        with open(clip, encoding="utf-8", newline="") as f:
            on_pc = f.read()
        if on_pc != "from the tablet: 日本\r\nline 2":
            problems.append(f"tablet -> PC: the PC's clipboard has {on_pc!r}")
        if got:
            problems.append(f"sent the tablet's own text back to it: {got!r}")

        # Input still works after a clipboard message: a ping gets its pong.
        sock.sendall(struct.pack(">BI", 7, 1234))
        end, pong = time.monotonic() + 3, False
        while time.monotonic() < end and not pong:
            ptype, _flags, length = struct.unpack(">BBI", smoke_stream.recv_exact(sock, 6))
            payload = smoke_stream.recv_exact(sock, length)
            pong = ptype == 6 and payload[:4] == struct.pack(">I", 1234)
        if not pong:
            problems.append("no pong after the clipboard message: input stopped")
        sock.close()

        # An app with sharing off (or from before 0.10) gets no clipboard.
        time.sleep(0.5)
        sock, reply, _ = smoke_stream.connect(None, None)
        copy_on_pc(clip, "not for this tablet")
        got = clipboard_packets(sock, 1.5)
        if got:
            problems.append(f"sent the clipboard to an app that didn't ask: {got!r}")
        sock.close()
    finally:
        host.terminate()
        try:
            out, _ = host.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            host.kill()
            out, _ = host.communicate()

    for line in out.splitlines():
        if "lipboard" in line or "Traceback" in line or "Error" in line:
            print("host:", line.strip())
    for p in problems:
        print("FAILED:", p)
    print("OK" if not problems else "")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
