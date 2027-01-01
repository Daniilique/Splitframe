#!/usr/bin/env python3
"""
Splitframe host: streams a (virtual) monitor to the Splitframe Android app.

  capture  : ffmpeg ddagrab (Windows Desktop Duplication, GPU)
  encode   : ffmpeg H.264, hardware encoder picked automatically (NVENC / QSV / AMF / MediaFoundation)
  transport: TLS over TCP. USB works through 'adb reverse', Wi-Fi connects directly.

Only the Python standard library is needed, plus ffmpeg (and adb for USB). The Windows setup puts both in a
"bin" folder next to this script; otherwise they're looked up on PATH.

The app itself: the same TCP port also answers plain HTTP, so a tablet's browser can open
http://<this PC>:8790/ and download the app (Splitframe.apk next to this script, or --apk). Over USB the
host installs or updates the app by itself with adb.

Wire format, host -> client, repeated:
  u8 type | u8 flags | u32 BE length | payload
    1 = H.264 SPS/PPS, 2 = H.264 frame (flags bit0 = keyframe); payloads are Annex-B
    3 = audio format, JSON {"rate", "channels", "format": "f32" | "s16"}
    4 = audio data, interleaved little-endian PCM in that format
    5 = timestamp of the next video frame: u64 host milliseconds (monotonic), taken when encoding finished
    6 = pong: u32 echoed client time, u64 host milliseconds (for latency and clock-offset estimates)
    10 = clipboard: UTF-8 text copied on the PC (lines end in \n). Only if the hello had "clipboard": true.
Discovery: the app broadcasts the UDP datagram b"SPLITFRAME?" to port 8791 (TCP port + 1); each host
replies to the sender with JSON {"service": "splitframe", "name", "port", "version", "app", "app_version",
"fp"} ("app" = versionCode of the app this host hands out, 0 if none; "app_version" = its version name;
"fp" = SHA-256 of this PC's TLS certificate, hex).

Security: the app connects with TLS (the port tells TLS from HTTP by the first byte) and checks the PC's
certificate fingerprint against the one it paired with. Everything below runs inside TLS.
Client -> host: one JSON line {"width", "height", "dpi", "name", "audio", "fps", "bitrate", "id", ...}
(fps/bitrate optional: 0 or missing = use the host's --fps/--bitrate; "id" = the tablet's random id, hex;
"clipboard": true = share copied text both ways;
optional "refresh" = the screen's fastest refresh rate and "max_fps" = how fast it decoded at this size
before: with fps on auto, the host streams no faster.)
  paired before:  + "secret"                 host -> {"status": "ok"}
  new, over USB:                             host -> {"status": "paired", "secret"}  (store it)
  new, Wi-Fi:     + "commit" = sha256("splitframe-commit-v1" + nonce_t), hex
                  host -> {"status": "pairing", "nonce": nonce_h}; client -> {"nonce": nonce_t}
                  both show security.pairing_code(fp, id, nonce_t, nonce_h); the user allows it on the PC
                  host -> {"status": "paired", "secret"} or {"status": "denied"}
  otherwise       host -> {"status": "error", "message"} and closes.
After "ok" or "paired", the stream starts, and the client sends 5-byte input messages:
  1 MOVE   u16 x, u16 y          (0..65535 across the streamed monitor)
  2 BUTTON u8 button, u8 down    (0 left, 1 right, 2 middle), 2 bytes padding
  3 WHEEL  i16 vertical, i16 horizontal (120 = one notch)
  4 PEN    u16 x, u16 y, u16 pressure (0..65535), i8 tilt x, i8 tilt y (degrees), u8 flags
           flags: bit0 in contact, bit1 barrel button, bit2 eraser, bit3 in range (hovering or touching)
  5 KEY    u16 Windows virtual-key code, u8 down, u8 flags (bit0 extended key)
  6 CHAR   u16 UTF-16 code unit (typed as Unicode, independent of the PC's keyboard layout), 2 bytes padding
  7 PING   u32 client milliseconds; answered with a type-6 pong
  8 LAG    i32 milliseconds: the average network lag of the last ~0.5 s (arrival - host stamp, with the
           clock offset from pings). Only if the answer had "lag_reports": true (older hosts stop reading
           input at a type they don't know). Used by automatic quality, and to pause until a keyframe
           when the tablet is far behind.
  9 DECODE u16 frames per second, 2 bytes padding: the tablet's decoder can't keep up (frames waited for
           it); this is how many it decoded. Only if the answer had "decode_reports": true. Used by
           automatic frame rate.
  10 CLIPBOARD u32 length, then that many bytes: UTF-8 text copied on the tablet (at most 1 MiB), for the
           PC's clipboard. Only if the answer had "clipboard": true and the hello asked for it.
"""

from __future__ import annotations

import argparse
import collections
import copy
import ctypes
import hashlib
import hmac
import html
import json
import os
import platform
import re
import secrets
import shlex
import shutil
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
from typing import ClassVar

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # in case the embedded Python leaves it out
import splitframe_power as power
import splitframe_security as security

IS_WINDOWS = platform.system() == "Windows"
IS_LINUX = platform.system() == "Linux"
if IS_LINUX:
    import splitframe_linux as linux  # (the Windows setup doesn't include these)
IS_MAC = platform.system() == "Darwin"
if IS_MAC:
    import splitframe_mac as mac
    import splitframe_mac_tray as mac_tray
if IS_LINUX or IS_MAC:
    import splitframe_capture as capture
START_CODE = b"\x00\x00\x00\x01"
TYPE_CONFIG = 1
TYPE_FRAME = 2
TYPE_AUDIO_FORMAT = 3
TYPE_AUDIO_DATA = 4
TYPE_FRAME_TIME = 5
TYPE_PONG = 6
CONGESTED_WAIT = 0.08  # s a frame waited to be sent: the network isn't keeping up (VideoQueue skips at 0.15)
LAG_FLUSH_LIMIT = 1000  # ms behind: pause until the next keyframe (with any bitrate setting)
LAG_FLOOR_SECONDS = 30  # how far back the best lag is looked for
LAG_REPORT_LIMIT = 150  # ms more than the best lag the tablet reported: the network isn't keeping up
# Added to the "ok"/"paired" answer: what this host understands beyond the first protocol.
STREAM_FEATURES = {"lag_reports": True, "decode_reports": True, "clipboard": True}


def stream_features():
    """STREAM_FEATURES as this host has them, for the "ok"/"paired" answer: "clipboard" only when sharing is
    on and works, so a tablet doesn't send what's copied on it to a PC that drops it (--no-clipboard promises
    it isn't shared). And the PC's name, for the tablet's list of paired PCs (over USB it doesn't know it)."""
    return {**STREAM_FEATURES, "clipboard": CLIPBOARD is not None, "pc_name": pc_name()}

# Frame rates automatic frame rate picks from (it takes the highest one the tablet can show and decode).
FPS_STEPS = (240, 165, 144, 120, 90, 72, 60, 50, 40, 30, 24, 20, 15)


def fps_within(limit):
    """The highest step of FPS_STEPS not above `limit` (at least the lowest step)."""
    return next((f for f in FPS_STEPS if f <= limit), FPS_STEPS[-1])


def auto_fps(default, hello):
    """The starting frame rate when the tablet leaves it on auto: the PC's --fps, at most what the tablet's
    screen shows ("refresh") and what it found it can decode at this size before ("max_fps")."""
    fps = default
    for key in ("refresh", "max_fps"):
        try:
            limit = float(hello.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if limit > 0 and limit + 0.5 < fps:  # 59.94 Hz still counts as 60
            fps = fps_within(limit + 0.5)
    return fps
TYPE_CLIPBOARD = 10  # text copied on the PC, for the tablet (and type 10 the other way)
CLIPBOARD_LIMIT = 1 << 20  # bytes of UTF-8: longer text isn't shared
TYPE_NOTICE = 8  # JSON for the app, e.g. {"behind": true}: the network can't keep up with the bitrate

HERE = os.path.dirname(os.path.abspath(__file__))
APP_PACKAGE = "dev.splitframe"
# The app's Android ID before it was renamed (versions up to 0.5.0, called UltraDisplay). Over USB the
# host removes it, so tablets don't keep two copies.
LEGACY_APP_PACKAGE = "dev.ultradisplay"


def bundled_tool(name):
    """A tool the Windows setup ships in the "bin" folder next to this script, else the one on PATH (or None)."""
    path = os.path.join(HERE, "bin", name + (".exe" if IS_WINDOWS else ""))
    return path if os.path.isfile(path) else shutil.which(name)


def host_ms():
    return int(time.monotonic() * 1000)
FLAG_KEYFRAME = 1

# Tried in order when --encoder auto.
ENCODER_CANDIDATES = (
    ["h264_nvenc", "h264_qsv", "h264_amf", "h264_mf", "libx264"]
    if IS_WINDOWS else
    ["h264_vaapi", "libx264"]
    if IS_LINUX else
    ["h264_videotoolbox", "libx264"]
)


# Child processes (ffmpeg, adb, PowerShell) get no console window of their own.
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW

LOG_LINES = collections.deque(maxlen=300)  # recent messages, for the status page
_log_lock = threading.Lock()
_log_file = None


def log(msg):
    """Print a message (when there's a console), keep it for the status page and write it to the log file."""
    line = time.strftime("[%H:%M:%S] ") + msg
    with _log_lock:
        LOG_LINES.append(line)
        if _log_file:
            try:
                _log_file.write(line + "\n")
                _log_file.flush()
            except (OSError, ValueError):
                pass
    if sys.stdout:  # None under pythonw.exe (tray mode)
        try:
            print(line, flush=True)
        except (OSError, ValueError):
            pass


def open_log_file(path):
    """Also write the log to `path`, keeping the previous run's log as <name>.old.log."""
    global _log_file
    os.makedirs(os.path.dirname(path), exist_ok=True)
    old = os.path.splitext(path)[0] + ".old.log"
    try:
        os.replace(path, old)
    except OSError:
        pass
    _log_file = open(path, "w", encoding="utf-8")  # noqa: SIM115 - stays open until the host exits


# --------------------------------------------------------------------------- ffmpeg

# The Mac's encoder otherwise holds 5 or 6 frames (200 ms at 30 fps). probe_encoder turns this off on a Mac
# that can't do it.
VIDEOTOOLBOX_LOW_DELAY = True
VIDEOTOOLBOX_SOFTWARE = False  # pick_encoder turns this on if nothing else works


def encoder_options(encoder, bitrate_bps, fps):
    rate = str(bitrate_bps)
    # Small VBV buffer (~2 frames) keeps per-frame latency low.
    # VAAPI (Intel) turns blocky with so small a buffer; it gets ~12 frames.
    bufsize = str(max(bitrate_bps * (12 if encoder == "h264_vaapi" else 2) // fps, 100_000))
    common = ["-g", str(fps * 2), "-bf", "0", "-b:v", rate, "-maxrate", rate, "-bufsize", bufsize]
    specific = {
        "h264_nvenc": ["-preset", "p1", "-tune", "ull", "-zerolatency", "1", "-rc", "cbr",
                       "-delay", "0", "-rc-lookahead", "0", "-forced-idr", "1"],
        "h264_qsv": ["-preset", "veryfast", "-look_ahead", "0", "-async_depth", "1"],
        "h264_amf": ["-usage", "ultralowlatency", "-quality", "speed", "-rc", "cbr"],
        "h264_mf": ["-hw_encoding", "1", "-scenario", "display_remoting", "-rate_control", "cbr"],
        "h264_videotoolbox": ["-realtime", "1", "-prio_speed", "1"],
        "h264_vaapi": ["-rc_mode", "VBR", "-async_depth", "1"],
        "libx264": ["-preset", "ultrafast", "-tune", "zerolatency"],
    }.get(encoder, [])
    if encoder == "h264_videotoolbox" and VIDEOTOOLBOX_LOW_DELAY:
        return [*specific, "-flags", "+low_delay", *common[:-4]]  # (keeps to the bitrate without a maximum)
    if encoder == "h264_videotoolbox" and VIDEOTOOLBOX_SOFTWARE:
        specific.extend(["-allow_sw", "1"])
    return specific + common


def output_args():
    # FLV gives exact frame boundaries with no added latency (raw H.264 would need the next
    # frame's start code to know the current one ended).
    return ["-an", "-flush_packets", "1", "-flvflags", "no_duration_filesize", "-f", "flv", "pipe:1"]


VAAPI_DEVICE = None  # the graphics chip h264_vaapi works on (/dev/dri/renderD...), found by probe_encoder


def vaapi_args(encoder, device=None):
    """(global options, output options) that bring frames to the encoder's graphics chip."""
    if encoder != "h264_vaapi":
        return [], ["-pix_fmt", "yuv420p"]
    return ["-vaapi_device", device or VAAPI_DEVICE or "/dev/dri/renderD128"], ["-vf", "format=nv12,hwupload"]


def probe_encoder(ffmpeg, encoder):
    global VAAPI_DEVICE, VIDEOTOOLBOX_LOW_DELAY, VIDEOTOOLBOX_SOFTWARE
    VIDEOTOOLBOX_SOFTWARE = False
    if encoder == "h264_videotoolbox":
        for VIDEOTOOLBOX_LOW_DELAY in (True, False):
            if _probe_encoder(ffmpeg, encoder):
                return True
        return False
    if encoder != "h264_vaapi":
        return _probe_encoder(ffmpeg, encoder)
    for device in linux.vaapi_devices():
        if _probe_encoder(ffmpeg, encoder, device):
            VAAPI_DEVICE = device
            return True
    return False


def _probe_encoder(ffmpeg, encoder, device=None):
    before, after = vaapi_args(encoder, device)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error"] + before + [
           "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30", "-frames:v", "5"] + after + ["-c:v", encoder] + encoder_options(encoder, 8_000_000, 30) + output_args()
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           timeout=20, check=False, creationflags=NO_WINDOW)
        return r.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def pick_encoder(ffmpeg, wanted):
    if wanted != "auto":
        if wanted in ("h264_vaapi", "h264_videotoolbox"):
            probe_encoder(ffmpeg, wanted)  # finds the graphics chip, or the options, to use
        return wanted
    for enc in ENCODER_CANDIDATES:
        log(f"Probing encoder {enc}...")
        if probe_encoder(ffmpeg, enc):
            return enc
    if IS_MAC:
        # macOS has an encoder for the processor too; Splitframe.app's ffmpeg has no libx264.
        global VIDEOTOOLBOX_SOFTWARE
        VIDEOTOOLBOX_SOFTWARE = True
        if _probe_encoder(ffmpeg, "h264_videotoolbox"):
            log("This Mac's graphics chip can't encode video now, so the processor does. Expect a slow picture.")
            return "h264_videotoolbox"
    sys.exit("No working H.264 encoder found in ffmpeg. Use a full ffmpeg build (e.g. gyan.dev 'full').")


# For an encoder that replaces another (automatic quality): an extra keyframe 1 s in, after ffmpeg's start-up
# burst, where it can take over (VideoQueue.put).
REPLACEMENT_KEYFRAMES = ["-force_key_frames", "expr:lt(n_forced,2)*gte(t,n_forced)"]  # at 0 s and 1 s
REPLACEMENT_WARMUP = 0.3  # s after its first packet: the burst is over


def build_ffmpeg_cmd(args, encoder, client_w, client_h, replacement=False):
    cmd = [args.ffmpeg, "-hide_banner", "-loglevel", args.ffmpeg_loglevel, "-fflags", "nobuffer"]
    before, after = vaapi_args(encoder)
    cmd += before
    if args.test_pattern:
        # In real time, like a screen. No initial burst (ffmpeg 6.1+ reads the first 0.5 s at once):
        # with automatic quality each new encoder would start with a burst no screen capture has.
        if getattr(args, "test_image", None):  # a still picture, filling the tablet's screen (screenshots)
            cmd += ["-re", "-readrate_initial_burst", "0", "-loop", "1", "-framerate", str(args.fps),
                    "-i", args.test_image, "-vf",
                    f"scale={client_w}:{client_h}:force_original_aspect_ratio=increase,crop={client_w}:{client_h}"
                    + (",format=nv12,hwupload" if before else "")]
            cmd += [] if before else after
        else:
            cmd += ["-re", "-readrate_initial_burst", "0", "-f", "lavfi", "-i",
                    f"testsrc2=size={client_w}x{client_h}:rate={args.fps}"] + after
    elif IS_LINUX or IS_MAC:  # VirtualMonitor writes the frames
        w, h = capture.even_size(client_w, client_h)
        if encoder == "h264_videotoolbox":
            after = ["-pix_fmt", "nv12"]  # as it is: no conversion
        cmd += ["-probesize", "32", "-analyzeduration", "0", "-f", "rawvideo", "-pix_fmt", "nv12",
                "-video_size", f"{w}x{h}", "-framerate", str(args.fps), "-i", "pipe:0"] + after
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
    cmd += ["-c:v", encoder] + encoder_options(encoder, args.bitrate, args.fps)
    return cmd + (REPLACEMENT_KEYFRAMES if replacement else []) + output_args()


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


def pick_output():
    """The monitor to stream when --output isn't given: the virtual display if there is one, else the
    primary monitor (mirroring it). Returns (index, description)."""
    outputs = dxgi_outputs()
    fallback = (outputs[0][0], "the first monitor") if outputs else (0, "the first monitor")
    for i, name, _rect, _rotation in outputs:
        adapter, monitor_id, primary = display_device_info(name)
        if not primary and VIRTUAL_DISPLAY_PATTERN.search(adapter + " " + monitor_id):
            return i, f"the virtual display {name}"
        if primary:
            fallback = (i, f"the main monitor {name} (no virtual display found, so it's mirrored)")
    return fallback


def display_adapters():
    """[(GDI device name, adapter description, attached to the desktop, primary)], also the unused ones."""
    adapters = []
    while True:
        dd = _DISPLAY_DEVICEW(cb=ctypes.sizeof(_DISPLAY_DEVICEW))
        if not ctypes.windll.user32.EnumDisplayDevicesW(None, len(adapters), ctypes.byref(dd), 0):
            return adapters
        adapters.append((dd.DeviceName, dd.DeviceString, bool(dd.StateFlags & 0x1), bool(dd.StateFlags & 0x4)))


def display_place(device_name):
    """[x, y, width, height, refresh] of a monitor on the desktop, or None."""
    dm = _DEVMODEW(dmSize=ctypes.sizeof(_DEVMODEW))
    if ctypes.windll.user32.EnumDisplaySettingsW(device_name, 0xFFFFFFFF, ctypes.byref(dm)):  # ENUM_CURRENT_SETTINGS
        return [dm.dmPositionX, dm.dmPositionY, dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency]
    return None


def place_display(device_name, x, y, width, height, refresh=0):
    """Put a monitor on the desktop, or take it off with a width and height of 0. 0 = success.

    Windows remembers it, also after a restart. Needs no administrator rights."""
    dm = _DEVMODEW(dmSize=ctypes.sizeof(_DEVMODEW))
    dm.dmPositionX, dm.dmPositionY = x, y
    dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency = width, height, refresh
    # DM_POSITION | DM_PELSWIDTH | DM_PELSHEIGHT, and DM_DISPLAYFREQUENCY if given
    dm.dmFields = 0x20 | 0x80000 | 0x100000 | (0x400000 if refresh else 0)
    change = ctypes.windll.user32.ChangeDisplaySettingsExW
    change.restype = ctypes.c_long
    result = change(device_name, ctypes.byref(dm), None, 0x1 | 0x10000000, None)  # CDS_UPDATEREGISTRY | CDS_NORESET
    return result or change(None, None, None, 0, None)  # apply it


def extend_desktop():
    """Windows' own "Extend these displays" (Win+P): turns on every monitor it knows. 0 = success."""
    return ctypes.windll.user32.SetDisplayConfig(0, None, 0, None, 0x80 | 0x4)  # SDC_APPLY | SDC_TOPOLOGY_EXTEND


class TabletMonitor:
    """The Virtual Display Driver's monitor, on the desktop only while a tablet shows it.

    The driver's monitor is always plugged in. Left on without a tablet, it's a screen nobody can see,
    where windows and the mouse pointer get lost. Only this driver's monitor is touched, and never the
    main or the only one."""

    ADAPTER = re.compile(r"virtual display driver|mttvdd", re.IGNORECASE)
    LINGER = 5.0  # seconds it stays after a tablet leaves: turning the tablet reconnects, as do short dropouts
    RETRY = 10.0  # while it's the main or only monitor, seconds until it's checked again

    def __init__(self, state_path):
        self.state_path = state_path  # where it was on the desktop, to put it back there
        self.lock = threading.RLock()
        self.users = set()
        self.timer = None
        self.left_on = False  # it's the main or only monitor, so it stays: with the laptop's lid closed, say

    def _ours(self):
        return [a for a in display_adapters() if self.ADAPTER.search(a[1])]

    def acquire(self, user):
        """A tablet connected: turn the monitor on if it's off."""
        with self.lock:
            self.users.add(user)
            if self.timer:
                self.timer.cancel()
                self.timer = None
            self._turn_on()

    def release(self, user):
        """The tablet left: turn the monitor off soon, unless one connects again."""
        with self.lock:
            if user not in self.users:
                return
            self.users.discard(user)
            if not self.users and not self.timer:
                self._turn_off_in(self.LINGER)

    def _turn_off_in(self, seconds):
        self.timer = threading.Timer(seconds, self.turn_off)
        self.timer.daemon = True
        self.timer.start()

    def turn_off(self):
        """Take the monitor off the desktop now, unless a tablet uses it."""
        with self.lock:
            if self.timer:
                self.timer.cancel()
                self.timer = None
            if self.users:
                return
            adapters = display_adapters()
            was_left_on, self.left_on = self.left_on, False
            for name, adapter, attached, primary in adapters:
                if not attached or not self.ADAPTER.search(adapter):
                    continue
                if primary or not any(a[2] and not self.ADAPTER.search(a[1]) for a in adapters):
                    if not was_left_on:
                        log(f"Monitor: leaving {name} on, as it's the main monitor.")
                    self.left_on = True
                    continue
                place = display_place(name)
                result = place_display(name, 0, 0, 0, 0)
                if result != 0:
                    log(f"Monitor: Windows didn't turn the tablet's monitor off (code {result}).")
                    continue
                if place:
                    self._save(name, place)
                log("Monitor: turned the tablet's monitor off until a tablet connects.")
            if self.left_on:  # until the laptop's lid opens, or another monitor is the main one
                self._turn_off_in(self.RETRY)

    def _turn_on(self):
        ours = self._ours()
        if not ours or any(attached for _name, _adapter, attached, _primary in ours):
            return
        saved_name, place = self._load()
        if place is None:  # to the right of the others
            others = [p for p in (display_place(a[0]) for a in display_adapters() if a[2]) if p]
            place = [max((p[0] + p[2] for p in others), default=0), 0, 1920, 1080, 0]
        names = sorted((a[0] for a in ours), key=lambda name: name != saved_name)  # (stable: the saved one first)
        for name in names:
            for refresh in dict.fromkeys((place[4], 0)):
                if place_display(name, *place[:4], refresh) == 0 and self._wait_on():
                    log("  Monitor: turned the tablet's monitor on.")
                    return
        result = extend_desktop()
        if result == 0 and self._wait_on():
            log("  Monitor: turned the tablet's monitor on (by extending the desktop).")
        else:
            log(f"  Monitor: couldn't turn the tablet's monitor on (code {result}). In Windows' Settings > System > "
                "Display, choose \"Extend these displays\", then reconnect.")

    def _wait_on(self):
        """Whether the monitor came on. Then also waits a moment until it can be captured."""
        deadline = time.monotonic() + 3
        while True:
            attached = {name for name, _adapter, on, _primary in self._ours() if on}
            if any(output[1] in attached for output in dxgi_outputs()):
                return True
            if time.monotonic() > deadline:
                return bool(attached)
            time.sleep(0.1)

    def _save(self, name, place):
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            with open(self.state_path, "w", encoding="utf-8") as f:
                json.dump({"name": name, "place": place}, f)
        except OSError as e:
            log(f"Monitor: couldn't save its place ({e}).")

    def _load(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                state = json.load(f)
            place = [int(v) for v in state["place"]]
            if len(place) == 5 and place[2] > 0 and place[3] > 0:
                return str(state["name"]), place
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None, None


TABLET_MONITOR = None  # TabletMonitor on Windows, unless the options say which monitor to stream


AWAKE = None  # power.KeepAwake


def set_lid_closed(on):
    """The user's choice on the status page or in the icon's menu: keep working with the lid closed."""
    log("Lid: " + ("keep working with it closed, while a tablet is connected." if on else "closing it works as usual."))
    path = settings_file()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"lid_closed": on}, f)
    except OSError as e:
        log(f"Lid: couldn't save the choice ({e}).")
    AWAKE.set_lid_closed(on)


