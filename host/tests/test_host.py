"""Unit tests for the Splitframe host. Standard library only:  python -m unittest discover host/tests"""

from __future__ import annotations

import array
import ctypes
import os
import struct
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import splitframe_host as h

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

class VideoQueueTest(unittest.TestCase):
    """When the network falls behind, the host skips to the next keyframe instead of lagging more."""

    def setUp(self):
        self.clock = [100.0]
        patcher = mock.patch.object(h.time, "monotonic", lambda: self.clock[0])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.q = h.VideoQueue(max_age=0.15)

    def frame(self, name, key=False):
        self.q.put(h.TYPE_FRAME, h.FLAG_KEYFRAME if key else 0, name)

    def test_frames_on_time_all_go_out(self):
        self.q.put(h.TYPE_CONFIG, 0, b"sps")
        self.frame(b"k", key=True)
        self.frame(b"p1")
        self.assertEqual([self.q.get()[3] for _ in range(3)], [b"sps", b"k", b"p1"])
        self.assertEqual(self.q.skipped, 0)

    def test_a_late_frame_skips_to_the_next_keyframe(self):
        self.frame(b"k1", key=True)
        self.frame(b"p1")
        self.frame(b"p2")
        self.clock[0] += 0.5  # the network stalled
        self.assertEqual(self.q.get()[3], b"k1")  # keyframes always go: later frames need them
        self.frame(b"p3")
        self.frame(b"k2", key=True)
        self.frame(b"p4")
        self.assertEqual(self.q.get()[3], b"k2")  # p1 and p2 are late; p3 depends on them
        self.assertEqual(self.q.get()[3], b"p4")
        self.assertEqual((self.q.skipped, self.q.catch_ups), (3, 1))

    def test_stamp_is_when_the_frame_was_encoded(self):
        self.frame(b"k", key=True)
        self.clock[0] += 0.1
        self.assertEqual(self.q.get()[0], 100_000)

    def test_close_wakes_a_waiting_sender(self):
        import threading
        got = []
        t = threading.Thread(target=lambda: got.append(self.q.get()))
        t.start()
        self.q.close()
        t.join(2)
        self.assertEqual(got, [None])

    def test_a_new_encoder_takes_over_at_a_keyframe_after_its_burst(self):
        switched = []
        self.q.on_switch = switched.append
        self.q.put(h.TYPE_CONFIG, 0, b"sps1", 1)
        self.q.put(h.TYPE_FRAME, h.FLAG_KEYFRAME, b"k1", 1)  # the first encoder: at once
        self.assertEqual([self.q.get()[3] for _ in range(2)], [b"sps1", b"k1"])
        self.q.put(h.TYPE_CONFIG, 0, b"sps2", 2, 0.3)
        self.q.put(h.TYPE_FRAME, h.FLAG_KEYFRAME, b"burst-k", 2, 0.3)  # in its start-up burst: too late
        self.q.put(h.TYPE_FRAME, 0, b"burst-p", 2, 0.3)
        self.clock[0] += 0.5
        self.q.put(h.TYPE_FRAME, 0, b"p1", 1)  # the old one goes on meanwhile
        self.q.put(h.TYPE_FRAME, 0, b"p2", 1)
        self.assertEqual([self.q.get()[3] for _ in range(2)], [b"p1", b"p2"])
        self.q.put(h.TYPE_FRAME, 0, b"new-p", 2, 0.3)
        self.q.put(h.TYPE_FRAME, 0, b"p3", 1)
        self.q.put(h.TYPE_FRAME, h.FLAG_KEYFRAME, b"k2", 2, 0.3)  # the forced keyframe after the burst
        self.q.put(h.TYPE_FRAME, 0, b"old-p4", 1)  # the old encoder is now ignored
        self.q.put(h.TYPE_FRAME, 0, b"p5", 2, 0.3)
        self.assertEqual([self.q.get()[3] for _ in range(3)], [b"sps2", b"k2", b"p5"])  # p3 was dropped
        self.assertEqual((switched, self.q.generation, self.q.replaced, self.q.skipped), ([1, 2], 2, 1, 0))

    def test_skip_to_keyframe_when_the_tablet_is_far_behind(self):
        self.frame(b"k1", key=True)
        self.assertEqual(self.q.get()[3], b"k1")
        self.frame(b"p1")
        self.q.skip_to_keyframe()  # also what's waiting
        self.frame(b"p2")
        self.frame(b"k2", key=True)
        self.assertEqual(self.q.get()[3], b"k2")
        self.assertEqual((self.q.skipped, self.q.catch_ups), (2, 1))

    def test_get_says_how_long_a_packet_waited(self):
        self.frame(b"k", key=True)
        self.clock[0] += 0.05
        self.assertAlmostEqual(self.q.get()[4], 0.05)


