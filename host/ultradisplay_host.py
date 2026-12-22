#!/usr/bin/env python3
"""
UltraDisplay host: streams a (virtual) monitor to the UltraDisplay Android app.

  capture  : ffmpeg ddagrab (Windows Desktop Duplication, GPU)
  encode   : ffmpeg H.264, hardware encoder picked automatically (NVENC / QSV / AMF / MediaFoundation)
  transport: TCP. USB works through 'adb reverse', Wi-Fi connects directly.

Only the Python standard library is needed, plus ffmpeg (and adb for USB) on PATH.

Wire format, host -> client, repeated:
  u8 type | u8 flags | u32 BE length | payload
    1 = H.264 SPS/PPS, 2 = H.264 frame (flags bit0 = keyframe); payloads are Annex-B
    3 = audio format, JSON {"rate", "channels", "format": "f32" | "s16"}
    4 = audio data, interleaved little-endian PCM in that format
    5 = timestamp of the next video frame: u64 host milliseconds (monotonic), taken when encoding finished
    6 = pong: u32 echoed client time, u64 host milliseconds (for latency and clock-offset estimates)
Discovery: the app broadcasts the UDP datagram b"ULTRADISPLAY?" to port 8791 (TCP port + 1); each host
replies to the sender with JSON {"service": "ultradisplay", "name", "port", "version"}.

Client -> host: one JSON line {"width", "height", "dpi", "name", "audio", "fps", "bitrate"} on connect
(fps/bitrate optional: 0 or missing = use the host's --fps/--bitrate), then 5-byte input messages:
  1 MOVE   u16 x, u16 y          (0..65535 across the streamed monitor)
  2 BUTTON u8 button, u8 down    (0 left, 1 right, 2 middle), 2 bytes padding
  3 WHEEL  i16 vertical, i16 horizontal (120 = one notch)
  4 PEN    u16 x, u16 y, u16 pressure (0..65535), i8 tilt x, i8 tilt y (degrees), u8 flags
           flags: bit0 in contact, bit1 barrel button, bit2 eraser, bit3 in range (hovering or touching)
  5 KEY    u16 Windows virtual-key code, u8 down, u8 flags (bit0 extended key)
  6 CHAR   u16 UTF-16 code unit (typed as Unicode, independent of the PC's keyboard layout), 2 bytes padding
  7 PING   u32 client milliseconds; answered with a type-6 pong
"""

from __future__ import annotations

import argparse
import copy
import ctypes
import json
import os
import platform
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from typing import ClassVar

IS_WINDOWS = platform.system() == "Windows"
START_CODE = b"\x00\x00\x00\x01"
TYPE_CONFIG = 1
TYPE_FRAME = 2
TYPE_AUDIO_FORMAT = 3
TYPE_AUDIO_DATA = 4
TYPE_FRAME_TIME = 5
TYPE_PONG = 6


def host_ms():
    return int(time.monotonic() * 1000)
FLAG_KEYFRAME = 1

# Tried in order when --encoder auto.
ENCODER_CANDIDATES = (
    ["h264_nvenc", "h264_qsv", "h264_amf", "h264_mf", "libx264"]
    if IS_WINDOWS else
    ["h264_videotoolbox", "libx264"]
)


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


# --------------------------------------------------------------------------- ffmpeg

def encoder_options(encoder, bitrate_bps, fps):
    rate = str(bitrate_bps)
    # Small VBV buffer (~2 frames) keeps per-frame latency low.
    bufsize = str(max(bitrate_bps * 2 // fps, 100_000))
    common = ["-g", str(fps * 2), "-bf", "0", "-b:v", rate, "-maxrate", rate, "-bufsize", bufsize]
    specific = {
        "h264_nvenc": ["-preset", "p1", "-tune", "ull", "-zerolatency", "1", "-rc", "cbr",
                       "-delay", "0", "-rc-lookahead", "0"],
        "h264_qsv": ["-preset", "veryfast", "-look_ahead", "0", "-async_depth", "1"],
        "h264_amf": ["-usage", "ultralowlatency", "-quality", "speed", "-rc", "cbr"],
        "h264_mf": ["-hw_encoding", "1", "-scenario", "display_remoting", "-rate_control", "cbr"],
        "h264_videotoolbox": ["-realtime", "1", "-prio_speed", "1"],
        "libx264": ["-preset", "ultrafast", "-tune", "zerolatency"],
    }.get(encoder, [])
    return specific + common


def output_args():
    # FLV gives exact frame boundaries with no added latency (raw H.264 would need the next
    # frame's start code to know the current one ended).
    return ["-an", "-flush_packets", "1", "-flvflags", "no_duration_filesize", "-f", "flv", "pipe:1"]


def probe_encoder(ffmpeg, encoder):
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error",
           "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30", "-frames:v", "5",
           "-pix_fmt", "yuv420p", "-c:v", encoder] + encoder_options(encoder, 8_000_000, 30) + output_args()
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=20, check=False)
        return r.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def pick_encoder(ffmpeg, wanted):
    if wanted != "auto":
        return wanted
    for enc in ENCODER_CANDIDATES:
        log(f"Probing encoder {enc}...")
        if probe_encoder(ffmpeg, enc):
            return enc
    sys.exit("No working H.264 encoder found in ffmpeg. Use a full ffmpeg build (e.g. gyan.dev 'full').")


def build_ffmpeg_cmd(args, encoder, client_w, client_h):
    cmd = [args.ffmpeg, "-hide_banner", "-loglevel", args.ffmpeg_loglevel, "-fflags", "nobuffer"]
    if args.test_pattern:
        cmd += ["-re", "-f", "lavfi", "-i",
                f"testsrc2=size={client_w}x{client_h}:rate={args.fps}",
                "-pix_fmt", "yuv420p"]
    else:
        draw_mouse = 1 if args.draw_mouse else 0
        cmd += ["-f", "lavfi", "-i",
                f"ddagrab=output_idx={args.output}:framerate={args.fps}:draw_mouse={draw_mouse}"]
        # ddagrab copies rotated monitors in the panel's native orientation (only the cursor is
        # rotated), so turn the picture upright. Rotation needs the CPU path.
        upright = {2: ",transpose=clock", 3: ",hflip,vflip", 4: ",transpose=cclock"}.get(
            getattr(args, "rotation", 1), "")
        if upright:
            cmd += ["-vf", f"hwdownload,format=bgra{upright},format=yuv420p"]
        elif args.zero_copy and encoder in ("h264_nvenc", "h264_amf"):
            pass  # these accept D3D11 frames directly
        elif args.zero_copy and encoder == "h264_qsv":
            cmd += ["-vf", "hwmap=derive_device=qsv,format=qsv"]
        else:
            # Download from GPU and convert to 4:2:0, which every Android decoder supports.
            cmd += ["-vf", "hwdownload,format=bgra,format=yuv420p"]
    cmd += ["-c:v", encoder] + encoder_options(encoder, args.bitrate, args.fps) + output_args()
    return cmd


# --------------------------------------------------------------------------- monitors + mouse input

def make_dpi_aware():
    """Use physical pixels everywhere, so DXGI rectangles and SendInput coordinates agree."""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    except (AttributeError, OSError):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()


