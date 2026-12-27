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


if __name__ == "__main__":
    unittest.main()
