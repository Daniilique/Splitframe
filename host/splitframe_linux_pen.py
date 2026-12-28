"""The tablet's pen on Linux: a virtual pen with pressure and tilt, made with the kernel's uinput.

The desktop treats it like a drawing tablet with a screen, so drawing programs get pressure. KDE Plasma can tie a pen
to one monitor, which is needed for it to land where the tablet shows it. Without that, or without permission to use
/dev/uinput (the Linux package gives it), the pen works as a mouse instead.
"""
from __future__ import annotations

import fcntl
import glob
import os
import struct
import time

NAME = "Splitframe Pen"
PEN_CONTACT, PEN_BARREL, PEN_ERASER, PEN_IN_RANGE, PEN_AS_MOUSE = 1, 2, 4, 8, 16

# linux/input-event-codes.h
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
BTN_TOOL_PEN, BTN_TOOL_RUBBER, BTN_TOUCH, BTN_STYLUS = 0x140, 0x141, 0x14A, 0x14B
ABS_X, ABS_Y, ABS_PRESSURE, ABS_TILT_X, ABS_TILT_Y = 0x00, 0x01, 0x18, 0x1A, 0x1B
INPUT_PROP_DIRECT = 1
BUS_VIRTUAL = 6

# linux/uinput.h
UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
UI_DEV_SETUP, UI_ABS_SETUP = 0x405C5503, 0x401C5504
UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_ABSBIT, UI_SET_PROPBIT = 0x40045564, 0x40045565, 0x40045567, 0x4004556E
UI_GET_SYSNAME_64 = 0x8040552C

FULL = 65535
# libinput takes a pen for touching from 5% pressure on, and counts pressure from there.
LIGHTEST = FULL * 6 // 100


class VirtualPen:
    """Raises OSError if this user may not use /dev/uinput."""

    def __init__(self, width, height):
        self.tool = None  # the end of the pen that's near the screen
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            for request, codes in ((UI_SET_EVBIT, (EV_KEY, EV_ABS)),
                                   (UI_SET_KEYBIT, (BTN_TOOL_PEN, BTN_TOOL_RUBBER, BTN_TOUCH, BTN_STYLUS)),
                                   (UI_SET_PROPBIT, (INPUT_PROP_DIRECT,))):
                for code in codes:
                    fcntl.ioctl(self.fd, request, code)
            # Positions need a size in the real world (units per mm): a 250 mm wide screen will do.
            per_mm = FULL // 250
            for code, low, high, resolution in (
                    (ABS_X, 0, FULL, per_mm), (ABS_Y, 0, FULL, max(1, per_mm * width // height)),
                    (ABS_PRESSURE, 0, FULL, 0),
                    (ABS_TILT_X, -90, 90, 57), (ABS_TILT_Y, -90, 90, 57)):  # (units per radian)
                fcntl.ioctl(self.fd, UI_SET_ABSBIT, code)
                fcntl.ioctl(self.fd, UI_ABS_SETUP, struct.pack("=Hxx6i", code, 0, low, high, 0, 0, resolution))
            fcntl.ioctl(self.fd, UI_DEV_SETUP,
                        struct.pack("=4H80sI", BUS_VIRTUAL, 0x5350, 0x0001, 1, NAME.encode(), 0))
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
        except BaseException:
            os.close(self.fd)
            raise

    def event_name(self, timeout=2):
        """The device's name in /dev/input, such as event12."""
        sysname = fcntl.ioctl(self.fd, UI_GET_SYSNAME_64, bytes(64)).split(b"\0")[0].decode()
        deadline = time.monotonic() + timeout
        while True:
            found = glob.glob(f"/sys/devices/virtual/input/{sysname}/event*")
            if found:
                return os.path.basename(found[0])
            if time.monotonic() > deadline:
                raise OSError("the virtual pen didn't appear")
            time.sleep(0.02)

    def _send(self, *events):
        """Events that happen at the same moment."""
        os.write(self.fd, b"".join(struct.pack("@llHHi", 0, 0, *e) for e in (*events, (EV_SYN, 0, 0))))

    def _leave(self):
        if self.tool is not None:
            self._send((EV_ABS, ABS_PRESSURE, 0), (EV_KEY, BTN_TOUCH, 0), (EV_KEY, BTN_STYLUS, 0))
            self._send((EV_KEY, self.tool, 0))
            self.tool = None

    def update(self, x, y, pressure, tilt_x, tilt_y, flags):
        contact = bool(flags & PEN_CONTACT)
        if not contact and not flags & PEN_IN_RANGE:
            self._leave()
            return
        where = ((EV_ABS, ABS_X, x), (EV_ABS, ABS_Y, y), (EV_ABS, ABS_TILT_X, tilt_x), (EV_ABS, ABS_TILT_Y, tilt_y))
        tool = BTN_TOOL_RUBBER if flags & PEN_ERASER else BTN_TOOL_PEN
        if tool != self.tool:
            self._leave()
            # Near first, touching after: pressure on arrival would be taken for a worn tip and subtracted.
            self._send((EV_KEY, tool, 1), *where, (EV_ABS, ABS_PRESSURE, 0))
            self.tool = tool
        self._send(*where, (EV_ABS, ABS_PRESSURE, LIGHTEST + pressure * (FULL - LIGHTEST) // FULL if contact else 0),
                   (EV_KEY, BTN_TOUCH, int(contact)), (EV_KEY, BTN_STYLUS, int(bool(flags & PEN_BARREL))))

    def close(self):
        if self.fd is None:
            return
        fd = self.fd
        try:
            self._leave()
            fcntl.ioctl(fd, UI_DEV_DESTROY)
        except OSError:
            pass
        self.fd = None
        os.close(fd)


def tie_to_monitor(monitor, event_name, timeout=5):
    """Has KDE Plasma map the pen to this monitor only. Raises OSError if it can't."""
    GLib, Gio = monitor.GLib, monitor.Gio

    def call(method, signature, *args):
        return monitor.bus.call_sync(
            "org.kde.KWin", f"/org/kde/KWin/InputDevice/{event_name}", "org.freedesktop.DBus.Properties", method,
            GLib.Variant(signature, ("org.kde.KWin.InputDevice", *args)), None, Gio.DBusCallFlags.NONE, 2_000, None)

    if not monitor.name:
        raise OSError("this desktop doesn't say which monitor is the tablet's")
    deadline = time.monotonic() + timeout
    while True:
        try:
            if call("Get", "(ss)", "name").unpack()[0] != NAME:
                raise OSError("the desktop mixed up the pen with another device")
            call("Set", "(ssv)", "outputName", GLib.Variant("s", monitor.name))
            if call("Get", "(ss)", "outputName").unpack()[0] != monitor.name:
                raise OSError("the desktop didn't tie the pen to the tablet's screen")
            return
        except GLib.Error as e:  # the desktop needs a moment to notice the new device
            if monitor.closed or time.monotonic() > deadline:
                raise OSError(f"the desktop can't tie it to the tablet's screen ({e.message})") from None
            time.sleep(0.05)