def dxgi_outputs():
    """List (index, device_name, (left, top, right, bottom), rotation) for the outputs ddagrab can capture.

    rotation is DXGI_MODE_ROTATION: 1 = none, 2 = 90°, 3 = 180°, 4 = 270° (0 = unspecified).

    ddagrab's output_idx counts the outputs of the first (default) GPU adapter, so this does too.
    """
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16),
                    ("d4", ctypes.c_ubyte * 8)]

    class DXGI_OUTPUT_DESC(ctypes.Structure):
        _fields_ = [("DeviceName", ctypes.c_wchar * 32), ("DesktopCoordinates", wintypes.RECT),
                    ("AttachedToDesktop", wintypes.BOOL), ("Rotation", ctypes.c_int),
                    ("Monitor", ctypes.c_void_p)]

    def vcall(obj, index, argtypes, *args):
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])
        return fn(obj, *args)

    def release(obj):
        vcall(obj, 2, [])

    iid_factory1 = GUID(0x770AAE78, 0xF26F, 0x4DBA,
                        (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
    factory = ctypes.c_void_p()
    if ctypes.windll.dxgi.CreateDXGIFactory1(ctypes.byref(iid_factory1), ctypes.byref(factory)) != 0:
        return []
    outputs = []
    adapter = ctypes.c_void_p()
    pp = ctypes.POINTER(ctypes.c_void_p)
    if vcall(factory, 7, [ctypes.c_uint, pp], 0, ctypes.byref(adapter)) == 0:  # EnumAdapters
        i = 0
        while True:
            output = ctypes.c_void_p()
            if vcall(adapter, 7, [ctypes.c_uint, pp], i, ctypes.byref(output)) != 0:  # EnumOutputs
                break
            desc = DXGI_OUTPUT_DESC()
            if vcall(output, 7, [ctypes.POINTER(DXGI_OUTPUT_DESC)], ctypes.byref(desc)) == 0:  # GetDesc
                r = desc.DesktopCoordinates
                outputs.append((i, desc.DeviceName, (r.left, r.top, r.right, r.bottom), desc.Rotation))
            release(output)
            i += 1
        release(adapter)
    release(factory)
    return outputs


# --------------------------------------------------------------------------- display modes

VDD_SETTINGS_DEFAULT = r"C:\VirtualDisplayDriver\vdd_settings.xml"
VDD_PIPE = r"\\.\pipe\MTTVirtualDisplayPipe"
VIRTUAL_DISPLAY_PATTERN = re.compile(r"virtual|idd|mtt|parsec|spacedesk|usbmmidd", re.IGNORECASE)


class _DEVMODEW(ctypes.Structure):
    # Display variant of DEVMODEW (220 bytes). Fixed-size types so the layout matches Windows.
    _fields_ = [("dmDeviceName", ctypes.c_uint16 * 32),
                ("dmSpecVersion", ctypes.c_uint16), ("dmDriverVersion", ctypes.c_uint16),
                ("dmSize", ctypes.c_uint16), ("dmDriverExtra", ctypes.c_uint16),
                ("dmFields", ctypes.c_uint32),
                ("dmPositionX", ctypes.c_int32), ("dmPositionY", ctypes.c_int32),
                ("dmDisplayOrientation", ctypes.c_uint32), ("dmDisplayFixedOutput", ctypes.c_uint32),
                ("dmColor", ctypes.c_int16), ("dmDuplex", ctypes.c_int16),
                ("dmYResolution", ctypes.c_int16), ("dmTTOption", ctypes.c_int16),
                ("dmCollate", ctypes.c_int16), ("dmFormName", ctypes.c_uint16 * 32),
                ("dmLogPixels", ctypes.c_uint16), ("dmBitsPerPel", ctypes.c_uint32),
                ("dmPelsWidth", ctypes.c_uint32), ("dmPelsHeight", ctypes.c_uint32),
                ("dmDisplayFlags", ctypes.c_uint32), ("dmDisplayFrequency", ctypes.c_uint32),
                ("dmICMMethod", ctypes.c_uint32), ("dmICMIntent", ctypes.c_uint32),
                ("dmMediaType", ctypes.c_uint32), ("dmDitherType", ctypes.c_uint32),
                ("dmReserved1", ctypes.c_uint32), ("dmReserved2", ctypes.c_uint32),
                ("dmPanningWidth", ctypes.c_uint32), ("dmPanningHeight", ctypes.c_uint32)]


assert ctypes.sizeof(_DEVMODEW) == 220


class _DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_uint32), ("DeviceName", ctypes.c_wchar * 32),
                ("DeviceString", ctypes.c_wchar * 128), ("StateFlags", ctypes.c_uint32),
                ("DeviceID", ctypes.c_wchar * 128), ("DeviceKey", ctypes.c_wchar * 128)]


def display_device_info(device_name):
    r"""(adapter description, monitor id, is_primary) for a GDI device name like \\.\DISPLAY3."""
    user32 = ctypes.windll.user32
    i = 0
    while True:
        dd = _DISPLAY_DEVICEW(cb=ctypes.sizeof(_DISPLAY_DEVICEW))
        if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
            return "", "", False
        if dd.DeviceName == device_name:
            primary = bool(dd.StateFlags & 0x4)  # DISPLAY_DEVICE_PRIMARY_DEVICE
            mon = _DISPLAY_DEVICEW(cb=ctypes.sizeof(_DISPLAY_DEVICEW))
            monitor_id = mon.DeviceID if user32.EnumDisplayDevicesW(dd.DeviceName, 0, ctypes.byref(mon), 0) else ""
            return dd.DeviceString, monitor_id, primary
        i += 1


def display_modes(device_name):
    """Set of (width, height, refresh) the monitor currently offers."""
    modes = set()
    i = 0
    while True:
        dm = _DEVMODEW(dmSize=ctypes.sizeof(_DEVMODEW))
        if not ctypes.windll.user32.EnumDisplaySettingsW(device_name, i, ctypes.byref(dm)):
            return modes
        modes.add((dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency))
        i += 1


DMDO_DEFAULT, DMDO_90 = 0, 1
ROTATION_DEGREES = {0: 0, 1: 0, 2: 90, 3: 180, 4: 270}


def current_mode(device_name):
    """(width, height, refresh, orientation) as the desktop currently sees it."""
    dm = _DEVMODEW(dmSize=ctypes.sizeof(_DEVMODEW))
    if ctypes.windll.user32.EnumDisplaySettingsW(device_name, 0xFFFFFFFF, ctypes.byref(dm)):  # ENUM_CURRENT_SETTINGS
        return dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency, dm.dmDisplayOrientation
    return None


def set_display_mode(device_name, width, height, refresh, orientation=DMDO_DEFAULT, test=False):
    """Width/height are as the desktop will see them (already swapped when rotated). 0 = success."""
    dm = _DEVMODEW(dmSize=ctypes.sizeof(_DEVMODEW))
    dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency = width, height, refresh
    dm.dmDisplayOrientation = orientation
    # DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY | DM_DISPLAYORIENTATION
    dm.dmFields = 0x80000 | 0x100000 | 0x400000 | 0x80
    change = ctypes.windll.user32.ChangeDisplaySettingsExW
    change.restype = ctypes.c_long
    flags = 0x2 if test else 0x1  # CDS_TEST: only check the mode; CDS_UPDATEREGISTRY: apply and keep it
    return change(device_name, ctypes.byref(dm), None, flags, None)