def saved_lid_closed():
    try:
        with open(settings_file(), encoding="utf-8") as f:
            return json.load(f).get("lid_closed") is True
    except (OSError, ValueError, AttributeError):
        return False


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
    backup = path + ".splitframe.bak"
    if not os.path.exists(backup) and not os.path.exists(path + ".ultradisplay.bak"):  # keep the original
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

    def __init__(self, rect, device=None):
        self.rect = rect
        self.device = device  # the monitor's name, to notice when it moves on the desktop
        self.checked = time.monotonic()
        self.user32 = ctypes.windll.user32
        self.pen_device = None  # created on first pen event
        self.pen_stroke = None  # [samples, max pressure] of the stroke being drawn, for the log
        self.pen_strokes = 0
        self.keys_down = {}  # vk -> extended, so nothing stays held if the tablet disconnects
        self.buttons_down = set()  # the same for mouse buttons (e.g. a touch drag cut off by a dropped link)

    def close(self):
        if self.pen_device:
            self.pen_device.close()
            self.pen_device = None
        for vk, extended in list(self.keys_down.items()):
            self.key(vk, False, extended)
        for button in list(self.buttons_down):
            self.button(button, False)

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
        now = time.monotonic()
        if self.device and now - self.checked > 1:
            # It moves when another monitor goes, e.g. the laptop's own as its lid closes.
            self.checked = now
            place = display_place(self.device)
            if place and place[2] and place[3]:
                self.rect = (place[0], place[1], place[0] + place[2], place[1] + place[3])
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
            if down:
                self.buttons_down.add(button)
            else:
                self.buttons_down.discard(button)

    def wheel(self, vertical, horizontal):
        if vertical:
            self._send(data=vertical, flags=self.WHEEL)
        if horizontal:
            self._send(data=horizontal, flags=self.HWHEEL)

    def pen(self, nx, ny, pressure, tilt_x, tilt_y, flags):
        want_mouse = bool(flags & PEN_AS_MOUSE)
        if self.pen_device is None or want_mouse != isinstance(self.pen_device, PenAsMouse):
            if self.pen_device is not None:
                self.pen_device.close()
            self.pen_device = None
            if not want_mouse:
                try:
                    self.pen_device = SyntheticPen()
                    log("  Pen: injecting as a Windows Ink pen (pressure + tilt).")
                except OSError as e:
                    log(f"  Pen: synthetic pen unavailable ({e}); falling back to mouse (no pressure).")
            elif self.pen_device is None:
                log("  Pen: driving the mouse (the tablet's pen setting is 'mouse'; no pressure).")
            if self.pen_device is None:
                self.pen_device = PenAsMouse(self)
        self.log_pen_stroke(pressure, flags)
        self.last_normalized = (nx, ny)
        x, y = self.to_screen(nx, ny)
        self.pen_device.update(x, y, pressure, tilt_x, tilt_y, flags)

    def log_pen_stroke(self, pressure, flags):
        """Logs the first few strokes, so the log shows whether the pen touched and with what pressure."""
        if flags & PEN_CONTACT:
            if self.pen_stroke is None:
                self.pen_stroke = [0, 0]
            self.pen_stroke[0] += 1
            self.pen_stroke[1] = max(self.pen_stroke[1], pressure)
        elif self.pen_stroke is not None:
            samples, top = self.pen_stroke
            self.pen_stroke = None
            self.pen_strokes += 1
            if self.pen_strokes <= 3:
                log(f"  Pen: stroke of {samples} samples, highest pressure {top * 100 // 65535}%"
                    + (" (the tablet reports no pressure)" if top == 0 else "") + ".")


PEN_CONTACT, PEN_BARREL, PEN_ERASER, PEN_IN_RANGE, PEN_AS_MOUSE = 1, 2, 4, 8, 16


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
        # Counted from the corner of all monitors together, which isn't 0, 0 when one is left of or above the main one.
        pi.ptPixelLocation.x = x - self.user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
        pi.ptPixelLocation.y = y - self.user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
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
    """The pen drives the mouse (no pressure): chosen on the tablet, or the fallback for old Windows."""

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
                                  (PEN_ERASER, "eraser"), (PEN_IN_RANGE, "in-range"),
                                  (PEN_AS_MOUSE, "as-mouse")) if flags & bit]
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
    return WindowsInput(rect, name)


# --------------------------------------------------------------------------- clipboard

class WindowsClipboard:
    """The PC's clipboard, as text."""

    CF_UNICODETEXT = 13

    def __init__(self):
        from ctypes import wintypes
        u = self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        k = self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        for fn, args, res in [
            (u.OpenClipboard, [wintypes.HWND], wintypes.BOOL), (u.CloseClipboard, [], wintypes.BOOL),
            (u.EmptyClipboard, [], wintypes.BOOL), (u.GetClipboardSequenceNumber, [], wintypes.DWORD),
            (u.GetClipboardData, [wintypes.UINT], wintypes.HANDLE),
            (u.SetClipboardData, [wintypes.UINT, wintypes.HANDLE], wintypes.HANDLE),
            (u.IsClipboardFormatAvailable, [wintypes.UINT], wintypes.BOOL),
            (u.RegisterClipboardFormatW, [wintypes.LPCWSTR], wintypes.UINT),
            (k.GlobalAlloc, [wintypes.UINT, ctypes.c_size_t], wintypes.HANDLE),
            (k.GlobalLock, [wintypes.HANDLE], ctypes.c_void_p), (k.GlobalUnlock, [wintypes.HANDLE], wintypes.BOOL),
            (k.GlobalSize, [wintypes.HANDLE], ctypes.c_size_t), (k.GlobalFree, [wintypes.HANDLE], wintypes.HANDLE),
        ]:
            fn.argtypes, fn.restype = args, res
        # Set by apps (password managers, for example) whose copies shouldn't leave the PC.
        self.private = u.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")
        self.cloud = u.RegisterClipboardFormatW("CanUploadToCloudClipboard")

    def sequence(self):
        return self.user32.GetClipboardSequenceNumber()

    def _open(self):
        for _ in range(10):  # another app may have it open for a moment
            if self.user32.OpenClipboard(None):
                return True
            time.sleep(0.02)
        return False

    def get_text(self):
        """The copied text; None if there's none, the clipboard is busy, or the app that copied it asked
        for it not to be shared (as for Windows' cloud clipboard)."""
        u = self.user32
        if not self._open():
            return None
        try:
            if u.IsClipboardFormatAvailable(self.private):
                return None
            if u.IsClipboardFormatAvailable(self.cloud):
                allowed = self._read(u.GetClipboardData(self.cloud), lambda p, n: ctypes.string_at(p, min(n, 4)))
                if allowed is not None and allowed[:4] == b"\0\0\0\0":
                    return None
            text = self._read(u.GetClipboardData(self.CF_UNICODETEXT), lambda p, n: ctypes.wstring_at(p, n // 2))
            return text.split("\0", 1)[0] if text is not None else None
        finally:
            u.CloseClipboard()

    def _read(self, handle, read):
        if not handle:
            return None
        k = self.kernel32
        pointer = k.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return read(pointer, k.GlobalSize(handle))
        finally:
            k.GlobalUnlock(handle)

    def set_text(self, text):
        u, k = self.user32, self.kernel32
        data = text.encode("utf-16-le") + b"\0\0"
        if not self._open():
            return False
        try:
            u.EmptyClipboard()
            handle = k.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
            pointer = k.GlobalLock(handle) if handle else None
            if not pointer:
                return False
            ctypes.memmove(pointer, data, len(data))
            k.GlobalUnlock(handle)
            if not u.SetClipboardData(self.CF_UNICODETEXT, handle):
                k.GlobalFree(handle)  # still ours: Windows takes it only when that works
                return False
            return True
        finally:
            u.CloseClipboard()


class FileClipboard:
    """A text file standing in for the clipboard (--clipboard-file), for tests on any OS."""

    def __init__(self, path):
        self.path = path

    def sequence(self):
        try:
            st = os.stat(self.path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def get_text(self):
        try:
            with open(self.path, encoding="utf-8", newline="") as f:
                return f.read()
        except (OSError, ValueError):
            return None

    def set_text(self, text):
        with open(self.path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return True


class ClipboardShare:
    """Text copied on the PC goes to the tablet, and text copied on the tablet to the PC.

    Only what's copied after the host started is shared. Lines end in \n between the two; the PC's
    clipboard gets \r\n. What one side just got isn't sent back to it."""

    POLL_SECONDS = 0.3

    def __init__(self, backend):
        self.backend = backend
        self.lock = threading.Lock()
        self.seen = backend.sequence()
        self.last = None  # the text both sides have, as far as the host knows

    @staticmethod
    def _plain(text):
        return text.replace("\r\n", "\n")

    def poll(self):
        """Text newly copied on the PC, to send; or None."""
        sequence = self.backend.sequence()
        with self.lock:
            if sequence == self.seen:
                return None
            self.seen = sequence
        text = self.backend.get_text()
        if not text:
            return None
        text = self._plain(text)
        if len(text.encode("utf-8")) > CLIPBOARD_LIMIT:
            log("Clipboard: the copied text is over 1 MB; not sending it to the tablet.")
            return None
        with self.lock:
            if text == self.last:
                return None
            self.last = text
        return text

    def from_tablet(self, text):
        """Puts text copied on the tablet on the PC's clipboard. False if it couldn't."""
        text = self._plain(text)
        with self.lock:
            if text == self.last:
                return True
            self.last = text
        return self.backend.set_text(text.replace("\n", "\r\n"))


def make_clipboard(args):
    if args.no_clipboard:
        return None
    if args.clipboard_file:
        return ClipboardShare(FileClipboard(args.clipboard_file))
    if IS_WINDOWS:
        try:
            return ClipboardShare(WindowsClipboard())
        except (OSError, AttributeError) as e:
            log(f"Clipboard sharing is off: {e}")
    if IS_LINUX and not args.test_pattern:
        try:
            return ClipboardShare(linux.KlipperClipboard(wait=30 if args.tray else 0))
        except (OSError, linux.CaptureError) as e:
            log(f"Clipboard sharing is off: {e}.")
    if IS_MAC and not args.test_pattern:
        try:
            return ClipboardShare(mac.MacClipboard())
        except OSError as e:
            log(f"Clipboard sharing is off: {e}.")
    return None


CLIPBOARD = None  # ClipboardShare, or None when it's off (--no-clipboard) or unavailable
PC_NAME = None  # --pc-name: the name tablets see, instead of the PC's own


def pc_name():
    name = PC_NAME or socket.gethostname()
    return name[:-len(".local")] if IS_MAC and name.endswith(".local") else name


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
        self.objects = []
        self.client = None
        try:
            self._open()
        except Exception:
            self.close()  # release what was opened before the failure
            raise

    def _open(self):
        pp = ctypes.POINTER(ctypes.c_void_p)
        ole32 = ctypes.windll.ole32
        ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED, on this (the audio) thread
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
        if self.client:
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
        due = round((time.monotonic() - self.start) * self.rate) - self.sent_frames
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


# --------------------------------------------------------------------------- QR codes (for the app link)

# Error correction level M, versions 1-10: (EC codewords per block, [(block count, data codewords), ...]).
_QR_BLOCKS_M = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]),
    5: (24, [(2, 43)]), 6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]),
    9: (22, [(3, 36), (2, 37)]), 10: (26, [(4, 43), (1, 44)]),
}
_QR_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
             7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}
_QR_MASKS = [
    lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0, lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0, lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
]


def _gf_mul(x, y):
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_remainder(data, degree):
    divisor = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            divisor[j] = _gf_mul(divisor[j], root)
            if j + 1 < degree:
                divisor[j] ^= divisor[j + 1]
        root = _gf_mul(root, 2)
    result = [0] * degree
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


