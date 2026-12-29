"""Mac screen capture for Splitframe: a virtual monitor from the helper in host/mac (Swift).

The helper adds the monitor, captures it and writes each new picture to its stdout as plain NV12. It runs until
its stdin closes, so the monitor can't outlive the host. What it has to say comes on stderr, one line at a time.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading

from splitframe_capture import CaptureError, FrameSource, even_size

HERE = os.path.dirname(os.path.abspath(__file__))
HELPER = os.path.join(HERE, "..", "..", "Helpers", "splitframe-mac")  # in Splitframe.app
if not os.path.isfile(HELPER):
    HELPER = os.path.join(HERE, "mac", "out", "splitframe-mac")
RETINA_FROM = 1400  # pixels on the shorter side: from here on, text at normal size would be tiny on a tablet
PEN_CONTACT, PEN_BARREL, PEN_AS_MOUSE = 1, 2, 16
START_TIMEOUT = 20  # seconds until the first picture


# Windows virtual keys (what the app sends) -> Mac key codes (Carbon's Events.h).
KEYS = {
    0x08: 51, 0x09: 48, 0x0D: 36, 0x13: 113, 0x14: 57, 0x1B: 53, 0x20: 49, 0x21: 116, 0x22: 121, 0x23: 119,
    0x24: 115, 0x25: 123, 0x26: 126, 0x27: 124, 0x28: 125, 0x2C: 105, 0x2D: 114, 0x2E: 117, 0x5D: 110,
    0x6A: 67, 0x6B: 69, 0x6D: 78, 0x6E: 65, 0x6F: 75, 0x90: 71, 0x91: 107,
    0xA0: 56, 0xA1: 60, 0xA2: 59, 0xA3: 62, 0xA4: 58, 0xA5: 61, 0x10: 56, 0x11: 59, 0x12: 58,
    0x5B: 55, 0x5C: 54,  # the Windows (or Meta) key is Command
    0xBA: 41, 0xBB: 24, 0xBC: 43, 0xBD: 27, 0xBE: 47, 0xBF: 44, 0xC0: 50, 0xDB: 33, 0xDC: 42, 0xDD: 30, 0xDE: 39,
}
KEYS.update(zip(b"ASDFHGZXCV", range(10)))
KEYS.update(zip(b"BQWERYT123465", range(11, 24)))
KEYS.update(zip(b"9780OUIPLJKNM", (25, 26, 28, 29, 31, 32, 34, 35, 37, 38, 40, 45, 46)))
KEYS.update(zip(range(0x70, 0x7C), (122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111)))  # F1 to F12
KEYS.update(zip(range(0x60, 0x6A), (82, 83, 84, 85, 86, 87, 88, 89, 91, 92)))  # the number pad
NUMPAD_ENTER = 76


def check(control):
    """Raises CaptureError if this Mac can't add and capture a virtual monitor. Asks for the permissions needed;
    returns what to do about the one for touch and keyboard, or ""."""
    if not os.path.isfile(HELPER):
        raise CaptureError("the Mac helper isn't built yet. Run: sh host/mac/build.sh")
    try:
        r = subprocess.run([HELPER, "check", *(["--input"] if control else [])], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CaptureError(f"the Mac helper didn't run ({e})") from None
    said = r.stderr.decode(errors="replace").strip().rstrip(".")
    if r.returncode:
        raise CaptureError(said or f"the Mac helper failed ({r.returncode})")
    return said


class Timebase(ctypes.Structure):
    _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]


def exact_waits(period):
    """Makes this thread's short waits exact, for work every `period` seconds. macOS otherwise wakes a program
    without a window up to 80 ms late. Its other ways to ask (QoS, latency tiers) hardly helped when measured."""
    lib = ctypes.CDLL(None)
    lib.pthread_self.restype = ctypes.c_void_p
    lib.pthread_mach_thread_np.argtypes = [ctypes.c_void_p]
    lib.pthread_mach_thread_np.restype = ctypes.c_uint32
    base = Timebase()
    lib.mach_timebase_info(ctypes.byref(base))

    def ticks(seconds):
        return int(seconds * 1e9 * base.denom / base.numer)

    # THREAD_TIME_CONSTRAINT_POLICY (2): how often it works, for how long, by when, and that others may interrupt
    policy = (ctypes.c_uint32 * 4)(ticks(period), ticks(0.003), ticks(0.008), 1)
    return lib.thread_policy_set(ctypes.c_uint32(lib.pthread_mach_thread_np(lib.pthread_self())), 2, policy, 4) == 0


class Sound:
    """What the Mac plays, from the same helper as the picture."""

    rate, channels, format = 48000, 2, "f32"
    FRAME = 8  # bytes

    def __init__(self):
        self.lock = threading.Lock()  # reading and closing happen on different threads
        self.pipe, self.helper_end = os.pipe()
        os.set_blocking(self.pipe, False)
        self.rest = b""  # part of a frame

    def out_channels(self):
        return self.channels

    def read(self):
        """The sound since the last call (maybe b"")."""
        with self.lock:
            if self.pipe is None:
                return b""
            try:
                data = self.rest + os.read(self.pipe, 1 << 16)
            except BlockingIOError:
                return b""
        whole = len(data) - len(data) % self.FRAME
        self.rest = data[whole:]
        return data[:whole]

    def started(self):
        """The helper has its end of the pipe now."""
        with self.lock:
            if self.helper_end is not None:
                os.close(self.helper_end)
                self.helper_end = None

    def close(self):
        self.started()
        with self.lock:
            if self.pipe is not None:
                os.close(self.pipe)
                self.pipe = None


class VirtualMonitor(FrameSource):
    """A virtual monitor that exists until close()."""

    def __init__(self, width, height, fps, draw_mouse, log, on_closed, control=False, sound=False):
        super().__init__(log, on_closed)
        self.size = even_size(width, height)
        self.command = [HELPER, "stream", "--width", str(self.size[0]), "--height", str(self.size[1]),
                        "--fps", str(fps)]
        if min(self.size) >= RETINA_FROM:
            self.command.append("--hidpi")
        if not draw_mouse:
            self.command.append("--no-mouse")
        if control:
            self.command.append("--input")
        self.sound = Sound() if sound else None
        if sound:
            self.command += ["--sound-to", str(self.sound.helper_end)]
        self.sending = threading.Lock()
        self.proc = None
        self.last_line = ""  # the helper's last message: why it stopped, if it does

    def precise_timing(self, fps):
        if sys.platform == "darwin" and not exact_waits(1 / fps):
            self.log("  macOS refused exact timing; the picture may be less smooth.")

    def start(self):
        """Blocks until the first frame."""
        with self.arrived:
            if self.closed:
                raise CaptureError("the tablet disconnected")
            try:
                self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.PIPE, bufsize=0,
                                             pass_fds=[self.sound.helper_end] if self.sound else [])
            except OSError as e:
                raise CaptureError(f"the Mac helper didn't start ({e})") from None
        if self.sound:
            self.sound.started()
        self.messages = threading.Thread(target=self._read_messages, daemon=True)
        self.messages.start()
        threading.Thread(target=self._read_frames, daemon=True).start()
        with self.arrived:
            self.arrived.wait_for(lambda: self.frame is not None or self.closed or self.proc.poll() is not None,
                                  START_TIMEOUT)
        if self.frame is None:
            self.messages.join(1)
            closed = self.closed
            self.close()
            raise CaptureError("the tablet disconnected" if closed else
                               self.last_line or "the virtual monitor sent no picture")

    def send(self, line):
        """A line for the helper (see Input.swift)."""
        with self.sending:
            if self.proc and not self.closed:
                try:
                    self.proc.stdin.write(line.encode() + b"\n")
                except (OSError, ValueError):
                    pass  # the helper is gone: _read_frames notices

    def _read_messages(self):
        for line in self.proc.stderr:
            self.last_line = line.decode(errors="replace").strip().rstrip(".")
            self.log(f"  Mac helper: {self.last_line}")

    def _read_frames(self):
        size = self.size[0] * self.size[1] * 3 // 2
        out = self.proc.stdout
        try:
            while not self.closed:
                frame = bytearray(size)  # a new one each time: an ffmpeg may still be getting the last one
                view = memoryview(frame)
                while view:
                    n = out.readinto(view)
                    if not n:
                        raise EOFError
                    view = view[n:]
                with self.arrived:
                    self.frame = frame
                    self.frames += 1
                    self.arrived.notify_all()
        except (OSError, EOFError, ValueError):
            pass
        out.close()
        self.messages.join(1)
        if self.frame is not None:
            self._ended(self.last_line or "the Mac helper stopped")
        with self.arrived:
            self.arrived.notify_all()  # start() notices that the helper ended

    def close(self):
        with self.arrived:
            if self.closed:
                return
            self.closed = True
            self.arrived.notify_all()
        if self.sound:
            self.sound.close()
        if self.proc:
            locked = self.sending.acquire(timeout=1)  # (not forever: the helper may hang)
            try:
                self.proc.stdin.close()  # the helper removes the monitor and ends
            except OSError:
                pass
            if locked:
                self.sending.release()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()


class MacClipboard:
    """The Mac's clipboard as text, through a helper of its own that runs as long as the host (see Clipboard.swift)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.count = self._ask("count")
        if self.count is None:
            raise OSError("the Mac helper doesn't answer. Build it again: sh host/mac/build.sh")

    def _ask(self, line, wait=-1):
        """The helper's answer; None if there's none. Started again if it ended."""
        if not self.lock.acquire(timeout=wait):
            return None
        try:
            if self.proc is None or self.proc.poll() is not None:
                self._stop()
                self.proc = subprocess.Popen([HELPER, "clipboard"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL)
            self.proc.stdin.write(line.encode() + b"\n")
            self.proc.stdin.flush()
            return json.loads(self.proc.stdout.readline())
        except (OSError, ValueError):
            self._stop()
            return None
        finally:
            self.lock.release()

    def _stop(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()
            for pipe in (self.proc.stdin, self.proc.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
            self.proc = None

    def sequence(self):
        count = self._ask("count")
        if count is not None:
            self.count = count
        return self.count

    def get_text(self):
        """This can take long: macOS may ask the user first."""
        return self._ask("text")

    def set_text(self, text):
        # Not waiting for get_text(): this runs on the thread for touches, which the user may need to answer macOS.
        return self._ask("set " + json.dumps(text.replace("\r\n", "\n")), wait=1) is True


class MacInput:
    """The tablet's touch, pen and keyboard, through the helper."""

    def __init__(self, monitor):
        self.monitor = monitor
        self.pen_button = None
        self.high_surrogate = None

    def move(self, nx, ny):
        self.monitor.send(f"move {nx} {ny}")

    def button(self, button, down):
        self.monitor.send(f"button {button} {int(down)}")

    def wheel(self, vertical, horizontal):
        self.monitor.send(f"wheel {vertical} {horizontal}")

    def pen(self, nx, ny, pressure, tilt_x, tilt_y, flags):
        if not flags & PEN_AS_MOUSE:
            self.monitor.send(f"pen {nx} {ny} {pressure} {tilt_x} {tilt_y} {flags}")
            return
        self.move(nx, ny)
        contact = bool(flags & PEN_CONTACT)
        if contact and self.pen_button is None:
            self.pen_button = 1 if flags & PEN_BARREL else 0
            self.button(self.pen_button, True)
        elif not contact and self.pen_button is not None:
            self.button(self.pen_button, False)
            self.pen_button = None

    def key(self, vk, down, extended):
        code = NUMPAD_ENTER if vk == 0x0D and extended else KEYS.get(vk)
        if code is not None:
            self.monitor.send(f"key {code} {int(down)}")

    def char(self, unit):
        """One UTF-16 unit; characters such as emoji come as two."""
        if 0xD800 <= unit < 0xDC00:
            self.high_surrogate = unit
            return
        if 0xDC00 <= unit < 0xE000:
            if self.high_surrogate is None:
                return
            unit = 0x10000 + ((self.high_surrogate - 0xD800) << 10) + (unit - 0xDC00)
        self.high_surrogate = None
        self.monitor.send(f"text {unit}")

    def close(self):
        self.monitor.send("release")
