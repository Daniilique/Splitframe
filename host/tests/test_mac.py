"""Unit tests for the Mac capture, with a stand-in for the Swift helper (so they run on Linux too)."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


@unittest.skipIf(sys.platform == "win32", "not for Windows")
class MacTest(unittest.TestCase):
    def setUp(self):
        import splitframe_mac
        self.mac = splitframe_mac
        self.logged, self.ended = [], []

    def helper(self, code):
        """A program that runs `code` in place of the Swift helper."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "helper")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"#!{sys.executable}\nimport sys, time\nout = sys.stdout.buffer\n" + textwrap.dedent(code))
        os.chmod(path, 0o755)
        patch = mock.patch.object(self.mac, "HELPER", path)
        patch.start()
        self.addCleanup(patch.stop)

    def monitor(self, width=64, height=32, control=False):
        monitor = self.mac.VirtualMonitor(width, height, 30, True, self.logged.append,
                                          lambda: self.ended.append(True), control)
        self.addCleanup(monitor.close)
        return monitor

    def test_reads_whole_frames(self):
        self.helper("""
            for value in (1, 2, 3):
                out.write(bytes([value]) * 1000); out.flush()  # in pieces, as a pipe delivers them
                out.write(bytes([value]) * (64 * 32 * 3 // 2 - 1000)); out.flush()
            sys.stdin.read()
            """)
        monitor = self.monitor()
        monitor.start()
        with monitor.arrived:
            self.assertTrue(monitor.arrived.wait_for(lambda: monitor.frames == 3, 5))
        self.assertEqual(bytes(monitor.frame), b"\x03" * (64 * 32 * 3 // 2))
        monitor.close()
        self.assertEqual(monitor.proc.returncode, 0)  # it ended by itself when its stdin closed
        self.assertEqual(self.ended, [])

    def test_says_why_it_failed(self):
        self.helper("sys.exit('macOS refused to add a virtual monitor')")
        with self.assertRaisesRegex(self.mac.CaptureError, "macOS refused"):
            self.monitor().start()

    def test_ends_the_session_when_the_helper_stops(self):
        self.helper("out.write(bytes(64 * 32 * 3 // 2)); out.flush(); time.sleep(0.3); sys.exit('stopped')")
        monitor = self.monitor()
        monitor.start()
        for _ in range(100):
            if self.ended:
                break
            self.mac.threading.Event().wait(0.05)
        self.assertEqual(self.ended, [True])
        self.assertIn("  Virtual monitor closed: stopped.", self.logged)

    def test_makes_room_for_an_encoder_that_holds_frames(self):
        import splitframe_capture
        for holds, limit in ((1, 3), (5, 6)):  # frames it keeps before giving any back
            feed = splitframe_capture.Feed()
            for _ in range(12):
                feed.wait_for_room()
                if len(feed.written) > holds:
                    feed.encoded()
            started = time.monotonic()
            for _ in range(20):
                feed.wait_for_room()
                if len(feed.written) > holds:
                    feed.encoded()
            self.assertLess(time.monotonic() - started, 0.2)  # no waiting once it knows
            self.assertEqual(feed.limit, limit)

    def test_start_up_doesnt_add_room(self):
        import splitframe_capture
        feed = splitframe_capture.Feed()
        for _ in range(5):  # nothing comes out yet
            feed.wait_for_room()
        self.assertEqual(feed.limit, splitframe_capture.MAX_IN_FLIGHT)

    def test_low_delay_only_where_it_works(self):
        import splitframe_host as h
        self.addCleanup(setattr, h, "VIDEOTOOLBOX_LOW_DELAY", True)
        for works in (True, False):
            def probe(_ffmpeg, encoder, works=works):
                return works or "+low_delay" not in h.encoder_options(encoder, 8_000_000, 30)
            with mock.patch.object(h, "_probe_encoder", probe):
                self.assertTrue(h.probe_encoder("ffmpeg", "h264_videotoolbox"))
            options = h.encoder_options("h264_videotoolbox", 8_000_000, 30)
            self.assertEqual("+low_delay" in options, works)
            self.assertIn("8000000", options)
            self.assertEqual("-maxrate" in options, not works)

    @unittest.skipUnless(sys.platform == "darwin", "needs a Mac")
    def test_exact_waits(self):
        late = []

        def wait():
            self.assertTrue(self.mac.exact_waits(1 / 30))
            for _ in range(40):
                started = time.monotonic()
                time.sleep(0.025)
                late.append(time.monotonic() - started - 0.025)
        thread = threading.Thread(target=wait)
        thread.start()
        thread.join()
        self.assertLess(sorted(late)[20], 0.005)

    def test_catches_up_after_a_late_wake_up(self):
        source = self.monitor()
        source.frame = b"x"
        read, write = os.pipe()
        proc = mock.Mock(stdin=os.fdopen(write, "wb", buffering=0), poll=lambda: None)
        sleep = time.sleep
        started = time.monotonic()
        with mock.patch("splitframe_capture.time.sleep", lambda s: sleep(s + 0.03)), \
                mock.patch("splitframe_capture.Feed.wait_for_room"):
            source.feed(proc, 50)
            got = 0
            while got < 50:
                got += len(os.read(read, 100))
        os.close(read)
        self.assertLess(time.monotonic() - started, 1.15)  # 50 at 50 a second, though each wait is 30 ms too long

    def test_retina_for_large_screens_only(self):
        self.assertIn("--hidpi", self.monitor(2560, 1600).command)
        self.assertNotIn("--hidpi", self.monitor(2340, 1080).command)

    def test_input_reaches_the_helper(self):
        self.helper("""
            out.write(bytes(64 * 32 * 3 // 2)); out.flush()
            for line in sys.stdin:
                print(line.strip(), file=sys.stderr, flush=True)
            """)
        monitor = self.monitor(control=True)
        self.assertIn("--input", monitor.command)
        tablet = self.mac.MacInput(monitor)
        tablet.move(1, 2)  # before the helper runs: ignored
        monitor.start()
        tablet.move(65535, 0)
        tablet.button(0, True)
        tablet.wheel(-120, 30)
        for vk, extended in ((0x41, False), (0x0D, False), (0x0D, True), (0xFF, False)):  # (the last is no key)
            tablet.key(vk, True, extended)
        for unit in (0x41F, 0xD83D, 0xDE00, 0xDE00):  # a letter, an emoji's two halves, a half alone
            tablet.char(unit)
        mouse = self.mac.PEN_AS_MOUSE
        tablet.pen(5, 6, 100, 0, 0, self.mac.PEN_CONTACT | mouse)
        tablet.pen(5, 7, 0, 0, 0, mouse)
        tablet.pen(5, 8, 100, -30, 20, self.mac.PEN_CONTACT)
        tablet.close()
        monitor.close()
        monitor.messages.join(2)
        self.assertEqual([line.split(": ", 1)[1] for line in self.logged], [
            "move 65535 0", "button 0 1", "wheel -120 30", "key 0 1", "key 36 1", "key 76 1", "text 1055",
            "text 128512", "move 5 6", "button 0 1", "move 5 7", "button 0 0", "pen 5 8 100 -30 20 1", "release"])
        tablet.move(1, 2)  # after it: ignored too

    def test_sound(self):
        self.helper("""
            import os
            pipe = int(sys.argv[sys.argv.index("--sound-to") + 1])
            out.write(bytes(64 * 32 * 3 // 2)); out.flush()
            os.write(pipe, bytes(range(12))); time.sleep(0.3)  # one and a half frames
            os.write(pipe, bytes(range(12, 16)))
            sys.stdin.read()
            """)
        self.assertIsNone(self.monitor().sound)
        monitor = self.mac.VirtualMonitor(64, 32, 30, True, self.logged.append, None, sound=True)
        self.addCleanup(monitor.close)
        self.assertEqual(monitor.sound.read(), b"")  # before the helper runs
        monitor.start()
        pieces, end = [], time.monotonic() + 5
        while sum(map(len, pieces)) < 16 and time.monotonic() < end:
            pieces.append(monitor.sound.read())
            time.sleep(0.01)
        self.assertEqual([p for p in pieces if p], [bytes(range(8)), bytes(range(8, 16))])
        monitor.close()
        self.assertEqual(monitor.sound.read(), b"")
        self.assertEqual(monitor.proc.returncode, 0)

    def test_clipboard(self):
        import splitframe_host as h
        self.helper("""
            import json
            assert sys.argv[1:] == ["clipboard"]
            count, text = 7, "copied before the host started"
            for line in sys.stdin:
                if line == "count\\n":
                    answer = count
                elif line == "text\\n":
                    answer = text
                else:
                    copied = json.loads(line[4:])
                    if copied == "crash":
                        sys.exit()
                    text, count, answer = copied, count + 1, True
                print(json.dumps(answer), flush=True)
            """)
        clipboard = self.mac.MacClipboard()
        self.addCleanup(clipboard._stop)
        share = h.ClipboardShare(clipboard)
        self.assertIsNone(share.poll())
        self.assertTrue(clipboard.set_text("\u041f\U0001f600 \"x\"\r\nline 2"))  # (stands for a copy on the Mac)
        self.assertEqual(share.poll(), "\u041f\U0001f600 \"x\"\nline 2")
        self.assertTrue(share.from_tablet("from\nthe tablet"))
        self.assertEqual(clipboard.get_text(), "from\nthe tablet")
        self.assertIsNone(share.poll())  # not sent back
        self.assertFalse(clipboard.set_text("crash"))
        self.assertEqual(clipboard.sequence(), 7)  # a new helper
        with clipboard.lock:  # macOS asks the user whether it may be read: touches must go on
            started = time.monotonic()
            self.assertFalse(clipboard.set_text("x"))
            self.assertLess(time.monotonic() - started, 2)

    def test_clipboard_without_the_helper(self):
        with mock.patch.object(self.mac, "HELPER", "/nonexistent"), self.assertRaisesRegex(OSError, "build.sh"):
            self.mac.MacClipboard()

    def test_every_key_has_its_own_code(self):
        self.assertEqual({k: self.mac.KEYS[ord(k)] for k in "AZQM15960"},
                         dict(zip("AZQM15960", (0, 6, 12, 46, 18, 23, 25, 22, 29))))
        same = {0x10: 0xA0, 0x11: 0xA2, 0x12: 0xA4}  # Shift, Ctrl and Alt, without saying which
        codes = [code for vk, code in self.mac.KEYS.items() if vk not in same]
        self.assertEqual(len(codes), len(set(codes)))
        import splitframe_linux
        self.assertEqual(set(self.mac.KEYS), set(splitframe_linux.KEYS))

    def test_check(self):
        with mock.patch.object(self.mac, "HELPER", "/nonexistent"), \
                self.assertRaisesRegex(self.mac.CaptureError, "build.sh"):
            self.mac.check(control=False)
        self.helper("sys.exit('not allowed yet')")
        with self.assertRaisesRegex(self.mac.CaptureError, "not allowed yet"):
            self.mac.check(control=False)
        self.helper("pass")
        self.assertEqual(self.mac.check(control=False), "")
        self.helper("if '--input' in sys.argv: print('allow it in Accessibility.', file=sys.stderr)")
        self.assertEqual(self.mac.check(control=True), "allow it in Accessibility")


class EncoderTest(unittest.TestCase):
    def test_software_encoder_comes_last(self):
        import splitframe_host as h
        tried = []

        def probe(_ffmpeg, encoder, _device=None):
            options = h.encoder_options(encoder, 8_000_000, 30)
            tried.append((encoder, "+low_delay" in options, "-allow_sw" in options))
            return "-allow_sw" in options
        with mock.patch.multiple(h, IS_MAC=True, ENCODER_CANDIDATES=["h264_videotoolbox", "libx264"],
                                 _probe_encoder=probe, VIDEOTOOLBOX_LOW_DELAY=True, VIDEOTOOLBOX_SOFTWARE=False):
            self.assertEqual(h.pick_encoder("ffmpeg", "auto"), "h264_videotoolbox")
        self.assertEqual(tried, [("h264_videotoolbox", True, False), ("h264_videotoolbox", False, False),
                                 ("libx264", False, False), ("h264_videotoolbox", False, True)])


class MacTrayTest(unittest.TestCase):
    """The host's side of Splitframe.app, with this test as the app."""

    CODE = """if True:
        import sys
        sys.path.insert(0, sys.argv[1])
        import splitframe_mac_tray as tray
        assert tray.connect()
        print("not for the app")
        icon = tray.TrayIcon(lambda: icon.open("http://page"), lambda: icon.open("/log"), lambda: icon.quit())
        icon.set_tip("Splitframe: \u041f")
        icon.notify("Title", "Two\\nlines")
        icon.run()
        tray.alert("ended")
        """

    def start(self, **env):
        folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        proc = subprocess.Popen([sys.executable, "-c", self.CODE, folder], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(os.environ, **env))
        self.addCleanup(proc.communicate)
        self.addCleanup(proc.kill)
        return proc

    def test_messages(self):
        proc = self.start(SPLITFRAME_APP="1")

        def answer():
            return json.loads(proc.stdout.readline())
        self.assertEqual(answer(), {"tip": "Splitframe: \u041f"})
        self.assertEqual(answer(), {"notify": ["Title", "Two\nlines"]})
        proc.stdin.write(b"show\nnonsense\nlog\n")
        proc.stdin.flush()
        self.assertEqual([answer(), answer()], [{"open": "http://page"}, {"open": "/log"}])
        proc.stdin.write(b"options\n")  # quits here, while the app is still there
        proc.stdin.flush()
        self.assertEqual(answer(), {"alert": "ended"})
        self.assertEqual(proc.wait(10), 0)

    def test_ends_with_the_app(self):
        proc = self.start(SPLITFRAME_APP="1")
        proc.stdin.close()
        self.assertEqual(proc.wait(10), 0)
        proc.stdin = None

    def test_needs_the_app(self):
        proc = self.start(SPLITFRAME_APP="")
        self.assertNotEqual(proc.wait(10), 0)


if __name__ == "__main__":
    unittest.main()
