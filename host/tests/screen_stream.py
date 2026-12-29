#!/usr/bin/env python3
"""End-to-end test of real screen capture on a Mac: starts the host, connects like a tablet twice, and checks
that the video has the right size, enough frames and a real picture, and that the virtual monitor goes away. Then
it plays a tone and checks that it arrives, copies text both ways, and clicks and types like a tablet, and checks what a window on the
virtual monitor gets.

  sh host/mac/build.sh && python3 host/tests/screen_stream.py

It adds a virtual monitor for some seconds, and clicks and types on it, plays a tone and replaces what you copied: don't use the Mac meanwhile. Needs ffmpeg, and
permission to record the screen and (Accessibility) to control the Mac.
"""
from __future__ import annotations

import argparse
import array
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import clipboard_share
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


RATE, TONES = 48000, (440, 1000)  # what the test plays: another tone on each side


def loudness(samples, frequency: int) -> float:
    """How loud this frequency is in `samples` (its amplitude, 0 to 1)."""
    angle = 2 * math.pi * frequency / RATE
    return 2 / len(samples) * math.hypot(sum(s * math.cos(angle * i) for i, s in enumerate(samples)),
                                         sum(s * math.sin(angle * i) for i, s in enumerate(samples)))


def check_sound(secret: str | None) -> list[str]:
    """Plays a tone on each side and looks for them in the sound that arrives."""
    sock, _reply, _ = smoke_stream.connect(secret, None, width=1920, height=1200, fps=30, audio=True)
    sock.settimeout(40)
    sound, info, player, until = bytearray(), None, None, math.inf
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "tone.wav")
        with wave.open(path, "wb") as f:
            f.setnchannels(2)
            f.setsampwidth(2)
            f.setframerate(RATE)
            f.writeframes(array.array("h", [round(9830 * math.sin(2 * math.pi * tone * i / RATE))
                                            for i in range(RATE * 6) for tone in TONES]).tobytes())
        try:
            while time.monotonic() < until:
                ptype, _flags, length = struct.unpack(">BBI", smoke_stream.recv_exact(sock, 6))
                payload = smoke_stream.recv_exact(sock, length)
                if ptype == 3:
                    info = json.loads(payload)
                elif ptype == 4 and player:
                    sound += payload
                elif ptype == 2 and not player:  # the stream runs
                    player = subprocess.Popen(["afplay", path])
                    until = time.monotonic() + 5
        finally:
            sock.close()
            if player:
                player.kill()
                player.wait()
    if info != {"rate": RATE, "channels": 2, "format": "f32"}:
        return [f"the sound's format is {info}"]
    samples = array.array("f", bytes(sound))
    print(f"sound: {len(samples) / 2 / RATE:.2f} s of it in 5 s", flush=True)
    if len(samples) < 2 * RATE * 4:
        return ["too little sound arrived"]
    problems, last = [], samples[-2 * RATE * 2:]  # the last 2 s: the tone plays by then
    for side, (name, tone, other) in enumerate((("left", *TONES), ("right", *reversed(TONES)))):
        channel = last[side::2]
        right, wrong = loudness(channel, tone), loudness(channel, other)
        breaks = sum(abs(b - a) > 0.1 for a, b in zip(channel, channel[1:]))  # the tones never jump that much
        print(f"  {name}: {tone} Hz at {right:.3f} (played at 0.300), {other} Hz at {wrong:.3f}, {breaks} breaks", flush=True)
        if right < 0.1 or wrong > right / 10:
            problems.append(f"the {name} side's tone didn't arrive")
        if breaks > 2:
            problems.append(f"the {name} side has {breaks} breaks in 2 s")
    return problems


def copy(text: str) -> None:
    subprocess.run(["pbcopy"], input=text.encode(), env=dict(os.environ, LC_CTYPE="UTF-8"), timeout=10, check=True)


def script(code: str, *options: str) -> None:
    subprocess.run(["osascript", *options, "-e", code], stdout=subprocess.DEVNULL, timeout=20, check=True)


SECRET = """ObjC.import("AppKit"); const board = $.NSPasteboard.generalPasteboard; board.clearContents;
board.setStringForType("a password", "public.utf8-plain-text");
board.setStringForType("", "org.nspasteboard.ConcealedType")"""


