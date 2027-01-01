"""Keeps the computer awake while a tablet is connected and, if the user wants that, with its lid closed.

Falling asleep by itself: a request to Windows, the Linux desktop or macOS, which ends with this program.

The lid: Windows and KDE only have a setting for what closing it does. It's changed while a tablet is connected
and put back afterwards. The original is on disk meanwhile, so it's also put back after a crash. Other Linux
desktops leave the lid to systemd, which takes a request. A Mac with its lid closed needs a real monitor, so
there it's left alone.
"""
from __future__ import annotations

import ctypes
import glob
import json
import os
import subprocess
import sys
import threading

STATE_FILE = "lid.json"
REASON = "A tablet or phone is connected as a monitor"
SLEEP, HIBERNATE = 1, 2  # what closing the lid does; the same numbers in Windows and KDE. 0: nothing


class PowerError(Exception):
    pass


class KeepAwake:
    """Decides when the computer may sleep. `system` does what differs between systems."""

    LINGER = 60.0  # seconds it stays awake after the last tablet left: it may be reconnecting

    def __init__(self, system, state_path, log, lid_closed=False):
        self.system = system
        self.state_path = state_path  # what closing the lid did before
        self.log = log
        self.lid_closed = lid_closed  # the user's setting: keep working with the lid closed
        self.lock = threading.RLock()
        self.users = set()
        self.timer = None
        self.awake = False
        self.closed = False  # Splitframe is quitting
        self.original = None  # what closing the lid did, while that's changed
        self.was_closed = False  # whether the lid was already closed when it was changed
        self.has_lid = system.has_lid()
        self._put_back_after_crash()

    def acquire(self, user):
        """A tablet connected."""
        self.users.add(user)
        self._soon(self._update)

    def release(self, user):
        """The tablet left."""
        self.users.discard(user)
        self._soon(self._update)

    @staticmethod
    def _soon(function):
        """Asking the system can take a second, which connecting shouldn't wait for."""
        threading.Thread(target=function, daemon=True).start()

    def _update(self):
        with self.lock:
            if self.closed:
                return
            if self.users:
                if self.timer:
                    self.timer.cancel()
                    self.timer = None
                if not self.awake:
                    self.awake = True
                    try:
                        self.system.stay_awake(True)
                    except (PowerError, OSError) as e:
                        self.log(f"  Sleep: couldn't keep the computer awake ({e}).")
                self._hold_lid()
            elif self.awake and not self.timer:
                self.timer = threading.Timer(self.LINGER, self._all_left)
                self.timer.daemon = True
                self.timer.start()

    def set_lid_closed(self, on):
        """The user changed the setting."""
        with self.lock:
            self.lid_closed = on
            if self.closed:
                return
            if not on:
                self._let_lid_go()
            elif self.users:
                self._hold_lid()

    def close(self):
        """Splitframe quits: everything as it was."""
        with self.lock:
            if self.timer:
                self.timer.cancel()
                self.timer = None
            self.closed = True
            self._let_lid_go()
            self._let_sleep()

    def _all_left(self):
        with self.lock:
            if self.users or self.closed:
                return
            self.timer = None
            original, closed_meanwhile = self.original, False
            if original is not None:
                closed_meanwhile = not self.was_closed and self.system.is_lid_closed()
            self._let_lid_go()
            self._let_sleep()
            if closed_meanwhile and self.original is None:
                # Closing it would have done this. Without it, the computer would stay on, perhaps in a bag.
                try:
                    if self.system.sleep_as(original):
                        self.log("Lid: closed and no tablet is connected, so the computer goes to sleep.")
                except (PowerError, OSError) as e:
                    self.log(f"Lid: closed, but the computer couldn't go to sleep ({e}).")

    def _let_sleep(self):
        if self.awake:
            self.awake = False
            try:
                self.system.stay_awake(False)
            except (PowerError, OSError) as e:
                self.log(f"Sleep: {e}.")

    def _hold_lid(self):
        if not self.lid_closed or not self.has_lid or self.original is not None:
            return
        try:
            original = self.system.lid_setting()
            self._save(original)  # first, in case this ends halfway
            self.original = original
            self.was_closed = self.system.is_lid_closed()
            self.system.ignore_lid(original)
            self.log("  Lid: closing it doesn't put the computer to sleep while a tablet is connected.")
        except (PowerError, OSError) as e:
            self.log(f"  Lid: couldn't change what closing it does ({e}).")
            self._let_lid_go()

    def _let_lid_go(self):
        if self.original is None:
            return
        try:
            self.system.restore_lid(self.original)
        except (PowerError, OSError) as e:
            self.log(f"Lid: couldn't put back what closing it does ({e}). Splitframe tries again when it starts.")
            return
        self.original = None
        self._forget()

    def _put_back_after_crash(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                original = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            self._forget()
            return
        try:
            self.system.restore_lid(original)
        except (PowerError, OSError, KeyError, TypeError, ValueError, AttributeError) as e:
            self.log(f"Lid: couldn't put back what closing it did before ({e}).")
            return
        self.log("Lid: put back what closing it does, as Splitframe didn't quit normally last time.")
        self._forget()

    def _save(self, original):
        if not original:
            return  # nothing to put back: the system undoes it when this program ends
        os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
        with open(self.state_path + ".new", "w", encoding="utf-8") as f:
            json.dump(original, f)
        os.replace(self.state_path + ".new", self.state_path)

    def _forget(self):
        try:
            os.remove(self.state_path)
        except OSError:
            pass


class NoPower:
    """A system without any of this."""

    def has_lid(self):
        return False

    def is_lid_closed(self):
        return False

    def stay_awake(self, on):
        pass

    def lid_setting(self):
        raise PowerError("not available on this system")

    def ignore_lid(self, original):
        pass

    def restore_lid(self, original):
        pass

    def sleep_as(self, original):
        """Do what closing the lid would have done. False if there's nothing to do."""
        return False


# --------------------------------------------------------------------------- Windows

class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text):
        import uuid
        return cls((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))

    def __str__(self):
        import uuid
        return str(uuid.UUID(bytes_le=bytes(self.data)))