def qr_matrix(text, mask=None):
    """QR code (byte mode, error correction M) as rows of booleans (True = dark), without a quiet zone."""
    data = text.encode()
    for version in range(1, 11):
        ec_len, groups = _QR_BLOCKS_M[version]
        capacity = sum(n * k for n, k in groups)
        count_bits = 8 if version < 10 else 16
        if 4 + count_bits + 8 * len(data) <= capacity * 8:
            break
    else:
        raise ValueError("text too long for a QR code here")

    bits = [0, 1, 0, 0] + [(len(data) >> i) & 1 for i in range(count_bits - 1, -1, -1)]
    for byte in data:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, capacity * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    codewords = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(codewords) < capacity:
        codewords.append(pad)
        pad ^= 0xEC ^ 0x11

    blocks, pos = [], 0
    for n, k in groups:
        for _ in range(n):
            blocks.append(codewords[pos:pos + k])
            pos += k
    ecc = [_rs_remainder(b, ec_len) for b in blocks]
    final = [b[i] for i in range(max(map(len, blocks))) for b in blocks if i < len(b)]
    final += [e[i] for i in range(ec_len) for e in ecc]

    size = version * 4 + 17
    dark = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def put(x, y, value):
        dark[y][x] = value
        reserved[y][x] = True

    for i in range(size):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                if 0 <= cx + dx < size and 0 <= cy + dy < size:
                    put(cx + dx, cy + dy, max(abs(dx), abs(dy)) not in (2, 4))
    align = _QR_ALIGN[version]
    for i, ax in enumerate(align):
        for j, ay in enumerate(align):
            if (i, j) in ((0, 0), (0, len(align) - 1), (len(align) - 1, 0)):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    put(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)

    def draw_format(m):
        value = m  # error correction level M is 00
        rem = value
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        fmt = ((value << 10) | rem) ^ 0x5412
        bit = [(fmt >> i) & 1 == 1 for i in range(15)]
        for i in range(6):
            put(8, i, bit[i])
        put(8, 7, bit[6])
        put(8, 8, bit[7])
        put(7, 8, bit[8])
        for i in range(9, 15):
            put(14 - i, 8, bit[i])
        for i in range(8):
            put(size - 1 - i, 8, bit[i])
        for i in range(8, 15):
            put(8, size - 15 + i, bit[i])
        put(8, size - 8, True)

    draw_format(0)  # reserve the area; redrawn with the real mask below
    if version >= 7:
        rem = version
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        ver = (version << 12) | rem
        for i in range(18):
            a, b = size - 11 + i % 3, i // 3
            put(a, b, (ver >> i) & 1 == 1)
            put(b, a, (ver >> i) & 1 == 1)

    i = 0
    total = len(final) * 8
    for right in range(size - 1, 0, -2):
        if right <= 6:
            right -= 1
        upward = ((right + 1) & 2) == 0
        for vert in range(size):
            y = size - 1 - vert if upward else vert
            for x in (right, right - 1):
                if not reserved[y][x] and i < total:
                    dark[y][x] = (final[i >> 3] >> (7 - (i & 7))) & 1 == 1
                    i += 1

    def masked(m):
        f = _QR_MASKS[m]
        grid = [[dark[y][x] ^ (not reserved[y][x] and f(x, y)) for x in range(size)] for y in range(size)]
        saved = [row[:] for row in dark]
        dark[:] = grid
        draw_format(m)
        grid = [row[:] for row in dark]
        dark[:] = saved
        return grid

    if mask is None:
        mask = min(range(8), key=lambda m: _qr_penalty(masked(m)))
    return masked(mask)


