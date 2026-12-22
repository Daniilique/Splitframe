"""Unit tests for the UltraDisplay host. Standard library only:  python -m unittest discover host/tests"""

from __future__ import annotations

import array
import ctypes
import os
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import ultradisplay_host as h

IS_WINDOWS = sys.platform == "win32"
IS_64BIT = struct.calcsize("P") == 8


# --------------------------------------------------------------------------- FLV parsing

def flv_tag(tag_type: int, body: bytes) -> bytes:
    return bytes([tag_type]) + len(body).to_bytes(3, "big") + bytes(7) + body + (11 + len(body)).to_bytes(4, "big")


class FlvTest(unittest.TestCase):
    SPS = b"\x67\x64\x00\x1f\xac"
    PPS = b"\x68\xee\x3c\xb0"

    def stream(self) -> bytes:
        avcc = (bytes([1, 0x64, 0, 0x1F, 0xFF, 0xE1]) + len(self.SPS).to_bytes(2, "big") + self.SPS
                + bytes([1]) + len(self.PPS).to_bytes(2, "big") + self.PPS)
        idr = b"\x65\x88\x84\x00"
        sei = b"\x06\x05\x01"
        p_frame = b"\x41\x9a\x02"
        header = b"FLV\x01\x01" + (9).to_bytes(4, "big") + bytes(4)  # header + PreviousTagSize0
        return (header
                + flv_tag(9, bytes([0x17, 0, 0, 0, 0]) + avcc)  # sequence header
                + flv_tag(18, b"metadata")  # script data: ignored
                + flv_tag(9, bytes([0x17, 1, 0, 0, 0]) + len(sei).to_bytes(4, "big") + sei
                          + len(idr).to_bytes(4, "big") + idr)  # keyframe, 2 NALs
                + flv_tag(9, bytes([0x27, 1, 0, 0, 0]) + len(p_frame).to_bytes(4, "big") + p_frame))

    def test_config_and_frames_become_annexb(self):
        import io
        packets = []
        with self.assertRaises(EOFError):  # raised when the stream ends; packets read so far are kept
            packets.extend(h.flv_video_packets(io.BytesIO(self.stream())))
        sc = h.START_CODE
        self.assertEqual(packets[0], (h.TYPE_CONFIG, 0, sc + self.SPS + sc + self.PPS))
        self.assertEqual(packets[1], (h.TYPE_FRAME, h.FLAG_KEYFRAME, sc + b"\x06\x05\x01" + sc + b"\x65\x88\x84\x00"))
        self.assertEqual(packets[2], (h.TYPE_FRAME, 0, sc + b"\x41\x9a\x02"))
        self.assertEqual(len(packets), 3)

    def test_rejects_non_flv(self):
        import io
        with self.assertRaises(ValueError):
            next(h.flv_video_packets(io.BytesIO(b"NOTFLV\x00\x00\x00")))


# --------------------------------------------------------------------------- audio

class AudioTest(unittest.TestCase):
    def test_downmix_keeps_front_left_right(self):
        six = array.array("f", [1, 2, 3, 4, 5, 6, 11, 12, 13, 14, 15, 16]).tobytes()
        self.assertEqual(array.array("f", h._first_two_channels(six, 6, 4)).tolist(), [1, 2, 11, 12])
        quad = array.array("h", [1, 2, 3, 4, 5, 6, 7, 8]).tobytes()
        self.assertEqual(array.array("h", h._first_two_channels(quad, 4, 2)).tolist(), [1, 2, 5, 6])

    def test_test_tone_is_paced_stereo_float(self):
        tone = h.TestTone()
        with mock.patch.object(h.time, "monotonic", return_value=tone.start + 0.5):
            data = tone.read()
        self.assertEqual(len(data), 24000 * 2 * 4)  # 0.5 s of 48 kHz stereo float32
        with mock.patch.object(h.time, "monotonic", return_value=tone.start + 0.5):
            self.assertEqual(tone.read(), b"")  # nothing more due yet