class ClipboardShareTest(unittest.TestCase):
    """Shared clipboard: what's copied on one side goes to the other, once, and never back."""

    class Fake:
        def __init__(self, text=None):
            self.text, self.seq, self.writes = text, 0, []

        def sequence(self):
            return self.seq

        def get_text(self):
            return self.text

        def set_text(self, text):
            self.text = text
            self.seq += 1
            self.writes.append(text)
            return True

        def copy(self, text):  # someone copies on the PC
            self.text = text
            self.seq += 1

    def setUp(self):
        self.pc = self.Fake("copied before the host started")
        self.share = h.ClipboardShare(self.pc)

    def test_only_what_is_copied_later(self):
        self.assertIsNone(self.share.poll())
        self.pc.copy("one\r\ntwo")
        self.assertEqual(self.share.poll(), "one\ntwo")  # the tablet gets \n
        self.assertIsNone(self.share.poll())  # once

    def test_from_the_tablet_is_not_sent_back(self):
        self.assertTrue(self.share.from_tablet("a\nb"))
        self.assertEqual(self.pc.writes, ["a\r\nb"])  # the PC gets \r\n
        self.assertIsNone(self.share.poll())  # the clipboard changed, but to what the tablet sent
        self.assertTrue(self.share.from_tablet("a\nb"))
        self.assertEqual(len(self.pc.writes), 1)  # nothing new to set

    def test_copying_the_same_text_again_on_the_pc(self):
        self.pc.copy("x")
        self.assertEqual(self.share.poll(), "x")
        self.pc.copy("x")
        self.assertIsNone(self.share.poll())  # the tablet already has it

    def test_nothing_or_too_long(self):
        self.pc.copy(None)  # an image, say
        self.assertIsNone(self.share.poll())
        self.pc.copy("x" * (h.CLIPBOARD_LIMIT + 1))
        with mock.patch.object(h, "log"):
            self.assertIsNone(self.share.poll())

    def test_file_clipboard(self):
        with tempfile.TemporaryDirectory() as d:
            share = h.ClipboardShare(h.FileClipboard(os.path.join(d, "clip.txt")))
            self.assertIsNone(share.poll())
            self.assertTrue(share.from_tablet("hi\nthere"))
            with open(os.path.join(d, "clip.txt"), encoding="utf-8", newline="") as f:
                self.assertEqual(f.read(), "hi\r\nthere")
            self.assertIsNone(share.poll())


@unittest.skipUnless(sys.platform == "win32", "Windows clipboard")
class WindowsClipboardTest(unittest.TestCase):
    def test_round_trip(self):
        clipboard = h.WindowsClipboard()
        before = clipboard.sequence()
        if not clipboard.set_text("Splitframe test: ü 🙂\r\nline 2"):
            self.skipTest("no clipboard in this session")
        self.assertNotEqual(clipboard.sequence(), before)
        self.assertEqual(clipboard.get_text(), "Splitframe test: ü 🙂\r\nline 2")


class AutoFpsTest(unittest.TestCase):
    """Automatic frame rate: no faster than the tablet's screen, or than it can decode."""

    def test_steps(self):
        self.assertEqual([h.fps_within(x) for x in (60, 59, 45, 22.5, 14, 500)], [60, 50, 40, 20, 15, 240])

    def test_start_within_what_the_tablet_shows_and_decodes(self):
        self.assertEqual(h.auto_fps(60, {}), 60)
        self.assertEqual(h.auto_fps(60, {"refresh": 120}), 60)  # never above the PC's --fps
        self.assertEqual(h.auto_fps(120, {"refresh": 59.94}), 60)
        self.assertEqual(h.auto_fps(120, {"refresh": 90}), 90)
        self.assertEqual(h.auto_fps(60, {"refresh": 60, "max_fps": 27}), 24)
        self.assertEqual(h.auto_fps(60, {"refresh": "bad", "max_fps": 0}), 60)
        self.assertEqual(h.auto_fps(60, {"max_fps": 3}), 15)  # never below the slowest step
        self.assertEqual(h.auto_fps(60, {"max_fps": -5}), 60)


class ScreenshotOptionsTest(unittest.TestCase):
    """--test-image and --pc-name, used for the store screenshots."""

    def cmd(self, **kw):
        args = types.SimpleNamespace(ffmpeg="ffmpeg", ffmpeg_loglevel="error", test_pattern=True, fps=30,
                                     bitrate=20_000_000, output=0, zero_copy=False, draw_mouse=True, **kw)
        return h.build_ffmpeg_cmd(args, "libx264", 2400, 1080)

    def test_image_fills_the_screen(self):
        cmd = self.cmd(test_image="desktop.png")
        self.assertEqual(cmd[cmd.index("-i") + 1], "desktop.png")
        self.assertIn("-loop", cmd)
        self.assertIn("crop=2400:1080", cmd[cmd.index("-vf") + 1])

    def test_pattern_without_an_image(self):
        cmd = self.cmd()
        self.assertIn("testsrc2=size=2400x1080:rate=30", cmd)

    def test_pc_name(self):
        with mock.patch.object(h, "PC_NAME", None), \
                mock.patch.object(h.socket, "gethostname", return_value="studio.local"):
            with mock.patch.object(h, "IS_MAC", False):
                self.assertEqual(h.pc_name(), "studio.local")
            with mock.patch.object(h, "IS_MAC", True):
                self.assertEqual(h.pc_name(), "studio")
        with mock.patch.object(h, "PC_NAME", "DESKTOP-STUDIO"):
            self.assertEqual(h.pc_name(), "DESKTOP-STUDIO")