def output_device_name(index):
    for i, name, _rect, _rotation in dxgi_outputs():
        if i == index:
            return name
    return None


def output_rotation(index):
    """DXGI rotation of an output (see dxgi_outputs), or 1 (none) if unknown."""
    for i, _name, _rect, rotation in dxgi_outputs():
        if i == index:
            return rotation or 1
    return 1


def vdd_add_resolution(path, width, height, refresh):
    """Add WxH to the Virtual Display Driver's settings. Returns True if the file changed."""
    import xml.etree.ElementTree as ET
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    tree = ET.parse(path, parser)
    root = tree.getroot()
    resolutions = next(root.iter("resolutions"), None)
    if resolutions is None:
        resolutions = ET.SubElement(root, "resolutions")
    for res in resolutions.iter("resolution"):
        if (res.findtext("width", "").strip() == str(width)
                and res.findtext("height", "").strip() == str(height)):
            return False
    backup = path + ".ultradisplay.bak"
    if not os.path.exists(backup):
        with open(path, "rb") as src, open(backup, "wb") as dst:
            dst.write(src.read())
    with open(path, encoding="utf-8") as f:
        text = f.read()
    entry = (f"    <resolution>\n            <width>{width}</width>\n            <height>{height}</height>\n"
             f"            <refresh_rate>{refresh}</refresh_rate>\n        </resolution>\n    ")
    if text.count("</resolutions>") == 1:
        # Insert as text so the rest of the file (comments, formatting) stays untouched.
        text = text.replace("</resolutions>", entry + "</resolutions>")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        res = ET.SubElement(resolutions, "resolution")
        for tag, value in (("width", width), ("height", height), ("refresh_rate", refresh)):
            ET.SubElement(res, tag).text = str(value)
        tree.write(path, encoding="utf-8", xml_declaration=True)
    return True


def vdd_reload():
    with open(VDD_PIPE, "r+b", buffering=0) as pipe:
        pipe.write("RELOAD_DRIVER".encode("utf-16-le"))


def ensure_resolution(args, width, height):
    """Switch the streamed monitor to the tablet's resolution, teaching the driver the mode if needed.

    Portrait (height > width) first tries a native portrait mode. If the driver can't provide one, it
    falls back to the landscape mode rotated 90° in Windows; capture then turns the image upright.
    """
    device = output_device_name(args.output)
    if not device:
        log(f"  Resolution: monitor output {args.output} not found; not changing resolution.")
        return
    adapter, monitor_id, primary = display_device_info(device)
    looks_virtual = bool(VIRTUAL_DISPLAY_PATTERN.search(adapter + " " + monitor_id))
    if primary or not (looks_virtual or args.resize_any_monitor):
        log(f"  Resolution: {device} ({adapter or 'unknown'}) is "
            + ("the primary monitor" if primary else "not a virtual display")
            + "; leaving its resolution alone (--resize-any-monitor overrides).")
        return
    portrait = height > width

    def usable_rate(dev, orientation):
        """Refresh rate to use for width×height in this orientation, if Windows accepts that mode.

        Mode lists follow the monitor's current rotation, so sizes are matched either way round and
        Windows' own check (CDS_TEST) decides whether the mode really works."""
        if not dev:
            return None
        rates = {m[2] for m in display_modes(dev) if m[:2] in ((width, height), (height, width))}
        if not rates:
            return None
        at_least = sorted(r for r in rates if r >= args.fps)  # requested fps or just above, else fastest
        for rate in at_least + sorted(rates - set(at_least), reverse=True):
            if set_display_mode(dev, width, height, rate, orientation, test=True) == 0:
                return rate
        return None

    def apply(dev, orientation):
        rate = usable_rate(dev, orientation)
        if rate is None:
            return False
        if current_mode(dev) == (width, height, rate, orientation):
            return True  # already set up
        result = set_display_mode(dev, width, height, rate, orientation)
        if result != 0:
            log(f"  Resolution: Windows refused {width}x{height} @ {rate} Hz (code {result}).")
            return False
        log(f"  Resolution: {dev} set to {width}x{height} @ {rate} Hz"
            + (" (landscape mode rotated to portrait)." if orientation != DMDO_DEFAULT else "."))
        time.sleep(0.5)  # let Desktop Duplication see the new mode before capturing
        return True

    def teach(w, h, orientation):
        """Add w×h to the driver and reload it. Returns the device name once the mode is usable."""
        try:
            added = vdd_add_resolution(args.vdd_settings, w, h, args.fps)
        except FileNotFoundError as e:
            log(f"  Resolution: {e.filename} not found. Is the Virtual Display Driver installed? "
                f"(--vdd-settings sets the settings path)")
            return None
        except PermissionError:
            log(f"  Resolution: no permission to edit {args.vdd_settings}. Run the host as administrator "
                f"once, or add {w}x{h} in the driver's settings yourself.")
            return None
        if not added:
            return None  # already in the settings but not offered: reloading again won't change that
        log(f"  Resolution: adding {w}x{h} to the virtual display driver and reloading it.")
        try:
            vdd_reload()
        except OSError as e:
            log(f"  Resolution: couldn't reload the driver ({e}).")
            return None
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            time.sleep(0.5)
            dev = output_device_name(args.output)
            if usable_rate(dev, orientation) is not None:
                return dev
        return None

    if not portrait or args.portrait != "rotate":
        if apply(device, DMDO_DEFAULT):
            return
        dev = teach(width, height, DMDO_DEFAULT)
        if dev and apply(dev, DMDO_DEFAULT):
            return
        device = output_device_name(args.output) or device
        if not portrait:
            log(f"  Resolution: couldn't switch to {width}x{height}. If it was just added, disable and "
                f"enable the virtual display in Device Manager (or reboot) once, then reconnect.")
            return
        if args.portrait == "native":
            log(f"  Resolution: no native {width}x{height} portrait mode (--portrait native, so not rotating).")
            return

    # Rotation fallback: the landscape mode (height x width), turned 90° by Windows.
    if args.portrait != "rotate":
        log(f"  Resolution: no native {width}x{height} mode; using {height}x{width} rotated to portrait.")
    if apply(device, DMDO_90):
        return
    dev = teach(height, width, DMDO_90)
    if dev and apply(dev, DMDO_90):
        return
    log(f"  Resolution: couldn't set up portrait {width}x{height}, natively or by rotating {height}x{width}. "
        f"Disable and enable the virtual display in Device Manager (or reboot) once, then reconnect.")