def check_clipboard(secret: str | None) -> list[str]:
    """Copies on the Mac and on the tablet, and looks what the other side gets."""
    sock, reply, _ = smoke_stream.connect(secret, None, width=1920, height=1200, fps=30, audio=False, clipboard=True)
    sock.settimeout(40)
    problems = [] if reply.get("clipboard") else ["the host doesn't offer the clipboard"]

    def expect(name, action, expected):
        action()
        got = clipboard_share.clipboard_packets(sock, 2)
        print(f"  {name}: {'ok' if got == expected else 'WRONG'}", flush=True)
        if got != expected:
            problems.append(f"{name}: expected {expected}, the tablet got {got}")

    def from_tablet():
        data = text.encode()
        sock.sendall(struct.pack(">BI", clipboard_share.TYPE_CLIPBOARD, len(data)) + data)

    print("clipboard:", flush=True)
    try:
        ptype = 0
        while ptype != 2:  # until the stream runs
            ptype, _flags, length = struct.unpack(">BBI", smoke_stream.recv_exact(sock, 6))
            smoke_stream.recv_exact(sock, length)
        expect("nothing from before the start", lambda: None, [])
        text = "from the Mac: \u041f \U0001f642 \"x\"\nline 2"
        expect("copied on the Mac", lambda: copy(text), [text])
        expect("a password isn't shared", lambda: script(SECRET, "-l", "JavaScript"), [])
        expect("a file's name isn't shared", lambda: script('set the clipboard to POSIX file "/etc/hosts"'), [])
        text = "from the tablet: \u65e5\u672c \U0001f642\nline 2"
        expect("copied on the tablet, not sent back", from_tablet, [])
        pasted = subprocess.run(["pbpaste"], env=dict(os.environ, LC_CTYPE="UTF-8"), stdout=subprocess.PIPE,
                                timeout=20, check=True).stdout.decode()
        print(f"  pasted on the Mac: {'ok' if pasted == text else 'WRONG'}", flush=True)
        if pasted != text:
            problems.append(f"the Mac's clipboard has {pasted!r}, not {text!r}")
    except subprocess.SubprocessError as e:
        problems.append(f"the clipboard test failed: {e}")
    finally:
        sock.close()
    return problems


def move(x: float, y: float) -> bytes:
    return struct.pack(">BHH", 1, round(x * 65535), round(y * 65535))


def button(number: int, down: int) -> bytes:
    return struct.pack(">BBB2x", 2, number, down)


def pen(x: float, y: float, pressure: float, flags: int, tilt=(0, 0)) -> bytes:
    return struct.pack(">BHHHbbB", 4, round(x * 65535), round(y * 65535), round(pressure * 65535), *tilt, flags)


def key(vk: int, down: int) -> bytes:
    return struct.pack(">BHBB", 5, vk, down, 0)


def text(string: str) -> bytes:
    units = string.encode("utf-16-be")
    return b"".join(b"\x06" + units[i:i + 2] + b"\0\0" for i in range(0, len(units), 2))


def same(line: str, expected: str) -> bool:
    """Whether they're equal, with positions and pressures up to 0.0045 apart (macOS rounds them, pressure to 1/255)."""
    a, b = line.split(" "), expected.split(" ")
    return len(a) == len(b) and all(
        x == y or ("." in x and "." in y and abs(float(x) - float(y)) <= 0.0045) for x, y in zip(a, b))


CLICK = button(0, 1) + button(0, 0)
# What the tablet sends, and what the window must get from it, in this order.
INPUT = [
    ("a tap", move(0.25, 0.75) + CLICK, ["down 0 0.250 0.750 clicks=1", "up 0 0.250 0.750"]),
    ("a double tap", move(0.5, 0.5) + CLICK + CLICK, ["down 0 0.500 0.500 clicks=1", "down 0 0.500 0.500 clicks=2"]),
    ("a drag", move(0.2, 0.2) + button(0, 1) + move(0.4, 0.3) + button(0, 0),
     ["down 0 0.200 0.200 clicks=1", "drag 0 0.400 0.300", "up 0 0.400 0.300"]),
    ("a right click", button(1, 1) + button(1, 0), ["down 1 0.400 0.300 clicks=1", "up 1 0.400 0.300"]),
    ("a pen stroke", pen(0.6, 0.6, 0, 8) + pen(0.6, 0.6, 0.25, 9, (32, -16)) + pen(0.7, 0.6, 0.75, 9, (-32, 16))
     + pen(0.7, 0.6, 0, 8) + pen(0.7, 0.6, 0, 0),
     ["pen1 near end=1 can=1479", "hover 0.600 0.600 pen1 0.000 0.000 0.000",
      "down 0 0.600 0.600 clicks=1 pen1 0.250 0.500 0.250", "drag 0 0.700 0.600 pen1 0.750 -0.500 -0.250",
      "up 0 0.700 0.600 pen1 0.000 0.000 0.000", "pen1 gone end=1 can=1479"]),
    ("the pen's eraser end", pen(0.3, 0.6, 0.5, 13) + pen(0.3, 0.6, 0, 4),
     ["pen1 near end=3 can=1479", "down 0 0.300 0.600 clicks=1 pen1 0.500 0.000 0.000", "up 0 0.300 0.600 pen1 0.000 0.000 0.000",
      "pen1 gone end=3 can=1479"]),
    ("the pen's side button", pen(0.3, 0.7, 0.5, 11) + pen(0.3, 0.7, 0, 0),
     ["down 1 0.300 0.700 clicks=1 pen1 0.500 0.000 0.000", "up 1 0.300 0.700 pen1 0.000 0.000 0.000"]),
    ("a pen set to Mouse", pen(0.5, 0.7, 0.5, 25) + pen(0.5, 0.7, 0, 24), ["down 0 0.500 0.700 clicks=1", "up 0 0.500 0.700"]),
    ("scrolling", struct.pack(">Bhh", 3, 120, 0), ["scroll 0 48"]),
    ("a key", key(0x41, 1) + key(0x41, 0), ["key 0 text=97 held=", "keyup 0"]),
    ("Shift and a key", key(0xA0, 1) + key(0x42, 1) + key(0x42, 0) + key(0xA0, 0),
     ["held shift", "key 11 text=66 held=shift", "keyup 11", "held "]),
    ("Command and a key", key(0x5B, 1) + key(0x43, 1) + key(0x43, 0) + key(0x5B, 0),
     ["held cmd", "key 8 text=99 held=cmd", "held "]),
    ("other alphabets and emoji", text("\u041f\U0001f600"), ["key 0 text=1055 held=", "key 0 text=128512 held="]),
    ("a key held while disconnecting", key(0xA0, 1), ["held shift"]),
]


