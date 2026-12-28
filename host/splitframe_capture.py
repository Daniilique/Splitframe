"""What screen capture on Linux and on the Mac share: each ffmpeg gets the newest frame on its stdin at its own
steady rate, so two encoders can share one capture while the quality changes, and a still screen (for which the
system sends no frames) still makes a steady stream. (The Windows setup doesn't ship this: ffmpeg captures there.)
"""
from __future__ import annotations

import collections
import os
import threading
import time

MAX_IN_FLIGHT = 3  # frames inside an ffmpeg at once: more would only wait there and add delay
MOST_IN_FLIGHT = 10  # for encoders that give nothing back until they have more


CATCH_UP = 0.1  # seconds


class CaptureError(Exception):
    pass


def even_size(width, height):
    """NV12 needs an even height; a width that is a multiple of 4 has no padding in GStreamer's buffers."""
    return max(width & ~3, 16), max(height & ~1, 16)


class Feed:
    """The frames on their way through one ffmpeg."""

    def __init__(self):
        self.changed = threading.Condition()
        self.written = collections.deque()  # when each frame still inside was written
        self.delay = 0.0  # of the last frame that came out, in seconds
        self.limit = MAX_IN_FLIGHT
        self.came_out = 0

    def wait_for_room(self):
        with self.changed:
            before = self.came_out
            if (not self.changed.wait_for(lambda: len(self.written) < self.limit, 0.25)
                    and before and self.came_out == before):
                # It's running (so this isn't its start-up), but gives nothing back until it gets another frame,
                # like the Mac's encoder. Without more room, every frame would wait this long.
                self.limit = min(self.limit + 1, MOST_IN_FLIGHT)
            self.written.append(time.monotonic())

    def encoded(self):
        """A frame came out of ffmpeg."""
        with self.changed:
            if self.written:
                self.delay = time.monotonic() - self.written.popleft()
            self.came_out += 1
            self.changed.notify_all()


class FrameSource:
    """A virtual monitor's frames. A subclass puts each new one in `frame` (whole, never changed afterwards),
    counts it in `frames` and notifies `arrived`; its close() sets `closed`."""

    def __init__(self, log, on_closed):
        self.log = log
        self.on_closed = on_closed
        self.closed = False
        self.frame = None  # the newest NV12 frame
        self.frames = 0  # received from the system
        self.arrived = threading.Condition()

    def close(self):
        raise NotImplementedError

    def precise_timing(self, fps):
        """Called on the thread that feeds an ffmpeg, where the system needs to be asked for short exact waits."""

    def feed(self, proc, fps):
        """Write the newest frame to an ffmpeg's stdin, `fps` times a second, until either ends.
        Call encoded() on the Feed this returns for each frame that comes out."""
        feed = Feed()
        threading.Thread(target=self._feed, args=(proc, fps, feed), daemon=True).start()
        return feed

    def _feed(self, proc, fps, feed):
        self.precise_timing(fps)
        fd = proc.stdin.fileno()
        due = time.monotonic()
        try:
            while not self.closed and proc.poll() is None:
                feed.wait_for_room()
                view = memoryview(self.frame)
                while view:
                    view = view[os.write(fd, view):]
                due += 1 / fps
                now = time.monotonic()
                if due > now:
                    time.sleep(due - now)
                else:  # catch up after a short delay, but not if the encoder is slower than this
                    due = max(due, now - CATCH_UP)
        except OSError:
            pass  # ffmpeg was stopped
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    def _ended(self, why):
        if not self.closed:
            self.log(f"  Virtual monitor closed: {why}.")
            # Not from here: this can be the capture's own thread, which close() waits for.
            threading.Thread(target=self._close_and_tell, daemon=True).start()

    def _close_and_tell(self):
        self.close()
        self.on_closed()