class WindowsInput:
    """Injects mouse and keyboard events with SendInput; mouse positions map onto one monitor."""

    MOVE, LEFTDOWN, LEFTUP, RIGHTDOWN, RIGHTUP, MIDDLEDOWN, MIDDLEUP = 0x1, 0x2, 0x4, 0x8, 0x10, 0x20, 0x40
    WHEEL, HWHEEL, VIRTUALDESK, ABSOLUTE = 0x800, 0x1000, 0x4000, 0x8000
    BUTTONS: ClassVar[dict[int, tuple[int, int]]] = {
        0: (LEFTDOWN, LEFTUP), 1: (RIGHTDOWN, RIGHTUP), 2: (MIDDLEDOWN, MIDDLEUP)}

    def __init__(self, rect):
        self.rect = rect
        self.user32 = ctypes.windll.user32
        self.pen_device = None  # created on first pen event
        self.keys_down = {}  # vk -> extended, so nothing stays held if the tablet disconnects

    def close(self):
        if self.pen_device:
            self.pen_device.close()
            self.pen_device = None
        for vk, extended in list(self.keys_down.items()):
            self.key(vk, False, extended)

    KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4

    def _send_key(self, vk, scan, flags):
        inp = _INPUT()
        inp.type = 1  # INPUT_KEYBOARD
        inp.ki = _KEYBDINPUT(vk, scan, flags, 0, 0)
        self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def key(self, vk, down, extended):
        # Send the scan code too: games and remote-desktop apps read scan codes, not virtual keys.
        scan = self.user32.MapVirtualKeyW(vk, 4)  # MAPVK_VK_TO_VSC_EX: 0xE0xx for extended keys
        flags = 0 if down else self.KEYEVENTF_KEYUP
        if extended or (scan >> 8) in (0xE0, 0xE1):
            flags |= self.KEYEVENTF_EXTENDEDKEY
        self._send_key(vk, scan & 0xFF, flags)
        if down:
            self.keys_down[vk] = extended
        else:
            self.keys_down.pop(vk, None)

    def char(self, unit):
        self._send_key(0, unit, self.KEYEVENTF_UNICODE)
        self._send_key(0, unit, self.KEYEVENTF_UNICODE | self.KEYEVENTF_KEYUP)

    def to_screen(self, nx, ny):
        left, top, right, bottom = self.rect
        return (round(left + nx * (right - left - 1) / 65535),
                round(top + ny * (bottom - top - 1) / 65535))

    def _send(self, dx=0, dy=0, data=0, flags=0):
        inp = _INPUT()
        inp.type = 0  # INPUT_MOUSE
        inp.mi = _MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
        self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def move(self, nx, ny):
        x, y = self.to_screen(nx, ny)
        gm = self.user32.GetSystemMetrics
        vx, vy, vw, vh = gm(76), gm(77), gm(78), gm(79)  # virtual screen
        dx = round((x - vx) * 65535 / max(vw - 1, 1))
        dy = round((y - vy) * 65535 / max(vh - 1, 1))
        self._send(dx, dy, flags=self.MOVE | self.ABSOLUTE | self.VIRTUALDESK)

    def button(self, button, down):
        if button in self.BUTTONS:
            self._send(flags=self.BUTTONS[button][0 if down else 1])

    def wheel(self, vertical, horizontal):
        if vertical:
            self._send(data=vertical, flags=self.WHEEL)
        if horizontal:
            self._send(data=horizontal, flags=self.HWHEEL)

    def pen(self, nx, ny, pressure, tilt_x, tilt_y, flags):
        if self.pen_device is None:
            try:
                self.pen_device = SyntheticPen()
                log("  Pen: injecting as a Windows Ink pen (pressure + tilt).")
            except OSError as e:
                log(f"  Pen: synthetic pen unavailable ({e}); falling back to mouse (no pressure).")
                self.pen_device = PenAsMouse(self)
        self.last_normalized = (nx, ny)
        x, y = self.to_screen(nx, ny)
        self.pen_device.update(x, y, pressure, tilt_x, tilt_y, flags)


PEN_CONTACT, PEN_BARREL, PEN_ERASER, PEN_IN_RANGE = 1, 2, 4, 8


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _POINTER_INFO(ctypes.Structure):
    _fields_ = [("pointerType", ctypes.c_uint32), ("pointerId", ctypes.c_uint32),
                ("frameId", ctypes.c_uint32), ("pointerFlags", ctypes.c_uint32),
                ("sourceDevice", ctypes.c_void_p), ("hwndTarget", ctypes.c_void_p),
                ("ptPixelLocation", _POINT), ("ptHimetricLocation", _POINT),
                ("ptPixelLocationRaw", _POINT), ("ptHimetricLocationRaw", _POINT),
                ("dwTime", ctypes.c_uint32), ("historyCount", ctypes.c_uint32),
                ("InputData", ctypes.c_int32), ("dwKeyStates", ctypes.c_uint32),
                ("PerformanceCount", ctypes.c_uint64), ("ButtonChangeType", ctypes.c_int)]


class _POINTER_PEN_INFO(ctypes.Structure):
    _fields_ = [("pointerInfo", _POINTER_INFO), ("penFlags", ctypes.c_uint32),
                ("penMask", ctypes.c_uint32), ("pressure", ctypes.c_uint32),
                ("rotation", ctypes.c_uint32), ("tiltX", ctypes.c_int32), ("tiltY", ctypes.c_int32)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _POINTER_TOUCH_INFO(ctypes.Structure):
    # Only here so the union below has the size Windows expects.
    _fields_ = [("pointerInfo", _POINTER_INFO), ("touchFlags", ctypes.c_uint32),
                ("touchMask", ctypes.c_uint32), ("rcContact", _RECT), ("rcContactRaw", _RECT),
                ("orientation", ctypes.c_uint32), ("pressure", ctypes.c_uint32)]


class _POINTER_TYPE_INFO(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("touchInfo", _POINTER_TOUCH_INFO), ("penInfo", _POINTER_PEN_INFO)]
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _U)]


