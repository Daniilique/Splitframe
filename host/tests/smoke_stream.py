r"""End-to-end smoke test: runs the real host with --test-pattern and talks to it like the app does,
and like a tablet's browser fetching the app does (in the middle of the stream).

    python host/tests/smoke_stream.py [--encoder libx264]
    python host/tests/smoke_stream.py --python "C:\Program Files\Splitframe\python\python.exe" ^
        --host-script "C:\Program Files\Splitframe\splitframe_host.py" --bundled-app   # an installed copy

Needs ffmpeg on PATH (or bundled). Exits non-zero (with a reason) if anything is missing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

HOST_SCRIPT = os.path.join(os.path.dirname(__file__), "..", "splitframe_host.py")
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


def check_discovery(app_code: int | None) -> dict:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(2)
        s.sendto(b"SPLITFRAME?", ("127.0.0.1", PORT + 1))
        data, _ = s.recvfrom(1024)
    reply = json.loads(data)
    assert reply.get("service") == "splitframe" and reply.get("port") == PORT, reply
    if app_code is not None:
        assert reply.get("app") == app_code, f"discovery offers app {reply.get('app')}, expected {app_code}"
    else:
        assert reply.get("app", 0) > 0, f"discovery offers no app version: {reply}"
    return reply


def check_http(apk: bytes | None) -> list[str]:
    """What a tablet's browser does: the page, app.json and the APK itself."""
    problems = []
    base = f"http://127.0.0.1:{PORT}"
    with urllib.request.urlopen(base + "/", timeout=10) as r:
        page = r.read().decode()
        if "Download the app" not in page:
            problems.append("download page has no download link")
    with urllib.request.urlopen(base + "/app.json", timeout=10) as r:
        meta = json.loads(r.read())
    link = page.split('href="/', 1)[1].split('"', 1)[0] if 'href="/' in page else "Splitframe.apk"
    with urllib.request.urlopen(f"{base}/{link}", timeout=30) as r:
        body = r.read()
        if r.headers.get("Content-Type") != "application/vnd.android.package-archive":
            problems.append(f"APK served as {r.headers.get('Content-Type')}")
    if apk is not None and body != apk:
        problems.append(f"downloaded APK differs from the file ({len(body)} vs {len(apk)} bytes)")
    if not body.startswith(b"PK"):
        problems.append("downloaded APK isn't a zip file")
    print(f"http: page ok, app.json {meta}, {link}: {len(body)} bytes", flush=True)
    return problems


TABLET_ID = secrets.token_hex(16)


def read_json_line(sock) -> dict:
    data = b""
    while not data.endswith(b"\n"):
        chunk = sock.recv(1)
        if not chunk:
            raise EOFError("host closed the connection")
        data += chunk
    return json.loads(data)