class BitrateControlTest(unittest.TestCase):
    """Automatic quality: lower when the network can't keep up, try higher again after a calm spell."""

    def setUp(self):
        self.now = 0.0
        self.c = h.BitrateControl(20_000_000)

    def send(self, seconds, mbit, late=False):
        """Sends at `mbit` Mbit/s for `seconds` (30 frames a second); returns the changes asked for."""
        changes = []
        for _ in range(int(seconds * 30)):
            self.now += 1 / 30
            # Sending takes the whole frame time when the network is full, next to none otherwise.
            self.c.on_sent(int(mbit * 1_000_000 / 8 / 30), self.now, 1 / 30 if late else 0.001)
            if late:
                lower = self.c.on_congestion(self.now)
                if lower:
                    changes.append(lower)
            if abs(self.now - round(self.now)) < 1 / 60:
                higher = self.c.on_tick(self.now)
                if higher:
                    changes.append(higher)
        return changes

    def test_lowers_to_what_the_network_carried(self):  # (sent over the time sending took)
        self.send(5, 20)
        # At first the network was full only briefly: a quarter less. Then, 2 s on, 85% of what got through.
        self.assertEqual(self.send(3, 8, late=True), [15_000_000, 6_500_000])
        self.assertEqual(self.c.current, 6_500_000)

    def test_one_late_frame_is_no_reason(self):
        self.send(5, 20)
        self.assertIsNone(self.c.on_congestion(self.now))
        self.assertEqual(self.c.current, 20_000_000)

    def test_a_quarter_less_when_the_rate_is_unknown(self):
        self.assertEqual(self.send(0.5, 40, late=True), [15_000_000])  # under 0.5 s of full sending

    def test_at_most_down_to_two_fifths_in_one_step(self):
        self.send(5, 20)
        self.send(0.5, 15, late=True)  # -> 15
        self.assertEqual(self.send(2.5, 0.5, late=True), [6_000_000])

    def test_waits_for_a_change_to_work(self):
        self.send(5, 20)
        self.assertEqual(len(self.send(1.9, 8, late=True)), 1)

    def test_never_below_the_floor(self):
        for _ in range(10):
            self.send(3, 0.5, late=True)
        self.assertEqual(self.c.current, 1_500_000)

    def test_tries_higher_after_a_calm_spell_and_backs_off_if_that_was_too_much(self):
        self.send(5, 20)
        self.send(3, 8, late=True)  # -> 15 -> 6.5
        self.assertEqual(self.send(9, 6.5), [])
        self.assertEqual(self.send(2, 6.5), [8_000_000])  # 10 s calm: 6.5 * 1.25 = 8.125 -> 8
        self.assertEqual(self.send(0.2, 6, late=True), [6_500_000])  # 8 was too much: straight back
        self.assertEqual(self.send(19, 6.5), [])  # and the next try waits 20 s, not 10
        self.assertEqual(self.send(2, 6.5), [8_000_000])
        self.assertEqual(self.send(0.2, 6, late=True), [6_500_000])
        self.assertEqual(self.send(39, 6.5), [])  # then 40 s

    def test_hold_makes_no_change_for_a_while(self):
        self.send(5, 20)
        self.c.hold(self.now)
        self.assertEqual(self.send(4.9, 8, late=True), [])
        self.assertEqual(self.send(0.5, 8, late=True), [8_000_000])  # then as usual (at most 2/5 down at once)

    def test_stops_at_the_ceiling(self):
        self.send(5, 20)
        self.send(0.5, 16, late=True)  # -> 15
        changes = self.send(60, 13)
        self.assertEqual(changes[-1], 20_000_000)
        self.assertEqual(self.send(30, 20), [])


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
            with open(path + ".splitframe.bak", encoding="utf-8") as f:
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


# --------------------------------------------------------------------------- picking the monitor

class PickOutputTest(unittest.TestCase):
    def pick(self, displays):
        outputs = [(i, name, (0, 0, 1920, 1080), 1) for i, (name, _info) in enumerate(displays)]
        info = dict(displays)
        with mock.patch.multiple(h, dxgi_outputs=lambda: outputs, display_device_info=lambda n: info[n]):
            return h.pick_output()[0]

    def test_prefers_the_virtual_display_wherever_it_is(self):
        self.assertEqual(self.pick([
            (r"\\.\DISPLAY1", ("NVIDIA GeForce", "MONITOR\\DEL1", True)),
            (r"\\.\DISPLAY2", ("NVIDIA GeForce", "MONITOR\\DEL2", False)),
            (r"\\.\DISPLAY9", ("Virtual Display Driver", "MONITOR\\MTT1337", False))]), 2)

    def test_falls_back_to_the_primary_monitor(self):
        self.assertEqual(self.pick([
            (r"\\.\DISPLAY2", ("Intel UHD", "MONITOR\\DEL2", False)),
            (r"\\.\DISPLAY1", ("Intel UHD", "MONITOR\\DEL1", True))]), 1)


class FakeDesktop:
    """Windows' monitors: {name: [adapter, place or None when off, primary]}."""

    def __init__(self, **displays):
        self.displays = displays

    def adapters(self):
        return [(name, d[0], d[1] is not None, d[2]) for name, d in self.displays.items()]

    def place(self, name):
        return self.displays[name][1]

    def set_place(self, name, x, y, width, height, refresh=0):
        self.displays[name][1] = [x, y, width, height, refresh] if width else None
        return 0

    def outputs(self):
        return [(i, name, (), 1) for i, (name, d) in enumerate(self.displays.items()) if d[1]]


class LagTest(unittest.TestCase):
    def test_a_wrong_first_report_is_forgotten(self):
        session = h.Session(None, ("", 0), types.SimpleNamespace(), "", {})
        session.control = h.BitrateControl(20_000_000)
        session._change_bitrate = lambda bitrate, why: lowered.append(now[0])
        now, lowered = [1000.0], []
        with mock.patch.object(h.time, "monotonic", lambda: now[0]):
            session._on_lag_report(-600)  # the tablet's clock guess was off
            for _ in range(120):
                now[0] += 0.5
                session._on_lag_report(20)
        self.assertTrue(lowered)
        self.assertLess(max(lowered), 1032)


