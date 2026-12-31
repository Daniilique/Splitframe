"""Unit tests for the Linux capture (no desktop needed)."""
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def output(current, *modes):
    return {"currentModeId": current,
            "modes": [{"id": i, "refreshRate": r, "size": {"width": w, "height": h}} for i, w, h, r in modes]}


@unittest.skipUnless(sys.platform.startswith("linux"), "needs Linux")
class LinuxTest(unittest.TestCase):
    def setUp(self):
        import splitframe_host
        import splitframe_linux
        self.h, self.linux = splitframe_host, splitframe_linux

    def test_data_folder_is_private(self):
        with tempfile.TemporaryDirectory() as parent:
            folder = os.path.join(parent, "splitframe")
            os.mkdir(folder, 0o755)
            instance = self.linux.SingleInstance(folder)
            self.addCleanup(instance.lock.close)
            self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)

    def test_even_size(self):
        self.assertEqual(self.linux.even_size(2400, 1080), (2400, 1080))
        self.assertEqual(self.linux.even_size(2403, 1081), (2400, 1080))

    def test_find_mode_picks_the_fastest(self):
        out = output("1", ("1", 1920, 1080, 60), ("2", 2400, 1080, 60), ("3", 2400, 1080, 120))
        self.assertEqual(self.linux.find_mode(out, 2400, 1080), "3")
        self.assertIsNone(self.linux.find_mode(out, 800, 600))
        self.assertEqual(self.linux.find_mode(out, 2400, 1080, 120), "3")
        self.assertIsNone(self.linux.find_mode(out, 1920, 1080, 120))

    def test_resize_adds_a_mode(self):
        before = output("1", ("1", 1920, 1080, 60))
        added = output("1", ("1", 1920, 1080, 60), ("2", 2400, 1080, 60))
        after = dict(added, currentModeId="2")
        with mock.patch.object(self.linux, "kde_outputs", side_effect=[{"V-1": o} for o in (before, added, after)]), \
                mock.patch.object(self.linux, "_kscreen") as kscreen:
            self.assertEqual(self.linux.kde_resize("V-1", 2400, 1080, 60), (2400, 1080))
        self.assertEqual([c.args[0] for c in kscreen.call_args_list],
                         ["output.V-1.addCustomMode.2400.1080.60000.full", "output.V-1.mode.2"])

    @staticmethod
    def screen(x, y, width, height, scale=1, **more):
        return {"enabled": True, "pos": {"x": x, "y": y}, "scale": scale, "currentModeId": "1",
                "modes": [{"id": "1", "refreshRate": 60, "size": {"width": width, "height": height}}], **more}

    def test_monitors_dont_overlap(self):
        separate, screen = self.linux.kde_separate, self.screen
        # The phone's monitor, on the left, grew from 1920 to 2340.
        laptop, phone = screen(1920, 0, 2560, 1440, 1.4), screen(0, 0, 2340, 1080)
        self.assertEqual(separate("V-1", {"eDP-1": laptop, "V-1": phone}), ["output.eDP-1.position.2340,0"])
        # On the right it has room.
        self.assertEqual(separate("V-1", {"eDP-1": screen(0, 0, 2560, 1440, 1.4), "V-1": screen(1829, 0, 2340, 1080)}), [])
        # On the right, but too close.
        self.assertEqual(separate("V-1", {"eDP-1": screen(0, 0, 1920, 1080), "V-1": screen(1800, 0, 2340, 1080)}),
                         ["output.V-1.position.1920,0"])
        # Above, and one more on the right that keeps its distance.
        self.assertEqual(separate("V-1", {"A": screen(0, 1080, 1920, 1080), "V-1": screen(0, 0, 1920, 1200)}),
                         ["output.A.position.0,1200"])
        self.assertEqual(separate("V-1", {"A": laptop, "B": screen(3749, 0, 1920, 1080), "V-1": phone}),
                         ["output.A.position.2340,0", "output.B.position.4169,0"])
        # Off, or mirrored: not in the way.
        self.assertEqual(separate("V-1", {"A": dict(laptop, enabled=False), "B": dict(laptop, replicationSource=1),
                                          "V-1": phone}), [])

    def test_layout_is_put_back(self):
        here = {"eDP-1": self.screen(0, 0, 1829, 1029), "Virtual-1": self.screen(1829, 0, 2340, 1080)}
        with mock.patch.object(self.linux, "_kscreen") as kscreen, \
                mock.patch.object(self.linux, "kde_outputs", side_effect=lambda: here):
            self.assertTrue(self.linux.kde_put_back({"eDP-1": (2340, 0), "Virtual-1": (0, 0)}))
            kscreen.assert_called_once_with("output.eDP-1.position.2340,0", "output.Virtual-1.position.0,0")
            self.assertFalse(self.linux.kde_put_back(self.linux.kde_layout()))
            self.assertFalse(self.linux.kde_put_back({"eDP-1": (0, 0), "HDMI-1": (1829, 0)}))  # another monitor now
            del here["Virtual-1"]
            self.assertIsNone(self.linux.kde_layout())

    def test_closed_lid_turns_the_laptops_screen_off(self):
        laptop, phone, off = self.screen(0, 0, 1920, 1080, type=7), self.screen(1920, 0, 2340, 1080, type=0), set()
        with mock.patch.object(self.linux, "_kscreen") as kscreen, \
                mock.patch.object(self.linux, "kde_outputs") as outputs:
            outputs.return_value = {"eDP-1": laptop}  # never the only screen
            self.assertFalse(self.linux.kde_lid_moved(True, off))
            outputs.return_value = {"eDP-1": laptop, "Virtual-1": phone}
            self.assertTrue(self.linux.kde_lid_moved(True, off))
            outputs.return_value = {"eDP-1": dict(laptop, enabled=False), "Virtual-1": phone}
            self.assertFalse(self.linux.kde_lid_moved(True, off))
            self.assertTrue(self.linux.kde_lid_moved(False, off))
            self.assertFalse(self.linux.kde_lid_moved(False, off))
        self.assertEqual([c.args for c in kscreen.call_args_list],
                         [("output.eDP-1.disable",), ("output.eDP-1.enable",)])

    def test_ffmpeg_reads_frames_from_stdin(self):
        args = types.SimpleNamespace(ffmpeg="ffmpeg", ffmpeg_loglevel="error", test_pattern=False, fps=30,
                                     bitrate=8_000_000)
        cmd = self.h.build_ffmpeg_cmd(args, "libx264", 2403, 1081)
        self.assertEqual(cmd[cmd.index("-i") + 1], "pipe:0")
        self.assertEqual(cmd[cmd.index("-video_size") + 1], "2400x1080")

    def test_feed_writes_whole_frames(self):
        monitor = self.linux.VirtualMonitor(640, 480, 60, True, "", print, lambda: None)
        monitor.frame = bytes(640 * 480 * 3 // 2)
        proc = subprocess.Popen(["head", "-c", str(3 * len(monitor.frame))], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, bufsize=0)
        feed = monitor.feed(proc, 60)
        for _ in range(3):
            feed.encoded()
        with proc.stdout as out:
            self.assertEqual(len(b"".join(iter(lambda: out.read(65536), b""))), 3 * len(monitor.frame))
        proc.wait(5)

    def test_single_instance(self):
        with tempfile.TemporaryDirectory() as folder:
            first = self.linux.SingleInstance(folder)
            self.assertIsNone(first.other_url)
            first.publish("http://127.0.0.1:1/x/")
            self.assertEqual(os.stat(first.path).st_mode & 0o777, 0o600)
            second = self.linux.SingleInstance(folder)
            self.assertEqual(second.other_url, "http://127.0.0.1:1/x/")
            second.lock.close()
            first.lock.close()

    def test_audio(self):
        script = "import sys, time; sys.stdout.buffer.write(bytes(range(10))); sys.stdout.flush(); time.sleep(9)"
        real, sinks = subprocess.Popen, ["speakers", "speakers", "headphones"]
        with mock.patch.object(self.linux, "default_sink", side_effect=sinks), \
                mock.patch.object(self.linux.shutil, "which", return_value="x"), \
                mock.patch.object(self.linux.subprocess, "Popen",
                                  side_effect=lambda cmd, **kw: real([sys.executable, "-c", script], **kw)) as popen:
            source = self.linux.AudioLoopback()
            self.addCleanup(source.close)
            self.assertIn("--device=speakers.monitor", popen.call_args.args[0])
            data, end = b"", time.monotonic() + 5
            while not data and time.monotonic() < end:
                data = source.read()
                time.sleep(0.01)
            self.assertEqual(data, bytes(range(8)))  # whole frames only
            source.checked = -1e9
            source.read()  # still the same output
            source.checked = -1e9
            with self.assertRaises(OSError):
                source.read()

    def test_clipboard(self):
        contents = ["old"]

        def call(_self, method, *text):
            if method == "setClipboardContents":
                contents[0] = text[0]
                return None
            return contents[0]

        with mock.patch.object(self.linux, "_load", return_value=(mock.Mock(), mock.Mock(Error=OSError), None)), \
                mock.patch.object(self.linux.KlipperClipboard, "_call", call):
            share = self.h.ClipboardShare(self.linux.KlipperClipboard())
            self.assertIsNone(share.poll())  # copied before the host started
            contents[0] = "Привет\nline 2"
            self.assertEqual(share.poll(), "Привет\nline 2")
            self.assertTrue(share.from_tablet("from\ntablet"))
            self.assertEqual(contents[0], "from\ntablet")
            self.assertIsNone(share.poll())  # not sent back

    def test_keysym(self):
        self.assertEqual([self.linux.keysym(ord(c)) for c in "aé€\n"], [0x61, 0xE9, 0x010020AC, 0xFF0D])

    def test_input(self):
        monitor = mock.Mock(size=(2340, 1080), node=7, devices=3, closed=False, stream_size=(1000, 1080))
        device = self.linux.PortalInput(monitor)
        sent = []
        device._notify = lambda method, signature, *args, needs=2: sent.append((method.replace("Notify", ""), *args))
        output = {"currentModeId": "1", "scale": 2,
                  "modes": [{"id": "1", "refreshRate": 60, "size": {"width": 2340, "height": 1080}}]}
        with mock.patch.object(self.linux, "kde_outputs", return_value={monitor.name: output}):
            device.move(65535, 65535)
        device.button(0, True)
        device.key(0x41, True, False)
        device.char(0xD83D)
        device.char(0xDE42)
        device.close()  # lets go of what's held
        self.assertEqual(sent, [
            ("PointerMotionAbsolute", 7, 999, 539.0), ("PointerMotion", 170.0, 0.0),
            ("PointerButton", 0x110, 1), ("KeyboardKeycode", 30, 1),
            ("KeyboardKeysym", 0x0101F642, 1), ("KeyboardKeysym", 0x0101F642, 0),
            ("KeyboardKeycode", 30, 0), ("PointerButton", 0x110, 0)])

    def pen_input(self, **virtual_pen):
        monitor = mock.Mock(size=(2340, 1080), node=7, devices=3, closed=False, stream_size=(2340, 1080))
        device = self.linux.PortalInput(monitor)
        device._notify = mock.Mock()
        for patch in (mock.patch.object(self.linux, "kde_outputs", return_value={}),
                      mock.patch.object(self.linux.linux_pen, "VirtualPen", **virtual_pen),
                      mock.patch.object(self.linux.linux_pen, "tie_to_monitor")):
            patch.start()
            self.addCleanup(patch.stop)
        with mock.patch.object(self.linux.threading, "Thread") as thread:
            device.pen(1, 2, 0, 0, 0, 8)  # near: the pen is a mouse until the virtual pen is ready
        return device, monitor, thread.call_args.kwargs["target"]

    def test_pen(self):
        device, _, make = self.pen_input()
        device.pen(1, 2, 500, 0, 0, 9)
        make()
        pen = device.pen_device
        device._notify.reset_mock()
        device.pen(3, 4, 500, 0, 0, 9)  # this stroke began as a mouse, so it ends as one
        device.pen(3, 4, 0, 0, 0, 8)
        pen.update.assert_not_called()
        device._notify.reset_mock()
        device.pen(5, 6, 700, 10, -10, 9)
        pen.update.assert_called_once_with(5, 6, 700, 10, -10, 9)
        device._notify.assert_not_called()
        device.pen(5, 6, 0, 0, 0, 9 | 16)  # set to "mouse" in the app
        device._notify.assert_called()
        device.close()
        pen.close.assert_called_once_with()

    def test_pen_without_permission(self):
        device, monitor, make = self.pen_input(side_effect=PermissionError(13, "Permission denied"))
        make()
        self.assertIn("works as a mouse", monitor.log.call_args.args[0])
        device._notify.reset_mock()
        device.pen(1, 2, 500, 0, 0, 9)
        self.assertEqual(device._notify.call_args.args[:3], ("NotifyPointerButton", "iu", 0x110))

    def test_virtual_pen_events(self):
        pen_module = self.linux.linux_pen
        sent = []
        with mock.patch.object(pen_module.os, "open", return_value=99), mock.patch.object(pen_module.os, "close"), \
                mock.patch.object(pen_module.fcntl, "ioctl"), \
                mock.patch.object(pen_module.VirtualPen, "_send", lambda _self, *events: sent.append(events)):
            pen = pen_module.VirtualPen(2560, 1600)
            pen.update(100, 200, 65535, 30, -30, 9)
            pen.close()
        near, touch, lift, away = sent
        self.assertEqual(near[0], (1, 0x140, 1))
        self.assertIn((3, 0x18, 0), near)  # no pressure on arrival
        self.assertIn((3, 0x18, 65535), touch)
        self.assertIn((3, 0x1B, -30), touch)
        self.assertIn((1, 0x14A, 1), touch)
        self.assertIn((1, 0x14A, 0), lift)
        self.assertEqual(away, ((1, 0x140, 0),))


if __name__ == "__main__":
    unittest.main()