# --------------------------------------------------------------------------- driver settings

SAMPLE_VDD = """<?xml version='1.0' encoding='utf-8'?>
<!-- === VIRTUAL DISPLAY DRIVER SETTINGS === -->
<vdd_settings>
    <resolutions>
        <resolution>
            <width>1920</width>
            <height>1080</height>
            <refresh_rate>60</refresh_rate>
        </resolution>
    </resolutions>
</vdd_settings>
"""


class VddSettingsTest(unittest.TestCase):
    def test_adds_once_keeps_rest_of_file_and_backs_up(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "vdd_settings.xml")
            with open(path, "w", encoding="utf-8") as f:
                f.write(SAMPLE_VDD)
            self.assertTrue(h.vdd_add_resolution(path, 1600, 2560, 60))
            self.assertFalse(h.vdd_add_resolution(path, 1600, 2560, 60))  # already there
            self.assertFalse(h.vdd_add_resolution(path, 1920, 1080, 60))
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertIn("<!-- === VIRTUAL DISPLAY DRIVER SETTINGS === -->", text)  # comment kept
            self.assertEqual(text.count("<resolution>"), 2)
            self.assertIn("<width>1600</width>", text)
            with open(path + ".ultradisplay.bak", encoding="utf-8") as f:
                self.assertEqual(f.read(), SAMPLE_VDD)
            import xml.etree.ElementTree as ET
            ET.parse(path)  # still valid XML


# --------------------------------------------------------------------------- resolution / rotation logic

class FakeWindows:
    """A virtual monitor whose driver offers the modes in `offered` (native orientation).

    Mode lists follow the current rotation, like Windows; `native_portrait=False` models a driver
    that ignores portrait entries in its settings."""

    def __init__(self, native_portrait, offered=((2560, 1600),)):
        self.native = native_portrait
        self.xml = set(offered)
        self.offered = set(offered)
        self.current = (2560, 1600, 60, 0)
        self.reloads = 0
        self.applied = []

    def modes(self, dev):
        rotated = self.current[3] == h.DMDO_90
        return {((b, a) if rotated else (a, b)) + (r,) for a, b in self.offered for r in (60, 120)}

    def set_mode(self, dev, w, hgt, rate, orientation=0, test=False):
        native = (hgt, w) if orientation == h.DMDO_90 else (w, hgt)
        if native not in self.offered:
            return -2  # DISP_CHANGE_BADMODE
        if not test:
            self.current = (w, hgt, rate, orientation)
            self.applied.append(self.current)
        return 0

    def add(self, path, w, hgt, rate):
        if (w, hgt) in self.xml:
            return False
        self.xml.add((w, hgt))
        return True

    def reload(self):
        self.reloads += 1
        self.offered = {m for m in self.xml if self.native or m[0] >= m[1]}