class WindowsPower(NoPower):
    BUTTONS = "4f971e89-eebd-4455-a8de-9e59040e7347"  # "Power buttons and lid"
    LID_ACTION = "5ca83367-6e45-459f-a27b-476b1d01c936"
    LID_STATE = "ba3e0f4d-b817-4094-a2d1-d56379e6a0f3"
    SYSTEM_REQUIRED = 1

    def __init__(self):
        from ctypes import wintypes as w

        self.power = ctypes.WinDLL("powrprof")
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.request = None
        self.closed = False
        guid, dword = ctypes.POINTER(_GUID), ctypes.POINTER(w.DWORD)
        for fn, args, res in [
            (self.power.PowerGetActiveScheme, [w.HKEY, ctypes.POINTER(ctypes.c_void_p)], w.DWORD),
            (self.power.PowerSetActiveScheme, [w.HKEY, guid], w.DWORD),
            (self.power.PowerReadACValueIndex, [w.HKEY, guid, guid, guid, dword], w.DWORD),
            (self.power.PowerReadDCValueIndex, [w.HKEY, guid, guid, guid, dword], w.DWORD),
            (self.power.PowerWriteACValueIndex, [w.HKEY, guid, guid, guid, w.DWORD], w.DWORD),
            (self.power.PowerWriteDCValueIndex, [w.HKEY, guid, guid, guid, w.DWORD], w.DWORD),
            (self.power.GetPwrCapabilities, [ctypes.c_void_p], w.BOOLEAN),
            (self.power.SetSuspendState, [w.BOOLEAN, w.BOOLEAN, w.BOOLEAN], w.BOOLEAN),
            (self.power.PowerSettingRegisterNotification,
             [guid, w.DWORD, ctypes.c_void_p, ctypes.POINTER(w.HANDLE)], w.DWORD),
            (self.kernel32.LocalFree, [ctypes.c_void_p], ctypes.c_void_p),
            (self.kernel32.PowerCreateRequest, [ctypes.c_void_p], w.HANDLE),
            (self.kernel32.PowerSetRequest, [w.HANDLE, ctypes.c_int], w.BOOL),
            (self.kernel32.PowerClearRequest, [w.HANDLE, ctypes.c_int], w.BOOL),
            (self.kernel32.GetSystemPowerStatus, [ctypes.c_void_p], w.BOOL),
        ]:
            fn.argtypes, fn.restype = args, res
        if self.has_lid():
            self._watch_lid()

    def has_lid(self):
        capabilities = (ctypes.c_ubyte * 256)()  # SYSTEM_POWER_CAPABILITIES; its third byte is LidPresent
        return bool(self.power.GetPwrCapabilities(capabilities)) and bool(capabilities[2])

    def _watch_lid(self):
        """Windows says only when the lid moves, and once at the start."""
        kind = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p)

        class Subscription(ctypes.Structure):
            _fields_ = [("callback", kind), ("context", ctypes.c_void_p)]

        def changed(_context, event, setting):
            if event == 0x8013 and setting:  # PBT_POWERSETTINGCHANGE; POWERBROADCAST_SETTING: GUID, length, data
                self.closed = ctypes.c_uint32.from_address(setting + 20).value == 0
            return 0

        self._subscription = Subscription(kind(changed), None)  # keep it: Windows calls it
        self._registration = ctypes.c_void_p()
        self.power.PowerSettingRegisterNotification(
            ctypes.byref(_GUID.of(self.LID_STATE)), 2,  # DEVICE_NOTIFY_CALLBACK
            ctypes.byref(self._subscription), ctypes.byref(self._registration))

    def is_lid_closed(self):
        return self.closed

    def stay_awake(self, on):
        if self.request is None:
            class Reason(ctypes.Structure):  # REASON_CONTEXT: its union is larger than the text it holds here
                _fields_ = [("version", ctypes.c_ulong), ("flags", ctypes.c_ulong), ("text", ctypes.c_wchar_p),
                            ("unused", ctypes.c_void_p * 3)]
            request = self.kernel32.PowerCreateRequest(ctypes.byref(Reason(0, 1, REASON)))  # ..._SIMPLE_STRING
            if request in (None, ctypes.c_void_p(-1).value):
                raise PowerError(f"error {ctypes.get_last_error()}")
            self.request = request
        change = self.kernel32.PowerSetRequest if on else self.kernel32.PowerClearRequest
        if not change(self.request, self.SYSTEM_REQUIRED):
            raise PowerError(f"error {ctypes.get_last_error()}")

    def _plan(self):
        found = ctypes.c_void_p()
        code = self.power.PowerGetActiveScheme(None, ctypes.byref(found))
        if code:
            raise PowerError(f"code {code}")
        try:
            return str(_GUID.from_address(found.value))
        finally:
            self.kernel32.LocalFree(found)

    def lid_setting(self):
        plan, values = self._plan(), []
        for read in (self.power.PowerReadACValueIndex, self.power.PowerReadDCValueIndex):
            value = ctypes.c_ulong()
            code = read(None, _GUID.of(plan), _GUID.of(self.BUTTONS), _GUID.of(self.LID_ACTION), ctypes.byref(value))
            if code:
                raise PowerError(f"code {code}")
            values.append(value.value)
        return {"plan": plan, "plugged_in": values[0], "battery": values[1]}

    def _set_lid(self, plan, plugged_in, battery):
        for write, value in ((self.power.PowerWriteACValueIndex, plugged_in),
                             (self.power.PowerWriteDCValueIndex, battery)):
            code = write(None, _GUID.of(plan), _GUID.of(self.BUTTONS), _GUID.of(self.LID_ACTION), int(value))
            if code:
                raise PowerError("Windows doesn't allow it" if code == 5 else f"code {code}")
        if self._plan() == plan:  # makes Windows use the new values
            self.power.PowerSetActiveScheme(None, _GUID.of(plan))

    def ignore_lid(self, original):
        self._set_lid(original["plan"], 0, 0)

    def restore_lid(self, original):
        self._set_lid(original["plan"], original["plugged_in"], original["battery"])

    def sleep_as(self, original):
        status = (ctypes.c_ubyte * 12)()  # SYSTEM_POWER_STATUS; its first byte is 0 on battery
        on_battery = bool(self.kernel32.GetSystemPowerStatus(status)) and status[0] == 0
        action = original["battery" if on_battery else "plugged_in"]
        if action not in (SLEEP, HIBERNATE):
            return False
        if not self.power.SetSuspendState(action == HIBERNATE, False, False):
            raise PowerError("Windows refused")
        return True


