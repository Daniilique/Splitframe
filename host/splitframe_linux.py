"""Linux screen capture for Splitframe: a virtual monitor from the desktop's ScreenCast portal.

The desktop (tested on KDE Plasma, Wayland) adds a virtual monitor and streams it over PipeWire. GStreamer
receives it as NV12 at the tablet's size. Each ffmpeg gets the newest frame on its stdin at its own steady rate,
so two encoders can share one capture while the quality changes, and a still screen (for which the desktop sends
no frames) still makes a steady stream.

Needs PyGObject and GStreamer's PipeWire plugin:
  sudo apt install python3-gi gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire
"""
from __future__ import annotations

import fcntl
import glob
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import threading
import time

import splitframe_linux_pen as linux_pen
from splitframe_capture import CaptureError, FrameSource, even_size
from splitframe_linux_pen import PEN_AS_MOUSE, PEN_BARREL, PEN_CONTACT

BUS_NAME = "org.freedesktop.portal.Desktop"
OBJECT_PATH = "/org/freedesktop/portal/desktop"
SCREENCAST = "org.freedesktop.portal.ScreenCast"
REMOTE_DESKTOP = "org.freedesktop.portal.RemoteDesktop"
SOURCE_VIRTUAL = 4
KEYBOARD, POINTER = 1, 2
CURSOR_HIDDEN, CURSOR_EMBEDDED = 1, 2
PERSIST_UNTIL_REVOKED = 2


def _load():
    """Import GStreamer when it's needed: the test pattern works without it."""
    try:
        import gi
        gi.require_version("Gst", "1.0")
        gi.require_version("GstApp", "1.0")
        from gi.repository import Gio, GLib, Gst, GstApp  # noqa: F401 - GstApp adds appsink's methods
    except (ImportError, ValueError) as e:
        raise CaptureError(f"PyGObject or GStreamer is missing ({e}). Install python3-gi, gir1.2-gstreamer-1.0, "
                           "gir1.2-gst-plugins-base-1.0 and gstreamer1.0-pipewire.") from None
    Gst.init(None)
    if not Gst.ElementFactory.find("pipewiresrc"):
        raise CaptureError("GStreamer's PipeWire plugin is missing. Install gstreamer1.0-pipewire.")
    return Gio, GLib, Gst


def check(wait=0):
    """Raises CaptureError if this desktop can't add a virtual monitor, trying for `wait` seconds."""
    deadline = time.monotonic() + wait
    while True:
        try:
            return _check()
        except CaptureError:
            if time.monotonic() > deadline:
                raise
            time.sleep(2)


def _check():
    Gio, GLib, Gst = _load()
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        types = bus.call_sync(BUS_NAME, OBJECT_PATH, "org.freedesktop.DBus.Properties", "Get",
                              GLib.Variant("(ss)", (SCREENCAST, "AvailableSourceTypes")),
                              None, Gio.DBusCallFlags.NONE, 10_000, None).unpack()[0]
    except GLib.Error as e:
        raise CaptureError(f"no ScreenCast portal on this desktop ({e.message})") from None
    if not types & SOURCE_VIRTUAL:
        raise CaptureError("this desktop's ScreenCast portal can't add a virtual monitor")
    _warm_up(Gst)


def _warm_up(Gst):
    """Load the graphics driver now. Loaded while the first capture starts, that whole capture got only half
    of the desktop's frames."""
    if not Gst.ElementFactory.find("vapostproc"):
        return
    pipeline = Gst.parse_launch("videotestsrc num-buffers=5 ! video/x-raw,format=NV12,width=640,height=480 ! "
                                "vapostproc ! fakesink")
    pipeline.set_state(Gst.State.PLAYING)
    pipeline.get_bus().timed_pop_filtered(5 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
    pipeline.set_state(Gst.State.NULL)


def vaapi_devices():
    return sorted(glob.glob("/dev/dri/renderD*"))


def notify(title, text):
    """A desktop notification, if there's a program to show it."""
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "--app-name=Splitframe", "--icon=splitframe", "--", title, text],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)