class SyntheticPen:
    """A Windows Ink pen built with CreateSyntheticPointerDevice (Windows 10 1809+)."""

    PT_PEN = 3
    # POINTER_FLAG_*
    NEW, INRANGE, INCONTACT, FIRSTBUTTON, SECONDBUTTON = 0x1, 0x2, 0x4, 0x10, 0x20
    PRIMARY, CONFIDENCE, DOWN, UPDATE, UP = 0x2000, 0x4000, 0x10000, 0x20000, 0x40000
    # PEN_FLAG_* and PEN_MASK_*
    FLAG_BARREL, FLAG_INVERTED, FLAG_ERASER = 0x1, 0x2, 0x4
    MASK = 0x1 | 0x4 | 0x8  # pressure, tilt x, tilt y
    # POINTER_BUTTON_CHANGE_TYPE
    FIRST_DOWN, FIRST_UP, SECOND_DOWN, SECOND_UP = 1, 2, 3, 4

    def __init__(self):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        try:
            create = self.user32.CreateSyntheticPointerDevice
        except AttributeError:
            raise OSError("needs Windows 10 version 1809 or later")
        create.restype = ctypes.c_void_p
        create.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
        self.inject = self.user32.InjectSyntheticPointerInput
        self.inject.restype = ctypes.c_int
        self.inject.argtypes = [ctypes.c_void_p, ctypes.POINTER(_POINTER_TYPE_INFO), ctypes.c_uint32]
        self.device = create(self.PT_PEN, 1, 1)  # 1 pointer, POINTER_FEEDBACK_DEFAULT
        if not self.device:
            raise OSError(f"CreateSyntheticPointerDevice failed ({ctypes.get_last_error()})")
        self.in_range = False
        self.in_contact = False
        self.second_button = False  # barrel held when the pen touched down
        self.last = (0, 0, 0, 0, 0, 0)
        self.errors = 0

    def close(self):
        if self.device:
            if self.in_range:
                self.update(*self.last[:5], 0)  # lift and leave cleanly
            self.user32.DestroySyntheticPointerDevice(ctypes.c_void_p(self.device))
            self.device = None

    def update(self, x, y, pressure, tilt_x, tilt_y, flags):
        self.last = (x, y, pressure, tilt_x, tilt_y, flags)
        in_range = bool(flags & (PEN_IN_RANGE | PEN_CONTACT))
        contact = bool(flags & PEN_CONTACT)

        if contact and not self.in_range:
            self._frame(x, y, 0, tilt_x, tilt_y, flags, self.INRANGE | self.UPDATE)  # hover first
        if contact and not self.in_contact:
            self.second_button = bool(flags & PEN_BARREL)  # barrel + touch = right click
            button = self.SECONDBUTTON if self.second_button else self.FIRSTBUTTON
            change = self.SECOND_DOWN if self.second_button else self.FIRST_DOWN
            self._frame(x, y, pressure, tilt_x, tilt_y, flags,
                        self.INRANGE | self.INCONTACT | button | self.DOWN, change)
        elif contact:
            button = self.SECONDBUTTON if self.second_button else self.FIRSTBUTTON
            self._frame(x, y, pressure, tilt_x, tilt_y, flags,
                        self.INRANGE | self.INCONTACT | button | self.UPDATE)
        else:
            if self.in_contact:
                change = self.SECOND_UP if self.second_button else self.FIRST_UP
                self._frame(x, y, 0, tilt_x, tilt_y, flags, self.INRANGE | self.UP, change)
            if in_range:
                self._frame(x, y, 0, tilt_x, tilt_y, flags, self.INRANGE | self.UPDATE)
            elif self.in_range:
                self._frame(x, y, 0, tilt_x, tilt_y, flags, self.UPDATE)  # left hover range
        self.in_range = in_range
        self.in_contact = contact

    def _frame(self, x, y, pressure, tilt_x, tilt_y, flags, pointer_flags, change=0):
        info = _POINTER_TYPE_INFO()
        info.type = self.PT_PEN
        pen = info.penInfo
        pi = pen.pointerInfo
        pi.pointerType = self.PT_PEN
        pi.pointerId = 0
        pi.pointerFlags = pointer_flags | self.PRIMARY | self.CONFIDENCE
        pi.ptPixelLocation.x = x
        pi.ptPixelLocation.y = y
        pi.ButtonChangeType = change
        pen_flags = 0
        if flags & PEN_BARREL:
            pen_flags |= self.FLAG_BARREL
        if flags & PEN_ERASER:
            pen_flags |= self.FLAG_INVERTED | (self.FLAG_ERASER if pointer_flags & self.INCONTACT else 0)
        pen.penFlags = pen_flags
        pen.penMask = self.MASK
        pen.pressure = min(1024, pressure * 1024 // 65535)
        pen.tiltX = max(-90, min(90, tilt_x))
        pen.tiltY = max(-90, min(90, tilt_y))
        if not self.inject(ctypes.c_void_p(self.device), ctypes.byref(info), 1):
            self.errors += 1
            if self.errors <= 5:
                log(f"  Pen: InjectSyntheticPointerInput failed (error {ctypes.get_last_error()})")


class PenAsMouse:
    """Fallback for old Windows: the pen drives the mouse (no pressure)."""

    def __init__(self, mouse):
        self.mouse = mouse
        self.down = None

    def close(self):
        if self.down is not None:
            self.mouse.button(self.down, False)

    def update(self, x, y, pressure, tilt_x, tilt_y, flags):
        nx, ny = self.mouse.last_normalized
        self.mouse.move(nx, ny)
        contact = bool(flags & PEN_CONTACT)
        if contact and self.down is None:
            self.down = 1 if flags & PEN_BARREL else 0
            self.mouse.button(self.down, True)
        elif not contact and self.down is not None:
            self.mouse.button(self.down, False)
            self.down = None


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_uint32),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16), ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        # MOUSEINPUT is the largest member, so the union size matches Windows.
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _U)]


class LoggingInput:
    """Stand-in for non-Windows/test-pattern runs: prints input events with -v."""

    def __init__(self, verbose):
        self.verbose = verbose

    def move(self, nx, ny):
        if self.verbose:
            log(f"  input: move {nx / 65535:.3f}, {ny / 65535:.3f}")

    def button(self, button, down):
        log(f"  input: button {button} {'down' if down else 'up'}")

    def wheel(self, vertical, horizontal):
        log(f"  input: wheel v={vertical} h={horizontal}")

    def pen(self, nx, ny, pressure, tilt_x, tilt_y, flags):
        names = [n for bit, n in ((PEN_CONTACT, "contact"), (PEN_BARREL, "barrel"),
                                  (PEN_ERASER, "eraser"), (PEN_IN_RANGE, "in-range")) if flags & bit]
        if self.verbose or not flags & PEN_IN_RANGE:
            log(f"  input: pen {nx / 65535:.3f}, {ny / 65535:.3f} pressure {pressure / 65535:.2f} "
                f"tilt {tilt_x},{tilt_y} [{' '.join(names) or 'out of range'}]")

    def key(self, vk, down, extended):
        log(f"  input: key vk=0x{vk:02X}{' ext' if extended else ''} {'down' if down else 'up'}")

    def char(self, unit):
        log(f"  input: char {chr(unit)!r}" if not 0xD800 <= unit <= 0xDFFF else f"  input: char unit 0x{unit:04X}")

    def close(self):
        pass


class NullInput:
    """Ignores input (--no-input, or no monitor to map it to)."""

    def __getattr__(self, name):
        return lambda *a, **k: None


def make_input(args):
    if args.no_input:
        return None
    if not IS_WINDOWS or args.test_pattern:
        return LoggingInput(args.verbose)
    outputs = {i: (name, rect) for i, name, rect, _rotation in dxgi_outputs()}
    if args.output not in outputs:
        log(f"Input disabled: monitor output {args.output} not found (see --list-outputs).")
        return None
    name, rect = outputs[args.output]
    log(f"  Touch input mapped to {name} at {rect}")
    return WindowsInput(rect)


# --------------------------------------------------------------------------- audio

class _COMGUID(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16),
                ("d4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text):
        import uuid
        u = uuid.UUID(text)
        return cls(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))


def _vcall(obj, index, argtypes, *args):
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])
    return fn(obj, *args)


def _check(hr, what):
    if hr < 0:
        raise OSError(f"{what} failed (HRESULT 0x{hr & 0xFFFFFFFF:08X})")