# --------------------------------------------------------------------------- Linux

def _run(*command):
    """What a command prints. PowerError if it fails or isn't there."""
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
                              check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise PowerError(f"{command[0]}: {e}") from None
    if done.returncode:
        raise PowerError(f"{command[0]}: {done.stderr.strip() or f'code {done.returncode}'}")
    return done.stdout.strip()


class LinuxPower(NoPower):
    """GNOME and other desktops where systemd handles the lid."""

    def __init__(self):
        self.bus = self.request = None
        self.inhibitor = None

    def has_lid(self):
        return bool(glob.glob("/proc/acpi/button/lid/*"))

    def is_lid_closed(self):
        try:
            return _run("busctl", "get-property", "org.freedesktop.login1", "/org/freedesktop/login1",
                        "org.freedesktop.login1.Manager", "LidClosed") == "b true"
        except PowerError:
            return False

    def stay_awake(self, on):
        try:
            from gi.repository import Gio, GLib
        except ImportError as e:
            raise PowerError(f"PyGObject is missing: {e}") from None
        portal = "org.freedesktop.portal."
        try:
            if on:
                # Its own connection: the desktop ends the request when it closes.
                flags = Gio.DBusConnectionFlags
                self.bus = Gio.DBusConnection.new_for_address_sync(
                    Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None),
                    flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)
                self.bus.set_exit_on_close(False)
                self.request = self.bus.call_sync(
                    portal + "Desktop", "/org/freedesktop/portal/desktop", portal + "Inhibit", "Inhibit",
                    GLib.Variant("(sua{sv})", ("", 4, {"reason": GLib.Variant("s", REASON)})),  # 4: sleep
                    GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE, 10_000, None).unpack()[0]
            elif self.bus:
                bus, self.bus = self.bus, None
                if self.request:
                    bus.call_sync(portal + "Desktop", self.request, portal + "Request", "Close", None, None,
                                  Gio.DBusCallFlags.NONE, 10_000, None)
                bus.close_sync(None)
        except GLib.Error as e:
            raise PowerError(e.message) from None

    def lid_setting(self):
        return {}

    def ignore_lid(self, original):
        # It holds the request until `cat` sees its input close, so also if this program is killed.
        try:
            self.inhibitor = subprocess.Popen(
                ["systemd-inhibit", "--what=handle-lid-switch", "--who=Splitframe", f"--why={REASON}", "--mode=block",
                 "cat"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except OSError as e:
            raise PowerError(str(e)) from None
        try:
            self.inhibitor.wait(0.5)  # it ends at once only if it's refused
        except subprocess.TimeoutExpired:
            return
        problem = self.inhibitor.stderr.read().decode(errors="replace").strip()
        self.restore_lid(original)
        raise PowerError(problem or "systemd refused")

    def restore_lid(self, original):
        """systemd then looks at the lid again by itself, and sleeps if it's closed."""
        if self.inhibitor:
            inhibitor, self.inhibitor = self.inhibitor, None
            inhibitor.stdin.close()
            inhibitor.stderr.close()
            try:
                inhibitor.wait(5)
            except subprocess.TimeoutExpired:
                inhibitor.kill()
                inhibitor.wait()


class KdePower(LinuxPower):
    """KDE Plasma 6 handles the lid itself, by its setting for each power state."""

    SERVICE, PATH = "org.kde.Solid.PowerManagement", "/org/kde/Solid/PowerManagement"
    PROFILES = ("AC", "Battery", "LowBattery")
    CHECK = 1.0  # seconds between looks at the lid

    def __init__(self):
        super().__init__()
        self.stop_watching = None

    @classmethod
    def runs(cls):
        try:
            return _run("busctl", "--user", "call", "org.freedesktop.DBus", "/org/freedesktop/DBus",
                        "org.freedesktop.DBus", "NameHasOwner", "s", cls.SERVICE) == "b true"
        except PowerError:
            return False

    def _config(self, tool, profile, *more):
        return _run(tool, "--file", "powerdevilrc", "--group", profile, "--group", "SuspendAndShutdown",
                    "--key", "LidAction", *more)

    def _ask(self, path, interface, method):
        return _run("busctl", "--user", "call", self.SERVICE, self.PATH + path, self.SERVICE + interface, method)

    def lid_setting(self):
        """Each profile's setting, "" where it's KDE's default."""
        return {profile: self._config("kreadconfig6", profile, "--default", "") for profile in self.PROFILES}

    def ignore_lid(self, original):
        self._write(dict.fromkeys(self.PROFILES, "0"))
        if self._ask("/Actions/HandleButtonEvents", ".Actions.HandleButtonEvents", "lidAction") != "i 0":
            raise PowerError("KDE didn't take the setting")
        self.stop_watching = threading.Event()
        threading.Thread(target=self._watch, args=(self.stop_watching,), daemon=True).start()

    def _watch(self, stop):
        import splitframe_linux as linux
        turned_off, layout, was_closed = set(), None, False
        wait = 0  # looks to let pass before asking KDE again
        put_back = 0  # looks after the lid opened: KDE takes a moment to switch
        while not stop.wait(self.CHECK):
            closed = self._closed()
            if closed is None:
                continue
            if closed != was_closed:
                was_closed, wait, put_back = closed, 0, 0 if closed else 5
            wait -= 1
            if wait >= 0:
                continue
            try:
                if closed:
                    # Again now and then: the tablet's monitor can come back after a dropout.
                    linux.kde_lid_moved(True, turned_off)
                    wait = 2
                elif put_back:
                    # KDE has another layout for the open lid, maybe an old one: the phone on the other side, say.
                    put_back -= 1
                    linux.kde_lid_moved(False, turned_off)
                    if layout:
                        linux.kde_put_back(layout)
                else:
                    found = linux.kde_layout()
                    if found and not self._closed():  # (KDE may have switched meanwhile)
                        layout = found
                    wait = 5
            except (OSError, subprocess.SubprocessError):
                pass  # at the next look
        if turned_off and not self._closed():
            linux.kde_lid_moved(False, turned_off)

    @staticmethod
    def _closed():
        for path in glob.glob("/proc/acpi/button/lid/*/state"):
            try:
                with open(path) as f:
                    return "closed" in f.read()
            except OSError:
                pass
        return None

    def restore_lid(self, original):
        if self.stop_watching:
            self.stop_watching.set()
            self.stop_watching = None
        self._write({profile: str(original[profile]) for profile in self.PROFILES})

    def _write(self, actions):
        for profile, action in actions.items():
            self._config("kwriteconfig6", profile, *([action] if action else ["--delete"]))
        if self.runs():  # (not yet, right after signing in: then it reads them when it starts)
            self._ask("", "", "refreshStatus")

    def sleep_as(self, original):
        profile = self._ask("", "", "currentProfile").split(" ", 1)[-1].strip('"')
        action = original.get(profile) or str(SLEEP)
        if action not in (str(SLEEP), str(HIBERNATE)):
            return False
        _run("systemctl", "hibernate" if action == str(HIBERNATE) else "suspend")
        return True


# --------------------------------------------------------------------------- Mac

class MacPower(NoPower):
    def __init__(self):
        self.caffeinate = None

    def stay_awake(self, on):
        if on:
            # -i: no sleep when idle. -w: until this program ends.
            self.caffeinate = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                                               stdin=subprocess.DEVNULL)
        elif self.caffeinate:
            self.caffeinate.terminate()
            self.caffeinate.wait()
            self.caffeinate = None


def this_system():
    try:
        if sys.platform == "win32":
            return WindowsPower()
        if sys.platform == "darwin":
            return MacPower()
        if sys.platform.startswith("linux"):
            kde = "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":") or KdePower.runs()
            return KdePower() if kde else LinuxPower()
    except (OSError, AttributeError):  # a Windows without these functions
        pass
    return NoPower()


if __name__ == "__main__":  # the Windows uninstaller: `splitframe_power.py --put-back FOLDER`
    if len(sys.argv) == 3 and sys.argv[1] == "--put-back":
        KeepAwake(this_system(), os.path.join(sys.argv[2], STATE_FILE), print)