def connect(secret: str | None, fingerprint: str | None, receive_buffer: int = 0, bitrate: int = 4_000_000,
            **extra):
    """Connects like the app: TLS, then the hello. Returns (socket, the host's answer, its fingerprint).
    A bitrate of 0 is the app's "auto": the host picks it and lowers it when the network can't keep up."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # the app pins the fingerprint instead
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if receive_buffer:
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, receive_buffer)  # before connecting, or it may not apply
    raw.settimeout(10)
    raw.connect(("127.0.0.1", PORT))
    sock = context.wrap_socket(raw)
    seen = hashlib.sha256(sock.getpeercert(True)).hexdigest()
    if fingerprint and seen != fingerprint:
        raise AssertionError(f"the host's certificate changed: {seen} != {fingerprint}")
    hello = {"width": 1280, "height": 800, "dpi": 240, "name": "smoke test", "audio": True,
             "fps": 30, "bitrate": bitrate, "id": TABLET_ID}
    hello.update(extra)  # e.g. fps=0, refresh=60, max_fps=30
    if secret:
        hello["secret"] = secret
    sock.sendall((json.dumps(hello) + "\n").encode())
    return sock, read_json_line(sock), seen


def check_pairing(fingerprint: str) -> tuple[str, list[str]]:
    """Over USB (127.0.0.1) a new tablet is paired at once; its secret then works; a wrong one doesn't."""
    problems = []
    sock, reply, seen = connect(None, None)
    sock.close()
    if seen != fingerprint:
        problems.append(f"TLS fingerprint {seen[:16]} differs from the one discovery announces {fingerprint[:16]}")
    if reply.get("status") != "paired" or not reply.get("secret"):
        problems.append(f"a new USB tablet wasn't paired: {reply}")
        return "", problems
    secret = reply["secret"]
    sock, reply, _ = connect("wrong" + secret, fingerprint)
    sock.close()
    if reply.get("status") != "paired":  # over USB a wrong secret just pairs again
        problems.append(f"a USB tablet with a wrong secret got {reply}")
    secret = reply.get("secret", secret)
    # An app from before encryption: plain JSON. The host must close without streaming.
    with socket.create_connection(("127.0.0.1", PORT), timeout=10) as plain:
        plain.sendall(b'{"width": 1280, "height": 800}\n')
        if plain.recv(16):
            problems.append("the host streamed to an unencrypted (old) app")
    print(f"pairing: ok, fingerprint {fingerprint[:16]}…", flush=True)
    return secret, problems


def check_stream(seconds: float, apk: bytes | None, secret: str, fingerprint: str) -> dict:
    sock, reply, _ = connect(secret, fingerprint)
    if reply.get("status") != "ok":
        return {"counts": {}, "frames": 0, "audio_bytes": 0, "problems": [f"paired tablet refused: {reply}"]}
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.sendall(struct.pack(">BI", 7, 12345))  # ping
    sock.sendall(struct.pack(">BHH", 1, 32768, 32768) + struct.pack(">BH2x", 6, ord("x")))  # move + char

    counts: dict[int, int] = {}
    stamped_frames = 0
    pending_stamp = False
    audio_bytes = 0
    pong = None
    http_problems = None
    start = time.monotonic()
    end = start + seconds
    while time.monotonic() < end:
        if http_problems is None and time.monotonic() > start + seconds / 3:
            # A browser fetching the app mid-stream must not disturb the stream.
            http_problems = check_http(apk)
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
    problems = ["the HTTP check didn't run"] if http_problems is None else list(http_problems)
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
    ap.add_argument("--python", default=sys.executable, help="Python to run the host with")
    ap.add_argument("--host-script", default=HOST_SCRIPT)
    ap.add_argument("--bundled-app", action="store_true",
                    help="Check the app installed next to the host instead of a made-up one")
    args = ap.parse_args()

    cmd = [args.python, args.host_script, "--test-pattern", "--port", str(PORT), "--no-adb",
           "--encoder", args.encoder, "-v"]
    apk = None
    app_code = None
    if not args.bundled_app:
        tmp = tempfile.mkdtemp(prefix="splitframe-smoke-")
        apk = b"PK\x03\x04" + os.urandom(300_000)  # big enough to need several sends
        with open(os.path.join(tmp, "Splitframe.apk"), "wb") as f:
            f.write(apk)
        app_code = 4242
        with open(os.path.join(tmp, "app.json"), "w") as f:
            json.dump({"versionCode": app_code, "versionName": "42.4.2"}, f)
        cmd += ["--apk", os.path.join(tmp, "Splitframe.apk")]
    print("starting:", " ".join(cmd), flush=True)
    # A fresh data folder: a new key, no paired tablets, nothing left in the user's own folder.
    env = dict(os.environ, LOCALAPPDATA=tempfile.mkdtemp(prefix="splitframe-data-"))
    host = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    try:
        wait_for_port(PORT, 30)
        discovery = check_discovery(app_code)
        print("discovery:", discovery, flush=True)
        secret, pairing_problems = check_pairing(discovery.get("fp", ""))
        result = check_stream(args.seconds, apk, secret, discovery.get("fp", ""))
        result["problems"] = pairing_problems + result["problems"]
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