class WasapiLoopback:
    """Captures everything the PC plays on its default output device (WASAPI loopback)."""

    def __init__(self):
        pp = ctypes.POINTER(ctypes.c_void_p)
        ole32 = ctypes.windll.ole32
        ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED, on this (the audio) thread
        self.objects = []
        enum = ctypes.c_void_p()
        _check(ole32.CoCreateInstance(
            ctypes.byref(_COMGUID.parse("BCDE0395-E52F-467C-8E3D-C4579291692E")), None, 0x17,
            ctypes.byref(_COMGUID.parse("A95664D2-9614-4F35-A746-DE8DB63617E6")), ctypes.byref(enum)),
            "Creating the audio device enumerator")
        self.objects.append(enum)
        device = ctypes.c_void_p()
        _check(_vcall(enum, 4, [ctypes.c_int, ctypes.c_int, pp], 0, 0, ctypes.byref(device)),
               "Finding the default speakers")  # eRender, eConsole
        self.objects.append(device)
        client = ctypes.c_void_p()
        iid_client = _COMGUID.parse("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
        _check(_vcall(device, 3, [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, pp],
                      ctypes.byref(iid_client), 0x17, None, ctypes.byref(client)), "Opening the audio device")
        self.objects.append(client)
        self.client = client

        fmt_ptr = ctypes.c_void_p()
        _check(_vcall(client, 8, [pp], ctypes.byref(fmt_ptr)), "Reading the mix format")
        raw = ctypes.string_at(fmt_ptr, 40)
        tag, channels, rate = struct.unpack_from("<HHI", raw, 0)
        block_align, bits = struct.unpack_from("<HH", raw, 12)
        if tag == 0xFFFE:  # WAVE_FORMAT_EXTENSIBLE: real type is in SubFormat
            tag = struct.unpack_from("<I", raw, 24)[0]
        if tag == 3 and bits == 32:
            self.format = "f32"
        elif tag == 1 and bits == 16:
            self.format = "s16"
        else:
            ctypes.windll.ole32.CoTaskMemFree(fmt_ptr)
            raise OSError(f"unsupported mix format (tag {tag}, {bits} bits)")
        self.rate, self.channels, self.block_align = rate, channels, block_align
        self.sample_size = bits // 8

        # Shared mode, loopback, 50 ms buffer, polled.
        hr = _vcall(client, 3, [ctypes.c_int, ctypes.c_uint32, ctypes.c_int64, ctypes.c_int64,
                                ctypes.c_void_p, ctypes.c_void_p],
                    0, 0x00020000, 500_000, 0, fmt_ptr, None)
        ctypes.windll.ole32.CoTaskMemFree(fmt_ptr)
        _check(hr, "Starting loopback capture")
        capture = ctypes.c_void_p()
        iid_capture = _COMGUID.parse("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
        _check(_vcall(client, 14, [ctypes.c_void_p, pp], ctypes.byref(iid_capture), ctypes.byref(capture)),
               "Opening the capture client")
        self.objects.append(capture)
        self.capture = capture
        _check(_vcall(client, 10, []), "Starting the audio stream")

    def out_channels(self):
        return min(self.channels, 2)

    def read(self):
        """Return the PCM captured since the last call (maybe b""), downmixed to at most 2 channels."""
        out = bytearray()
        size = ctypes.c_uint32()
        data = ctypes.c_void_p()
        frames = ctypes.c_uint32()
        flags = ctypes.c_uint32()
        while True:
            _check(_vcall(self.capture, 5, [ctypes.POINTER(ctypes.c_uint32)], ctypes.byref(size)),
                   "Reading audio")
            if size.value == 0:
                return bytes(out)
            _check(_vcall(self.capture, 3, [ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32),
                                            ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p, ctypes.c_void_p],
                          ctypes.byref(data), ctypes.byref(frames), ctypes.byref(flags), None, None),
                   "Reading audio")
            n = frames.value * self.block_align
            if flags.value & 0x2 or not data.value:  # AUDCLNT_BUFFERFLAGS_SILENT
                chunk = bytes(n)
            else:
                chunk = ctypes.string_at(data, n)
            _vcall(self.capture, 4, [ctypes.c_uint32], frames)  # ReleaseBuffer
            if self.channels > 2:
                chunk = _first_two_channels(chunk, self.channels, self.sample_size)
            out += chunk

    def close(self):
        try:
            _vcall(self.client, 11, [])  # Stop
        except OSError:
            pass
        for obj in reversed(self.objects):
            _vcall(obj, 2, [])  # Release
        self.objects = []


def _first_two_channels(chunk, channels, sample_size):
    """Keep front-left/front-right of a multichannel (5.1, 7.1) stream."""
    import array
    a = array.array("f" if sample_size == 4 else "h")
    a.frombytes(chunk)
    out = array.array(a.typecode, bytes(len(a) // channels * 2 * sample_size))
    out[0::2] = a[0::channels]
    out[1::2] = a[1::channels]
    return out.tobytes()


class TestTone:
    """Stand-in audio source for --test-pattern: a short 440 Hz beep every second."""

    def __init__(self):
        import array
        import math
        self.rate, self.format = 48000, "f32"
        beep = [0.2 * math.sin(2 * math.pi * 440 * i / self.rate) if i < self.rate // 5 else 0.0
                for i in range(self.rate)]
        self.second = array.array("f", [v for v in beep for _ in (0, 1)]).tobytes()  # stereo
        self.pos = 0
        self.start = time.monotonic()
        self.sent_frames = 0

    def out_channels(self):
        return 2

    def read(self):
        due = int((time.monotonic() - self.start) * self.rate) - self.sent_frames
        if due <= 0:
            return b""
        out = bytearray()
        need = due * 8
        while len(out) < need:
            take = min(need - len(out), len(self.second) - self.pos)
            out += self.second[self.pos:self.pos + take]
            self.pos = (self.pos + take) % len(self.second)
        self.sent_frames += due
        return bytes(out)

    def close(self):
        pass


# --------------------------------------------------------------------------- FLV -> packets

def read_exact(stream, n):
    data = bytearray()
    while len(data) < n:
        chunk = stream.read(n - len(data))
        if not chunk:
            raise EOFError
        data += chunk
    return bytes(data)


def flv_video_packets(stream):
    """Yield (type, flags, annexb_payload) from an FLV byte stream containing H.264."""
    header = read_exact(stream, 9)
    if header[:3] != b"FLV":
        raise ValueError("ffmpeg did not produce FLV output")
    data_offset = struct.unpack(">I", header[5:9])[0]
    if data_offset > 9:
        read_exact(stream, data_offset - 9)
    nal_len_size = 4
    while True:
        read_exact(stream, 4)  # PreviousTagSize
        tag = read_exact(stream, 11)
        tag_type = tag[0]
        size = int.from_bytes(tag[1:4], "big")
        body = read_exact(stream, size)
        if tag_type != 9 or size < 5:
            continue
        if body[0] & 0x0F != 7:
            raise ValueError("FLV video is not H.264")
        keyframe = (body[0] >> 4) == 1
        avc_type = body[1]
        payload = body[5:]
        if avc_type == 0:  # AVCDecoderConfigurationRecord
            nal_len_size = (payload[4] & 0x03) + 1
            out = bytearray()
            pos = 5
            for count_mask in (0x1F, 0xFF):  # SPS list, then PPS list
                count = payload[pos] & count_mask
                pos += 1
                for _ in range(count):
                    n = int.from_bytes(payload[pos:pos + 2], "big")
                    pos += 2
                    out += START_CODE + payload[pos:pos + n]
                    pos += n
            yield TYPE_CONFIG, 0, bytes(out)
        elif avc_type == 1:  # NAL units
            out = bytearray()
            pos = 0
            while pos + nal_len_size <= len(payload):
                n = int.from_bytes(payload[pos:pos + nal_len_size], "big")
                pos += nal_len_size
                out += START_CODE + payload[pos:pos + n]
                pos += n
            if out:
                yield TYPE_FRAME, FLAG_KEYFRAME if keyframe else 0, bytes(out)


# --------------------------------------------------------------------------- sessions

class Session:
    """One connected tablet: runs ffmpeg and forwards its packets."""

    def __init__(self, conn, addr, args, encoder):
        self.conn = conn
        self.addr = addr
        self.args = args
        self.encoder = encoder
        self.proc = None
        self.stopped = False
        self.greeted = False  # the client sent its hello (it's really the app)
        self.send_lock = threading.Lock()  # video and audio threads share the socket

    def send_packet(self, ptype, flags, payload):
        with self.send_lock:
            self.conn.sendall(struct.pack(">BBI", ptype, flags, len(payload)) + payload)

    def stop(self):
        self.stopped = True
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
        try:
            self.conn.close()
        except OSError:
            pass

    def run(self):
        try:
            self.conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.conn.settimeout(10)
            hello = json.loads(self._read_line())
            self.greeted = True
            self.conn.settimeout(None)
            w, h = int(hello.get("width", 1920)), int(hello.get("height", 1080))
            log(f"Tablet connected from {self.addr[0]}: {hello.get('name', '?')}, "
                f"{w}x{h} @ {hello.get('dpi', '?')} dpi")
            # The tablet's settings screen can override frame rate and bitrate for this session.
            self.args = copy.copy(self.args)
            if int(hello.get("fps") or 0) > 0:
                self.args.fps = max(10, min(240, int(hello["fps"])))
            if int(hello.get("bitrate") or 0) > 0:
                self.args.bitrate = max(1_000_000, min(200_000_000, int(hello["bitrate"])))
            log(f"  Stream: {self.args.fps} fps, {self.args.bitrate / 1_000_000:g} Mbit/s")
            if IS_WINDOWS and not self.args.test_pattern and self.args.auto_resolution:
                ensure_resolution(self.args, w, h)
            if IS_WINDOWS and not self.args.test_pattern:
                self.args.rotation = output_rotation(self.args.output)
                if self.args.rotation in (2, 3, 4):
                    log(f"  Capture: monitor is rotated {ROTATION_DEGREES[self.args.rotation]}°; "
                        f"turning the picture upright.")

            if hello.get("audio") and not self.args.no_audio:
                threading.Thread(target=self._audio_loop, daemon=True).start()

            # Always read client messages (pings too), even when input injection is off.
            mouse = make_input(self.args) or NullInput()
            threading.Thread(target=self._input_loop, args=(mouse,), daemon=True).start()

            cmd = build_ffmpeg_cmd(self.args, self.encoder, w, h)
            if self.args.verbose:
                log("  " + subprocess.list2cmdline(cmd))
            self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, bufsize=0)

            frames = 0
            started = time.monotonic()
            for ptype, flags, payload in flv_video_packets(self.proc.stdout):
                if self.stopped:
                    break
                if ptype == TYPE_FRAME:
                    self.send_packet(TYPE_FRAME_TIME, 0, struct.pack(">Q", host_ms()))
                self.send_packet(ptype, flags, payload)
                if ptype == TYPE_FRAME:
                    frames += 1
                    if self.args.verbose and frames % (self.args.fps * 5) == 0:
                        fps = frames / (time.monotonic() - started)
                        log(f"  {frames} frames sent, {fps:.1f} fps average")
        except EOFError:
            if self.stopped:
                pass
            elif not self.greeted:
                if self.args.verbose:
                    log(f"Connection from {self.addr[0]} closed before saying hello (not the app?).")
            else:
                code = self.proc.poll() if self.proc else None
                log(f"ffmpeg stopped (exit code {code}). Check its messages above.")
        except (OSError, ValueError) as e:
            if not self.stopped:
                log(f"Session ended: {e}")
        finally:
            self.stop()
            if self.greeted:
                log(f"Tablet {self.addr[0]} disconnected.")

    def _audio_loop(self):
        """Capture PC audio and send it; restarts capture if the output device changes."""
        announced = False
        while not self.stopped:
            source = None
            try:
                source = TestTone() if self.args.test_pattern or not IS_WINDOWS else WasapiLoopback()
                fmt = {"rate": source.rate, "channels": source.out_channels(), "format": source.format}
                self.send_packet(TYPE_AUDIO_FORMAT, 0, json.dumps(fmt).encode())
                if not announced:
                    log(f"  Audio: streaming {fmt['rate']} Hz, {fmt['channels']} ch, {fmt['format']}.")
                    announced = True
                while not self.stopped:
                    data = source.read()
                    if data:
                        self.send_packet(TYPE_AUDIO_DATA, 0, data)
                    time.sleep(0.005)
            except OSError as e:
                if self.stopped:
                    return
                # E.g. headphones plugged in: the default device changed. Try again shortly.
                log(f"  Audio: {e}; retrying.")
                time.sleep(1)
            finally:
                if source:
                    try:
                        source.close()
                    except OSError:
                        pass

    # Payload size of each client -> host message type.
    INPUT_SIZES: ClassVar[dict[int, int]] = {1: 4, 2: 4, 3: 4, 4: 9, 5: 4, 6: 4, 7: 4}

    def _input_loop(self, mouse):
        try:
            while not self.stopped:
                kind = self._recv_exact(1)[0]
                size = self.INPUT_SIZES.get(kind)
                if size is None:
                    log(f"Unknown input message type {kind}; ignoring further input.")
                    return
                body = self._recv_exact(size)
                if kind == 1:
                    x, y = struct.unpack(">HH", body)
                    mouse.move(x, y)
                elif kind == 2:
                    mouse.button(body[0], body[1] != 0)
                elif kind == 3:
                    v, h = struct.unpack(">hh", body)
                    mouse.wheel(v, h)
                elif kind == 4:
                    x, y, pressure, tilt_x, tilt_y, flags = struct.unpack(">HHHbbB", body)
                    mouse.pen(x, y, pressure, tilt_x, tilt_y, flags)
                elif kind == 5:
                    vk, down, flags = struct.unpack(">HBB", body)
                    mouse.key(vk, down != 0, bool(flags & 1))
                elif kind == 6:
                    (unit,) = struct.unpack(">H2x", body)
                    mouse.char(unit)
                elif kind == 7:
                    self.send_packet(TYPE_PONG, 0, body + struct.pack(">Q", host_ms()))
        except (OSError, EOFError):
            pass  # connection closed; the video side handles cleanup
        finally:
            mouse.close()

    def _recv_exact(self, n):
        data = bytearray()
        while len(data) < n:
            chunk = self.conn.recv(n - len(data))
            if not chunk:
                raise EOFError
            data += chunk
        return bytes(data)

    def _read_line(self):
        data = bytearray()
        while not data.endswith(b"\n"):
            chunk = self.conn.recv(1)
            if not chunk:
                raise EOFError
            data += chunk
            if len(data) > 4096:
                raise ValueError("hello too long")
        return data.decode()


def adb_reverse_loop(adb, port):
    """Keep 'adb reverse' in place for every USB-connected device, so the tablet can reach 127.0.0.1."""
    configured = set()
    while True:
        try:
            out = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=10,
                                 check=False).stdout
            devices = {line.split()[0] for line in out.splitlines()[1:]
                       if line.strip().endswith("\tdevice")}
            for serial in devices - configured:
                r = subprocess.run([adb, "-s", serial, "reverse", f"tcp:{port}", f"tcp:{port}"],
                                   capture_output=True, text=True, timeout=10, check=False)
                if r.returncode == 0:
                    log(f"USB: adb reverse set up for {serial}. Connect to 127.0.0.1 in the app.")
                    configured.add(serial)
                else:
                    log(f"USB: adb reverse failed for {serial}: {r.stderr.strip()}")
            configured &= devices
        except (OSError, subprocess.TimeoutExpired):
            pass
        time.sleep(3)


DISCOVERY_QUERY = b"ULTRADISPLAY?"


def discovery_loop(port, tcp_port):
    """Answer the app's Wi-Fi broadcasts so it can list this PC without typing an IP."""
    reply = json.dumps({"service": "ultradisplay", "name": socket.gethostname(),
                        "port": tcp_port, "version": 1}).encode()
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", port))
    except OSError as e:
        log(f"Wi-Fi discovery disabled: can't listen on UDP port {port} ({e}).")
        return
    while True:
        try:
            data, addr = sock.recvfrom(512)
            if data.startswith(DISCOVERY_QUERY):
                sock.sendto(reply, addr)
        except OSError:
            # Windows reports ICMP "port unreachable" for an earlier reply as an error here; ignore it.
            continue


def local_ips():
    ips = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 1))  # no packets are sent
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def parse_bitrate(text):
    text = text.strip().upper()
    mult = {"K": 1_000, "M": 1_000_000}.get(text[-1:], 1)
    return int(float(text.rstrip("KM")) * mult)