class SingleInstance:
    """One background copy per user. `other_url` is the running copy's status page ("" if it isn't up yet),
    or None if this is the only copy."""

    def __init__(self, folder):
        os.makedirs(folder, exist_ok=True)
        os.chmod(folder, 0o700)  # the log has network addresses: only this user may read it
        self.path = os.path.join(folder, "status-page")
        # Held until this process ends, however it ends.
        self.lock = open(os.path.join(folder, "lock"), "w", encoding="utf-8")  # noqa: SIM115
        self.other_url = None
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.other_url = self._read()
        else:
            self.publish("")

    def _read(self):
        for _ in range(20):  # it may be starting
            try:
                with open(self.path, encoding="utf-8") as f:
                    url = f.read().strip()
            except OSError:
                url = ""
            if url:
                return url
            time.sleep(0.25)
        return ""

    def publish(self, url):
        """The address lets whoever has it allow new tablets, so only this user can read it."""
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(url)


# --------------------------------------------------------------------------- the monitor's resolution (KDE)

def _kscreen(*args):
    r = subprocess.run(["kscreen-doctor", *args], stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=10, check=False)
    return r.stdout.decode(errors="replace")


def kde_outputs():
    """{name: output} from KDE's screen settings; empty on other desktops."""
    if not shutil.which("kscreen-doctor"):
        return {}
    try:
        return {o["name"]: o for o in json.loads(_kscreen("-j"))["outputs"]}
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return {}


def current_size(output):
    for mode in output.get("modes", []):
        if mode["id"] == output.get("currentModeId"):
            return mode["size"]["width"], mode["size"]["height"]
    return None


def find_mode(output, width, height, refresh=0):
    """The id of the output's fastest mode of this size, or None if none is as fast as `refresh`."""
    modes = [m for m in output.get("modes", [])
             if (m["size"]["width"], m["size"]["height"]) == (width, height) and m["refreshRate"] > refresh - 1]
    return max(modes, key=lambda m: m["refreshRate"])["id"] if modes else None


def _place(output):
    """[left, top, width, height] on the desktop, or None if it's off or shows another one's picture."""
    size = current_size(output)
    if not size or not output.get("enabled") or output.get("replicationSource") or not output.get("pos"):
        return None
    if output.get("rotation") in (2, 8):  # on its side
        size = size[::-1]
    scale = output.get("scale") or 1
    return [output["pos"]["x"], output["pos"]["y"], math.ceil(size[0] / scale), math.ceil(size[1] / scale)]


def kde_separate(name, outputs):
    """What to tell kscreen-doctor so that no monitor lies on top of `name`. They stay on the side they're on."""
    places = {n: p for n, p in ((n, _place(o)) for n, o in outputs.items()) if p and re.fullmatch(r"[\w-]+", n)}
    ours = places.pop(name, None)
    before = {n: list(p) for n, p in places.items()}

    def overlap(p, axis):
        return min(p[axis] + p[axis + 2], ours[axis] + ours[axis + 2]) - max(p[axis], ours[axis])

    over = [p for p in places.values() if ours and overlap(p, 0) > 0 and overlap(p, 1) > 0]
    if not over:
        return []
    axis = 0 if min(overlap(p, 0) for p in over) <= min(overlap(p, 1) for p in over) else 1
    moves = {}
    edge = min(p[axis] for p in over)
    if ours[axis] < edge:  # ours is on the left (or above): the others make room
        shift = ours[axis] + ours[axis + 2] - edge
        for n, p in places.items():
            if p[axis] >= edge:
                p[axis] += shift
                moves[n] = p
    else:
        ours[axis] = max(p[axis] + p[axis + 2] for p in over)
        moves[name] = ours
    return [f"output.{n}.position.{p[0]},{p[1]}" for n, p in moves.items() if p != before.get(n)]


def kde_layout():
    """{name: (left, top)} while the tablet's monitor is on the desktop next to others, else None."""
    places = {n: tuple(p[:2]) for n, p in ((n, _place(o)) for n, o in kde_outputs().items()) if p}
    return places if len(places) > 1 and any(n.startswith("Virtual-") for n in places) else None