class MovedMonitorTest(unittest.TestCase):
    def test_taps_follow_the_monitor(self):
        mouse = h.WindowsInput.__new__(h.WindowsInput)
        mouse.rect, mouse.device, mouse.checked = (1920, 0, 3840, 1080), "tablet", time.monotonic()
        with mock.patch.object(h, "display_place", return_value=[0, 0, 1920, 1080, 60]) as place:
            self.assertEqual(mouse.to_screen(0, 0), (1920, 0))  # (it isn't asked at each tap)
            mouse.checked -= 2
            self.assertEqual(mouse.to_screen(65535, 65535), (1919, 1079))
            place.return_value = None  # gone for a moment
            mouse.checked -= 2
            self.assertEqual(mouse.to_screen(0, 0), (0, 0))


class TabletMonitorTest(unittest.TestCase):
    PLACE = (-2560, 100, 2560, 1600, 60)

    def setUp(self):
        self.desktop = FakeDesktop(real=["NVIDIA GeForce", [0, 0, 1920, 1080, 60], True],
                                   other=["Parsec Virtual Display Adapter", [1920, 0, 1920, 1080, 60], False],
                                   ours=["Virtual Display Driver", list(self.PLACE), False])
        patch = mock.patch.multiple(h, display_adapters=self.desktop.adapters, display_place=self.desktop.place,
                                    place_display=self.desktop.set_place, dxgi_outputs=self.desktop.outputs,
                                    log=lambda m: None)
        patch.start()
        self.addCleanup(patch.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = os.path.join(folder.name, "monitor.json")
        self.monitor = h.TabletMonitor(self.state)
        self.monitor.LINGER = 0.05

    def is_on(self):
        return self.desktop.displays["ours"][1] is not None

    def test_goes_off_and_comes_back_where_it_was(self):
        self.monitor.turn_off()
        self.assertFalse(self.is_on())
        self.assertIsNotNone(self.desktop.displays["other"][1])  # another program's: not touched
        h.TabletMonitor(self.state).acquire("tablet")  # also after Splitframe was restarted
        self.assertEqual(self.desktop.displays["ours"][1], list(self.PLACE))

    def test_goes_off_only_after_the_last_tablet_left(self):
        self.monitor.acquire("a")
        self.monitor.acquire("b")  # it took over from a
        self.monitor.release("a")
        time.sleep(0.2)
        self.assertTrue(self.is_on())
        self.monitor.release("b")
        self.assertTrue(self.is_on())  # not at once: it may be reconnecting
        time.sleep(0.2)
        self.assertFalse(self.is_on())

    def test_a_quick_reconnect_keeps_it(self):
        self.monitor.acquire("a")
        self.monitor.release("a")
        self.monitor.acquire("b")
        time.sleep(0.2)
        self.assertTrue(self.is_on())

    def test_never_turns_off_the_main_or_the_only_monitor(self):
        self.desktop.displays["real"][2], self.desktop.displays["ours"][2] = False, True
        self.monitor.turn_off()
        self.assertTrue(self.is_on())
        self.desktop.displays["ours"][2] = False
        self.desktop.displays["real"][1] = self.desktop.displays["other"][1] = None
        self.monitor.turn_off()
        self.assertTrue(self.is_on())

    def test_goes_off_once_the_lid_opens_again(self):
        self.monitor.RETRY = 0.05
        real, ours = self.desktop.displays["real"], self.desktop.displays["ours"]
        self.monitor.acquire("a")
        place, real[1], real[2], ours[2] = real[1], None, False, True  # closed: the laptop's own screen goes
        self.monitor.release("a")
        time.sleep(0.2)
        self.assertTrue(self.is_on())
        real[1], real[2], ours[2] = place, True, False
        time.sleep(0.2)
        self.assertFalse(self.is_on())

    def test_a_damaged_state_file_puts_it_to_the_right(self):
        self.monitor.turn_off()
        with open(self.state, "w") as f:
            f.write("[]")
        self.monitor.acquire("a")
        self.assertEqual(self.desktop.displays["ours"][1][:2], [3840, 0])


# --------------------------------------------------------------------------- handing out the app

class QrTest(unittest.TestCase):
    # Made by the independent 'qrcode' package (version 2, level M, mask 5) for the same text.
    EXPECTED = (
        "#######..#.###..#.#######",
        "#.....#.#.##.#....#.....#",
        "#.###.#.#..#....#.#.###.#",
        "#.###.#.##...####.#.###.#",
        "#.###.#.....#.#...#.###.#",
        "#.....#..#.#.#..#.#.....#",
        "#######.#.#.#.#.#.#######",
        "........###.#.#..........",
        "#.....#.#.#.##.####..###.",
        "#.#..#.#..##.#.###..####.",
        "##.#.####.#.##.#..##.#.##",
        "#..#.......#...##...##..#",
        "###.####.##.#.#.###.....#",
        "###.##..#.#..###.......#.",
        "#..#.##.##.##..#.#.#.#.##",
        "#...#..#####..#.#...#.#.#",
        "#.#...#..#####..#####.#..",
        "........###.#.###...#.#..",
        "#######....#....#.#.##..#",
        "#.....#..###..#.#...#..##",
        "#.###.#...####.########..",
        "#.###.#..#.###....##.#.##",
        "#.###.#...#.#....#....#.#",
        "#.....#...#.#.###.###...#",
        "#######.#.##..###.#..#..#",
    )

    def test_matches_reference_encoder(self):
        rows = ["".join("#" if v else "." for v in r) for r in h.qr_matrix("http://192.168.1.23:8790/")]
        self.assertEqual(tuple(rows), self.EXPECTED)

    def test_sizes_and_text_rendering(self):
        self.assertEqual(len(h.qr_matrix("x")), 21)
        self.assertEqual(len(h.qr_matrix("http://[fe80::1234:5678:9abc:def0]:8790/" + "a" * 120)), 53)  # version 9
        lines = h.qr_text("http://10.0.0.2:8790/")
        self.assertEqual(len(lines), (25 + 8 + 1) // 2)  # two module rows per line, 4-module quiet zone
        self.assertTrue(all(len(line) == 33 for line in lines))
        with self.assertRaises(ValueError):
            h.qr_matrix("x" * 300)


class AppServingTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.apk = os.path.join(self.dir, "Splitframe.apk")
        with open(self.apk, "wb") as f:
            f.write(b"PK\x03\x04" + b"z" * 200_000)
        with open(os.path.join(self.dir, "app.json"), "w") as f:
            f.write('{"versionCode": 102, "versionName": "0.1.2"}')

    def request(self, app, line):
        import socket
        a, b = socket.socketpair()
        with a, b:
            a.sendall(b"Host: x\r\nUser-Agent: test\r\n\r\n")
            import threading
            t = threading.Thread(target=lambda: (h.serve_http(b, line, app), b.shutdown(socket.SHUT_WR)))
            with mock.patch.object(h, "log", lambda m: None):
                t.start()
                data = b""
                while True:
                    chunk = a.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                t.join()
        head, _, body = data.partition(b"\r\n\r\n")
        return head.decode(), body

    def test_page_apk_and_version(self):
        app = h.AppPackage(self.apk)
        self.assertEqual((app.version_code, app.version_name, app.file_name), (102, "0.1.2", "Splitframe-0.1.2.apk"))
        head, body = self.request(app, b"GET / HTTP/1.1\r\n")
        self.assertIn("200 OK", head)
        self.assertIn(b'href="/Splitframe-0.1.2.apk"', body)
        head, body = self.request(app, b"GET /Splitframe-0.1.2.apk HTTP/1.1\r\n")
        self.assertIn("application/vnd.android.package-archive", head)
        self.assertIn("Content-Length: 200004", head)
        self.assertEqual(len(body), 200004)
        head, body = self.request(app, b"HEAD /Splitframe.apk HTTP/1.1\r\n")
        self.assertEqual(body, b"")
        head, body = self.request(app, b"GET /app.json HTTP/1.1\r\n")
        self.assertIn(b'"versionCode": 102', body)
        head, body = self.request(app, b"GET /PublicSans.ttf HTTP/1.1\r\n")
        self.assertIn("font/ttf", head)
        self.assertEqual(body, h.page_font())
        with mock.patch.object(h, "HERE", self.dir):  # without the file, the page uses the system's font
            self.assertIn("404", self.request(app, b"GET /PublicSans.ttf HTTP/1.1\r\n")[0])
        head, _ = self.request(app, b"GET /../../etc/passwd HTTP/1.1\r\n")
        self.assertIn("404", head)

    def test_release_link_only_for_that_exact_file(self):
        import hashlib
        import json
        with open(self.apk, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        url = "https://github.com/Daniilique/Splitframe/releases/download/v0.1.2/Splitframe-0.1.2.apk"

        def app_with(**meta):
            with open(os.path.join(self.dir, "app.json"), "w") as f:
                json.dump({"versionCode": 102, "versionName": "0.1.2", **meta}, f)
            return h.AppPackage(self.apk)

        self.assertEqual(app_with(releaseUrl=url, sha256=digest.upper()).release_url, url)
        self.assertEqual(app_with(releaseUrl=url, sha256="0" * 64).release_url, "")  # a different APK
        self.assertEqual(app_with(releaseUrl=url).release_url, "")
        self.assertEqual(app_with(releaseUrl="http://example.com/a.apk", sha256=digest).release_url, "")
        self.assertEqual(app_with().release_url, "")  # a self-built setup

    def test_from_google_play(self):
        url = "https://play.google.com/store/apps/details?id=dev.splitframe"
        with open(os.path.join(self.dir, "app.json"), "w") as f:
            f.write('{"playUrl": "' + url + '"}')
        app = h.AppPackage(self.apk)  # an APK left from an older version
        self.assertEqual((app.play_url, app.path, app.version_code, app.release_url), (url, None, 0, ""))
        _, body = self.request(app, b"GET / HTTP/1.1\r\n")
        self.assertIn(f'href="{url}"'.encode(), body)
        head, _ = self.request(app, b"GET /Splitframe.apk HTTP/1.1\r\n")
        self.assertIn("404", head)
        self.assertFalse(h.adb_install_app("adb", "SER1", app))  # Google Play installs and updates it
        os.remove(self.apk)
        self.assertEqual(h.AppPackage(self.apk).play_url, url)
        with open(os.path.join(self.dir, "app.json"), "w") as f:
            f.write('{"playUrl": "https://example.com/"}')
        self.assertEqual(h.AppPackage(self.apk).play_url, "")

    def test_without_an_app(self):
        app = h.AppPackage(os.path.join(self.dir, "missing.apk"))
        self.assertIsNone(app.path)
        head, body = self.request(app, b"GET / HTTP/1.1\r\n")
        self.assertIn(b"doesn't have the app", body)
        head, _ = self.request(app, b"GET /Splitframe.apk HTTP/1.1\r\n")
        self.assertIn("404", head)


class UsbInstallTest(unittest.TestCase):
    def run_install(self, installed_code, bundled_code, install_output="Success", installer="null"):
        app = types.SimpleNamespace(path="app.apk", version_code=bundled_code, version_name="1.2.3")
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd[3:])
            if "dumpsys" in cmd:
                out = (f"  versionCode={installed_code} minSdk=26 targetSdk=35\n"
                       f"  installerPackageName={installer}\n") if installed_code else ""
                return types.SimpleNamespace(stdout=out, stderr="", returncode=0)
            return types.SimpleNamespace(stdout=install_output, stderr="", returncode=0 if "Success" in
                                         install_output else 1)

        with mock.patch.object(h.subprocess, "run", fake_run), mock.patch.object(h, "log", lambda m: None):
            done = h.adb_install_app("adb", "SER1", app)
        return done, [c[0] for c in calls]

    def test_installs_when_missing_and_updates_older(self):
        self.assertEqual(self.run_install(0, 102), (True, ["shell", "install"]))
        self.assertEqual(self.run_install(101, 102), (True, ["shell", "install"]))

    def test_leaves_same_or_newer_or_unknown_alone(self):
        self.assertEqual(self.run_install(102, 102), (False, ["shell"]))
        self.assertEqual(self.run_install(103, 102), (False, ["shell"]))
        self.assertEqual(self.run_install(5, 0), (False, ["shell"]))  # bundled version unknown

    def test_leaves_a_store_install_to_the_store(self):
        # Even when older: Play updates it, and may sign it with another key (which would mean replacing it).
        self.assertEqual(self.run_install(101, 102, installer="com.android.vending"), (False, ["shell"]))
        # Installed by hand (the package installer) or over USB: updated as before.
        self.assertEqual(self.run_install(101, 102, installer="com.google.android.packageinstaller"),
                         (True, ["shell", "install"]))

    def test_replaces_an_app_signed_with_another_key(self):
        outputs = iter(["Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures do not match]", "Success"])
        app = types.SimpleNamespace(path="app.apk", version_code=400, version_name="0.4.0")
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd[3:5])
            if "dumpsys" in cmd:
                return types.SimpleNamespace(stdout="  versionCode=306 minSdk=26\n", stderr="", returncode=0)
            if "uninstall" in cmd:
                return types.SimpleNamespace(stdout="Success", stderr="", returncode=0)
            out = next(outputs)
            return types.SimpleNamespace(stdout=out, stderr="", returncode=0 if out == "Success" else 1)

        with mock.patch.object(h.subprocess, "run", fake_run), mock.patch.object(h, "log", lambda m: None):
            self.assertTrue(h.adb_install_app("adb", "SER1", app))
        self.assertEqual([c[0] for c in calls], ["shell", "install", "uninstall", "install"])
        self.assertIn(["uninstall", h.APP_PACKAGE], calls)

    def test_removes_the_app_from_before_the_rename(self):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd[3:])
            out = f"package:{h.LEGACY_APP_PACKAGE}\n" if "list" in cmd else "Success"
            return types.SimpleNamespace(stdout=out, stderr="", returncode=0)

        with mock.patch.object(h.subprocess, "run", fake_run), mock.patch.object(h, "log", lambda m: None):
            self.assertTrue(h.adb_remove_legacy_app("adb", "SER1"))
        self.assertEqual(calls[-1], ["uninstall", "dev.ultradisplay"])

        calls.clear()
        with mock.patch.object(h.subprocess, "run", lambda cmd, **kw: types.SimpleNamespace(
                stdout="", stderr="", returncode=0)), mock.patch.object(h, "log", lambda m: None):
            self.assertFalse(h.adb_remove_legacy_app("adb", "SER1"))  # not installed: nothing to remove

    def test_reports_failure(self):
        done, _ = self.run_install(0, 102, "Failure [INSTALL_FAILED_USER_RESTRICTED: Install canceled by user]")
        self.assertFalse(done)