class EnsureResolutionTest(unittest.TestCase):
    def run_case(self, fw, w, hgt, portrait="auto", fps=60):
        clock = [0.0]
        fake_time = types.SimpleNamespace(monotonic=lambda: clock[0],
                                          sleep=lambda s: clock.__setitem__(0, clock[0] + s))
        args = types.SimpleNamespace(output=1, fps=fps, resize_any_monitor=False, vdd_settings="x",
                                     portrait=portrait)
        fw.applied.clear()
        with mock.patch.multiple(
                h, output_device_name=lambda i: r"\\.\DISPLAY2",
                display_device_info=lambda d: ("Virtual Display Driver", "", False),
                display_modes=fw.modes, current_mode=lambda d: fw.current, set_display_mode=fw.set_mode,
                vdd_add_resolution=fw.add, vdd_reload=fw.reload, time=fake_time, log=lambda m: None):
            h.ensure_resolution(args, w, hgt)
        return fw.applied, clock[0]

    def test_native_portrait_when_driver_supports_it(self):
        applied, _ = self.run_case(FakeWindows(native_portrait=True), 1600, 2560)
        self.assertEqual(applied, [(1600, 2560, 60, h.DMDO_DEFAULT)])

    def test_rotation_fallback_and_it_is_remembered(self):
        fw = FakeWindows(native_portrait=False)
        applied, waited = self.run_case(fw, 1600, 2560)
        self.assertEqual(applied, [(1600, 2560, 60, h.DMDO_90)])
        self.assertGreater(waited, 10)  # first time: waited for the driver to (not) pick it up
        applied, waited = self.run_case(fw, 1600, 2560)
        self.assertEqual((applied, waited), ([], 0))  # already set up, no waiting
        applied, _ = self.run_case(fw, 2560, 1600)  # back to landscape un-rotates
        self.assertEqual(applied, [(2560, 1600, 60, h.DMDO_DEFAULT)])
        applied, waited = self.run_case(fw, 1600, 2560)  # and portrait again, instantly
        self.assertEqual(applied, [(1600, 2560, 60, h.DMDO_90)])
        self.assertLess(waited, 1)

    def test_forced_methods(self):
        applied, _ = self.run_case(FakeWindows(native_portrait=True), 1600, 2560, portrait="rotate")
        self.assertEqual(applied, [(1600, 2560, 60, h.DMDO_90)])
        applied, _ = self.run_case(FakeWindows(native_portrait=False), 1600, 2560, portrait="native")
        self.assertEqual(applied, [])

    def test_refresh_rate_follows_fps(self):
        applied, _ = self.run_case(FakeWindows(native_portrait=False), 2560, 1600, fps=120)
        self.assertEqual(applied, [(2560, 1600, 120, h.DMDO_DEFAULT)])
        applied, _ = self.run_case(FakeWindows(native_portrait=False), 2560, 1600, fps=30)
        self.assertEqual(applied, [])  # 60 Hz (lowest rate >= 30) is already current

    def test_leaves_primary_or_real_monitors_alone(self):
        fw = FakeWindows(native_portrait=True)
        args = types.SimpleNamespace(output=1, fps=60, resize_any_monitor=False, vdd_settings="x", portrait="auto")
        for info in (("Virtual Display Driver", "", True), ("NVIDIA GeForce", "MONITOR\\DEL1234", False)):
            with mock.patch.multiple(h, output_device_name=lambda i: r"\\.\DISPLAY1",
                                     display_device_info=lambda d, info=info: info,
                                     set_display_mode=fw.set_mode, log=lambda m: None):
                h.ensure_resolution(args, 1600, 2560)
        self.assertEqual(fw.applied, [])


# --------------------------------------------------------------------------- pen state machine

class SyntheticPenTest(unittest.TestCase):
    def frames_for(self, updates):
        pen = object.__new__(h.SyntheticPen)
        pen.in_range = pen.in_contact = pen.second_button = False
        pen.errors = 0
        frames = []
        pen._frame = lambda x, y, pr, tx, ty, fl, pf, change=0: frames.append((pf, change))
        out = []
        for u in updates:
            frames.clear()
            pen.update(*u)
            out.append(list(frames))
        return out

    def test_hover_touch_drag_lift_leave(self):
        P = h.SyntheticPen
        r, c = h.PEN_IN_RANGE, h.PEN_CONTACT
        steps = self.frames_for([
            (10, 10, 0, 0, 0, r), (10, 10, 65535, 0, 0, r | c), (11, 11, 30000, 0, 0, r | c),
            (11, 11, 0, 0, 0, r), (11, 11, 0, 0, 0, 0)])
        self.assertEqual(steps[0], [(P.INRANGE | P.UPDATE, 0)])
        self.assertEqual(steps[1], [(P.INRANGE | P.INCONTACT | P.FIRSTBUTTON | P.DOWN, P.FIRST_DOWN)])
        self.assertEqual(steps[2], [(P.INRANGE | P.INCONTACT | P.FIRSTBUTTON | P.UPDATE, 0)])
        self.assertEqual(steps[3], [(P.INRANGE | P.UP, P.FIRST_UP), (P.INRANGE | P.UPDATE, 0)])
        self.assertEqual(steps[4], [(P.UPDATE, 0)])

    def test_touch_without_hover_and_barrel_is_right_button(self):
        P = h.SyntheticPen
        steps = self.frames_for([(1, 1, 65535, 0, 0, h.PEN_IN_RANGE | h.PEN_CONTACT | h.PEN_BARREL),
                                 (1, 1, 0, 0, 0, 0)])
        self.assertEqual(steps[0], [(P.INRANGE | P.UPDATE, 0),
                                    (P.INRANGE | P.INCONTACT | P.SECONDBUTTON | P.DOWN, P.SECOND_DOWN)])
        self.assertEqual(steps[1], [(P.INRANGE | P.UP, P.SECOND_UP), (P.UPDATE, 0)])