def kde_put_back(layout):
    """Move the monitors to where they were. Returns whether that was needed. Not if they aren't the same ones."""
    now = kde_layout()
    if not now or set(now) != set(layout) or now == layout or not all(re.fullmatch(r"[\w-]+", n) for n in now):
        return False
    _kscreen(*(f"output.{n}.position.{x},{y}" for n, (x, y) in layout.items()))
    return True


KDE_PANEL = 7  # a laptop's own screen


def kde_lid_moved(closed, turned_off):
    """KDE turns a closed laptop's screen off only if there's a real monitor. With just ours, windows would stay
    on a screen nobody sees. `turned_off`: the screens turned off here, to turn on when the lid opens."""
    outputs = kde_outputs()
    on = {n for n, o in outputs.items() if o.get("enabled")}
    panels = {n for n, o in outputs.items() if o.get("type") == KDE_PANEL and re.fullmatch(r"[\w-]+", n)}
    if closed and on & panels and any(n.startswith("Virtual-") for n in on):
        turned_off |= on & panels
        _kscreen(*(f"output.{n}.disable" for n in sorted(on & panels)))
        return True
    if not closed and turned_off:
        off = (turned_off & panels) - on
        if off:
            _kscreen(*(f"output.{n}.enable" for n in sorted(off)))
        turned_off.clear()
        return bool(off)
    return False


def kde_resize(name, width, height, refresh):
    """Give the virtual monitor this size. Returns the size it has afterwards (None: unknown)."""
    if not re.fullmatch(r"[\w-]+", name):  # kscreen-doctor splits its arguments at dots
        return None
    output = kde_outputs().get(name)
    if output and find_mode(output, width, height, refresh) is None:  # (KDE remembers earlier ones, maybe slower)
        _kscreen(f"output.{name}.addCustomMode.{width}.{height}.{refresh * 1000}.full")
        output = kde_outputs().get(name)
    mode = find_mode(output, width, height) if output else None
    if mode is not None and mode != output.get("currentModeId"):
        _kscreen(f"output.{name}.mode.{mode}")
        output = kde_outputs().get(name)
    return current_size(output) if output else None


# --------------------------------------------------------------------------- sound