class LocalAddressTest(unittest.TestCase):
    def test_home_networks(self):
        self.assertTrue(h.is_home_network("192.168.1.5"))
        self.assertTrue(h.is_home_network("10.0.0.2"))
        self.assertTrue(h.is_home_network("172.20.1.1"))
        self.assertFalse(h.is_home_network("100.96.10.111"))  # VPN (CGNAT range)
        self.assertFalse(h.is_home_network("172.32.0.1"))


class OpenServerTest(unittest.TestCase):
    def test_second_copy_gets_a_clear_error(self):
        first = h.open_server(0)  # any free port
        try:
            port = first.getsockname()[1]
            with self.assertRaises(SystemExit) as cm:
                h.open_server(port)
            self.assertIn(f"Port {port} is already in use", str(cm.exception))
        finally:
            first.close()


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

    def test_position_counts_from_the_corner_of_all_monitors(self):
        # With the tablet's monitor left of (and higher than) the main one, its positions are negative.
        pen = object.__new__(h.SyntheticPen)
        pen.device, pen.errors, sent = 1, 0, []
        pen.user32 = mock.Mock()
        pen.user32.GetSystemMetrics = {76: -1920, 77: -300}.get

        def inject(_device, info, _count):
            at = info._obj.penInfo.pointerInfo.ptPixelLocation
            sent.append((at.x, at.y))
            return 1
        pen.inject = inject
        pen._frame(-1344, 24, 0, 0, 0, 0, 0)
        self.assertEqual(sent, [(576, 324)])