def main():
    p = argparse.ArgumentParser(description="Stream a monitor to the UltraDisplay Android app.")
    p.add_argument("--port", type=int, default=8790)
    p.add_argument("--output", type=int, default=1,
                   help="DXGI output index of the monitor to stream (0 = first monitor). Default: 1")
    p.add_argument("--fps", type=int, default=60)
    p.add_argument("--bitrate", type=parse_bitrate, default=parse_bitrate("20M"), help="e.g. 20M")
    p.add_argument("--encoder", default="auto", help="auto, " + ", ".join(ENCODER_CANDIDATES))
    p.add_argument("--zero-copy", action="store_true",
                   help="Feed GPU frames straight to NVENC/AMF/QSV (lower CPU use; experimental)")
    p.add_argument("--no-mouse", dest="draw_mouse", action="store_false", help="Don't draw the cursor")
    p.add_argument("--no-audio", action="store_true", help="Don't stream the PC's sound to the tablet")
    p.add_argument("--no-input", action="store_true", help="Ignore touch, pen and keyboard input from the tablet")
    p.add_argument("--list-outputs", action="store_true", help="List capturable monitors and exit")
    p.add_argument("--no-auto-resolution", dest="auto_resolution", action="store_false",
                   help="Don't switch the virtual monitor to the tablet's resolution")
    p.add_argument("--portrait", choices=["auto", "native", "rotate"], default="auto",
                   help="Portrait tablets: native portrait mode if the driver offers one, else rotate a "
                        "landscape mode (auto); or force one method")
    p.add_argument("--resize-any-monitor", action="store_true",
                   help="Allow resolution changes even if the output doesn't look like a virtual display")
    p.add_argument("--vdd-settings", default=VDD_SETTINGS_DEFAULT,
                   help="Virtual Display Driver settings file (default: %(default)s)")
    p.add_argument("--test-pattern", action="store_true",
                   help="Stream a test pattern instead of the screen (works on any OS)")
    p.add_argument("--ffmpeg", default=shutil.which("ffmpeg") or "ffmpeg")
    p.add_argument("--adb", default=shutil.which("adb"), help="Path to adb (USB mode)")
    p.add_argument("--no-adb", action="store_true", help="Don't set up adb reverse")
    p.add_argument("--discovery-port", type=int, default=None,
                   help="UDP port for Wi-Fi discovery (default: --port + 1)")
    p.add_argument("--no-discovery", action="store_true", help="Don't answer Wi-Fi discovery broadcasts")
    p.add_argument("--ffmpeg-loglevel", default="warning")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    if IS_WINDOWS:
        make_dpi_aware()
        outputs = dxgi_outputs()
        if args.list_outputs:
            for i, name, (l, t, r, b), rotation in outputs:
                adapter, _monitor, primary = display_device_info(name)
                tags = (", primary" if primary else "") + (
                    ", virtual" if VIRTUAL_DISPLAY_PATTERN.search(adapter) else "") + (
                    f", rotated {ROTATION_DEGREES[rotation]}°" if rotation in (2, 3, 4) else "")
                print(f"  --output {i}: {name}  {r - l}x{b - t} at ({l}, {t})  [{adapter}{tags}]")
            return
        if not args.test_pattern and args.output not in {o[0] for o in outputs}:
            log(f"Warning: monitor output {args.output} not found. Run with --list-outputs.")
    elif args.list_outputs:
        sys.exit("--list-outputs needs Windows.")

    if not IS_WINDOWS and not args.test_pattern:
        sys.exit("Screen capture needs Windows. On other systems use --test-pattern.")
    if not shutil.which(args.ffmpeg):
        sys.exit(f"ffmpeg not found ({args.ffmpeg}). Install it or pass --ffmpeg PATH.")

    encoder = pick_encoder(args.ffmpeg, args.encoder)
    log(f"Encoder: {encoder}, {args.fps} fps, {args.bitrate // 1_000_000} Mbit/s, "
        + ("test pattern" if args.test_pattern else f"monitor output {args.output}"))

    if args.adb and not args.no_adb:
        threading.Thread(target=adb_reverse_loop, args=(args.adb, args.port), daemon=True).start()
    elif not args.no_adb:
        log("adb not found: USB mode disabled (Wi-Fi still works). Pass --adb PATH to enable it.")

    if not args.no_discovery:
        dport = args.discovery_port or args.port + 1
        threading.Thread(target=discovery_loop, args=(dport, args.port), daemon=True).start()

    # Look up the addresses before opening the port: the lookup can take seconds, and a tablet that
    # connected meanwhile would sit unanswered in the accept queue.
    ips = ", ".join(local_ips()) or "unknown"
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("0.0.0.0", args.port))
    server.listen(2)
    log(f"Listening on port {args.port}. Wi-Fi address(es) for the app: {ips}"
        + ("" if args.no_discovery else " (the app also finds this PC automatically)"))

    current = None
    try:
        while True:
            conn, addr = server.accept()
            if current:
                current.stop()  # a new connection replaces the old one
            current = Session(conn, addr, args, encoder)
            threading.Thread(target=current.run, daemon=True).start()
    except KeyboardInterrupt:
        log("Shutting down.")
    finally:
        if current:
            current.stop()
        server.close()


if __name__ == "__main__":
    main()