def default_sink():
    """The name of the output device the PC plays on, or None."""
    try:
        r = subprocess.run(["pactl", "get-default-sink"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.decode(errors="replace").strip() or None


class AudioLoopback:
    """Everything the PC plays on its default output, recorded by PulseAudio's parec (PipeWire has it too)."""

    rate, channels, format = 48000, 2, "s16"
    FRAME = 4  # bytes
    CHECK_SECONDS = 3  # how often to look whether the default output changed

    def __init__(self):
        if not shutil.which("parec") or not shutil.which("pactl"):
            raise OSError("parec is missing (install pulseaudio-utils)")
        self.sink = default_sink()
        if not self.sink:
            raise OSError("no sound output found")
        self.rest = b""  # part of a frame
        self.checked = time.monotonic()
        self.proc = subprocess.Popen(
            ["parec", f"--device={self.sink}.monitor", "--raw", "--format=s16le", f"--rate={self.rate}",
             f"--channels={self.channels}", "--latency-msec=10", "--client-name=Splitframe"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        os.set_blocking(self.proc.stdout.fileno(), False)

    def out_channels(self):
        return self.channels

    def read(self):
        """The sound since the last call (maybe b"")."""
        now = time.monotonic()
        if now - self.checked > self.CHECK_SECONDS:
            self.checked = now
            if default_sink() not in (self.sink, None):
                raise OSError("the sound output changed")
        try:
            data = os.read(self.proc.stdout.fileno(), 1 << 16)
        except BlockingIOError:
            return b""
        if not data:
            raise OSError("recording the PC's sound stopped")
        data = self.rest + data
        whole = len(data) - len(data) % self.FRAME
        self.rest = data[whole:]
        return data[:whole]

    def close(self):
        self.proc.kill()
        self.proc.wait()
        self.proc.stdout.close()


# --------------------------------------------------------------------------- clipboard

class KlipperClipboard:
    """The clipboard as text, through KDE's Klipper. (On Wayland a program without a window can't read it itself.)
    Klipper leaves out what password managers mark as secret."""

    def __init__(self, wait=0):
        self.Gio, self.GLib, _ = _load()
        self.text = ""  # the last answer
        deadline = time.monotonic() + wait
        while True:
            try:
                self.bus = self.Gio.bus_get_sync(self.Gio.BusType.SESSION, None)
                self.text = self._call("getClipboardContents")
                return
            except self.GLib.Error as e:
                if time.monotonic() > deadline:
                    raise OSError(f"it needs KDE's clipboard service, Klipper ({e.message})") from None
            time.sleep(1)

    def _call(self, method, *text):
        answer = self.bus.call_sync("org.kde.klipper", "/klipper", "org.kde.klipper.klipper", method,
                                    self.GLib.Variant("(s)", text) if text else None, None,
                                    self.Gio.DBusCallFlags.NO_AUTO_START, 2_000, None).unpack()
        return answer[0] if answer else None

    def sequence(self):
        """Changes when the text does."""
        try:
            self.text = self._call("getClipboardContents") or ""
        except self.GLib.Error:
            pass  # the desktop's panel, which Klipper is part of, is restarting
        return hash(self.text)

    def get_text(self):
        return self.text or None

    def set_text(self, text):
        try:
            self._call("setClipboardContents", text.replace("\r\n", "\n"))
        except self.GLib.Error:
            return False
        return True


# --------------------------------------------------------------------------- input

# Windows virtual keys (what the app sends) -> Linux key codes (linux/input-event-codes.h).
KEYS = {
    0x08: 14, 0x09: 15, 0x0D: 28, 0x13: 119, 0x14: 58, 0x1B: 1, 0x20: 57, 0x21: 104, 0x22: 109, 0x23: 107,
    0x24: 102, 0x25: 105, 0x26: 103, 0x27: 106, 0x28: 108, 0x2C: 99, 0x2D: 110, 0x2E: 111, 0x5B: 125, 0x5C: 126,
    0x5D: 127, 0x6A: 55, 0x6B: 78, 0x6D: 74, 0x6E: 83, 0x6F: 98, 0x90: 69, 0x91: 70, 0xA0: 42, 0xA1: 54,
    0xA2: 29, 0xA3: 97, 0xA4: 56, 0xA5: 100, 0x10: 42, 0x11: 29, 0x12: 56, 0xBA: 39, 0xBB: 13, 0xBC: 51,
    0xBD: 12, 0xBE: 52, 0xBF: 53, 0xC0: 41, 0xDB: 26, 0xDC: 43, 0xDD: 27, 0xDE: 40, 0x7A: 87, 0x7B: 88,
}
KEYS.update(zip(b"QWERTYUIOP", range(16, 26)))
KEYS.update(zip(b"ASDFGHJKL", range(30, 39)))
KEYS.update(zip(b"ZXCVBNM", range(44, 51)))
KEYS.update(zip(b"1234567890", range(2, 12)))
KEYS.update({0x70 + i: 59 + i for i in range(10)})  # F1 to F10
KEYS.update(zip(range(0x60, 0x6A), (82, 79, 80, 81, 75, 76, 77, 71, 72, 73)))  # the number pad
NUMPAD_ENTER = 96
BUTTONS = {0: 0x110, 1: 0x111, 2: 0x112}  # BTN_LEFT, BTN_RIGHT, BTN_MIDDLE


def keysym(codepoint):
    """The X11 keysym that types this character."""
    if codepoint in (0x08, 0x09, 0x0D, 0x1B):
        return 0xFF00 | codepoint
    if codepoint == 0x0A:
        return 0xFF0D
    return codepoint if 0x20 <= codepoint <= 0x7E or 0xA0 <= codepoint <= 0xFF else 0x01000000 | codepoint


class PortalInput:
    """The tablet's touch and keyboard, through the RemoteDesktop portal, and its pen, which the portal doesn't have."""

    def __init__(self, monitor):
        self.monitor = monitor
        self.checked = set()  # methods that were called once with their answer checked
        self.keys_down = {}  # vk -> extended, so nothing stays held if the tablet disconnects
        self.buttons_down = set()
        self.pen_button = None
        self.pen_device = None  # made on the first pen event
        self.pen_tried = False
        self.pen_lock = threading.Lock()
        self.pen_stroke = None  # the highest pressure of the stroke being drawn, for the log
        self.pen_strokes = 0
        self.closed = False
        self.high_surrogate = None
        self.area = None  # the monitor's size in the desktop's coordinates
        self.area_checked = 0.0

    def _notify(self, method, signature, *args, needs=POINTER):
        m = self.monitor
        if m.closed or not m.devices & needs:
            return
        call = (BUS_NAME, OBJECT_PATH, REMOTE_DESKTOP, method,
                m.GLib.Variant("(oa{sv}" + signature + ")", (m.session, {}, *args)), None, m.Gio.DBusCallFlags.NONE)
        try:
            if method in self.checked:
                m.bus.call(*call, -1, None, None)  # don't wait: waiting would delay the next event
            else:
                self.checked.add(method)
                m.bus.call_sync(*call, 5_000, None)
        except m.GLib.Error as e:
            m.log(f"  Input: {method} failed: {e.message}")

    def _refresh_area(self):
        """The scale can be changed in the screen settings at any time."""
        self.area_checked = time.monotonic()
        output = kde_outputs().get(self.monitor.name) if self.monitor.name else None
        size = current_size(output) if output else None
        if size:
            scale = output.get("scale") or 1
            self.area = size[0] / scale, size[1] / scale

    def move(self, nx, ny):
        if not self.monitor.devices & POINTER:
            return
        if self.area is None:
            self.area = self.monitor.size
            self._refresh_area()
        elif not self.buttons_down and time.monotonic() - self.area_checked > 5:
            self.area_checked = time.monotonic()
            threading.Thread(target=self._refresh_area, daemon=True).start()
        w, h = self.area
        x, y = nx * (w - 1) / 65535, ny * (h - 1) / 65535
        # The portal refuses positions outside the size the monitor was made with, before it got the tablet's:
        # go as far as that allows, then the rest of the way with a relative move.
        limit_w, limit_h = self.monitor.stream_size or (w, h)
        inside_x, inside_y = min(x, limit_w - 1), min(y, limit_h - 1)
        self._notify("NotifyPointerMotionAbsolute", "udd", self.monitor.node, inside_x, inside_y)
        if (x, y) != (inside_x, inside_y):
            self._notify("NotifyPointerMotion", "dd", x - inside_x, y - inside_y)

    def button(self, button, down):
        if button in BUTTONS:
            self._notify("NotifyPointerButton", "iu", BUTTONS[button], int(down))
            (self.buttons_down.add if down else self.buttons_down.discard)(button)

    def wheel(self, vertical, horizontal):
        # Smooth scrolling: 120 is one notch, which desktops scroll by 15. Positive is down here, up on Windows.
        self._notify("NotifyPointerAxis", "dd", horizontal * 15 / 120, -vertical * 15 / 120)

    def _make_pen(self):
        """Takes a moment, in which the pen works as a mouse."""
        m, device = self.monitor, None
        try:
            device = linux_pen.VirtualPen(*m.size)
            linux_pen.tie_to_monitor(m, device.event_name())
        except OSError as e:
            if device:
                device.close()
            hint = " See the README's Linux section, Pen pressure." if isinstance(e, (PermissionError, FileNotFoundError)) else ""
            m.log(f"  Pen: works as a mouse, without pressure ({e}).{hint}")
            return
        with self.pen_lock:
            if not self.closed:
                self.pen_device = device
                m.log("  Pen: working as a drawing pen (pressure + tilt).")
                return
        device.close()

    def pen(self, nx, ny, pressure, tilt_x, tilt_y, flags):
        if not self.monitor.devices & POINTER:
            return
        if not flags & PEN_AS_MOUSE:
            if not self.pen_tried:
                self.pen_tried = True
                threading.Thread(target=self._make_pen, daemon=True).start()
            with self.pen_lock:
                if self.pen_device and self.pen_button is None:  # (a stroke begun as a mouse ends as one)
                    self._log_stroke(pressure, flags)
                    self.pen_device.update(nx, ny, pressure, tilt_x, tilt_y, flags)
                    return
        self._pen_as_mouse(nx, ny, flags)

    def _log_stroke(self, pressure, flags):
        """The first few strokes, so the log shows whether the pen touched and with what pressure."""
        if flags & PEN_CONTACT:
            self.pen_stroke = max(self.pen_stroke or 0, pressure)
        elif self.pen_stroke is not None:
            self.pen_strokes += 1
            if self.pen_strokes <= 3:
                self.monitor.log(f"  Pen: stroke, highest pressure {self.pen_stroke * 100 // 65535}%.")
            self.pen_stroke = None

    def _pen_as_mouse(self, nx, ny, flags):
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
        if code is None:
            return
        self._notify("NotifyKeyboardKeycode", "iu", code, int(down), needs=KEYBOARD)
        if down:
            self.keys_down[vk] = extended
        else:
            self.keys_down.pop(vk, None)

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
        for state in (1, 0):
            self._notify("NotifyKeyboardKeysym", "iu", keysym(unit), state, needs=KEYBOARD)

    def close(self):
        with self.pen_lock:
            self.closed = True
            if self.pen_device:
                self.pen_device.close()
                self.pen_device = None
        for vk, extended in list(self.keys_down.items()):
            self.key(vk, False, extended)
        for button in list(self.buttons_down):
            self.button(button, False)


# --------------------------------------------------------------------------- the capture

class VirtualMonitor(FrameSource):
    """A virtual monitor that exists until close()."""

    def __init__(self, width, height, fps, draw_mouse, token_path, log, on_closed, control=False):
        super().__init__(log, on_closed)
        self.size = even_size(width, height)
        self.fps = fps
        self.draw_mouse = draw_mouse
        self.token_path = token_path
        self.control = control  # ask for the mouse and keyboard too
        self.devices = 0  # what the desktop allowed: KEYBOARD | POINTER
        self.node = None  # the PipeWire stream
        self.name = None  # the monitor's name in the screen settings
        self.stream_size = None  # its size when the desktop made it
        self.session = None
        self.pipeline = None
        self.started = False
        self.problem = None  # why the pipeline failed to start
        self.loop = None

    def start(self):
        """Blocks until the first frame: the desktop asks the user the first time."""
        self.Gio, self.GLib, self.Gst = _load()
        self.context = self.GLib.MainContext.new()
        self.loop = self.GLib.MainLoop.new(self.context, False)
        try:
            before = {(name, o.get("id")) for name, o in kde_outputs().items()}
            # Signals arrive in the main context that was current when they were subscribed to.
            self.context.push_thread_default()
            try:
                self.bus = self.Gio.bus_get_sync(self.Gio.BusType.SESSION, None)
                self._open_session()
            finally:
                self.context.pop_thread_default()
            threading.Thread(target=self.loop.run, daemon=True).start()
            self._start_capture()
            self._resize(before)
        except self.GLib.Error as e:
            self.close()
            raise CaptureError(e.message) from None
        except BaseException:
            self.close()
            raise

    # --- the portal

    def _call(self, method, signature, *args, interface=SCREENCAST):
        reply, fds = self.bus.call_with_unix_fd_list_sync(
            BUS_NAME, OBJECT_PATH, interface, method, self.GLib.Variant(signature, args), None,
            self.Gio.DBusCallFlags.NONE, 30_000, None, None)
        return reply.unpack(), fds

    def _request(self, method, signature, *args, options, timeout=30, interface=SCREENCAST):
        """A portal call whose answer comes later, as a Response signal."""
        token = "splitframe" + secrets.token_hex(8)
        sender = self.bus.get_unique_name()[1:].replace(".", "_")
        path = f"{OBJECT_PATH}/request/{sender}/{token}"
        answer = []
        subscription = self.bus.signal_subscribe(
            BUS_NAME, "org.freedesktop.portal.Request", "Response", path, None, self.Gio.DBusSignalFlags.NONE,
            lambda *a: answer.append(a[5].unpack()))
        # Wakes the loop below regularly, to notice close() and the timeout.
        tick = self.GLib.timeout_source_new(200)
        tick.set_callback(lambda *_: True)
        tick.attach(self.context)
        try:
            options = dict(options, handle_token=self.GLib.Variant("s", token))
            self._call(method, signature, *args, options, interface=interface)
            deadline = time.monotonic() + timeout
            while not answer:
                if self.closed:
                    raise CaptureError("the tablet disconnected")
                if time.monotonic() > deadline:
                    raise CaptureError(f"no answer from the desktop ({method})")
                self.context.iteration(True)
        finally:
            tick.destroy()
            self.bus.signal_unsubscribe(subscription)
        code, results = answer[0]
        if code != 0:
            raise CaptureError("sharing a virtual screen wasn't allowed on the PC" if code == 1 else
                               f"the desktop refused ({method}, code {code})")
        return results

    def _open_session(self):
        V = self.GLib.Variant
        main = REMOTE_DESKTOP if self.control else SCREENCAST  # the interface the session belongs to
        results = self._request("CreateSession", "(a{sv})", interface=main,
                                options={"session_handle_token": V("s", "splitframe" + secrets.token_hex(8))})
        self.session = results["session_handle"]
        self.bus.signal_subscribe(BUS_NAME, "org.freedesktop.portal.Session", "Closed", self.session, None,
                                  self.Gio.DBusSignalFlags.NONE, lambda *_: self._ended("the desktop stopped it"))
        options = {"types": V("u", SOURCE_VIRTUAL), "multiple": V("b", False),
                   "cursor_mode": V("u", CURSOR_EMBEDDED if self.draw_mouse else CURSOR_HIDDEN)}
        remember = {"persist_mode": V("u", PERSIST_UNTIL_REVOKED)}
        try:
            with open(self.token_path, encoding="utf-8") as f:
                remember["restore_token"] = V("s", f.read().strip())
        except OSError:
            pass
        if self.control:
            self._request("SelectDevices", "(oa{sv})", self.session, interface=REMOTE_DESKTOP,
                          options=dict(remember, types=V("u", KEYBOARD | POINTER)))
        else:
            options.update(remember)
        self._request("SelectSources", "(oa{sv})", self.session, options=options)
        self.log("  Virtual monitor: if the desktop asks to share a screen, allow it.")
        results = self._request("Start", "(osa{sv})", self.session, "", options={}, timeout=180, interface=main)
        if results.get("restore_token"):  # single use: each session gives the next one
            fd = os.open(self.token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(results["restore_token"])
        if not results.get("streams"):
            raise CaptureError("the desktop shared no screen")
        self.devices = results.get("devices", 0)
        self.node, properties = results["streams"][0]
        self.stream_size = properties.get("size")
        return self.node

    def _pipewire_fd(self):
        reply, fds = self._call("OpenPipeWireRemote", "(oa{sv})", self.session, {})
        return fds.get(reply[0])

    # --- frames

    def _start_capture(self):
        """On the graphics chip if it can, else on the CPU: copying each picture off the chip slows the desktop."""
        ways = [False]
        if self.Gst.ElementFactory.find("vapostproc"):
            ways.insert(0, True)
        for gpu in ways:
            self.problem = None
            self._start_pipeline(gpu)
            with self.arrived:
                self.arrived.wait_for(lambda: self.frame is not None or self.problem or self.closed, 5)
            if self.closed:
                raise CaptureError("the virtual monitor was closed")
            if self.frame is not None:
                self.started = True
                self.log(f"  Capture: on the {'graphics chip' if gpu else 'CPU'}.")
                return
            self.pipeline.set_state(self.Gst.State.NULL)
            if gpu:
                self.log(f"  Capture: the graphics chip can't do it ({self.problem or 'no picture'}); using the CPU.")
        raise CaptureError(self.problem or "the virtual monitor sent no picture")

    def _start_pipeline(self, gpu):
        w, h = self.size
        fd = self._pipewire_fd()
        # No queue on the graphics chip: it's fast, and a picture waiting in a queue is a buffer KDE can't
        # draw the next one into, which at times halved the frame rate.
        convert = ("video/x-raw(memory:DMABuf) ! vapostproc add-borders=true" if gpu else
                   "queue leaky=downstream max-size-buffers=1 max-size-bytes=0 max-size-time=0 ! "
                   "videoconvertscale add-borders=true n-threads=4")
        # With fewer buffers, whole captures at times got only every other of KDE's frames. (8 fail on KDE.)
        buffers = "min-buffers=4 " if gpu else ""
        # provide-clock=false: with PipeWire's clock, KDE's frames arrive at only 5 to 10 a second.
        self.pipeline = self.Gst.parse_launch(
            f"pipewiresrc fd={fd} path={self.node} do-timestamp=true provide-clock=false {buffers}! {convert} ! "
            f"video/x-raw,format=NV12,width={w},height={h},pixel-aspect-ratio=1/1 ! "
            "appsink name=sink emit-signals=true sync=false max-buffers=1 drop=true")
        self.pipeline.get_by_name("sink").connect("new-sample", self._on_sample)
        self.pipeline.get_bus().set_sync_handler(self._on_message)
        self.pipeline.set_state(self.Gst.State.PLAYING)

    def _on_sample(self, sink):
        sample = sink.emit("pull-sample")
        if sample:
            buffer = sample.get_buffer()
            data = buffer.extract_dup(0, buffer.get_size())
            if len(data) != self.size[0] * self.size[1] * 3 // 2:  # padded rows: the picture would be skewed
                self._failed(f"unexpected picture layout, {len(data)} bytes")
                return self.Gst.FlowReturn.ERROR
            with self.arrived:
                self.frame = data
                self.frames += 1
                self.arrived.notify_all()
        return self.Gst.FlowReturn.OK

    def _on_message(self, _bus, message):
        if message.type == self.Gst.MessageType.ERROR:
            self._failed(message.parse_error()[0].message)
        elif message.type == self.Gst.MessageType.EOS:
            self._failed("the stream ended")
        return self.Gst.BusSyncReply.DROP

    def _failed(self, why):
        if self.started:
            self._ended(why)
            return
        with self.arrived:  # _start_capture may have another way
            self.problem = self.problem or why
            self.arrived.notify_all()

    def _resize(self, before):
        new = []
        for _ in range(20):
            # (By id too: the monitor of a connection this one replaces can still be there, with the same name.)
            new = [name for name, o in kde_outputs().items() if (name, o.get("id")) not in before]
            if new or not before:
                break
            time.sleep(0.1)
        if len(new) != 1:
            self.log("  Virtual monitor: couldn't find it in the screen settings; its size stays as it is.")
            return
        self.name = new[0]
        try:
            # Twice the frame rate, so KDE's limit on frames (the monitor's rate) doesn't skip some.
            size = kde_resize(new[0], *self.size, self.fps * 2)
        except (OSError, subprocess.SubprocessError) as e:
            self.log(f"  Virtual monitor: couldn't change its size ({e}).")
            return
        # KDE made room for the monitor's first size, not for its new one, and remembers that for the next time.
        try:
            moves = kde_separate(new[0], kde_outputs())
            if moves:
                _kscreen(*moves)
                self.log("  Virtual monitor: made room for it next to the others.")
        except (OSError, subprocess.SubprocessError) as e:
            self.log(f"  Virtual monitor: couldn't make room for it ({e}).")
        if size == self.size:
            self.log(f"  Virtual monitor: {new[0]}, {size[0]}x{size[1]}.")
        else:
            is_now = f"{size[0]}x{size[1]}" if size else "unknown"
            self.log(f"  Virtual monitor: {new[0]} didn't take {self.size[0]}x{self.size[1]} (it's {is_now}); "
                     "the picture is scaled to fit.")

    # --- the end

    def close(self):
        with self.arrived:
            if self.closed:
                return
            self.closed = True
            self.arrived.notify_all()
        if self.pipeline:
            self.pipeline.set_state(self.Gst.State.NULL)
        if self.session:
            try:
                self.bus.call_sync(BUS_NAME, self.session, "org.freedesktop.portal.Session", "Close", None, None,
                                   self.Gio.DBusCallFlags.NONE, 5_000, None)
            except self.GLib.Error:
                pass  # already closed
        if self.loop:
            self.loop.quit()