class PenModeTest(unittest.TestCase):
    def test_mouse_mode_drives_the_mouse_and_logs_strokes(self):
        w = object.__new__(h.WindowsInput)
        w.pen_device = None
        w.pen_stroke = None
        w.pen_strokes = 0
        w.to_screen = lambda nx, ny: (nx, ny)
        events = []
        w.move = lambda nx, ny: events.append(("move", nx, ny))
        w.button = lambda b, down: events.append(("button", b, down))
        m, r, c = h.PEN_AS_MOUSE, h.PEN_IN_RANGE, h.PEN_CONTACT
        before = len(h.LOG_LINES)
        w.pen(5, 6, 0, 0, 0, m | r)
        w.pen(7, 8, 40000, 0, 0, m | r | c)
        w.pen(9, 9, 20000, 0, 0, m | r | c)
        w.pen(9, 9, 0, 0, 0, m | r)
        self.assertIsInstance(w.pen_device, h.PenAsMouse)
        self.assertEqual([e for e in events if e[0] == "button"], [("button", 0, True), ("button", 0, False)])
        self.assertIn(("move", 9, 9), events)
        logged = "\n".join(list(h.LOG_LINES)[before:])
        self.assertIn("driving the mouse", logged)
        self.assertIn("stroke of 2 samples, highest pressure 61%", logged)