# --------------------------------------------------------------------------- keyboard bookkeeping

class KeyReleaseTest(unittest.TestCase):
    def test_held_keys_are_released_on_close(self):
        w = object.__new__(h.WindowsInput)
        w.pen_device = None
        w.keys_down = {}
        sent = []
        w._send_key = lambda vk, scan, flags: sent.append((vk, flags))
        w.user32 = types.SimpleNamespace(MapVirtualKeyW=lambda vk, m: {0x25: 0xE04B}.get(vk, 0x1D))
        w.key(0xA2, True, False)  # Ctrl down
        w.key(0x25, True, False)  # Left arrow down: extended via its E0 scan code
        self.assertEqual(sent[-1], (0x25, w.KEYEVENTF_EXTENDEDKEY))
        w.close()
        self.assertEqual(w.keys_down, {})
        self.assertIn((0xA2, w.KEYEVENTF_KEYUP), sent)
        self.assertIn((0x25, w.KEYEVENTF_KEYUP | w.KEYEVENTF_EXTENDEDKEY), sent)


# --------------------------------------------------------------------------- Windows ABI

@unittest.skipUnless(IS_WINDOWS and IS_64BIT, "Windows x64 struct layouts")
class WindowsStructLayoutTest(unittest.TestCase):
    """Sizes from the Windows SDK headers (x64). A mismatch would corrupt SendInput/pen calls."""

    def test_sizes(self):
        expected = {
            h._MOUSEINPUT: 32, h._KEYBDINPUT: 24, h._INPUT: 40,
            h._POINTER_INFO: 96, h._POINTER_PEN_INFO: 120, h._POINTER_TOUCH_INFO: 144, h._POINTER_TYPE_INFO: 152,
            h._DEVMODEW: 220, h._DISPLAY_DEVICEW: 840,
        }
        for struct_type, size in expected.items():
            with self.subTest(struct_type.__name__):
                self.assertEqual(ctypes.sizeof(struct_type), size)

    def test_offsets(self):
        self.assertEqual(h._INPUT.u.offset, 8)
        self.assertEqual(h._POINTER_TYPE_INFO.u.offset, 8)
        self.assertEqual(h._POINTER_INFO.PerformanceCount.offset, 80)
        self.assertEqual(h._DEVMODEW.dmPelsWidth.offset, 172)
        self.assertEqual(h._DEVMODEW.dmDisplayOrientation.offset, 84)


@unittest.skipUnless(IS_WINDOWS, "needs Windows")
class WindowsApiSmokeTest(unittest.TestCase):
    """Calls the real Windows APIs the host uses (no display or GPU needed to not crash)."""

    def test_dxgi_and_display_queries(self):
        h.make_dpi_aware()
        outputs = h.dxgi_outputs()  # a CI runner may have zero or one output
        self.assertIsInstance(outputs, list)
        for i, name, rect, rotation in outputs:
            self.assertTrue(name.startswith("\\\\.\\"), name)
            self.assertIn(rotation, (0, 1, 2, 3, 4))
            h.display_device_info(name)
            h.display_modes(name)
            h.current_mode(name)


if __name__ == "__main__":
    unittest.main()
