"""Unit tests for the Mac capture, with a stand-in for the Swift helper (so they run on Linux too)."""
import os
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

    def monitor(self, width=64, height=32):
        monitor = self.mac.VirtualMonitor(width, height, 30, True, self.logged.append,
                                          lambda: self.ended.append(True))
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

    def test_check(self):
        with mock.patch.object(self.mac, "HELPER", "/nonexistent"), \
                self.assertRaisesRegex(self.mac.CaptureError, "build.sh"):
            self.mac.check()
        self.helper("sys.exit('not allowed yet')")
        with self.assertRaisesRegex(self.mac.CaptureError, "not allowed yet"):
            self.mac.check()
        self.helper("pass")
        self.mac.check()


if __name__ == "__main__":
    unittest.main()
