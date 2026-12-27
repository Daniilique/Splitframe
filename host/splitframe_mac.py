"""Mac screen capture for Splitframe: a virtual monitor from the helper in host/mac (Swift).

The helper adds the monitor, captures it and writes each new picture to its stdout as plain NV12. It runs until
its stdin closes, so the monitor can't outlive the host. What it has to say comes on stderr, one line at a time.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading

from splitframe_capture import CaptureError, FrameSource, even_size

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mac", "out", "splitframe-mac")
RETINA_FROM = 1400  # pixels on the shorter side: from here on, text at normal size would be tiny on a tablet
START_TIMEOUT = 20  # seconds until the first picture


def check():
    """Raises CaptureError if this Mac can't add and capture a virtual monitor. Asks for the permission if needed."""
    if not os.path.isfile(HELPER):
        raise CaptureError("the Mac helper isn't built yet. Run: sh host/mac/build.sh")
    try:
        r = subprocess.run([HELPER, "check"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CaptureError(f"the Mac helper didn't run ({e})") from None
    if r.returncode:
        raise CaptureError(r.stderr.decode(errors="replace").strip().rstrip(".") or f"the Mac helper failed ({r.returncode})")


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


class VirtualMonitor(FrameSource):
    """A virtual monitor that exists until close()."""

    def __init__(self, width, height, fps, draw_mouse, log, on_closed):
        super().__init__(log, on_closed)
        self.size = even_size(width, height)
        self.command = [HELPER, "stream", "--width", str(self.size[0]), "--height", str(self.size[1]),
                        "--fps", str(fps)]
        if min(self.size) >= RETINA_FROM:
            self.command.append("--hidpi")
        if not draw_mouse:
            self.command.append("--no-mouse")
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
                                             stderr=subprocess.PIPE, bufsize=0)
            except OSError as e:
                raise CaptureError(f"the Mac helper didn't start ({e})") from None
        messages = threading.Thread(target=self._read_messages, daemon=True)
        messages.start()
        threading.Thread(target=self._read_frames, args=(messages,), daemon=True).start()
        with self.arrived:
            self.arrived.wait_for(lambda: self.frame is not None or self.closed or self.proc.poll() is not None,
                                  START_TIMEOUT)
        if self.frame is None:
            messages.join(1)
            closed = self.closed
            self.close()
            raise CaptureError("the tablet disconnected" if closed else
                               self.last_line or "the virtual monitor sent no picture")

    def _read_messages(self):
        for line in self.proc.stderr:
            self.last_line = line.decode(errors="replace").strip().rstrip(".")
            self.log(f"  Mac helper: {self.last_line}")

    def _read_frames(self, messages):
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
        messages.join(1)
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
        if self.proc:
            try:
                self.proc.stdin.close()  # the helper removes the monitor and ends
            except OSError:
                pass
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
