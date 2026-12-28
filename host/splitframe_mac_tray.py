"""The host's side of Splitframe.app: the app (host/mac/App.swift) has the menu bar icon and runs this host.

They talk over the host's stdin and stdout, a line at a time:
  from the app: show, options, log (menu choices). When stdin closes, the app is quitting.
  to the app: JSON, one of {"tip": text}, {"notify": [title, text]}, {"open": address or path}, {"alert": text}
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading

STARTED_BY_APP = "SPLITFRAME_APP"  # the app sets this environment variable
_lock = threading.Lock()
_app = None


def connect():
    """Keeps stdout for the app: nothing else may print there. Returns False if the app didn't start this."""
    global _app
    if not os.environ.get(STARTED_BY_APP):
        return False
    _app = os.fdopen(os.dup(1), "w", encoding="utf-8")
    sys.stdout = None
    os.dup2(2, 1)
    return True


def tell(what, value):
    with _lock:
        if _app:
            try:
                _app.write(json.dumps({what: value}) + "\n")
                _app.flush()
            except (OSError, ValueError):
                pass  # the app is gone: run() notices


def notify(title, text):
    tell("notify", [title, text])


def alert(text):
    """What went wrong, for the app to show once this host has ended."""
    tell("alert", text)


class TrayIcon:
    def __init__(self, on_show, on_open_log, on_options):
        self.choices = {"show": on_show, "log": on_open_log, "options": on_options}
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        # Not through sys.stdin: Python can't end while a thread is waiting in that.
        rest = b""
        while True:
            try:
                data = os.read(0, 1024)
            except OSError:
                data = b""
            if not data:
                self.lines.put(None)
                return
            *lines, rest = (rest + data).split(b"\n")
            for line in lines:
                self.lines.put(line.decode(errors="replace").strip())

    def set_tip(self, text):
        tell("tip", text)

    def notify(self, title, text):
        notify(title, text)

    def open(self, target):
        tell("open", target)

    def quit(self):
        self.lines.put(None)

    def run(self):
        """Until quit(), or the app quits."""
        while True:
            line = self.lines.get()
            if line is None:
                return
            if line in self.choices:
                self.choices[line]()

    def close(self):
        pass