def _qr_penalty(grid):
    size = len(grid)
    score = 0
    lines = ["".join("1" if v else "0" for v in row) for row in grid]
    lines += ["".join("1" if grid[y][x] else "0" for y in range(size)) for x in range(size)]
    for line in lines:
        for run in re.findall(r"0{5,}|1{5,}", line):
            score += len(run) - 2
        padded = "0000" + line + "0000"
        score += 40 * (len(re.findall(r"(?=10111010000)", padded)) + len(re.findall(r"(?=00001011101)", padded)))
    for y in range(size - 1):
        for x in range(size - 1):
            if grid[y][x] == grid[y][x + 1] == grid[y + 1][x] == grid[y + 1][x + 1]:
                score += 3
    dark = sum(map(sum, grid))
    score += 10 * (abs(dark * 20 - size * size * 10) // (size * size))
    return score


def qr_text(text):
    """The QR code as text lines of half blocks: each line shows two rows of modules, light on dark
    terminal background (light modules are drawn), with a quiet zone around it."""
    grid = qr_matrix(text)
    quiet = 4
    size = len(grid) + 2 * quiet

    def light(x, y):
        x -= quiet
        y -= quiet
        return not (0 <= x < len(grid) and 0 <= y < len(grid) and grid[y][x])

    lines = []
    for y in range(0, size, 2):
        line = ""
        for x in range(size):
            top, bottom = light(x, y), y + 1 < size and light(x, y + 1)
            line += "\u2588" if top and bottom else "\u2580" if top else "\u2584" if bottom else " "
        lines.append(line)
    return lines


def qr_svg(text, quiet=4):
    """The QR code as an SVG image: dark modules on white, with a quiet zone around it."""
    grid = qr_matrix(text)
    size = len(grid) + 2 * quiet
    path = "".join(f"M{x + quiet} {y + quiet}h1v1h-1z"
                   for y, row in enumerate(grid) for x, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges">'
            f'<rect width="{size}" height="{size}" fill="#fff"/><path d="{path}" fill="#000"/></svg>')


# --------------------------------------------------------------------------- handing out the app

PLAY_PAGE = "https://play.google.com/store/apps/details?id="


class AppPackage:
    """The Android app (APK) this host gives to tablets: over HTTP to a browser, or over USB with adb.

    Its version comes from app.json next to the APK ({"versionCode": 101, "versionName": "0.1.1"}), which the
    Windows setup writes. Without it the APK can still be downloaded, but isn't offered as an update.

    A release's setup also writes "releaseUrl", where the same APK is on GitHub, and its "sha256". When this
    APK has that hash, [release_url] is set: the QR code then leads there, over HTTPS, so a first install
    can't be swapped on the way, as the PC's plain-HTTP download could.

    Once the app is on Google Play, the setups come without an APK, and app.json has only "playUrl", the app's
    page there. [play_url] is then set, and an APK left from an older version isn't handed out.
    """

    def __init__(self, path):
        self.path = path if path and os.path.isfile(path) else None
        self.version_code = 0
        self.version_name = ""
        self.release_url = ""
        self.play_url = ""
        try:
            with open(os.path.join(os.path.dirname(path), "app.json"), encoding="utf-8") as f:
                url = str(json.load(f).get("playUrl") or "")
            if url.startswith(PLAY_PAGE):
                self.play_url, self.path = url, None
        except (OSError, TypeError, ValueError, AttributeError):
            pass
        if self.path:
            try:
                with open(os.path.join(os.path.dirname(self.path), "app.json"), encoding="utf-8") as f:
                    meta = json.load(f)
                self.version_code = int(meta.get("versionCode") or 0)
                self.version_name = str(meta.get("versionName") or "")
                url = str(meta.get("releaseUrl") or "")
                digest = str(meta.get("sha256") or "").lower()
                if url.startswith("https://github.com/") and digest and digest == file_sha256(self.path):
                    self.release_url = url
            except (OSError, ValueError, AttributeError):
                pass

    @property
    def file_name(self):
        return f"Splitframe-{self.version_name}.apk" if self.version_name else "Splitframe.apk"


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def page_font():
    """The font of the pages below, Public Sans (SIL Open Font License, fonts/OFL.txt). None if the file is
    missing: the pages then use the system's font."""
    try:
        with open(os.path.join(HERE, "fonts", "PublicSans.ttf"), "rb") as f:
            return f.read()
    except OSError:
        return None


# The app's icon for the pages below (docs/images/logo.svg), as an address that holds the picture itself.
LOGO = "data:image/svg+xml," + urllib.parse.quote(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 108 108"><rect width="108" height="108" fill="#0A0A0A"/>'
    '<g transform="translate(-21.6,-23.8) scale(1.4)"><path fill="#FFF" d="M25,36h44v30H25z"/>'
    '<path fill="#D7182A" d="M28,39h38v24H28z"/><path fill="#FFF" d="M44,66h6v5h-6zM36,71h22v3H36z"/>'
    '<path fill="#0A0A0A" d="M63,46h22v30H63z"/><path fill="#FFF" d="M65,48h18v26H65z"/>'
    '<path fill="#0A0A0A" d="M67,50h14v22H67z"/><path fill="#D7182A" d="M76,50h5L72,72h-5z"/></g></svg>')

APP_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark light">
<title>Splitframe</title>
<style>
 @font-face {{ font-family: "Public Sans"; src: url("PublicSans.ttf"); font-weight: 100 900; font-display: swap; }}
 /* The app's look, "refined noir": a near-black page, rounded shapes, red only for the main action. */
 :root {{ --bg: #0e0e10; --ink: #f4f4f5; --hint: #a1a1aa; --surface: #232328; --red: #d7182a; --red-pressed: #b01423; }}
 @media (prefers-color-scheme: light) {{ :root {{ --bg: #f4f2ee; --ink: #18181b; --hint: #5e5a53; --surface: #e6e2da; }} }}
 * {{ box-sizing: border-box; }}
 body {{ font: 17px/1.5 "Public Sans", system-ui, sans-serif; max-width: 34em; margin: 0 auto; padding: 1.6em 1.4em;
        background: var(--bg); color: var(--ink); }}
 .brand {{ font-weight: 600; display: flex; align-items: center; gap: 10px; }}
 .brand::before {{ content: ""; width: 30px; height: 30px; background: url("{logo}") center / cover; border-radius: 7px; }}
 h1 {{ font: 700 2.1em/1.15 "Public Sans", system-ui, sans-serif; margin: .9em 0 .2em; letter-spacing: -.01em; }}
 .muted {{ color: var(--hint); }}
 a.button {{ display: block; text-align: center; margin: 1.4em 0; padding: .9em; background: var(--red);
            color: #fff; font-weight: 600; font-size: 1.05em; border-radius: 12px; text-decoration: none; }}
 a.button:active {{ background: var(--red-pressed); }}
 ol {{ padding-left: 1.3em; }} li {{ margin: .45em 0; }} li::marker {{ color: var(--hint); font-weight: 600; }}
 code {{ background: var(--surface); padding: .1em .35em; border-radius: 6px; }}
</style></head><body>
<div class="brand">Splitframe</div>
<h1>Get the app</h1>
<p class="muted">Turns this tablet into a second screen for <b>{host}</b>.</p>
{body}
</body></html>
"""

APP_PAGE_DOWNLOAD = """<a class="button" href="/{file}" download="{file}">Download the app{version}</a>
<ol>
 <li>Tap <b>Download the app</b>. If the browser warns about the file, choose <b>Download anyway</b>.</li>
 <li>Open the downloaded file. If Android asks, allow your browser to <b>install unknown apps</b>,
     then go back and tap <b>Install</b>.</li>
 <li>Open <b>Splitframe</b>: <b>{host}</b> shows up in its list. Tap it.</li>
</ol>
<p class="muted">Updates: Splitframe offers them itself, at the top of its screen, and checks them before
installing.
Splitframe was called <b>UltraDisplay</b> until version 0.5.0: if the tablet still has UltraDisplay,
uninstall it once you have Splitframe.</p>"""

APP_PAGE_PLAY = """<a class="button" href="{url}">Get it on Google Play</a>
<p>Then open <b>Splitframe</b>: <b>{host}</b> shows up in its list. Tap it.</p>"""

APP_PAGE_MISSING = """<p>This PC doesn't have the app to hand out. Install Splitframe on the PC with its setup program
(it includes the app), or start the host with <code>--apk PATH</code>.</p>"""


def serve_http(conn, request_line, app):
    """Answer one plain HTTP request on the stream port: the download page, its font, the APK, or app.json."""
    conn.settimeout(10)
    head = bytearray()
    while b"\r\n\r\n" not in head and b"\n\n" not in head:  # skip the request headers
        chunk = conn.recv(1024)
        if not chunk or len(head) > 16384:
            break
        head += chunk
    parts = request_line.decode("latin-1").split()
    method = parts[0] if parts else "GET"
    path = parts[1].split("?")[0] if len(parts) > 1 else "/"
    host = html.escape(pc_name())
    file_size = 0
    font = page_font() if path == "/PublicSans.ttf" else None
    if path == "/" or path == "/index.html":
        if app.path:
            version = f" ({html.escape(app.version_name)})" if app.version_name else ""
            body = APP_PAGE_DOWNLOAD.format(file=app.file_name, version=version, host=host)
        elif app.play_url:
            body = APP_PAGE_PLAY.format(url=html.escape(app.play_url), host=host)
        else:
            body = APP_PAGE_MISSING
        status, ctype, data = "200 OK", "text/html; charset=utf-8", APP_PAGE.format(
            logo=LOGO, host=host, body=body).encode()
    elif path == "/app.json":
        status, ctype = "200 OK", "application/json"
        data = json.dumps({"versionCode": app.version_code, "versionName": app.version_name,
                           "available": bool(app.path)}).encode()
    elif font:
        status, ctype, data = "200 OK", "font/ttf", font
    elif app.path and path.endswith(".apk"):
        status, ctype, data = "200 OK", "application/vnd.android.package-archive", None
        file_size = os.path.getsize(app.path)
    else:
        status, ctype, data = "404 Not Found", "text/plain", b"Not found\n"
    headers = [f"HTTP/1.1 {status}", f"Content-Type: {ctype}",
               f"Content-Length: {file_size if data is None else len(data)}",
               "Cache-Control: no-store", "Connection: close"]
    if data is None:
        headers.append(f'Content-Disposition: attachment; filename="{app.file_name}"')
    conn.sendall(("\r\n".join(headers) + "\r\n\r\n").encode())
    if method == "HEAD":
        return
    if data is not None:
        conn.sendall(data)
    else:
        with open(app.path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                conn.sendall(chunk)
        try:
            peer = conn.getpeername()
        except OSError:
            peer = None
        peer = peer[0] if isinstance(peer, tuple) else "a tablet"
        log(f"Sent the app ({app.file_name}) to {peer}.")


def adb_installed_app(adb, serial):
    """(versionCode, installer) of the app on a USB-connected device: (0, None) if it isn't installed; the
    installer is the package that installed it (com.android.vending for Google Play), None if unknown."""
    r = subprocess.run([adb, "-s", serial, "shell", "dumpsys", "package", APP_PACKAGE], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=20, check=False, creationflags=NO_WINDOW)
    m = re.search(r"versionCode=(\d+)", r.stdout)
    if not m:
        return 0, None
    installer = re.search(r"installerPackageName=(\S+)", r.stdout)
    return int(m.group(1)), installer.group(1) if installer and installer.group(1) != "null" else None


def adb_remove_legacy_app(adb, serial):
    """Uninstall the app from before the rename (UltraDisplay, dev.ultradisplay). True if it was there."""
    r = subprocess.run([adb, "-s", serial, "shell", "pm", "list", "packages", LEGACY_APP_PACKAGE],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20, check=False,
                       creationflags=NO_WINDOW)
    if f"package:{LEGACY_APP_PACKAGE}" not in r.stdout.split():
        return False
    r = subprocess.run([adb, "-s", serial, "uninstall", LEGACY_APP_PACKAGE], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=120, check=False, creationflags=NO_WINDOW)
    ok = "Success" in r.stdout + r.stderr
    log(f"USB: {'removed' if ok else 'could not remove'} the old UltraDisplay app from {serial} "
        "(Splitframe was called UltraDisplay before 0.5.1).")
    return ok


# Stores that update the app themselves: the PC doesn't install over their copy.
STORE_INSTALLERS = {"com.android.vending": "Google Play"}


def adb_install_app(adb, serial, app):
    """Install the app on a USB-connected device, or update an older one. Returns True if it did."""
    if not app.path:
        return False
    installed, installer = adb_installed_app(adb, serial)
    if installer in STORE_INSTALLERS:
        # Updated by the store, and maybe signed with the store's key: installing over it would fail, or
        # (below) replace it with another build.
        if app.version_code and installed < app.version_code:
            log(f"USB: the app on {serial} comes from {STORE_INSTALLERS[installer]}, so this PC leaves "
                f"updating it to the store (this PC has version {app.version_name}).")
        return False
    if installed and (not app.version_code or installed >= app.version_code):
        return False
    log(f"USB: {'updating' if installed else 'installing'} the Splitframe app on {serial}"
        + (f" (version {app.version_name})" if app.version_name else "") + "...")
    STATUS.set_usb(serial, "updating the app" if installed else "installing the app")

    def install():
        r = subprocess.run([adb, "-s", serial, "install", "-r", app.path], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=300, check=False, creationflags=NO_WINDOW)
        return r.returncode == 0 and "Success" in r.stdout + r.stderr, (r.stdout + r.stderr).strip(), r.returncode

    ok, output, code = install()
    if not ok and installed and ("UPDATE_INCOMPATIBLE" in output or "SIGNATURES" in output):
        # The tablet's app is signed with another key: releases before 0.4.0 used a public one. Android
        # can't update across keys, so replace it. Only the app's settings are lost.
        log("USB: the app on the tablet is signed with a different key (versions before 0.4.0 were); "
            "replacing it. Its settings go back to the defaults.")
        subprocess.run([adb, "-s", serial, "uninstall", APP_PACKAGE], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=120, check=False, creationflags=NO_WINDOW)
        ok, output, code = install()
    if ok:
        log("USB: app installed.")
        return True
    reason = output.splitlines()[-1] if output else f"exit code {code}"
    log(f"USB: couldn't install the app: {reason}")
    notify("Couldn't install the app", f"On the tablet over USB: {reason}"[:250])
    if "UPDATE_INCOMPATIBLE" in output or "SIGNATURES" in output:
        log("USB: the app on the tablet comes from a different build. Uninstall it there, then reconnect.")
    elif "USER_RESTRICTED" in output or "ABORTED" in output:
        log("USB: the tablet refused. Some tablets (e.g. Xiaomi) need 'Install via USB' turned on in Developer "
            "options, or ask for confirmation on screen.")
    return False


def print_app_link(ips, port, app):
    """Tell the user how to get the app onto a tablet: a link and, in a console, a QR code for it."""
    if not (app.path or app.play_url) or not ips:
        return
    url = f"http://{ips[0]}:{port}/"
    show_qr = sys.stdout.isatty() and enable_console_colors()
    if app.play_url:
        log("The app for the tablet is on Google Play: " + ("scan this code with its camera" if show_qr else
            f"open {app.play_url} on it") + ".")
    elif app.release_url:
        log("To install the app on a tablet, " + ("scan this code with its camera" if show_qr else
            f"open {app.release_url} in its browser") + ": it downloads the app from GitHub, encrypted.")
    else:
        log(f"To install the app on a tablet, open {url} in the tablet's browser"
            + (" or scan this code with its camera:" if show_qr else "."))
    if show_qr:
        # Light modules on black, whatever the console's colours: scanners need a light quiet zone.
        for line in qr_text(app.play_url or app.release_url or url):
            print("    \x1b[97;40m" + line + "\x1b[0m")
        sys.stdout.flush()
    if app.play_url:
        return
    if app.release_url:
        log(f"  Without internet on the tablet, open {url} in its browser instead (not encrypted: only on a "
            f"network you trust).")
    if len(ips) > 1:
        log("  (If the tablet can't open it, try " + ", ".join(f"http://{ip}:{port}/" for ip in ips[1:]) + ")")
    log("  Over USB (with USB debugging on) the app is installed automatically.")


def enable_console_colors():
    """Turn on ANSI colour codes in the Windows console. True if colours can be used."""
    if not IS_WINDOWS:
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x4))  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except (AttributeError, OSError):
        return False


# --------------------------------------------------------------------------- sessions

class VideoQueue:
    """Encoded video waiting to be sent, read from ffmpeg as fast as it comes.

    If the network can't keep up, frames that waited longer than `max_age` aren't sent: the queue skips
    ahead to the next keyframe (the picture pauses for a moment, then is live again) instead of the delay
    growing. Waiting in ffmpeg or in socket buffers instead would keep every frame, ever later.
    """

    def __init__(self, max_age=0.15, on_switch=None):
        self.max_age = max_age
        self.on_switch = on_switch  # called with the new generation when a replacement encoder takes over
        self.generation = 0  # the encoder whose packets are taken
        self._pending = {}  # newer generation -> [its SPS/PPS, when its first packet came]
        self._cond = threading.Condition()
        self._items = collections.deque()
        self._closed = False
        self._skipping = False
        self.skipped = 0  # frames skipped so far
        self.catch_ups = 0  # times it fell behind
        self.replaced = 0  # frames not sent because a new encoder took over

    def put(self, ptype, flags, payload, generation=0, warmup=0.0):
        """Queues a packet from encoder `generation`. A newer encoder (started to change the bitrate) takes
        over at a keyframe that comes at least `warmup` s after its first packet: ffmpeg starts with a burst
        of frames read while it probed the input, late already. Until then the current one goes on; once
        it has, older ones are ignored."""
        now = time.monotonic()
        with self._cond:
            if generation < self.generation:
                return
            if generation > self.generation:
                pending = self._pending.setdefault(generation, [None, now])
                if ptype == TYPE_CONFIG:
                    pending[0] = payload
                if ptype != TYPE_FRAME or not flags & FLAG_KEYFRAME or pending[0] is None \
                        or now - pending[1] < warmup:
                    return
                self.generation = generation
                self._pending = {g: p for g, p in self._pending.items() if g > generation}
                # The old encoder's frames still waiting would only add delay: the new keyframe follows.
                self.replaced += sum(1 for item in self._items if item[1] == TYPE_FRAME)
                self._items.clear()
                self._skipping = False
                self._items.append((now, TYPE_CONFIG, 0, pending[0]))
                switched = True
            else:
                switched = False
            self._items.append((now, ptype, flags, payload))
            self._cond.notify()
        if switched and self.on_switch:
            self.on_switch(generation)

    def skip_to_keyframe(self):
        """Send nothing more until the next keyframe (the tablet is far behind)."""
        with self._cond:
            waiting = [item for item in self._items if item[1] == TYPE_FRAME]
            self.skipped += len(waiting)
            self._items = collections.deque(item for item in self._items if item[1] != TYPE_FRAME)
            if not self._skipping:
                self._skipping = True
                self.catch_ups += 1

    def close(self):
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def get(self):
        """The next packet to send, as (host_ms when encoded, type, flags, payload, seconds it waited);
        None once closed."""
        with self._cond:
            while True:
                while not self._items and not self._closed:
                    self._cond.wait()
                if self._closed:
                    return None
                queued, ptype, flags, payload = self._items.popleft()
                if ptype == TYPE_FRAME:
                    if flags & FLAG_KEYFRAME:
                        self._skipping = False
                    elif self._skipping:
                        self.skipped += 1
                        continue
                    elif time.monotonic() - queued > self.max_age:
                        # The frames after this one depend on it, so skip to the next keyframe.
                        self._skipping = True
                        self.catch_ups += 1
                        self.skipped += 1
                        continue
                return int(queued * 1000), ptype, flags, payload, time.monotonic() - queued


class BitrateControl:
    """Automatic video quality: picks the bitrate the network can carry, up to `ceiling`.

    Down: when frames start waiting to be sent, the new bitrate is a bit below what the network actually
    carried over the last couple of seconds (it was full then, so that's its speed), and at most 3/4 of
    the old one. Up: after a calm spell it tries 1/4 more; if that soon has to come down again, the next
    try waits twice as long (up to 2 minutes), so a link at its limit doesn't keep going up and down.
    """

    STEP = 500_000  # bitrates are rounded to this

    def __init__(self, ceiling, floor=1_500_000):
        self.ceiling = ceiling
        self.floor = min(floor, ceiling)
        self.current = ceiling
        self._sent = collections.deque()  # (time, bytes, seconds the send took)
        self._last_change = -1e9
        self._last_raise = -1e9
        self._before_raise = None  # the bitrate before the last raise: it was fine
        self._hold_until = -1e9  # hold(): no changes until then
        self._last_congestion = None  # None until something was sent
        self._probe_wait = 10.0
        self._late = collections.deque()  # when frames were late, over the last second

    def _round(self, bitrate):
        return max(self.floor, min(self.ceiling, int(bitrate // self.STEP * self.STEP)))

    def on_sent(self, nbytes, now, busy=0.0):
        """`nbytes` were sent; it took `busy` seconds (long when the network is full)."""
        self._sent.append((now, nbytes, busy))
        while self._sent and now - self._sent[0][0] > 3:
            self._sent.popleft()
        if self._last_congestion is None:
            self._last_congestion = now

    def throughput(self, now, window=2.0):
        """What the network carries, in bits per second: what was sent over the last `window` seconds, over
        the time sending took (not wall time: while VideoQueue skips ahead, the network idles). None if
        sending took too little time to tell: the network wasn't full."""
        recent = [(n, busy) for t, n, busy in self._sent if now - t <= window]
        busy = sum(b for _, b in recent)
        if busy < 0.5:
            return None
        return sum(n for n, _ in recent) * 8 / busy

    @property
    def changed_at(self):
        return self._last_change

    def hold(self, now, seconds=5.0):
        """Something else changed (the frame rate): make no change for `seconds`, while what was queued
        before (late because of that, not the network) drains."""
        self._hold_until = now + seconds
        self._late.clear()

    def probing(self, now):
        """Just tried a higher bitrate: going back is cheap, so react to the first sign of trouble."""
        return self._before_raise is not None and now - self._last_raise < 15

    def on_congestion(self, now, frames=1):
        """`frames` waited too long to be sent (or were skipped). Returns a lower bitrate, or None."""
        if now < self._hold_until:
            return None
        self._late.extend([now] * frames)
        while now - self._late[0] > 1:
            self._late.popleft()
        if len(self._late) < 3:
            return None  # one big frame (a keyframe) can wait a little: that's not a slow network
        self._last_congestion = now
        if self.probing(now):
            # The last raise was too much: straight back to what was fine, and wait longer to try again.
            target, self._before_raise = self._before_raise, None
            self._probe_wait = min(self._probe_wait * 2, 120.0)
        elif now - self._last_change < 2:
            return None  # the last change hasn't had time to work yet
        else:
            carried = self.throughput(now)
            target = self.current * 0.75
            if carried is not None:
                target = min(target, max(carried * 0.85, self.current * 0.4))
            target = self._round(target)
        if target >= self.current:
            return None
        self.current = target
        self._last_change = now
        return target

    def on_tick(self, now):
        """Call about once a second. Returns a higher bitrate to try, or None."""
        if now < self._hold_until:
            return None
        if self.current >= self.ceiling or self._last_congestion is None:
            return None
        calm = now - self._last_congestion
        if calm < self._probe_wait or now - self._last_change < self._probe_wait:
            return None
        if calm > 60:
            self._probe_wait = 10.0  # it's been fine for a while: try again at the normal pace
        target = self._round(self.current * 1.25)
        if target <= self.current:
            return None
        self._before_raise = self.current
        self.current = target
        self._last_change = self._last_raise = now
        return target


class Session:
    """One connected tablet: runs ffmpeg and forwards its packets."""

    def __init__(self, conn, addr, args, encoder, hello):
        self.conn = conn
        self.addr = addr
        self.args = args
        self.encoder = encoder
        self.hello = hello
        self.tablet_id = hello.get("id")
        self.stopped = False
        self.ended = threading.Event()
        self.send_lock = threading.Lock()  # video and audio threads share the socket
        self.video = VideoQueue(on_switch=self._retire_older)
        self.control = None  # BitrateControl when the tablet leaves the bitrate on "auto"
        self.control_lock = threading.Lock()
        self.encoder_lock = threading.Lock()
        self.procs = {}  # generation -> ffmpeg
        self.generations = 0  # encoders started so far
        self.retired = set()  # generations stopped on purpose
        self.size = (0, 0)
        self.lags = collections.deque()  # (when, lag) the tablet reported lately
        self.auto_fps = False  # the tablet leaves the frame rate to the PC
        self.fps_changed_at = -1e9
        self.last_flush = 0.0  # when the tablet was last so far behind that the host paused until a keyframe
        self.clipboard = None  # ClipboardShare, when both sides share it
        self.monitor = None  # linux.VirtualMonitor or mac.VirtualMonitor

    def send_packet(self, ptype, flags, payload):
        with self.send_lock:
            self.conn.sendall(struct.pack(">BBI", ptype, flags, len(payload)) + payload)

    def stop(self):
        self.stopped = True
        self.ended.set()
        self.video.close()
        with self.encoder_lock:
            procs = list(self.procs.values())
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
        try:
            self.conn.close()
        except OSError:
            pass
        if self.monitor:
            self.monitor.close()

    def run(self):
        try:
            hello = self.hello
            self.conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.conn.settimeout(None)
            w, h = int(hello.get("width", 1920)), int(hello.get("height", 1080))
            name = str(hello.get("name") or "a tablet")
            log(f"Tablet connected from {self.addr[0]}: {name}, {w}x{h} @ {hello.get('dpi', '?')} dpi")
            via = "USB" if self.addr[0].startswith("127.") else self.addr[0]
            self.size = (w, h)
            STATUS.tablet_connected(self, {"name": name, "address": via, "size": f"{w}x{h}", "since": time.time()})
            if AWAKE:
                AWAKE.acquire(self)
            notify("Tablet connected", f"{name} is now a second screen.")
            # The tablet's settings screen can override frame rate and bitrate for this session.
            self.args = copy.copy(self.args)
            self.auto_fps = int(hello.get("fps") or 0) <= 0
            if not self.auto_fps:
                self.args.fps = max(10, min(240, int(hello["fps"])))
            else:
                fps = auto_fps(self.args.fps, hello)
                if fps != self.args.fps:
                    log(f"  Frame rate: {fps} fps, as much as this tablet can show and decode.")
                self.args.fps = fps
            if int(hello.get("bitrate") or 0) > 0:
                self.args.bitrate = max(1_000_000, min(200_000_000, int(hello["bitrate"])))
                how = "as set on the tablet"
            else:
                self.control = BitrateControl(self.args.bitrate)
                how = "at most; lowered automatically if the network can't keep up"
            log(f"  Stream: {self.args.fps} fps, {self.args.bitrate / 1_000_000:g} Mbit/s {how}")
            if IS_WINDOWS and not self.args.test_pattern and self.args.output is None:
                if TABLET_MONITOR:
                    TABLET_MONITOR.acquire(self)
                # Picked per connection: the virtual display may have appeared since the host started.
                self.args.output, what = pick_output()
                log(f"  Monitor: streaming {what} (output {self.args.output}).")
            if IS_WINDOWS and not self.args.test_pattern and self.args.auto_resolution:
                try:
                    ensure_resolution(self.args, w, h)
                except (OSError, ValueError, SyntaxError) as e:  # SyntaxError: a damaged driver settings file (XML)
                    log(f"  Resolution: couldn't change it ({e}); streaming at the monitor's current size.")
            if IS_WINDOWS and not self.args.test_pattern:
                self.args.rotation = output_rotation(self.args.output)
                if self.args.rotation in (2, 3, 4):
                    log(f"  Capture: monitor is rotated {ROTATION_DEGREES[self.args.rotation]}°; "
                        f"turning the picture upright.")

            self.clipboard = CLIPBOARD if hello.get("clipboard") is True else None
            if self.clipboard:
                threading.Thread(target=self._clipboard_loop, daemon=True).start()

            # A small send buffer: when the network is slow, frames wait in VideoQueue, which can skip
            # ahead, rather than in the system's buffer, which can't. ~1/16 s of video.
            self.conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, max(64 * 1024, self.args.bitrate // 128))
            threading.Thread(target=self._send_video, daemon=True).start()

            sound = bool(hello.get("audio")) and not self.args.no_audio
            # Always read client messages (pings too), even when input injection is off.
            if IS_LINUX and not self.args.test_pattern:
                control = not self.args.no_input
                self.monitor = linux.VirtualMonitor(
                    w, h, self.args.fps, self.args.draw_mouse,
                    os.path.join(data_dir(), "remote-desktop-token" if control else "screencast-token"),
                    log, self.stop, control)
                mouse = linux.PortalInput(self.monitor) if control else NullInput()  # (idle until it's started)
            elif IS_MAC and not self.args.test_pattern:
                control = not self.args.no_input
                self.monitor = mac.VirtualMonitor(w, h, self.args.fps, self.args.draw_mouse, log, self.stop, control, sound)
                mouse = mac.MacInput(self.monitor) if control else NullInput()  # (idle until it's started)
            else:
                mouse = make_input(self.args) or NullInput()
            threading.Thread(target=self._input_loop, args=(mouse,), daemon=True).start()
            if sound:  # (after the monitor above, which brings the sound on a Mac)
                threading.Thread(target=self._audio_loop, daemon=True).start()

            self._update_status()
            if self.monitor:
                try:
                    self.monitor.start()
                except capture.CaptureError as e:
                    log(f"  Screen capture failed: {e}.")
                    return
            self._start_encoder(self.args.bitrate)
            if self.control:
                self.send_packet(TYPE_NOTICE, 0, json.dumps({"bitrate": self.args.bitrate}).encode())
                threading.Thread(target=self._quality_loop, daemon=True).start()
            self.ended.wait()
        except (OSError, ValueError, TypeError) as e:  # TypeError: a hello field of the wrong type
            if not self.stopped:
                log(f"Session ended: {e}")
        finally:
            self.stop()
            if TABLET_MONITOR:
                TABLET_MONITOR.release(self)
            if AWAKE:
                AWAKE.release(self)
            STATUS.tablet_disconnected(self)
            log(f"Tablet {self.addr[0]} disconnected.")

    # --- the encoder (ffmpeg), restarted at a new bitrate when the quality changes

    def _start_encoder(self, bitrate, alone=False):
        """Starts ffmpeg at `bitrate`. While an older one runs, both do until the new one's first packet;
        VideoQueue then switches to it and the old one is stopped, so the picture doesn't pause."""
        with self.encoder_lock:
            if self.stopped:
                return
            self.generations += 1
            generation = self.generations
            args = copy.copy(self.args)
            args.bitrate = bitrate  # (args.fps is the current frame rate: automatic frame rate changes it)
            replacement = not alone and bool(self.procs)  # runs next to the current one for a moment
            cmd = build_ffmpeg_cmd(args, self.encoder, *self.size, replacement=replacement)
            if self.args.verbose and generation == 1:
                log("  " + subprocess.list2cmdline(cmd))
            # ffmpeg's own messages go to the log (there may be no console to show them).
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if self.monitor else subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                                    creationflags=NO_WINDOW)
            self.procs[generation] = proc
            feed = self.monitor.feed(proc, args.fps) if self.monitor else None
        threading.Thread(target=log_lines, args=(proc.stderr, "  ffmpeg: "), daemon=True).start()
        threading.Thread(target=self._read_encoder, args=(proc, generation, bitrate, replacement, feed),
                         daemon=True).start()

    def _retire_older(self, generation):
        """VideoQueue took over the encoder `generation`: stop the ones before it."""
        with self.encoder_lock:
            old = [(g, p) for g, p in self.procs.items() if g < generation]
            for g, _ in old:
                self.retired.add(g)
                del self.procs[g]
        for _, proc in old:
            if proc.poll() is None:
                proc.kill()

    def _read_encoder(self, proc, generation, bitrate, replacement, feed=None):
        warmup = REPLACEMENT_WARMUP if replacement else 0.0
        frames = 0
        started = time.monotonic()
        shown, shown_at = self.monitor.frames if feed else 0, started
        try:
            for ptype, flags, payload in flv_video_packets(proc.stdout):
                if feed and ptype == TYPE_FRAME:
                    feed.encoded()
                if self.stopped:
                    return
                self.video.put(ptype, flags, payload, generation, warmup)
                if ptype == TYPE_FRAME and generation == self.video.generation:
                    frames += 1
                    if self.args.verbose and frames % (self.args.fps * 5) == 0:
                        fps = frames / (time.monotonic() - started)
                        log(f"  {frames} frames sent, {fps:.1f} fps average")
                        if feed:
                            now, count = time.monotonic(), self.monitor.frames
                            log(f"  Desktop: {(count - shown) / (now - shown_at):.1f} new frames/s; "
                                f"encoder delay {feed.delay * 1000:.0f} ms")
                            shown, shown_at = count, now
        except (EOFError, OSError, ValueError):
            pass
        if self.stopped or generation in self.retired:
            return  # stopped on purpose
        if generation > self.video.generation and replacement:
            # A replacement didn't start (two at once may be too many for the capture or the encoder).
            # Stop the current one first, then start it again: a short pause instead of no change.
            with self.encoder_lock:
                self.procs.pop(generation, None)
                newest = generation == self.generations
            if newest:  # (if not, a later change has replaced this one already)
                log(f"  Changing the quality needs a short pause on this PC; switching to "
                    f"{bitrate / 1_000_000:g} Mbit/s.")
                self._retire_older(generation)
                self._start_encoder(bitrate, alone=True)
            return
        code = proc.poll()
        log(f"ffmpeg stopped (exit code {code}). Check its messages above.")
        notify("The stream stopped", "FFmpeg stopped unexpectedly. Open the log for details.")
        self.ended.set()

    # --- automatic quality

    def _change_bitrate(self, bitrate, why):
        log(f"  {why}: video quality {bitrate / 1_000_000:g} Mbit/s.")
        self._update_status()
        self._start_encoder(bitrate)
        try:
            self.send_packet(TYPE_NOTICE, 0, json.dumps({"bitrate": bitrate}).encode())  # for the stats overlay
        except OSError:
            pass  # the connection is closing: the sender notices

    def _on_lag_report(self, lag_ms):
        """The tablet's view: how late frames arrive. Unlike waiting frames, this also shows a backlog
        in the system's or the Wi-Fi's buffers, where the host can't see it."""
        now = time.monotonic()
        self.lags.append((now, lag_ms))
        # The best case: the clock estimate's error cancels out. Only the last while, as the estimate can change: a
        # wrong first one (the Wi-Fi just woke up) would make everything look late for the whole connection.
        while now - self.lags[0][0] > LAG_FLOOR_SECONDS:
            self.lags.popleft()
        excess = lag_ms - min(lag for _, lag in self.lags)
        sent = now - excess / 1000  # about when the frames reported on were sent
        if excess > LAG_FLUSH_LIMIT and sent >= self.last_flush:
            # Far behind, in buffers the host can't reach (the Wi-Fi's, or a tablet decoding slower than the
            # frames come): send nothing until the next keyframe, so they can drain. Then, if that wasn't
            # enough, again: reports on frames sent before this one are ignored.
            self.last_flush = now
            self.video.skip_to_keyframe()
        if not self.control:
            return
        with self.control_lock:
            probing = self.control.probing(now)
            if sent < self.control.changed_at:
                lower = None  # about frames from before the last change: they don't tell about this bitrate
            # Two such reports in a row are enough; while trying higher, one at half the lag.
            elif excess > (LAG_REPORT_LIMIT / 2 if probing else LAG_REPORT_LIMIT):
                lower = self.control.on_congestion(now, frames=3 if probing else 2)
            else:
                lower = None
        if lower:
            self._change_bitrate(lower, f"Frames reach the tablet {excess} ms late; lowering")

    def _on_decode_report(self, fps):
        """The tablet's decoder can't keep up: it decoded `fps` frames a second while frames waited for it.
        With the frame rate on auto, stream fewer frames: what it can't decode only adds delay."""
        now = time.monotonic()
        if not self.auto_fps or now - self.fps_changed_at < 3:
            return  # a fixed frame rate, or the last change hasn't had time to work yet
        target = fps_within(fps * 0.9)  # some room: decoding takes turns with showing frames
        if target >= self.args.fps:
            return
        # The frames waiting now wait for the decoder, not the network: don't let automatic quality lower
        # the bitrate for them too. First, before the sender sees more of them.
        if self.control:
            with self.control_lock:
                self.control.hold(now)
        self.lags.clear()
        log(f"  The tablet decodes about {fps} fps; streaming {target} fps instead of {self.args.fps}.")
        self.args.fps = target
        self.fps_changed_at = now
        self._start_encoder(self.control.current if self.control else self.args.bitrate)
        try:
            self.send_packet(TYPE_NOTICE, 0, json.dumps({"fps": target}).encode())  # for the stats overlay
        except OSError:
            pass

    def _quality_loop(self):
        while not self.ended.wait(1):
            with self.control_lock:
                higher = self.control.on_tick(time.monotonic())
            if higher:
                self._change_bitrate(higher, "The network has kept up for a while; trying higher")

    def _update_status(self):
        rate = (self.control.current if self.control else self.args.bitrate) / 1_000_000
        STATUS.update_tablet(self, stream=f"{rate:g} Mbit/s" + (" (auto)" if self.control else ""))

    def _send_video(self):
        """Sends what VideoQueue hands out; each frame goes with the time it was encoded."""
        reported = 0
        last_report = 0.0
        skipped = 0
        try:
            while True:
                item = self.video.get()
                if item is None:
                    return
                stamp, ptype, flags, payload, waited = item
                data = struct.pack(">BBI", ptype, flags, len(payload)) + payload
                if ptype == TYPE_FRAME:
                    data = struct.pack(">BBIQ", TYPE_FRAME_TIME, 0, 8, stamp) + data
                began = time.monotonic()
                with self.send_lock:
                    self.conn.sendall(data)
                if self.control:
                    now = time.monotonic()
                    with self.control_lock:
                        self.control.on_sent(len(data), now, now - began)
                        # Waiting frames are the first sign, skipped ones a later one.
                        late = self.video.skipped - skipped + (waited > CONGESTED_WAIT)
                        skipped = self.video.skipped
                        lower = self.control.on_congestion(now, late) if late else None
                    if lower:
                        self._change_bitrate(lower, "The network can't keep up; lowering")
                at_floor = not self.control or self.control.current <= self.control.floor
                # With automatic quality, only once it can't go lower: until then it's being dealt with.
                if self.video.catch_ups > reported and at_floor and time.monotonic() - last_report > 10:
                    reported, last_report = self.video.catch_ups, time.monotonic()
                    rate = (self.control.current if self.control else self.args.bitrate) / 1_000_000
                    log(f"  The network is too slow for {rate:g} Mbit/s: skipped {self.video.skipped} frames "
                        f"so far to stay live." + ("" if self.control else " A lower bitrate would be smoother."))
                    self.send_packet(TYPE_NOTICE, 0, json.dumps({"behind": True}).encode())
        except OSError:
            self.stop()

    def _audio_loop(self):
        """Capture PC audio and send it; restarts capture if the output device changes."""
        announced = False
        last_error, delay = None, 1
        while not self.stopped:
            source = None
            try:
                if self.args.test_pattern:
                    source = TestTone()
                elif IS_MAC:
                    source = self.monitor.sound
                else:
                    source = linux.AudioLoopback() if IS_LINUX else WasapiLoopback()
                fmt = {"rate": source.rate, "channels": source.out_channels(), "format": source.format}
                self.send_packet(TYPE_AUDIO_FORMAT, 0, json.dumps(fmt).encode())
                if not announced:
                    log(f"  Audio: streaming {fmt['rate']} Hz, {fmt['channels']} ch, {fmt['format']}.")
                    announced = True
                last_error, delay = None, 1
                while not self.stopped:
                    data = source.read()
                    if data:
                        self.send_packet(TYPE_AUDIO_DATA, 0, data)
                    time.sleep(0.005)
            except OSError as e:
                if self.stopped:
                    return
                # E.g. headphones plugged in: the default device changed. Try again shortly, and less often
                # while it keeps failing the same way (no speakers at all), logging that only once.
                if str(e) != last_error:
                    log(f"  Audio: {e}; retrying.")
                    last_error = str(e)
                time.sleep(delay)
                delay = min(delay * 2, 30)
            finally:
                if source:
                    try:
                        source.close()
                    except OSError:
                        pass

    def _clipboard_loop(self):
        """Sends what's copied on the PC. At the start too, if something was copied while no tablet was."""
        try:
            while True:
                text = self.clipboard.poll()
                if text:
                    self.send_packet(TYPE_CLIPBOARD, 0, text.encode("utf-8"))
                    if self.args.verbose:
                        log(f"  Clipboard: sent {len(text)} characters to the tablet.")
                if self.ended.wait(ClipboardShare.POLL_SECONDS):
                    return
        except OSError:
            pass  # the connection is closing

    def _on_clipboard(self, data):
        if not self.clipboard:
            return  # this tablet didn't ask to share it
        if not self.clipboard.from_tablet(data.decode("utf-8", "replace")):
            log("Clipboard: couldn't put the tablet's text on the PC's clipboard (another app has it open?).")
        elif self.args.verbose:
            log(f"  Clipboard: got {len(data)} bytes from the tablet.")

    # Payload size of each client -> host message type (type 10 is then followed by its text).
    INPUT_SIZES: ClassVar[dict[int, int]] = {1: 4, 2: 4, 3: 4, 4: 9, 5: 4, 6: 4, 7: 4, 8: 4, 9: 4, 10: 4}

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
                elif kind == 8:
                    self._on_lag_report(struct.unpack(">i", body)[0])
                elif kind == 9:
                    self._on_decode_report(struct.unpack(">H2x", body)[0])
                elif kind == 10:
                    (length,) = struct.unpack(">I", body)
                    if length > CLIPBOARD_LIMIT:
                        log("Clipboard text from the tablet is too long; ignoring further input.")
                        return
                    self._on_clipboard(self._recv_exact(length))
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



def read_line(conn, limit=4096):
    """The first line a client sends (the app's JSON hello, or an HTTP request line)."""
    data = bytearray()
    while not data.endswith(b"\n"):
        chunk = conn.recv(1)
        if not chunk:
            raise EOFError
        data += chunk
        if len(data) > limit:
            raise ValueError("first line too long")
    return bytes(data)


class TlsChannel:
    """A TLS connection that one thread can read while others write.

    Python's SSLSocket can't be used from several threads at once, and the host reads input on one thread
    while video and audio are sent from others. So the TLS work goes through memory buffers under a lock,
    and the encrypted bytes are sent in the order they were made, under a second lock.
    """

    def __init__(self, sock, context, timeout=10, server_side=True):
        import ssl
        self._ssl = ssl
        self.sock = sock
        self._in, self._out = ssl.MemoryBIO(), ssl.MemoryBIO()
        self._tls = context.wrap_bio(self._in, self._out, server_side=server_side)
        self._lock = threading.Lock()       # the TLS object
        self._send_lock = threading.Lock()  # the socket's sending side
        self._pending = collections.deque()  # encrypted bytes to send, in order
        sock.settimeout(timeout)
        while True:
            try:
                with self._lock:
                    self._tls.do_handshake()
                    self._queue_output()
                break
            except ssl.SSLWantReadError:
                with self._lock:
                    self._queue_output()
                self._flush()
                self._receive_raw()
        self._flush()

    def _queue_output(self):  # with self._lock held
        data = self._out.read()
        if data:
            self._pending.append(data)

    def _flush(self):
        with self._send_lock:
            while self._pending:
                self.sock.sendall(self._pending.popleft())

    def _receive_raw(self):
        data = self.sock.recv(65536)
        if not data:
            raise EOFError
        with self._lock:
            self._in.write(data)

    def recv(self, n):
        while True:
            with self._lock:
                try:
                    data = self._tls.read(n)
                except self._ssl.SSLWantReadError:
                    data = None
                except self._ssl.SSLZeroReturnError:
                    data = b""
                self._queue_output()  # e.g. a TLS 1.3 key update answers itself
            if self._pending and self._send_lock.acquire(blocking=False):
                # Don't wait for a video send in progress (touch would stall behind it on a slow link):
                # the thread sending is draining the same queue and sends this too.
                try:
                    while self._pending:
                        self.sock.sendall(self._pending.popleft())
                finally:
                    self._send_lock.release()
            if data is not None:
                return data
            try:
                self._receive_raw()
            except EOFError:
                return b""

    def sendall(self, data):
        with self._lock:
            self._tls.write(data)
            self._queue_output()
        self._flush()

    def settimeout(self, timeout):
        self.sock.settimeout(timeout)

    def setsockopt(self, *args):
        self.sock.setsockopt(*args)

    def close(self):
        self.sock.close()


def send_line(conn, obj):
    conn.sendall((json.dumps(obj) + "\n").encode())


class PairingRequests:
    """Tablets waiting to be allowed on this PC (from the status page, or the console)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.pending = {}  # request id -> {"name", "address", "code", "event", "allowed"}
        self.console = False  # ask in the console (when there's no status page)
        self._reader = None  # the one thread reading the console's answers

    MAX_PENDING = 3  # at once, and one per address: anyone on the network can ask, so they can't flood

    def ask(self, name, address, code, timeout=120):
        """Blocks until the user allows (True) or refuses (False) the tablet, or the time runs out (None).
        Refuses at once (False) while too many requests, or one from the same address, are waiting."""
        request_id = secrets.token_hex(8)
        entry = {"name": name, "address": address, "code": code, "event": threading.Event(), "allowed": None}
        with self.lock:
            if len(self.pending) >= self.MAX_PENDING or any(
                    e["address"] == address for e in self.pending.values()):
                busy = True
            else:
                busy = False
                self.pending[request_id] = entry
        if busy:
            log(f"{name} ({address}) asks to connect, but other requests are waiting; refused it.")
            return False
        STATUS._changed()
        log(f"{name} ({address}) asks to connect. Pairing code {code}: allow it only if the tablet shows "
            "the same code.")
        notify(f"Allow {name}?", f"Pairing code {code}. Click to open Splitframe and allow it.")
        if self.console:
            print("Type y and press Enter to allow it, or just Enter to refuse: ", end="", flush=True)
            with self.lock:
                if not self._reader:
                    self._reader = threading.Thread(target=self._console_loop, daemon=True)
                    self._reader.start()
        entry["event"].wait(timeout)
        with self.lock:
            self.pending.pop(request_id, None)
        STATUS._changed()
        return entry["allowed"]

    def answer(self, request_id, allowed):
        with self.lock:
            entry = self.pending.get(request_id)
        if not entry:
            return False
        entry["allowed"] = allowed
        entry["event"].set()
        return True

    def _console_loop(self):
        """Each line typed answers the oldest waiting request. One thread for all of them: a thread per
        request would stay blocked in input() after its request timed out, and take the next one's answer."""
        while True:
            try:
                reply = input()
            except (EOFError, OSError):
                return
            with self.lock:
                oldest = next(iter(self.pending), None)
            if oldest:
                self.answer(oldest, reply.strip().lower() in ("y", "yes"))

    def listing(self):
        with self.lock:
            return [{"request": k, "name": v["name"], "address": v["address"], "code": v["code"]}
                    for k, v in self.pending.items()]


PAIRING = PairingRequests()
IDENTITY = None   # security.Identity, set up in main()
PAIRINGS = None   # security.Pairings


def authorize(conn, hello, address, identity, pairings, requests=PAIRING):
    """Decides whether this tablet may connect, pairing it if needed. Answers it with a status line.

    Paired tablets show their secret. Over USB (the tablet reaches the PC as 127.0.0.1) a new tablet is
    paired at once: the cable shows it's yours. Over Wi-Fi the user allows it on the PC, after checking
    that both screens show the same code (see splitframe_security).
    """
    tablet_id = hello.get("id")
    name = str(hello.get("name") or "a tablet")[:80]
    if not isinstance(tablet_id, str) or not re.fullmatch(r"[0-9a-f]{16,64}", tablet_id):
        send_line(conn, {"status": "error", "message": "This app is too old for this PC. Update it."})
        return False
    if hello.get("secret") and pairings.check(tablet_id, hello["secret"]):
        send_line(conn, {"status": "ok", **stream_features()})
        return True
    if address.startswith("127."):
        secret = pairings.add(tablet_id, name)
        log(f"Paired with {name} over USB.")
        send_line(conn, {"status": "paired", "secret": secret, **stream_features()})
        return True
    commit = hello.get("commit")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{64}", commit):
        send_line(conn, {"status": "error", "message": "Pairing failed: the app sent no pairing data."})
        return False
    host_nonce = secrets.token_bytes(16)
    send_line(conn, {"status": "pairing", "nonce": host_nonce.hex()})
    try:
        tablet_nonce = bytes.fromhex(json.loads(read_line(conn)).get("nonce", ""))
    except (ValueError, AttributeError):
        tablet_nonce = b""
    if len(tablet_nonce) < 16 or not hmac.compare_digest(security.commitment(tablet_nonce), commit):
        log(f"Pairing with {name} ({address}) failed: its answer didn't match what it promised.")
        send_line(conn, {"status": "error", "message": "Pairing failed. Try again."})
        return False
    code = security.pairing_code(identity.fingerprint, tablet_id, tablet_nonce, host_nonce)
    allowed = requests.ask(name, address, code)
    if not allowed:
        log(f"{name} ({address}) was {'refused' if allowed is False else 'not allowed in time'}.")
        send_line(conn, {"status": "denied"})
        return False
    secret = pairings.add(tablet_id, name)
    try:
        send_line(conn, {"status": "paired", "secret": secret, **stream_features()})
    except OSError:
        pairings.remove(tablet_id)  # it left before it got the secret: a pairing nobody can use
        raise
    log(f"Paired with {name}.")
    return True


def adb_reverse_loop(adb, port, app, install):
    """For every USB-connected device: install or update the app (if `install`), and keep 'adb reverse' in
    place so the tablet can reach 127.0.0.1. A freshly installed app is opened and connects by itself."""
    configured = set()
    unauthorized = set()
    while True:
        try:
            out = subprocess.run([adb, "devices"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                 timeout=10, check=False, creationflags=NO_WINDOW).stdout
            states = dict(line.split()[:2] for line in out.splitlines()[1:] if len(line.split()) >= 2)
            for serial in {s for s, state in states.items() if state == "unauthorized"} - unauthorized:
                log(f"USB: {serial} is connected; tap 'Allow' in the USB debugging prompt on the tablet.")
                STATUS.set_usb(serial, "tap Allow on the tablet")
                notify("Allow USB debugging", "A tablet is plugged in. Tap Allow on its screen.")
            unauthorized = {s for s, state in states.items() if state == "unauthorized"}
            devices = {s for s, state in states.items() if state == "device"}
            for serial in set(STATUS.usb) - devices - unauthorized:
                STATUS.set_usb(serial, None)  # unplugged
            for serial in devices - configured:
                fresh = False
                if install:
                    STATUS.set_usb(serial, "checking the app")
                    try:
                        fresh = adb_install_app(adb, serial, app)
                        adb_remove_legacy_app(adb, serial)
                    except subprocess.TimeoutExpired:
                        log(f"USB: installing the app on {serial} timed out.")
                r = subprocess.run([adb, "-s", serial, "reverse", f"tcp:{port}", f"tcp:{port}"],
                                   stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
                                   check=False, creationflags=NO_WINDOW)
                if r.returncode == 0:
                    log(f"USB: {serial} is ready. In the app, tap 'USB cable'.")
                    STATUS.set_usb(serial, "ready: tap USB cable in the app")
                    configured.add(serial)
                else:
                    log(f"USB: adb reverse failed for {serial}: {r.stderr.strip()}")
                    STATUS.set_usb(serial, "couldn't connect (see activity)")
                if fresh:
                    subprocess.run([adb, "-s", serial, "shell", "am", "start", "-n",
                                    f"{APP_PACKAGE}/.MainActivity", "--ez", "connect_usb", "true",
                                    "--ei", "port", str(port)],
                                   stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=False,
                                   creationflags=NO_WINDOW)
            configured &= devices
        except (OSError, subprocess.TimeoutExpired):
            pass
        time.sleep(3)


DISCOVERY_QUERY = b"SPLITFRAME?"
# Apps from before the rename (UltraDisplay, up to 0.5.0) ask this and expect "service": "ultradisplay".
# Answering them lists this PC there and offers its newer app, which installs as Splitframe.
LEGACY_DISCOVERY_QUERY = b"ULTRADISPLAY?"


def discovery_loop(port, tcp_port, app):
    """Answer the app's Wi-Fi broadcasts so it can list this PC without typing an IP."""
    fields = {"name": pc_name(), "port": tcp_port, "version": 1, "app": app.version_code,
              "app_version": app.version_name}
    if IDENTITY:
        fields["fp"] = IDENTITY.fingerprint  # which PC this is, for the app's list of paired PCs
    reply = json.dumps({"service": "splitframe", **fields}).encode()
    legacy_reply = json.dumps({"service": "ultradisplay", **fields}).encode()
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
            elif data.startswith(LEGACY_DISCOVERY_QUERY):
                sock.sendto(legacy_reply, addr)
        except OSError:
            # Windows reports ICMP "port unreachable" for an earlier reply as an error here; ignore it.
            continue


def warn_public_networks():
    """The firewall rules from the setup allow tablets on private networks only. Windows often marks a new
    Wi-Fi network as public, which silently blocks them, so say so."""
    try:
        command = "Get-NetConnectionProfile | Where-Object NetworkCategory -eq 'Public' | ForEach-Object { $_.Name }"
        r = subprocess.run(["powershell", "-NoProfile", "-Command", command], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=30, check=False, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return
    public = [line.strip() for line in r.stdout.splitlines() if line.strip()]
    STATUS.set(public_networks=public)
    if public:
        notify("Wi-Fi tablets are blocked", f"Windows treats '{public[0]}' as a public network. "
               "Make it private to connect over Wi-Fi; the status page explains how.")
    for name in public:
        log(f"Note: Windows treats the network '{name}' as public, so tablets on it can't connect over Wi-Fi. "
            "If it's your home network, open Settings > Network & internet, pick it and choose 'Private network'.")


def local_ips():
    """This PC's IPv4 addresses, the one used for the default route (most likely the Wi-Fi/LAN one) first."""
    first = None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 1))  # no packets are sent
            first = s.getsockname()[0]
    except OSError:
        pass
    others = set()

    def look_up():
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                others.add(info[4][0])
        except OSError:
            pass

    if IS_MAC:  # its own name can take a Mac over 30 s to look up, and `first` is normally enough
        lookup = threading.Thread(target=look_up, daemon=True)
        lookup.start()
        lookup.join(2)
    else:
        look_up()
    ips = ([first] if first else []) + sorted(set(others) - {first})
    ips = [ip for ip in ips if not ip.startswith(("127.", "169.254.", "0."))]
    # Home networks first: the default route may go through a VPN the tablet can't reach.
    return sorted(ips, key=lambda ip: not is_home_network(ip))


def is_home_network(ip):
    """A private (RFC 1918) address, as Wi-Fi routers hand out."""
    try:
        a, b = (int(x) for x in ip.split(".")[:2])
    except ValueError:
        return False
    return a == 10 or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31)


def open_server(port):
    """Listen on the stream port, or exit with a clear message if another program (usually another copy of
    Splitframe) has it."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if IS_WINDOWS:
        # On Windows SO_REUSEADDR would let a second copy share the port silently; claim it outright.
        server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # restart quickly after a crash
    try:
        server.bind(("0.0.0.0", port))
        server.listen(8)
    except OSError as e:
        server.close()
        sys.exit(f"Port {port} is already in use ({e.strerror or e}). Is Splitframe already running? "
                 "Close the other copy (check the taskbar and the icons next to the clock), then start this "
                 "one again.")
    return server


# --------------------------------------------------------------------------- status, status page and tray icon

def log_lines(stream, prefix):
    """Log each line a child process writes (e.g. ffmpeg's warnings)."""
    try:
        for raw in iter(stream.readline, b""):
            text = raw.decode("utf-8", "replace").rstrip()
            if text:
                log(prefix + text)
    except (OSError, ValueError):
        pass


_notifier = None


def notify(title, text):
    """Show a desktop notification (tray mode only; otherwise the log says it all)."""
    if _notifier:
        _notifier(title, text)


class HostStatus:
    """What the status page and the tray icon show. Updated by the threads that know."""

    def __init__(self):
        self.lock = threading.Lock()
        self.port = 0
        self.ips = []
        self.app = None
        self.tablet = None       # {"name", "address", "size", "since"} of the connected tablet
        self.tablet_owner = None  # the Session that tablet belongs to
        self.usb = {}            # serial -> what's happening with it
        self.public_networks = []
        self.on_change = None    # called after each change

    def _changed(self):
        if self.on_change:
            self.on_change()

    def set(self, **changes):
        with self.lock:
            for name, value in changes.items():
                setattr(self, name, value)
        self._changed()

    def set_usb(self, serial, text):
        with self.lock:
            if text:
                self.usb[serial] = text
            else:
                self.usb.pop(serial, None)
        self._changed()

    def tablet_connected(self, owner, info):
        with self.lock:
            self.tablet, self.tablet_owner = info, owner
        self._changed()

    def update_tablet(self, owner, **fields):
        with self.lock:
            if self.tablet_owner is not owner or not self.tablet:
                return
            self.tablet.update(fields)
        self._changed()

    def tablet_disconnected(self, owner):
        with self.lock:
            if self.tablet_owner is not owner:
                return  # another tablet has taken over already
            self.tablet = self.tablet_owner = None
        self._changed()

    def app_url(self):
        return f"http://{self.ips[0]}:{self.port}/" if self.ips else ""

    def snapshot(self):
        with self.lock:
            tablet = dict(self.tablet) if self.tablet else None
            usb = [f"{serial}: {text}" for serial, text in sorted(self.usb.items())]
            public = list(self.public_networks)
        if tablet:
            minutes = int((time.time() - tablet.pop("since")) // 60)
            tablet["for"] = "just now" if minutes < 1 else f"for {minutes} min"
        with _log_lock:
            lines = list(LOG_LINES)[-80:]
        paired = PAIRINGS.listing() if PAIRINGS else []
        for t in paired:
            t["last_seen"] = time.strftime("%d %b %Y", time.localtime(t["last_seen"]))
        return {"tablet": tablet, "usb": usb, "public_networks": public, "log": lines,
                "addresses": [f"http://{ip}:{self.port}/" for ip in self.ips],
                "pairing": PAIRING.listing(), "paired": paired,
                "lid": AWAKE.lid_closed if AWAKE and AWAKE.has_lid else None}


STATUS = HostStatus()

STATUS_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark light">
<title>Splitframe</title>
<style>
 @font-face {{ font-family: "Public Sans"; src: url("PublicSans.ttf"); font-weight: 100 900; font-display: swap; }}
 /* Splitframe's look, "refined noir", the same as the app's: rounded cards on a near-black page, red only
    for what matters. Follows Windows' light or dark app mode (dark when it can't tell). */
 :root {{ --bg: #0e0e10; --surface: #18181b; --surface-2: #232328; --line: #26262b; --ink: #f4f4f5;
         --ink-soft: #d4d4d8; --hint: #a1a1aa; --link: #ff6b6b; --ok: #34d399; --red: #d7182a;
         --red-pressed: #b01423; }}
 @media (prefers-color-scheme: light) {{
  :root {{ --bg: #f4f2ee; --surface: #fff; --surface-2: #efece6; --line: #e3dfd8; --ink: #18181b;
          --ink-soft: #3f3f46; --hint: #5e5a53; --link: #b0101f; --ok: #15803d; }}
 }}
 * {{ box-sizing: border-box; }}
 body {{ margin: 0; background: var(--bg); color: var(--ink);
        font: 15px/1.5 "Public Sans", "Segoe UI", system-ui, sans-serif; }}
 main {{ max-width: 980px; margin: 0 auto; padding: 28px 32px 48px; }}
 .brand {{ font-weight: 600; font-size: 16px; display: flex; align-items: center; gap: 10px; }}
 .brand::before {{ content: ""; width: 30px; height: 30px; background: url("{logo}") center / cover; border-radius: 7px; }}
 .brand .version {{ color: var(--hint); font-weight: 400; font-size: 13px; }}
 h1 {{ font: 700 38px/1.15 "Public Sans", "Segoe UI", system-ui, sans-serif; margin: 28px 0 6px;
      letter-spacing: -.01em; }}
 .lead {{ color: var(--hint); margin: 0 0 24px; }}
 .label {{ font-size: 12px; font-weight: 600; letter-spacing: .12em; text-transform: uppercase; color: var(--hint);
          display: flex; align-items: center; gap: 8px; }}
 h2 {{ font-size: 12px; font-weight: 600; letter-spacing: .12em; text-transform: uppercase; color: var(--hint);
      margin: 32px 4px 10px; }}
 .card {{ background: var(--surface); border: 1px solid var(--line); border-radius: 18px; padding: 18px 20px; }}
 .grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }}
 .grid .card {{ min-height: 120px; display: flex; flex-direction: column; gap: 6px; }}
 .getapp {{ grid-column: 1 / -1; flex-direction: row !important; align-items: center; gap: 24px !important; }}
 .qr {{ flex: none; width: 176px; height: 176px; background: #fff; border-radius: 14px; padding: 10px; }}
 .qr svg {{ width: 100%; height: 100%; display: block; }}
 .url {{ font: 600 22px/1.3 "Public Sans", "Segoe UI", system-ui, sans-serif; margin: 4px 0 6px;
        word-break: break-all; }}
 .val {{ font-size: 18px; font-weight: 600; white-space: pre-line; word-break: break-word; }}
 .hint {{ color: var(--hint); font-size: 13px; margin: 0; }}
 .dot {{ width: 8px; height: 8px; border-radius: 50%; background: var(--surface-2); display: none; }}
 .live {{ border-color: var(--ok); }}
 .live .dot {{ display: inline-block; background: var(--ok); }}
 .warn {{ background: var(--red); color: #fff; border-radius: 14px; padding: 14px 18px; margin: 0 0 12px;
         font-weight: 600; }}
 .pair {{ background: var(--red); color: #fff; border-radius: 18px; padding: 20px 22px 22px; margin: 0 0 12px; }}
 .pair .label {{ color: rgba(255, 255, 255, .8); }}
 .pair .val {{ margin-top: 6px; }}
 .pair .code {{ font: 700 56px/1 "Public Sans", "Segoe UI", system-ui, sans-serif;
               letter-spacing: .12em; margin: 12px 0 8px; }}
 ol {{ list-style: none; counter-reset: step; margin: 0; padding: 4px 0; }}
 ol li {{ counter-increment: step; position: relative; padding: 6px 0 6px 38px; }}
 ol li::before {{ content: counter(step); position: absolute; left: 0; top: 6px; width: 24px; height: 24px;
                 border-radius: 50%; background: var(--surface-2); color: var(--ink); font-size: 13px;
                 font-weight: 600; line-height: 24px; text-align: center; }}
 .heading {{ display: flex; align-items: center; justify-content: space-between; margin: 32px 4px 10px; }}
 .heading h2, .heading button {{ margin: 0; padding-top: 0; padding-bottom: 0; }}
 #paired {{ list-style: none; margin: 0; padding: 0; }}
 #paired li {{ display: flex; align-items: center; gap: 16px; padding: 10px 0; border-top: 1px solid var(--line); }}
 #paired li:first-child {{ border-top: 0; }}
 #paired li span {{ flex: 1; }}
 #log {{ font: 12px/1.6 "Cascadia Mono", Consolas, monospace; color: var(--hint); white-space: pre-wrap;
        max-height: 45vh; overflow: auto; margin: 0; padding: 16px 20px; }}
 button {{ font: 600 14px "Public Sans", "Segoe UI", system-ui, sans-serif; border-radius: 12px; padding: 10px 20px; cursor: pointer;
          border: 1px solid var(--line); background: var(--surface-2); color: var(--ink); }}
 button:hover {{ border-color: var(--hint); }}
 button.text {{ background: transparent; border: 0; color: var(--link); padding: 6px 4px; }}
 button.text:hover {{ text-decoration: underline; }}
 .pair button {{ margin: 12px 8px 0 0; background: #fff; color: var(--red); border: 0; }}
 .pair button + button {{ background: transparent; color: #fff; border: 1px solid rgba(255, 255, 255, .7); }}
 #quit {{ margin-top: 32px; }}
 [hidden] {{ display: none !important; }}
 @media (max-width: 760px) {{
  .grid {{ grid-template-columns: 1fr; }}
  .getapp {{ flex-direction: column !important; align-items: flex-start; }}
 }}
</style></head><body><main>
<div class="brand">Splitframe <span class="version">{version}</span></div>
<h1 id="title">Waiting for a tablet</h1>
<p class="lead">Use an Android tablet as a second monitor for <b>{host}</b>.</p>
<div id="pairing"></div>
<div id="warnings"></div>
<div class="grid">
 <section class="card getapp" {qr_hidden}>
  <div class="qr">{qr}</div>
  <div>
   <div class="label">Get the app</div>
   <div class="url">{url}</div>
   <p class="hint">{get_app}</p>
  </div>
 </section>
 <section class="card" id="tablet-tile">
  <div class="label"><span class="dot"></span>Tablet</div>
  <div class="val" id="tablet">None connected</div>
  <p class="hint" id="tablet-info"></p>
 </section>
 <section class="card">
  <div class="label">USB</div>
  <div class="val" id="usb">Nothing plugged in</div>
  <p class="hint">With USB debugging on, the app installs and opens by itself.</p>
 </section>
 <section class="card">
  <div class="label">This PC</div>
  <div class="val">{host}</div>
  <p class="hint" id="addresses"></p>
 </section>
</div>
<h2>How to connect</h2>
<div class="card"><ol>
 <li>Get the app on the tablet: scan the code above, or plug the tablet in with USB debugging turned on.</li>
 <li>Open <b>Splitframe</b> on the tablet and tap <b>Connect</b> next to <b>{host}</b> (Wi-Fi), or <b>USB cable</b>.</li>
 <li>The tablet becomes a second monitor. Arrange it in Windows under Settings &gt; System &gt; Display.</li>
</ol></div>
<div id="lid-part" hidden>
<h2>Laptop lid</h2>
<div class="card">
 <label><input type="checkbox" id="lid"> Keep working with the lid closed</label>
 <p class="hint">While a tablet or phone is connected, closing the lid turns off only this laptop's own screen. If
 it's still closed a minute after that disconnects, the laptop goes to sleep. Don't carry it in a bag while connected: it can get hot.</p>
</div>
</div>
<div class="heading"><h2>Paired tablets</h2><button class="text" id="forget-all" hidden>Forget all</button></div>
<div class="card">
 <p class="hint" id="paired-none">None yet. A tablet pairs the first time it connects: over USB by itself,
 over Wi-Fi once you allow it here.</p>
 <ul id="paired"></ul>
</div>
<h2>Activity</h2>
<div class="card" style="padding: 0"><pre id="log"></pre></div>
<button id="quit">Stop Splitframe</button>
</main>
<script>
const $ = id => document.getElementById(id);
let stopped = false;
async function refresh() {{
  if (stopped) return;
  try {{
    const s = await (await fetch("status.json", {{cache: "no-store"}})).json();
    $("title").textContent = s.tablet ? "Connected" : "Waiting for a tablet";
    $("tablet").textContent = s.tablet ? s.tablet.name : "None connected";
    $("tablet-info").textContent = s.tablet
      ? [s.tablet.address, s.tablet.size, s.tablet.stream, s.tablet.for].filter(Boolean).join(" · ") : "";
    $("tablet-tile").className = "card" + (s.tablet ? " live" : "");
    $("usb").textContent = s.usb.length ? s.usb.join("\\n") : "Nothing plugged in";
    $("addresses").textContent = s.addresses.join("  ");
    $("warnings").innerHTML = "";
    for (const name of s.public_networks) {{
      const div = document.createElement("div");
      div.className = "warn";
      div.textContent = `Windows treats the network "${{name}}" as public, so tablets on it can't connect over ` +
        "Wi-Fi. If it's your home network, open Settings > Network & internet, pick it and choose Private network.";
      $("warnings").appendChild(div);
    }}
    const pairing = $("pairing"), shown = new Set([...pairing.children].map(e => e.dataset.request));
    const wanted = new Set(s.pairing.map(r => r.request));
    for (const el of [...pairing.children]) if (!wanted.has(el.dataset.request)) el.remove();
    for (const r of s.pairing) {{
      if (shown.has(r.request)) continue;
      const div = document.createElement("div");
      div.className = "pair";
      div.dataset.request = r.request;
      div.innerHTML = '<div class="label">A tablet asks to connect</div><div class="val"></div>' +
        '<div class="code"></div><div>Allow it only if the tablet shows the same code.</div>' +
        '<button data-answer="allow">Allow</button><button data-answer="refuse">Refuse</button>';
      div.querySelector(".val").textContent = `${{r.name}} (${{r.address}})`;
      div.querySelector(".code").textContent = r.code;
      for (const b of div.querySelectorAll("button"))
        b.onclick = async () => {{
          div.remove();
          await fetch(`${{b.dataset.answer}}?request=${{r.request}}`, {{method: "POST"}});
          refresh();
        }};
      pairing.appendChild(div);
    }}
    $("lid-part").hidden = s.lid === null;
    $("lid").checked = s.lid === true;
    const paired = $("paired");
    paired.innerHTML = "";
    $("paired-none").hidden = s.paired.length > 0;
    $("forget-all").hidden = s.paired.length < 2;
    for (const t of s.paired) {{
      const li = document.createElement("li"), span = document.createElement("span"),
            forget = document.createElement("button");
      span.textContent = `${{t.name}} · last connected ${{t.last_seen}}`;
      forget.textContent = "Forget";
      forget.className = "text";
      forget.onclick = async () => {{
        if (!confirm(`Forget ${{t.name}}? It will have to pair again to connect.`)) return;
        await fetch(`forget?id=${{t.id}}`, {{method: "POST"}});
        refresh();
      }};
      li.append(span, forget);
      paired.appendChild(li);
    }}
    const log = $("log"), atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 4;
    log.textContent = s.log.join("\\n");
    if (atEnd) log.scrollTop = log.scrollHeight;
  }} catch (e) {{
    $("title").textContent = "Not running";
  }}
}}
$("lid").onchange = async () => {{
  await fetch(`lid?closed=${{$("lid").checked ? "work" : "sleep"}}`, {{method: "POST"}});
  refresh();
}};
$("forget-all").onclick = async () => {{
  if (!confirm("Forget all tablets and phones? They will have to pair again to connect. " +
               "If one is connected now, it disconnects.")) return;
  await fetch("forget-all", {{method: "POST"}});
  refresh();
}};
$("quit").onclick = async () => {{
  if (!confirm("Stop Splitframe? Tablets disconnect until you start it again from the Start menu.")) return;
  stopped = true;
  try {{ await fetch("quit", {{method: "POST"}}); }} catch (e) {{}}
  document.body.innerHTML = '<main><div class="brand">Splitframe</div><h1>Stopped</h1>' +
    '<p class="lead">Start it again from the Start menu.</p></main>';
}};
refresh();
setInterval(refresh, 1500);
</script>
</body></html>
"""


def open_url(url):
    """Opens the default browser."""
    if IS_WINDOWS:
        os.startfile(url)
    elif IS_MAC:
        subprocess.run(["/usr/bin/open", url], check=False)
    else:
        import webbrowser
        webbrowser.open(url)


class StatusPage:
    """The status page, served to this PC only: http://127.0.0.1:<random port>/<random token>/.

    It's separate from the stream port, which tablets reach (over USB even as 127.0.0.1), and the token
    keeps other programs' web pages from using it.
    """

    def __init__(self, on_quit):
        import http.server

        token = secrets.token_urlsafe(16)
        page = self
        self.on_quit = on_quit

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # the name http.server calls
                if self.path == f"/{token}/":
                    page._send(self, "text/html; charset=utf-8", page.render().encode())
                elif self.path == f"/{token}/status.json":
                    page._send(self, "application/json", json.dumps(STATUS.snapshot()).encode())
                elif self.path == f"/{token}/PublicSans.ttf" and (font := page_font()):
                    page._send(self, "font/ttf", font)
                else:
                    page._send(self, "text/plain", b"Not found\n", "404 Not Found")

            def do_POST(self):
                path, _, query = self.path.partition("?")
                params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
                if path == f"/{token}/quit":
                    page.on_quit()  # before answering, so the page knows it has stopped
                    page._send(self, "text/plain", b"Stopping\n")
                elif path in (f"/{token}/allow", f"/{token}/refuse"):
                    found = PAIRING.answer(params.get("request", ""), path.endswith("/allow"))
                    page._send(self, "text/plain", b"OK\n" if found else b"No such request\n",
                               "200 OK" if found else "404 Not Found")
                elif path == f"/{token}/lid" and AWAKE and AWAKE.has_lid:
                    set_lid_closed(params.get("closed") == "work")
                    page._send(self, "text/plain", b"OK\n")
                elif path in (f"/{token}/forget", f"/{token}/forget-all"):
                    if not PAIRINGS:
                        found = set()
                    elif path.endswith("-all"):
                        found = PAIRINGS.remove_all()
                    else:
                        found = {params["id"]} if PAIRINGS.remove(params.get("id", "")) else set()
                    if found:
                        log("Forgot a paired tablet: it has to pair again to connect." if len(found) == 1 else
                            f"Forgot {len(found)} paired tablets: they have to pair again to connect.")
                        with STATUS.lock:
                            owner = STATUS.tablet_owner
                        if owner and getattr(owner, "tablet_id", None) in found:
                            owner.stop()
                    page._send(self, "text/plain", b"OK\n" if found else b"Not paired\n",
                               "200 OK" if found else "404 Not Found")
                else:
                    page._send(self, "text/plain", b"Not found\n", "404 Not Found")

            def log_message(self, *args):
                pass

        class Server(http.server.ThreadingHTTPServer):
            def server_bind(self):  # without http.server's look-up of the PC's name, which can take a Mac 30 s
                socketserver.TCPServer.server_bind(self)
                self.server_name, self.server_port = self.server_address[:2]

        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/{token}/"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def _send(handler, ctype, data, status="200 OK"):
        handler.send_response(int(status.split()[0]))
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(data)

    def render(self):
        url = STATUS.app_url()
        play = STATUS.app.play_url if STATUS.app else ""
        offer = bool(play or (url and STATUS.app and STATUS.app.path))
        release = play or (STATUS.app.release_url if offer else "")
        if play:
            url = play.split("://")[1]
            get_app = "Scan the code with the tablet's camera, or search for Splitframe in Google Play on the tablet."
        elif release:
            get_app = ("Scan the code with the tablet's camera: it downloads the app from Splitframe's release on "
                       "GitHub, encrypted. Without internet on the tablet, open this address in its browser "
                       "instead; that download isn't encrypted, so use it only on a network you trust.")
        else:
            get_app = ("Scan the code with the tablet's camera, or open this address in its browser. The download "
                       "isn't encrypted: on a network you don't trust, install over USB instead.")
        template = STATUS_PAGE
        if IS_LINUX:
            template = template.replace("in Windows under Settings &gt; System &gt; Display",
                                        "in System Settings under Display")
        elif IS_MAC:
            template = template.replace("in Windows under Settings &gt; System &gt; Display",
                                        "in System Settings under Displays")
        if not IS_WINDOWS:
            template = template.replace("from the Start menu", "from your applications")
        return template.format(
            logo=LOGO, qr=qr_svg(release or url) if offer else "", qr_hidden="" if offer else "hidden", get_app=get_app,
            url=html.escape(url), host=html.escape(pc_name()), version=html.escape(host_version()))

    def open(self):
        open_url(self.url)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def host_version():
    """This copy's version: version.txt, written by the setup next to this script. Run from source: "dev"."""
    try:
        with open(os.path.join(HERE, "version.txt"), encoding="utf-8") as f:
            return f.read().strip() or "dev"
    except OSError:
        return "dev"


def data_dir():
    """Where Splitframe keeps its log and options for this Windows user."""
    if IS_LINUX and not os.environ.get("LOCALAPPDATA"):  # (the tests set it)
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        return os.path.join(base, "splitframe")
    if IS_MAC and not os.environ.get("LOCALAPPDATA"):
        return os.path.expanduser("~/Library/Application Support/Splitframe")
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Splitframe")


OPTIONS_TEMPLATE = """# Options for Splitframe, used when it starts from the Start menu or at sign-in.
# Put options on the lines below, e.g.
#   --bitrate 30M
#   --output 2
# Lines starting with # are ignored. Quit Splitframe (its icon next to the clock) and start it again
# to use them. All the options are listed in the README, under "Host options".
"""


def settings_file():
    """What's chosen in Splitframe itself. (options.txt is the user's to write.)"""
    return os.path.join(data_dir(), "settings.json")


def options_file():
    return os.path.join(data_dir(), "options.txt")


def read_options_file(path):
    """The options in the tray mode's options file, as command-line arguments."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = [line.strip() for line in f]
    except OSError:
        return []
    return [arg for line in lines for arg in shlex.split(_strip_comment(line))]


def _strip_comment(line):
    """`line` up to a `#` that starts a word outside quotes, as in a shell; `a#b` and `'#2'` keep theirs."""
    quote, i = None, 0
    while i < len(line):
        c = line[i]
        if quote:
            if c == quote:
                quote = None
            elif c == "\\" and quote == '"':
                i += 1
        elif c in "'\"":
            quote = c
        elif c == "\\":
            i += 1
        elif c == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
        i += 1
    return line


# Win32 constants for the tray icon.
_WM_DESTROY, _WM_CLOSE, _WM_ENDSESSION, _WM_CONTEXTMENU = 0x0002, 0x0010, 0x0016, 0x007B
_WM_APP = 0x8000
_NIN_SELECT, _NIN_KEYSELECT, _NIN_BALLOONUSERCLICK = 0x0400, 0x0401, 0x0405
_NIM_ADD, _NIM_MODIFY, _NIM_DELETE, _NIM_SETVERSION = 0, 1, 2, 4
_NIF_MESSAGE, _NIF_ICON, _NIF_TIP, _NIF_INFO, _NIF_SHOWTIP = 0x01, 0x02, 0x04, 0x10, 0x80
_NIIF_USER, _NIIF_LARGE_ICON = 0x04, 0x20
_MB_ICONERROR, _MB_SETFOREGROUND = 0x10, 0x10000
TRAY_WINDOW_CLASS = "SplitframeTray"
TRAY_SHOW = _WM_APP + 2  # posted by a second copy started with --show: open the status page
LID_LABEL = "Keep working with the lid closed"
APP_USER_MODEL_ID = "Splitframe.Host"  # the Start menu shortcut has the same ID, for notifications


def _win32():
    """user32/shell32 functions with their 64-bit-safe prototypes."""
    from ctypes import wintypes as w

    u = ctypes.WinDLL("user32", use_last_error=True)
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    lresult = ctypes.c_ssize_t
    protos = [  # ctypes functions can't be dict keys
        (u.DefWindowProcW, [w.HWND, w.UINT, w.WPARAM, w.LPARAM], lresult),
        (u.RegisterClassExW, [ctypes.c_void_p], w.ATOM),
        (u.CreateWindowExW, [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID], w.HWND),
        (u.DestroyWindow, [w.HWND], w.BOOL),
        (u.PostMessageW, [w.HWND, w.UINT, w.WPARAM, w.LPARAM], w.BOOL),
        (u.FindWindowW, [w.LPCWSTR, w.LPCWSTR], w.HWND),
        (u.GetMessageW, [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT], w.BOOL),
        (u.TranslateMessage, [ctypes.POINTER(w.MSG)], w.BOOL),
        (u.DispatchMessageW, [ctypes.POINTER(w.MSG)], lresult),
        (u.PostQuitMessage, [ctypes.c_int], None),
        (u.RegisterWindowMessageW, [w.LPCWSTR], w.UINT),
        (u.LoadImageW, [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT], w.HANDLE),
        (u.LoadIconW, [w.HINSTANCE, ctypes.c_void_p], w.HICON),
        (u.GetSystemMetrics, [ctypes.c_int], ctypes.c_int),
        (u.CreatePopupMenu, [], w.HMENU),
        (u.AppendMenuW, [w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR], w.BOOL),
        (u.SetMenuDefaultItem, [w.HMENU, w.UINT, w.UINT], w.BOOL),
        (u.TrackPopupMenu, [w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, ctypes.c_void_p],
                           w.BOOL),
        (u.DestroyMenu, [w.HMENU], w.BOOL),
        (u.SetForegroundWindow, [w.HWND], w.BOOL),
        (u.GetCursorPos, [ctypes.POINTER(w.POINT)], w.BOOL),
        (u.MessageBoxW, [w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT], ctypes.c_int),
        (shell.Shell_NotifyIconW, [w.DWORD, ctypes.c_void_p], w.BOOL),
        (shell.SetCurrentProcessExplicitAppUserModelID, [w.LPCWSTR], ctypes.c_long),
        (kernel.GetModuleHandleW, [w.LPCWSTR], w.HMODULE),
    ]
    for fn, argtypes, restype in protos:
        fn.argtypes, fn.restype = argtypes, restype
    return u, shell, kernel


def message_box(text, title="Splitframe"):
    """An error message for the user when there's no console to print it in."""
    if IS_WINDOWS:
        try:
            _win32()[0].MessageBoxW(None, text, title, _MB_ICONERROR | _MB_SETFOREGROUND)
        except Exception:  # noqa: BLE001, S110 - reporting an error must not fail
            pass
    elif IS_LINUX:
        linux.notify(title, text)
    elif IS_MAC:
        mac_tray.alert(text)


class TrayIcon:
    """Splitframe's icon in the notification area, with its menu and notifications.

    Runs a hidden window's message loop on the calling thread; other threads talk to it through post().
    """

    WM_TRAY = _WM_APP + 1
    WM_REFRESH = _WM_APP + 3
    MENU_SHOW, MENU_LOG, MENU_OPTIONS, MENU_QUIT, MENU_LID = 1, 2, 3, 4, 5

    def __init__(self, icon_path, on_show, on_open_log, on_options):
        from ctypes import wintypes as w

        self.user32, self.shell32, kernel32 = _win32()
        self.on_show, self.on_open_log, self.on_options = on_show, on_open_log, on_options
        self.pending = collections.deque()  # notifications to show, from any thread
        self.added = False
        self.taskbar_created = 0  # set below; the window procedure runs while the window is being created
        self.tip = "Splitframe"
        wndproc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_: ClassVar = [
                ("cbSize", w.UINT), ("style", w.UINT), ("lpfnWndProc", wndproc_type), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                ("lpszClassName", w.LPCWSTR), ("hIconSm", w.HICON)]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_: ClassVar = [
                ("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", ctypes.c_wchar * 128),
                ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", ctypes.c_wchar * 256),
                ("uVersion", w.UINT), ("szInfoTitle", ctypes.c_wchar * 64), ("dwInfoFlags", w.DWORD),
                ("guidItem", _COMGUID), ("hBalloonIcon", w.HICON)]

        self.NOTIFYICONDATAW = NOTIFYICONDATAW
        self._wndproc_ref = wndproc_type(self._wndproc)  # keep a reference: Windows calls it
        hinstance = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW(cbSize=ctypes.sizeof(WNDCLASSEXW), lpfnWndProc=self._wndproc_ref,
                         hInstance=hinstance, lpszClassName=TRAY_WINDOW_CLASS)
        if not self.user32.RegisterClassExW(ctypes.byref(wc)):
            raise OSError(f"RegisterClassExW failed (error {ctypes.get_last_error()})")
        # A hidden top-level window (not message-only, so it hears that Explorer restarted).
        self.hwnd = self.user32.CreateWindowExW(0, TRAY_WINDOW_CLASS, "Splitframe", 0, 0, 0, 0, 0,
                                                None, None, hinstance, None)
        if not self.hwnd:
            raise OSError(f"CreateWindowExW failed (error {ctypes.get_last_error()})")
        self.taskbar_created = self.user32.RegisterWindowMessageW("TaskbarCreated")
        self.small_icon = self._load_icon(icon_path, 49, 50)  # SM_CXSMICON, SM_CYSMICON
        self.large_icon = self._load_icon(icon_path, 11, 12)  # SM_CXICON, SM_CYICON
        self._add()

    def _load_icon(self, path, metric_x, metric_y):
        cx, cy = self.user32.GetSystemMetrics(metric_x), self.user32.GetSystemMetrics(metric_y)
        icon = self.user32.LoadImageW(None, path, 1, cx, cy, 0x10) if path and os.path.isfile(path) else None
        return icon or self.user32.LoadIconW(None, ctypes.c_void_p(32512))  # IMAGE_ICON, LR_LOADFROMFILE; IDI_APPLICATION

    def _data(self, flags):
        data = self.NOTIFYICONDATAW(cbSize=ctypes.sizeof(self.NOTIFYICONDATAW), hWnd=self.hwnd, uID=1,
                                    uFlags=flags, uCallbackMessage=self.WM_TRAY, hIcon=self.small_icon)
        data.szTip = self.tip[:127]
        return data

    def _add(self):
        data = self._data(_NIF_MESSAGE | _NIF_ICON | _NIF_TIP | _NIF_SHOWTIP)
        self.added = bool(self.shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(data)))
        if not self.added:
            log("Couldn't add the icon to the notification area; the status page still works.")
            return
        data.uVersion = 4  # NOTIFYICON_VERSION_4: clicks arrive as NIN_SELECT / WM_CONTEXTMENU
        self.shell32.Shell_NotifyIconW(_NIM_SETVERSION, ctypes.byref(data))

    def _flush(self):
        """Show queued notifications and the current tooltip (on the window's thread)."""
        data = self._data(_NIF_TIP | _NIF_SHOWTIP)
        self.shell32.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(data))
        while self.pending:
            title, text = self.pending.popleft()
            data = self._data(_NIF_INFO)
            data.szInfoTitle, data.szInfo = title[:63], text[:255]
            data.dwInfoFlags, data.hBalloonIcon = _NIIF_USER | _NIIF_LARGE_ICON, self.large_icon
            self.shell32.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(data))

    def _menu(self):
        from ctypes import wintypes as w

        menu = self.user32.CreatePopupMenu()
        self.user32.AppendMenuW(menu, 0, self.MENU_SHOW, "Show QR code and status")
        if AWAKE and AWAKE.has_lid:
            self.user32.AppendMenuW(menu, 0x8 if AWAKE.lid_closed else 0, self.MENU_LID, LID_LABEL)  # MF_CHECKED
        self.user32.AppendMenuW(menu, 0, self.MENU_OPTIONS, "Options...")
        self.user32.AppendMenuW(menu, 0, self.MENU_LOG, "Open log")
        self.user32.AppendMenuW(menu, 0x800, 0, None)  # MF_SEPARATOR
        self.user32.AppendMenuW(menu, 0, self.MENU_QUIT, "Quit Splitframe")
        self.user32.SetMenuDefaultItem(menu, self.MENU_SHOW, 0)
        point = w.POINT()
        self.user32.GetCursorPos(ctypes.byref(point))
        self.user32.SetForegroundWindow(self.hwnd)  # so the menu closes when clicking elsewhere
        choice = self.user32.TrackPopupMenu(menu, 0x0100 | 0x0002, point.x, point.y, 0, self.hwnd, None)
        self.user32.DestroyMenu(menu)
        if choice == self.MENU_SHOW:
            self.on_show()
        elif choice == self.MENU_LID:
            set_lid_closed(not AWAKE.lid_closed)
        elif choice == self.MENU_OPTIONS:
            self.on_options()
        elif choice == self.MENU_LOG:
            self.on_open_log()
        elif choice == self.MENU_QUIT:
            self.quit()

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == self.WM_TRAY:
                event = lparam & 0xFFFF
                if event in (_NIN_SELECT, _NIN_KEYSELECT, _NIN_BALLOONUSERCLICK):
                    self.on_show()
                elif event == _WM_CONTEXTMENU:
                    self._menu()
                return 0
            if msg == TRAY_SHOW:
                self.on_show()
                return 0
            if msg == self.WM_REFRESH:
                self._flush()
                return 0
            if self.taskbar_created and msg == self.taskbar_created:
                self._add()  # Explorer restarted and lost the icon
                return 0
            if msg == _WM_ENDSESSION and wparam:
                if AWAKE:
                    AWAKE.close()  # Windows ends this program without the rest of its code
                self.close()  # Windows is signing out or shutting down
                return 0
            if msg == _WM_CLOSE:
                self.close()
                self.user32.DestroyWindow(hwnd)
                return 0
            if msg == _WM_DESTROY:
                self.user32.PostQuitMessage(0)
                return 0
        except Exception as e:  # noqa: BLE001 - never let an exception escape into Windows
            log(f"Tray icon: {e!r}")
        return self.user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def close(self):
        """Removes the icon."""
        if self.added:
            data = self._data(0)
            self.shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(data))
            self.added = False

    def notify(self, title, text):
        """Show a notification. Safe to call from any thread."""
        self.pending.append((title, text))
        self.user32.PostMessageW(self.hwnd, self.WM_REFRESH, 0, 0)

    def set_tip(self, text):
        self.tip = text
        self.user32.PostMessageW(self.hwnd, self.WM_REFRESH, 0, 0)

    def quit(self):
        self.user32.PostMessageW(self.hwnd, _WM_CLOSE, 0, 0)

    def run(self):
        """The message loop; returns after quit()."""
        from ctypes import wintypes as w

        msg = w.MSG()
        while self.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self.user32.TranslateMessage(ctypes.byref(msg))
            self.user32.DispatchMessageW(ctypes.byref(msg))


def open_in_notepad(path):
    subprocess.Popen(["notepad.exe", path], creationflags=NO_WINDOW)  # Windows' own Notepad


def run_tray(page):
    """Tray mode's main loop: the icon, its menu and notifications, until the user quits."""
    global _notifier

    def show():
        log("Opening the status page.")
        if IS_WINDOWS:
            page.open()
        else:
            tray.open(page.url)

    def open_log():
        open_text(os.path.join(data_dir(), "Splitframe.log"))

    def options():
        path = options_file()
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(OPTIONS_TEMPLATE)
        open_text(path)

    if IS_LINUX:
        import splitframe_linux_tray
        tray = splitframe_linux_tray.TrayIcon(
            show, open_log, options, LID_LABEL, lambda: AWAKE.lid_closed if AWAKE and AWAKE.has_lid else None,
            lambda: set_lid_closed(not AWAKE.lid_closed))
        open_text = tray.open
    elif IS_MAC:
        tray = mac_tray.TrayIcon(show, open_log, options)
        open_text = tray.open
    else:
        tray = TrayIcon(os.path.join(HERE, "Splitframe.ico"), show, open_log, options)
        open_text = open_in_notepad
    page.on_quit = tray.quit

    def tip():
        tablet = STATUS.tablet
        tray.set_tip(f"Splitframe: connected to {tablet['name']}" if tablet else "Splitframe: waiting for a tablet")

    STATUS.on_change = tip
    tip()
    _notifier = tray.notify
    try:
        tray.run()
    finally:
        _notifier = None
        STATUS.on_change = None
        tray.close()


def parse_bitrate(text):
    text = text.strip().upper()
    mult = {"K": 1_000, "M": 1_000_000}.get(text[-1:], 1)
    return int(float(text.rstrip("KM")) * mult)


def main():
    tray_mode = "--tray" in sys.argv[1:]
    try:
        run(tray_mode)
    except SystemExit as e:
        if tray_mode and isinstance(e.code, str):
            log(e.code)  # no console to print it in: show it instead
            message_box(e.code)
            raise SystemExit(1) from None
        raise
    except Exception:
        if not tray_mode:
            raise
        import traceback
        log(traceback.format_exc().rstrip())
        message_box("Splitframe stopped because of an unexpected error. The details are in its log:\n"
                    + os.path.join(data_dir(), "Splitframe.log"))
        raise SystemExit(1) from None


def run(tray_mode):
    p = argparse.ArgumentParser(description="Stream a monitor to the Splitframe Android app.")
    p.add_argument("--port", type=int, default=8790)
    p.add_argument("--output", type=int, default=None,
                   help="DXGI output index of the monitor to stream (see --list-outputs). Default: the "
                        "virtual display if there is one, else the main monitor")
    p.add_argument("--fps", type=int, default=60)
    p.add_argument("--bitrate", type=parse_bitrate, default=parse_bitrate("20M"), help="e.g. 20M")
    p.add_argument("--encoder", default="auto", help="auto, " + ", ".join(ENCODER_CANDIDATES))
    p.add_argument("--zero-copy", action="store_true",
                   help="Feed GPU frames straight to NVENC/AMF/QSV (lower CPU use; experimental)")
    p.add_argument("--no-mouse", dest="draw_mouse", action="store_false", help="Don't draw the cursor")
    p.add_argument("--no-audio", action="store_true", help="Don't stream the PC's sound to the tablet")
    p.add_argument("--no-input", action="store_true", help="Ignore touch, pen and keyboard input from the tablet")
    p.add_argument("--no-clipboard", action="store_true",
                   help="Don't share copied text between the PC and the tablet")
    p.add_argument("--clipboard-file", help=argparse.SUPPRESS)  # tests: a text file instead of the clipboard
    p.add_argument("--list-outputs", action="store_true", help="List capturable monitors and exit")
    p.add_argument("--no-auto-resolution", dest="auto_resolution", action="store_false",
                   help="Don't switch the virtual monitor to the tablet's resolution")
    p.add_argument("--portrait", choices=["auto", "native", "rotate"], default="auto",
                   help="Portrait tablets: native portrait mode if the driver offers one, else rotate a "
                        "landscape mode (auto); or force one method")
    p.add_argument("--keep-monitor", action="store_true",
                   help="Windows: leave the virtual monitor on while no tablet is connected")
    p.add_argument("--lid-closed", action="store_true",
                   help="Windows and Linux laptops: closing the lid doesn't put the computer to sleep while a "
                        "tablet is connected (also a choice on the status page)")
    p.add_argument("--resize-any-monitor", action="store_true",
                   help="Allow resolution changes even if the output doesn't look like a virtual display")
    p.add_argument("--vdd-settings", default=VDD_SETTINGS_DEFAULT,
                   help="Virtual Display Driver settings file (default: %(default)s)")
    p.add_argument("--test-pattern", action="store_true",
                   help="Stream a test pattern instead of the screen (works on any OS)")
    p.add_argument("--test-image", help=argparse.SUPPRESS)
    p.add_argument("--pc-name", help=argparse.SUPPRESS)  # the name tablets see (screenshots)  # like --test-pattern, with a picture (screenshots)
    p.add_argument("--ffmpeg", default=bundled_tool("ffmpeg") or "ffmpeg")
    p.add_argument("--adb", default=bundled_tool("adb"), help="Path to adb (USB mode)")
    p.add_argument("--no-adb", action="store_true", help="Don't use USB (adb) at all")
    p.add_argument("--apk", default=os.path.join(HERE, "Splitframe.apk"),
                   help="The app to hand out to tablets (default: Splitframe.apk next to this script)")
    p.add_argument("--no-usb-install", action="store_true",
                   help="Don't install or update the app on USB-connected tablets")
    p.add_argument("--discovery-port", type=int, default=None,
                   help="UDP port for Wi-Fi discovery (default: --port + 1)")
    p.add_argument("--no-discovery", action="store_true", help="Don't answer Wi-Fi discovery broadcasts")
    p.add_argument("--ffmpeg-loglevel", default="warning")
    p.add_argument("--tray", action="store_true",
                   help="Run without a console window: an icon in the notification area, a status page in the "
                        "browser and a log file. Also reads options from %%LOCALAPPDATA%%\\Splitframe\\options.txt")
    p.add_argument("--show", action="store_true",
                   help="With --tray: open the status page (if Splitframe is already running, it opens there)")
    p.add_argument("-v", "--verbose", action="store_true")
    if tray_mode:
        global _notifier
        if IS_MAC and not mac_tray.connect():
            sys.exit("--tray needs Splitframe.app on a Mac. Leave it out to run here.")
        if not (IS_WINDOWS or IS_LINUX or IS_MAC):
            sys.exit("--tray needs Windows, Linux or a Mac.")
        p.error = lambda message: sys.exit(f"Splitframe couldn't start: {message}.\n\n"
                                           f"Check the options in {options_file()}.")
        args = p.parse_args(read_options_file(options_file()) + sys.argv[1:])
        if IS_MAC:  # the app itself runs only once
            _notifier = mac_tray.notify
        elif IS_LINUX:
            instance = linux.SingleInstance(data_dir())
            if instance.other_url is not None:  # already running: show its status page instead
                if args.show and instance.other_url:
                    open_url(instance.other_url)
                return
            _notifier = linux.notify
        else:
            u32, shell32, _ = _win32()
            running = u32.FindWindowW(TRAY_WINDOW_CLASS, None)
            if running:
                # Already running in the tray: show its status page instead of starting a second copy.
                if args.show:
                    u32.PostMessageW(running, TRAY_SHOW, 0, 0)
                return
            shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        open_log_file(os.path.join(data_dir(), "Splitframe.log"))
    else:
        args = p.parse_args()
    if args.test_image:
        args.test_pattern = True
    global PC_NAME
    PC_NAME = args.pc_name

    if IS_WINDOWS:
        make_dpi_aware()
        outputs = dxgi_outputs()
        if args.list_outputs:
            auto = pick_output()[0] if outputs else None
            for i, name, (l, t, r, b), rotation in outputs:
                adapter, _monitor, primary = display_device_info(name)
                tags = (", primary" if primary else "") + (
                    ", virtual" if VIRTUAL_DISPLAY_PATTERN.search(adapter) else "") + (
                    f", rotated {ROTATION_DEGREES[rotation]}°" if rotation in (2, 3, 4) else "") + (
                    ", streamed by default" if i == auto else "")
                print(f"  --output {i}: {name}  {r - l}x{b - t} at ({l}, {t})  [{adapter}{tags}]")
            ours = [a for a in display_adapters() if TabletMonitor.ADAPTER.search(a[1])]
            if ours and not any(a[2] for a in ours):
                print("  The virtual monitor is off, as no tablet is connected. To list it, connect one, or turn it on "
                      "in Windows' display settings.")
            return
        if not args.test_pattern and args.output is not None and args.output not in {o[0] for o in outputs}:
            log(f"Warning: monitor output {args.output} not found. Run with --list-outputs.")
    elif args.list_outputs:
        sys.exit("--list-outputs needs Windows.")

    if IS_LINUX and not args.test_pattern:
        try:
            linux.check(wait=60 if tray_mode else 0)  # at sign-in the desktop may still be starting
        except linux.CaptureError as e:
            sys.exit(f"Can't capture the screen: {e}. --test-pattern works without it.")
    elif IS_MAC and not args.test_pattern:
        try:
            problem = mac.check(control=not args.no_input)
        except capture.CaptureError as e:
            if not tray_mode:
                sys.exit(f"Can't capture the screen: {e}\n(--test-pattern works without it.)")
            problem = str(e)  # it can be allowed while this runs
            notify("Splitframe can't show the screen yet", problem[:1].upper() + problem[1:] + ".")
        log("Mac support is a first version.")
        if problem:
            log(f"Note: {problem}.")
    elif not IS_WINDOWS and not args.test_pattern:
        sys.exit("Screen capture needs Windows, Linux or a Mac. On other systems use --test-pattern.")
    if not shutil.which(args.ffmpeg):
        sys.exit(f"ffmpeg not found ({args.ffmpeg}). Install it or pass --ffmpeg PATH.")

    encoder = pick_encoder(args.ffmpeg, args.encoder)
    global TABLET_MONITOR
    if IS_WINDOWS and not args.test_pattern and args.output is None and not args.keep_monitor and any(
            TabletMonitor.ADAPTER.search(a[1]) for a in display_adapters()):
        TABLET_MONITOR = TabletMonitor(os.path.join(data_dir(), "monitor.json"))
    if args.test_pattern:
        what = "test pattern"
    elif args.output is None:
        what = "monitor: " + (pick_output()[1] if IS_WINDOWS and not TABLET_MONITOR
                              else "a virtual one, added when a tablet connects")
    else:
        what = f"monitor output {args.output}"
    log(f"Splitframe {host_version()}")
    log(f"Encoder: {encoder}, {args.fps} fps, {args.bitrate // 1_000_000} Mbit/s, {what}")

    app = AppPackage(args.apk)
    if args.verbose:
        log(f"App to hand out: {app.path or 'none'}"
            + (f" (version {app.version_name}, code {app.version_code})" if app.version_code else ""))

    if IS_WINDOWS:
        threading.Thread(target=warn_public_networks, daemon=True).start()

    # The PC's TLS identity and the tablets paired with it.
    global IDENTITY, PAIRINGS
    IDENTITY = security.Identity(os.path.join(data_dir(), "identity"))
    PAIRINGS = security.Pairings(os.path.join(data_dir(), "pairings.json"))
    tls_context = IDENTITY.server_context()
    if IDENTITY.created:
        log("Made this PC's encryption key. Tablets pair with it the first time they connect.")
    if args.verbose:
        log(f"This PC's fingerprint: {IDENTITY.fingerprint}")
    PAIRING.console = not tray_mode and sys.stdin is not None and sys.stdin.isatty()
    global CLIPBOARD
    CLIPBOARD = make_clipboard(args)

    if not args.no_discovery:
        dport = args.discovery_port or args.port + 1
        threading.Thread(target=discovery_loop, args=(dport, args.port, app), daemon=True).start()

    # Look up the addresses before opening the port: the lookup can take seconds, and a tablet that
    # connected meanwhile would sit unanswered in the accept queue.
    ips = local_ips()
    if tray_mode and not IS_WINDOWS:
        for _ in range(15):  # at sign-in Wi-Fi may still be connecting
            if ips:
                break
            time.sleep(2)
            ips = local_ips()
    server = open_server(args.port)
    if TABLET_MONITOR:  # (once the port is ours, so no other copy is streaming it)
        TABLET_MONITOR.turn_off()
    global AWAKE
    if not args.test_pattern:
        AWAKE = power.KeepAwake(power.this_system(), os.path.join(data_dir(), power.STATE_FILE), log,
                                args.lid_closed or saved_lid_closed())
    log(f"Listening on port {args.port}. Wi-Fi address(es) for the app: {', '.join(ips) or 'unknown'}"
        + ("" if args.no_discovery else " (the app also finds this PC automatically)"))
    STATUS.set(port=args.port, ips=ips, app=app)
    if tray_mode:
        if app.play_url:
            log("The app for the tablet is on Google Play. The QR code on the status page leads to it.")
        elif app.path and ips:
            log(f"To install the app on a tablet, open http://{ips[0]}:{args.port}/ in its browser, "
                "or scan the QR code on the status page"
                + (" (it downloads the app from GitHub, encrypted)." if app.release_url else "."))
    else:
        print_app_link(ips, args.port, app)

    # After listen(): a freshly installed app connects as soon as it's opened.
    if args.adb and not args.no_adb:
        threading.Thread(target=adb_reverse_loop, args=(args.adb, args.port, app, not args.no_usb_install),
                         daemon=True).start()
    elif not args.no_adb:
        log("adb not found: USB mode disabled (Wi-Fi still works). Pass --adb PATH to enable it.")

    sessions = {"current": None}
    lock = threading.Lock()

    def handle(conn, addr):
        """Tell the app's (TLS) stream connections from browser requests, by the first bytes sent."""
        try:
            conn.settimeout(10)
            first_byte = conn.recv(1, socket.MSG_PEEK)
            if first_byte == b"\x16":  # a TLS handshake: the app
                conn = TlsChannel(conn, tls_context)
                hello = json.loads(read_line(conn))
                if not isinstance(hello, dict):
                    raise ValueError("the hello isn't a JSON object")
                if not authorize(conn, hello, addr[0], IDENTITY, PAIRINGS):
                    conn.close()
                    return
            else:
                first = read_line(conn)
                if first.startswith((b"GET ", b"HEAD ")):
                    serve_http(conn, first, app)
                elif first.startswith(b"{"):
                    log(f"An older Splitframe app tried to connect from {addr[0]}. Update it: newer apps "
                        "connect securely. It offers the update itself, or open this PC's address in the "
                        "tablet's browser.")
                conn.close()
                return
        except (OSError, EOFError, ValueError) as e:
            if args.verbose:
                log(f"Connection from {addr[0]} closed without a valid hello or request ({str(e) or 'it closed'}).")
            conn.close()
            return
        session = Session(conn, addr, args, encoder, hello)
        with lock:
            old, sessions["current"] = sessions["current"], session
        if old:
            old.stop()  # a new tablet connection replaces the old one
        session.run()

    def stop_serving():
        """The status page's Stop button, without a tray: close the server, so serve() returns and we quit."""
        log("Stopping (from the status page).")
        try:
            server.shutdown(socket.SHUT_RDWR)  # wakes accept() on Linux and macOS
        except OSError:
            pass  # Windows: closing is enough
        server.close()

    def serve():
        while True:
            try:
                conn, addr = server.accept()
            except OSError:
                return  # the server was closed: quitting
            threading.Thread(target=handle, args=(conn, addr), daemon=True).start()

    if not IS_WINDOWS:
        # Signing out or shutting down: quit normally, which puts back what closing the lid does.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    page = None
    try:
        if tray_mode:
            accepting = threading.Thread(target=serve, daemon=True)
            accepting.start()
            page = StatusPage(on_quit=stop_serving)
            if IS_LINUX:
                instance.publish(page.url)
            if args.show:
                page.open()
            try:
                run_tray(page)  # until the user quits
            except OSError as e:
                if IS_WINDOWS:
                    raise
                log(f"No icon next to the clock: {e}. The status page has the button to stop Splitframe.")
                accepting.join()
            log("Quitting.")
        else:
            if not PAIRING.console:
                # No terminal to ask in (started by a script or a service): allow new tablets on the page.
                page = StatusPage(on_quit=stop_serving)
                log(f"To allow a new tablet over Wi-Fi, open {page.url}")
            serve()
    except KeyboardInterrupt:
        log("Shutting down.")
    finally:
        with lock:
            if sessions["current"]:
                sessions["current"].stop()
                if TABLET_MONITOR:
                    TABLET_MONITOR.release(sessions["current"])
        if TABLET_MONITOR:
            TABLET_MONITOR.turn_off()
        if AWAKE:
            AWAKE.close()
        server.close()
        if page:
            page.close()


if __name__ == "__main__":
    main()