# --------------------------------------------------------------------------- keyboard bookkeeping

class KeyReleaseTest(unittest.TestCase):
    def test_held_keys_are_released_on_close(self):
        w = object.__new__(h.WindowsInput)
        w.pen_device = None
        w.keys_down = {}
        w.buttons_down = set()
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

    def test_held_mouse_buttons_are_released_on_close(self):
        w = object.__new__(h.WindowsInput)
        w.pen_device = None
        w.keys_down = {}
        w.buttons_down = set()
        sent = []
        w._send = lambda dx=0, dy=0, data=0, flags=0: sent.append(flags)
        w.button(0, True)   # a touch drag...
        w.button(1, True)
        w.button(1, False)
        w.close()           # ...cut off by a dropped connection
        self.assertEqual(sent, [w.LEFTDOWN, w.RIGHTDOWN, w.RIGHTUP, w.LEFTUP])
        self.assertEqual(w.buttons_down, set())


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


# --------------------------------------------------------------------------- tray mode: status, page, log

class HostStatusTest(unittest.TestCase):
    def test_a_replaced_session_does_not_clear_the_new_tablet(self):
        status = h.HostStatus()
        first, second = object(), object()
        status.tablet_connected(first, {"name": "A", "address": "USB", "size": "1x1", "since": 0})
        status.tablet_connected(second, {"name": "B", "address": "USB", "size": "1x1", "since": 0})
        status.tablet_disconnected(first)  # the old session ends after the new one started
        self.assertEqual(status.tablet["name"], "B")
        status.tablet_disconnected(second)
        self.assertIsNone(status.tablet)

    def test_usb_and_snapshot(self):
        status = h.HostStatus()
        status.set(port=8790, ips=["192.168.1.5"])
        status.set_usb("SER1", "tap Allow on the tablet")
        snap = status.snapshot()
        self.assertEqual(snap["usb"], ["SER1: tap Allow on the tablet"])
        self.assertEqual(snap["addresses"], ["http://192.168.1.5:8790/"])
        status.set_usb("SER1", None)
        self.assertEqual(status.snapshot()["usb"], [])


