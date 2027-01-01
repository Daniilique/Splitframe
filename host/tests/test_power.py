"""Tests for staying awake while a tablet is connected, also with the lid closed."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import splitframe_power as power

PLAN = {"plan": "381b4222-f694-41f0-9685-ff5bb260df2e", "plugged_in": 1, "battery": 2}


class FakeSystem(power.NoPower):
    def __init__(self):
        self.lid, self.closed, self.awake, self.slept, self.fails = dict(PLAN), False, False, None, ()

    def has_lid(self):
        return True

    def is_lid_closed(self):
        return self.closed

    def stay_awake(self, on):
        self.awake = on

    def lid_setting(self):
        return dict(self.lid)

    def ignore_lid(self, original):
        self.lid = dict(original, plugged_in=0)
        if "ignore" in self.fails:
            raise power.PowerError("refused halfway")
        self.lid["battery"] = 0

    def restore_lid(self, original):
        if "restore" in self.fails:
            raise power.PowerError("refused")
        self.lid = dict(original)

    def sleep_as(self, original):
        self.slept = original
        return True


class KeepAwakeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = os.path.join(folder.name, "new", "lid.json")
        self.system, self.lines = FakeSystem(), []
        patch = mock.patch.object(power.KeepAwake, "_soon", staticmethod(lambda function: function()))
        patch.start()
        self.addCleanup(patch.stop)
        self.keep = self.make(True)

    def make(self, lid_closed):
        keep = power.KeepAwake(self.system, self.state, self.lines.append, lid_closed)
        keep.LINGER = 0.05
        return keep

    def ignored(self):
        return self.system.lid == dict(PLAN, plugged_in=0, battery=0)

    def test_only_while_a_tablet_is_connected(self):
        self.assertEqual((self.system.awake, self.system.lid), (False, PLAN))
        self.keep.acquire("a")
        self.assertTrue(self.system.awake and self.ignored())
        self.keep.release("a")
        self.assertTrue(self.ignored())  # it may be reconnecting
        time.sleep(0.2)
        self.assertEqual((self.system.awake, self.system.lid), (False, PLAN))
        self.assertIsNone(self.system.slept)  # the lid is open
        self.assertFalse(os.path.exists(self.state))

    def test_a_reconnect_keeps_it(self):
        self.keep.acquire("a")
        self.keep.acquire("b")
        self.keep.release("a")
        self.keep.release("b")
        self.keep.acquire("c")
        time.sleep(0.2)
        self.assertTrue(self.system.awake and self.ignored())

    def test_a_tablet_that_left_before_it_was_handled(self):
        self.keep.release("a")
        time.sleep(0.2)
        self.assertEqual((self.system.awake, self.system.lid), (False, PLAN))

    def test_sleeps_after_the_tablet_left_a_closed_laptop(self):
        self.keep.acquire("a")
        self.system.closed = True
        self.keep.release("a")
        time.sleep(0.2)
        self.assertEqual((self.system.slept, self.system.lid), (PLAN, PLAN))

    def test_a_lid_closed_before_stays_the_users_choice(self):
        self.system.closed = True  # it works on a desk with another monitor, say
        self.keep.acquire("a")
        self.keep.release("a")
        time.sleep(0.2)
        self.assertIsNone(self.system.slept)

    def test_the_setting(self):
        keep = self.make(False)
        keep.acquire("a")
        self.assertEqual((self.system.awake, self.system.lid), (True, PLAN))
        keep.set_lid_closed(True)
        self.assertTrue(self.ignored())
        keep.set_lid_closed(False)
        self.assertEqual((self.system.awake, self.system.lid), (True, PLAN))

    def test_quitting_puts_it_back(self):
        self.keep.acquire("a")
        self.keep.close()
        self.keep.acquire("b")  # a connection that's just coming in
        self.keep.release("a")
        time.sleep(0.2)
        self.assertEqual((self.system.awake, self.system.lid), (False, PLAN))
        self.assertFalse(os.path.exists(self.state))

    def test_the_next_start_puts_it_back_after_a_crash(self):
        self.keep.acquire("a")
        with open(self.state) as f:
            self.assertEqual(json.load(f), PLAN)
        self.make(False)
        self.assertEqual(self.system.lid, PLAN)
        self.assertFalse(os.path.exists(self.state))

    def test_a_damaged_file(self):
        for text in ("{", "[]", "{}"):
            os.makedirs(os.path.dirname(self.state), exist_ok=True)
            with open(self.state, "w") as f:
                f.write(text)
            self.make(False)

    def test_refused_halfway_is_undone(self):
        self.system.fails = ("ignore",)
        self.keep.acquire("a")
        self.assertEqual(self.system.lid, PLAN)
        self.assertFalse(os.path.exists(self.state))

    def test_not_put_back_is_kept_for_the_next_start(self):
        self.keep.acquire("a")
        self.system.closed, self.system.fails = True, ("restore",)
        self.keep.release("a")
        time.sleep(0.2)
        self.assertTrue(os.path.exists(self.state))
        self.assertIsNone(self.system.slept)
        self.system.fails = ()
        self.make(False)
        self.assertEqual(self.system.lid, PLAN)


@unittest.skipUnless(sys.platform == "win32", "needs Windows")
class WindowsPowerTest(unittest.TestCase):
    def test_reads_and_keeps_awake(self):
        system = power.WindowsPower()
        self.assertEqual(sorted(system.lid_setting()), ["battery", "plan", "plugged_in"])
        system.is_lid_closed()
        system.stay_awake(True)
        system.stay_awake(False)

    @unittest.skipUnless(os.environ.get("CI"), "changes this PC's power plan for a moment")
    def test_changes_the_lid_and_puts_it_back(self):
        system = power.WindowsPower()
        before = system.lid_setting()
        self.addCleanup(system.restore_lid, before)
        system.restore_lid(dict(before, plugged_in=1, battery=2))
        self.assertEqual(system.lid_setting(), dict(before, plugged_in=1, battery=2))
        system.ignore_lid(before)
        self.assertEqual(system.lid_setting(), dict(before, plugged_in=0, battery=0))
        system._watch_lid()  # these computers have no lid: at least it takes the request
        self.assertTrue(system._registration.value)


@unittest.skipUnless(sys.platform == "darwin", "needs a Mac")
class MacPowerTest(unittest.TestCase):
    def test_keeps_awake(self):
        system = power.MacPower()
        system.stay_awake(True)
        time.sleep(1)
        listed = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True, check=True).stdout
        system.stay_awake(False)
        self.assertIn("caffeinate", listed)
        self.assertIsNone(system.caffeinate)


@unittest.skipUnless(sys.platform.startswith("linux"), "needs Linux")
class LinuxPowerTest(unittest.TestCase):
    def test_refused_by_systemd(self):
        with tempfile.TemporaryDirectory() as folder:
            tool = os.path.join(folder, "systemd-inhibit")
            with open(tool, "w") as f:
                f.write("#!/bin/sh\necho 'Access denied' >&2\nexit 1\n")
            os.chmod(tool, 0o755)
            system = power.LinuxPower()
            with mock.patch.dict(os.environ, PATH=folder + ":" + os.environ["PATH"]), \
                    self.assertRaisesRegex(power.PowerError, "Access denied"):
                system.ignore_lid({})
            self.assertIsNone(system.inhibitor)

    def test_kde_layout_comes_back_when_the_lid_opens(self):
        import splitframe_linux as linux
        left, right = {"eDP-1": (2340, 0), "Virtual-1": (0, 0)}, {"eDP-1": (0, 0), "Virtual-1": (1829, 0)}
        desktop, closed, calls = {"now": left}, [False], []

        def put_back(layout):
            calls.append(layout)
            desktop["now"] = layout
        system = power.KdePower()
        system.CHECK = 0.01
        stop = power.threading.Event()
        with mock.patch.object(power.KdePower, "_closed", side_effect=lambda: closed[0]), \
                mock.patch.object(linux, "kde_layout", lambda: desktop["now"]), \
                mock.patch.object(linux, "kde_put_back", put_back), \
                mock.patch.object(linux, "kde_lid_moved") as moved:
            watching = power.threading.Thread(target=system._watch, args=(stop,))
            watching.start()
            time.sleep(0.2)
            self.assertEqual((calls, moved.call_count), ([], 0))
            closed[0] = True
            time.sleep(0.2)
            self.assertEqual(calls, [])
            desktop["now"], closed[0] = right, False  # KDE's own layout for the open lid
            time.sleep(0.3)
            stop.set()
            watching.join(5)
        self.assertEqual(desktop["now"], left)
        self.assertEqual({c.args[0] for c in moved.call_args_list}, {True, False})

    @unittest.skipUnless(shutil.which("kwriteconfig6"), "needs KDE's tools")
    def test_kde_settings_come_back_as_they_were(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, XDG_CONFIG_HOME=folder), \
                mock.patch.object(power.KdePower, "runs", return_value=False):
            system = power.KdePower()
            system._config("kwriteconfig6", "Battery", "2")
            before = system.lid_setting()
            self.assertEqual(before, {"AC": "", "Battery": "2", "LowBattery": ""})
            system._write(dict.fromkeys(system.PROFILES, "0"))
            self.assertEqual(set(system.lid_setting().values()), {"0"})
            system.restore_lid(before)
            self.assertEqual(system.lid_setting(), before)


if __name__ == "__main__":
    unittest.main()
