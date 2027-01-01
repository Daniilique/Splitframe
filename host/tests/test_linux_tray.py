"""Tests the Linux icon next to the clock on a private D-Bus, with a stand-in for the panel and the notifications."""
import os
import shutil
import signal
import subprocess
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
try:
    from gi.repository import Gio, GLib
except ImportError:
    Gio = None

DESKTOP = """<node>
<interface name="org.kde.StatusNotifierWatcher">
  <method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method></interface>
<interface name="org.freedesktop.Notifications">
  <method name="GetCapabilities"><arg type="as" direction="out"/></method>
  <method name="Notify"><arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="s" direction="in"/>
    <arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="as" direction="in"/>
    <arg type="a{sv}" direction="in"/><arg type="i" direction="in"/><arg type="u" direction="out"/></method></interface>
</node>"""


@unittest.skipUnless(Gio and shutil.which("dbus-daemon"), "needs PyGObject and D-Bus")
class LinuxTrayTest(unittest.TestCase):
    def setUp(self):
        daemon = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address"],
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(daemon.stdout.close)
        self.addCleanup(daemon.wait)
        self.addCleanup(daemon.kill)
        address = daemon.stdout.readline().strip()
        patch = mock.patch.dict(os.environ, DBUS_SESSION_BUS_ADDRESS=address)
        patch.start()
        self.addCleanup(patch.stop)
        flags = Gio.DBusConnectionFlags
        self.bus = Gio.DBusConnection.new_for_address_sync(
            address, flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)
        self.addCleanup(self.bus.close_sync, None)
        self.lid = None  # no lid on this computer
        self.got, self.news = [], threading.Condition()
        context, ready = GLib.MainContext.new(), threading.Event()
        loop = GLib.MainLoop.new(context, False)

        def desktop():
            context.push_thread_default()
            info = Gio.DBusNodeInfo.new_for_xml(DESKTOP)
            for name, path in (("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher"),
                               ("org.freedesktop.Notifications", "/org/freedesktop/Notifications")):
                self.bus.register_object(path, info.lookup_interface(name), self.called, None, None)
            for interface in ("org.kde.StatusNotifierItem", "com.canonical.dbusmenu"):
                self.bus.signal_subscribe(None, interface, None, None, None, Gio.DBusSignalFlags.NONE,
                                          lambda *a: self.note(a[4], *a[5].unpack()))
            ready.set()
            loop.run()
        thread = threading.Thread(target=desktop, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(loop.quit)
        self.assertTrue(ready.wait(5))
        self.own("org.freedesktop.Notifications")

        import splitframe_linux_tray
        self.tray = splitframe_linux_tray.TrayIcon(
            *(lambda n=n: self.note(n) for n in ("show", "log", "options")), "Lid", lambda: self.lid, lambda: self.note("lid"))
        running = threading.Thread(target=self.tray.run, daemon=True)
        running.start()
        self.addCleanup(self.tray.close)
        self.addCleanup(running.join, 5)
        self.addCleanup(self.tray.quit)
        self.item = self.tray.bus.get_unique_name()

    def note(self, *what):
        with self.news:
            self.got.append(what)
            self.news.notify_all()

    def called(self, _bus, _sender, _path, _interface, method, parameters, invocation):
        self.note(method, *parameters.unpack())
        invocation.return_value({"GetCapabilities": GLib.Variant("(as)", (["actions", "body-markup"],)),
                                 "Notify": GLib.Variant("(u)", (7,))}.get(method))

    def wait_for(self, name):
        """The newest call or signal with this name; forgets the ones before it."""
        with self.news:
            self.assertTrue(self.news.wait_for(lambda: any(g[0] == name for g in self.got), 5), (name, self.got))
            found = next(g for g in self.got if g[0] == name)
            self.got.clear()
            return found

    def own(self, name, method="RequestName"):
        args = GLib.Variant("(su)", (name, 0)) if method == "RequestName" else GLib.Variant("(s)", (name,))
        self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", method, args,
                           None, Gio.DBusCallFlags.NONE, 5000, None)

    def call(self, path, interface, method, signature=None, *args):
        return self.bus.call_sync(self.item, path, interface, method,
                                  GLib.Variant(signature, args) if signature else None, None,
                                  Gio.DBusCallFlags.NONE, 5000, None).unpack()

    def properties(self, path, interface):
        return self.call(path, "org.freedesktop.DBus.Properties", "GetAll", "(s)", interface)[0]

    def menu(self):
        _revision, (_root, _properties, children) = self.call(
            "/MenuBar", "com.canonical.dbusmenu", "GetLayout", "(iias)", 0, -1, [])
        return {p.get("label", "-"): (number, p) for number, p, _ in children}

    def test_registers_with_each_panel(self):
        for _ in range(2):  # the second is the panel after a restart
            self.own("org.kde.StatusNotifierWatcher")
            self.assertEqual(self.wait_for("RegisterStatusNotifierItem")[1], self.item)
            self.own("org.kde.StatusNotifierWatcher", "ReleaseName")

    def test_shows_the_state(self):
        item = self.properties("/StatusNotifierItem", "org.kde.StatusNotifierItem")
        self.assertEqual((item["IconName"], item["Status"], item["Menu"]), ("splitframe", "Active", "/MenuBar"))
        self.assertEqual(self.properties("/MenuBar", "com.canonical.dbusmenu")["Version"], 3)
        self.tray.set_tip("Splitframe: connected to my_tablet")
        changed = self.wait_for("ItemsPropertiesUpdated")[1]
        self.assertEqual(changed[0][1]["label"], "Connected to my__tablet")
        self.assertEqual(self.properties("/StatusNotifierItem", "org.kde.StatusNotifierItem")["ToolTip"][2:],
                         ("Splitframe", "Connected to my_tablet"))

    def test_lid_entry(self):
        for ticked in (False, True):
            self.lid = ticked
            number, properties = self.menu()["Lid"][:2]
            self.assertEqual((properties["toggle-type"], properties["toggle-state"]), ("checkmark", int(ticked)))
        self.call("/MenuBar", "com.canonical.dbusmenu", "Event", "(isvu)", number, "clicked", GLib.Variant("i", 0), 0)
        self.wait_for("lid")

    def test_menu_and_click(self):
        menu = self.menu()
        self.assertEqual(list(menu)[1:], ["Show QR code and status", "Options...", "Open log", "-", "Quit Splitframe"])
        self.assertFalse(menu["Splitframe"][1]["enabled"])
        self.call("/StatusNotifierItem", "org.kde.StatusNotifierItem", "Activate", "(ii)", 0, 0)
        self.wait_for("show")
        for label, action in (("Show QR code and status", "show"), ("Options...", "options"), ("Open log", "log")):
            self.call("/MenuBar", "com.canonical.dbusmenu", "Event", "(isvu)", menu[label][0], "clicked",
                      GLib.Variant("i", 0), 0)
            self.wait_for(action)

    def test_quit(self):
        self.call("/MenuBar", "com.canonical.dbusmenu", "Event", "(isvu)", self.menu()["Quit Splitframe"][0],
                  "clicked", GLib.Variant("i", 0), 0)
        for _ in range(100):
            if not self.tray.loop.is_running():
                return
            threading.Event().wait(0.05)
        self.fail("still running")

    def test_quits_when_signing_out(self):
        for _ in range(100):  # until it's set up
            if self.tray.loop.is_running():
                break
            threading.Event().wait(0.05)
        os.kill(os.getpid(), signal.SIGTERM)
        for _ in range(100):
            if not self.tray.loop.is_running():
                return
            threading.Event().wait(0.05)
        self.fail("still running")

    def test_notification_opens_the_page(self):
        self.tray.notify("Allow <b>Tab</b>?", "<a href='x'>Tab</a> & co")
        notification = self.wait_for("Notify")
        self.assertEqual(notification[4:6], ("Allow <b>Tab</b>?", "&lt;a href='x'&gt;Tab&lt;/a&gt; &amp; co"))
        for number in (6, 7):  # another program's, ours
            self.bus.emit_signal(None, "/org/freedesktop/Notifications", "org.freedesktop.Notifications",
                                 "ActionInvoked", GLib.Variant("(us)", (number, "default")))
        self.wait_for("show")
        self.assertNotIn(("show",), self.got)


if __name__ == "__main__":
    unittest.main()