def check_input(secret: str | None) -> list[str]:
    """Sends clicks and keys, and compares them with what a window on the virtual monitor gets."""
    sock, _reply, _ = smoke_stream.connect(secret, None, width=1920, height=1200, fps=30, audio=False)
    picture = threading.Event()
    threading.Thread(target=drain, args=(sock, picture), daemon=True).start()
    # Not earlier: until then the monitor can still change its size, and the window would be in the wrong place.
    if not picture.wait(40):
        sock.close()
        return ["no picture came for the input test"]
    window = subprocess.Popen([HELPER, "events", "--seconds", "35"], stdout=subprocess.PIPE, text=True)
    lines, news = [], threading.Condition()

    def read():
        for line in window.stdout:
            with news:
                lines.append(line.rstrip("\n"))
                news.notify_all()
    threading.Thread(target=read, daemon=True).start()

    def wait_for(expected, start, timeout=3):
        """Whether all of `expected` arrives after `start`, in order (others may be in between)."""
        def found():
            rest = iter(lines[start:])
            return all(any(same(line, e) for line in rest) for e in expected)
        with news:
            return news.wait_for(found, timeout)

    problems = []
    try:
        with news:
            if not news.wait_for(lambda: any(line.startswith("ready") for line in lines), 25):
                return ["the window for the input test didn't open"]
        print(f"input: window {lines[-1]}", flush=True)
        for name, data, expected in INPUT:
            start = len(lines)
            sock.sendall(data)
            ok = wait_for(expected, start)
            print(f"  {name}: {'ok' if ok else 'WRONG'}", flush=True)
            if not ok:
                problems.append(f"{name}: expected {expected}, the window got {lines[start:]}")
            pressed = [line for line in lines[start:] if line.startswith("hover") and float(line.split()[4]) > 0]
            if pressed:
                problems.append(f"{name}: pressure from a pen that isn't touching: {pressed}")
            time.sleep(0.6)  # so that two taps aren't a double tap
        start = len(lines)
        sock.close()
        if not wait_for(["held "], start):
            problems.append(f"Shift stayed held after disconnecting: {lines[start:]}")
    finally:
        sock.close()
        window.kill()
        window.wait()
    return problems


def drain(sock, picture: threading.Event) -> None:
    """Takes everything the host sends; sets `picture` at the first frame."""
    try:
        sock.settimeout(40)
        while True:
            ptype, _flags, length = struct.unpack(">BBI", smoke_stream.recv_exact(sock, 6))
            smoke_stream.recv_exact(sock, length)
            if ptype == 2:
                picture.set()
    except (OSError, EOFError, ValueError):
        pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--encoder", default="auto")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--app", help="Test this Splitframe.app instead, with the Python and FFmpeg inside it")
    ap.add_argument("--host-ffmpeg", help="With --app: use this ffmpeg instead of the one inside it")
    args = ap.parse_args()
    port = smoke_stream.PORT = 8797
    copy("copied before the host started")
    program = [sys.executable, smoke_stream.HOST_SCRIPT, "--ffmpeg", args.ffmpeg]
    if args.app:
        resources = os.path.join(args.app, "Contents", "Resources")
        program = [os.path.join(resources, "python", "bin", "python3"), "-E", "-s", "-B",
                   os.path.join(resources, "host", "splitframe_host.py"),
                   *(["--ffmpeg", args.host_ffmpeg] if args.host_ffmpeg else [])]
    host = subprocess.Popen(
        [*program, "--port", str(port), "--no-adb", "--no-discovery", "-v",
         "--encoder", args.encoder],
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
        problems += check_sound(secret)
        problems += check_clipboard(secret)
        problems += check_input(secret)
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