class StatusPageTest(unittest.TestCase):
    def setUp(self):
        app = types.SimpleNamespace(path="app.apk", version_code=1, version_name="1", release_url="", play_url="")
        self.status = h.HostStatus()
        self.status.set(port=8790, ips=["192.168.1.5"], app=app)
        patcher = mock.patch.object(h, "STATUS", self.status)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.quits = []
        self.page = h.StatusPage(on_quit=lambda: self.quits.append(1))
        self.addCleanup(self.page.close)

    def fetch(self, url, method="GET"):
        import urllib.error
        import urllib.request
        try:
            with urllib.request.urlopen(urllib.request.Request(url, method=method, data=b"" if method == "POST"
                                                               else None), timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, ""

    def test_needs_the_token(self):
        self.assertTrue(self.page.url.startswith("http://127.0.0.1:"))
        root = self.page.url.rsplit("/", 2)[0] + "/"
        self.assertEqual(self.fetch(root)[0], 404)
        self.assertEqual(self.fetch(root + "status.json")[0], 404)
        self.assertEqual(self.fetch(root + "quit", "POST")[0], 404)
        self.assertEqual(self.quits, [])

    def test_page_status_and_quit(self):
        code, body = self.fetch(self.page.url)
        self.assertEqual(code, 200)
        self.assertIn("http://192.168.1.5:8790/", body)
        self.assertIn("<svg", body)
        import urllib.request
        with urllib.request.urlopen(self.page.url + "PublicSans.ttf", timeout=5) as r:
            self.assertEqual((r.headers["Content-Type"], r.read()), ("font/ttf", h.page_font()))
        self.status.tablet_connected(self, {"name": "Tab S9", "address": "USB", "size": "2560x1600",
                                            "since": h.time.time()})
        import json
        status = json.loads(self.fetch(self.page.url + "status.json")[1])
        self.assertEqual(status["tablet"]["name"], "Tab S9")
        self.assertEqual(status["tablet"]["for"], "just now")
        self.assertEqual(self.fetch(self.page.url + "quit", "POST")[0], 200)
        self.assertEqual(self.quits, [1])

    def test_forget_one_or_all_tablets(self):
        with tempfile.TemporaryDirectory() as folder:
            pairings = h.security.Pairings(os.path.join(folder, "pairings.json"))
            for i in "abcd":
                pairings.add(i, "Tab " + i)
            stopped = []
            owner = types.SimpleNamespace(tablet_id="c", stop=lambda: stopped.append(1))
            self.status.tablet_connected(owner, {"name": "Tab c", "address": "USB", "since": h.time.time()})
            with mock.patch.object(h, "PAIRINGS", pairings):
                self.assertEqual(self.fetch(self.page.url + "forget?id=a", "POST")[0], 200)
                self.assertEqual(self.fetch(self.page.url + "forget?id=a", "POST")[0], 404)
                self.assertEqual(self.fetch(self.page.url + "forget", "POST")[0], 404)
                self.assertEqual({t["id"] for t in pairings.listing()}, {"b", "c", "d"})
                self.assertEqual(stopped, [])
                root = self.page.url.rsplit("/", 2)[0] + "/"
                self.assertEqual(self.fetch(root + "forget-all", "POST")[0], 404)  # without the token
                self.assertEqual(len(pairings.listing()), 3)
                self.assertEqual(self.fetch(self.page.url + "forget-all", "POST")[0], 200)
                self.assertEqual(stopped, [1])  # the connected one disconnects
                self.assertEqual(self.fetch(self.page.url + "forget-all", "POST")[0], 404)
            self.assertEqual(h.security.Pairings(pairings.path).listing(), [])

    def test_no_qr_without_the_app(self):
        self.status.set(app=types.SimpleNamespace(path=None, version_code=0, version_name="", release_url="", play_url=""))
        body = self.fetch(self.page.url)[1]
        self.assertNotIn("<svg", body)

    def test_qr_leads_to_the_release_when_there_is_one(self):
        body = self.fetch(self.page.url)[1]
        self.assertIn(h.qr_svg("http://192.168.1.5:8790/"), body)
        self.assertIn("install over USB instead", body)
        url = "https://github.com/Daniilique/Splitframe/releases/download/v1.0.0/Splitframe-1.0.0.apk"
        self.status.set(app=types.SimpleNamespace(path="app.apk", version_code=1, version_name="1", release_url=url, play_url=""))
        body = self.fetch(self.page.url)[1]
        self.assertIn(h.qr_svg(url), body)
        self.assertIn("http://192.168.1.5:8790/", body)  # still shown, for tablets without internet
        self.assertIn("release on GitHub", body)

    def test_qr_leads_to_google_play(self):
        url = "https://play.google.com/store/apps/details?id=dev.splitframe"
        self.status.set(app=types.SimpleNamespace(path=None, version_code=0, version_name="", release_url="",
                                                  play_url=url))
        body = self.fetch(self.page.url)[1]
        self.assertIn(h.qr_svg(url), body)
        self.assertNotIn("192.168.1.5:8790", body)
        self.assertNotIn("GitHub", body)


class TrayFilesTest(unittest.TestCase):
    def test_qr_svg_draws_each_dark_module(self):
        svg = h.qr_svg("http://10.0.0.2:8790/")
        dark = sum(v for row in h.qr_matrix("http://10.0.0.2:8790/") for v in row)
        self.assertEqual(svg.count("h1v1h-1z"), dark)
        self.assertIn('viewBox="0 0 33 33"', svg)  # 25 modules + 2 x 4 quiet zone

    def test_options_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "options.txt")
            self.assertEqual(h.read_options_file(path), [])  # missing: no options
            with open(path, "w", encoding="utf-8") as f:
                f.write(h.OPTIONS_TEMPLATE + "--bitrate 30M\n\n  --output 2  # a comment too\n"
                        "--name 'Desk #2' --password a#b\n")
            self.assertEqual(h.read_options_file(path), ["--bitrate", "30M", "--output", "2",
                                                         "--name", "Desk #2", "--password", "a#b"])

    def test_log_file_keeps_the_previous_run(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "logs", "Splitframe.log")
            try:
                with mock.patch.object(h.sys, "stdout", None):
                    h.open_log_file(path)
                    h.log("first run")
                    h._log_file.close()
                    h.open_log_file(path)
                    h.log("second run")
                    h._log_file.close()
            finally:
                h._log_file = None
            with open(path, encoding="utf-8") as f:
                self.assertIn("second run", f.read())
            with open(os.path.join(d, "logs", "Splitframe.old.log"), encoding="utf-8") as f:
                self.assertIn("first run", f.read())
            self.assertTrue(h.LOG_LINES[-1].endswith("second run"))


@unittest.skipUnless(IS_WINDOWS and IS_64BIT, "needs 64-bit Windows")
class TrayIconTest(unittest.TestCase):
    def test_icon_window_and_quit(self):
        logged = []
        with mock.patch.object(h, "log", logged.append):
            tray = h.TrayIcon(os.path.join(os.path.dirname(__file__), "..", "installer", "Splitframe.ico"),
                              lambda: None, lambda: None, lambda: None)
        self.assertEqual(ctypes.sizeof(tray.NOTIFYICONDATAW), 976)  # NOTIFYICONDATAW on x64
        self.assertFalse([m for m in logged if m.startswith("Tray icon:")], logged)  # no errors in the window procedure
        self.assertTrue(tray.small_icon)
        self.assertEqual(h._win32()[0].FindWindowW(h.TRAY_WINDOW_CLASS, None), tray.hwnd)
        tray.notify("Splitframe test", "A notification from the unit tests.")
        tray.set_tip("Splitframe: testing")
        tray.quit()
        tray.run()  # returns once the window is gone
        self.assertFalse(h._win32()[0].FindWindowW(h.TRAY_WINDOW_CLASS, None))


if __name__ == "__main__":
    unittest.main()
