"""Splitframe's icon next to the clock on Linux, with its menu and notifications.

The icon is a StatusNotifierItem and its menu a dbusmenu: what KDE Plasma and most panels show (GNOME needs its
AppIndicator extension, which Ubuntu has built in). Without such a panel nothing appears, and the status page does it all.
"""
from __future__ import annotations

import html
import os
import signal
import subprocess
import threading

import splitframe_linux as linux

WATCHER, WATCHER_PATH = "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher"
ITEM_PATH, MENU_PATH = "/StatusNotifierItem", "/MenuBar"
NOTIFICATIONS, NOTIFICATIONS_PATH = "org.freedesktop.Notifications", "/org/freedesktop/Notifications"
ITEM, MENU = "org.kde.StatusNotifierItem", "com.canonical.dbusmenu"

INTERFACES = """<node>
<interface name="org.kde.StatusNotifierItem">
  <property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
  <property name="IconName" type="s" access="read"/><property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
  <property name="ItemIsMenu" type="b" access="read"/><property name="Menu" type="o" access="read"/>
  <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
  <method name="ProvideXdgActivationToken"><arg type="s" direction="in"/></method>
  <signal name="NewToolTip"/>
</interface>
<interface name="com.canonical.dbusmenu">
  <property name="Version" type="u" access="read"/><property name="Status" type="s" access="read"/>
  <property name="TextDirection" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
  <method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
    <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/></method>
  <method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/>
    <arg type="a(ia{sv})" direction="out"/></method>
  <method name="GetProperty"><arg type="i" direction="in"/><arg type="s" direction="in"/>
    <arg type="v" direction="out"/></method>
  <method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/>
    <arg type="u" direction="in"/></method>
  <method name="EventGroup"><arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/></method>
  <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
  <method name="AboutToShowGroup"><arg type="ai" direction="in"/><arg type="ai" direction="out"/>
    <arg type="ai" direction="out"/></method>
  <signal name="ItemsPropertiesUpdated"><arg type="a(ia{sv})"/><arg type="a(ias)"/></signal>
  <signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
</interface>
</node>"""


class TrayIcon:
    """Like the Windows one: run() handles the icon on the calling thread until quit(). The other methods can be
    called from any thread. Raises OSError if there's no session bus or no PyGObject."""

    STATE, SHOW, OPTIONS, LOG, QUIT, LID = 1, 2, 3, 4, 6, 7

    def __init__(self, on_show, on_open_log, on_options, lid_label="", lid=lambda: None, on_lid=None):
        """lid() says whether the entry `lid_label` is ticked, or None to leave it out."""
        try:
            from gi.repository import Gio, GLib
        except ImportError as e:
            raise OSError(f"PyGObject is missing ({e})") from None
        self.Gio, self.GLib = Gio, GLib
        self.actions = {self.SHOW: on_show, self.OPTIONS: on_options, self.LOG: on_open_log, self.QUIT: self.quit,
                        self.LID: on_lid}
        self.lid_label, self.lid = lid_label, lid
        self.tip = "Splitframe"
        self.token = ""  # lets the program we open next come to the front (Wayland)
        self.shown = set()  # our notifications that are still there
        self.markup = None  # whether notifications take HTML, once known
        self.context = GLib.MainContext.new()
        self.loop = GLib.MainLoop.new(self.context, False)
        flags = Gio.DBusConnectionFlags
        self.context.push_thread_default()  # what's set up here is then handled in run()
        try:
            self.bus = Gio.DBusConnection.new_for_address_sync(
                Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None),
                flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)
            info = Gio.DBusNodeInfo.new_for_xml(INTERFACES)
            self.bus.register_object(ITEM_PATH, info.lookup_interface(ITEM), self._call, self._property, None)
            self.bus.register_object(MENU_PATH, info.lookup_interface(MENU), self._call, self._property, None)
            self.bus.signal_subscribe(NOTIFICATIONS, NOTIFICATIONS, None, NOTIFICATIONS_PATH, None,
                                      Gio.DBusSignalFlags.NONE, self._notification_event)
            # Each time a panel appears, also after it restarted.
            Gio.bus_watch_name_on_connection(self.bus, WATCHER, Gio.BusNameWatcherFlags.NONE, self._register, None)
        except GLib.Error as e:
            raise OSError(e.message) from None
        finally:
            self.context.pop_thread_default()

    # --- for the host

    def set_tip(self, text):
        self._post(self._set_tip, text)

    def notify(self, title, text):
        self._post(self._notify, title, text)

    def quit(self):
        self._post(self.loop.quit)

    def run(self):
        self.context.push_thread_default()
        # Signing out or shutting down. Python's own signal handlers don't run while this waits.
        try:
            from gi.repository import GLibUnix
            ended = GLibUnix.signal_source_new(signal.SIGTERM)
        except (ImportError, AttributeError):  # an older PyGObject
            ended = self.GLib.unix_signal_source_new(signal.SIGTERM)
        ended.set_callback(lambda *_: self.loop.quit() or True)
        ended.attach(self.context)
        try:
            self.loop.run()
        finally:
            self.context.pop_thread_default()

    def close(self):
        """Removes the icon."""
        try:
            self.bus.close_sync(None)
        except self.GLib.Error:
            pass

    def open(self, target):
        """Opens a file or an address in the user's program for it."""
        env = dict(os.environ)
        token, self.token = self.token, ""
        if token:
            env["XDG_ACTIVATION_TOKEN"] = token
        subprocess.Popen(["xdg-open", target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, env=env)

    # --- on the thread in run()

    def _post(self, function, *args):
        source = self.GLib.idle_source_new()
        source.set_callback(lambda *_: function(*args) and False)
        source.attach(self.context)

    def _act(self, item):
        if item in self.actions:
            threading.Thread(target=self.actions[item], daemon=True).start()

    def _register(self, bus, _name, _owner):
        bus.call(WATCHER, WATCHER_PATH, WATCHER, "RegisterStatusNotifierItem",
                 self.GLib.Variant("(s)", (bus.get_unique_name(),)), None, self.Gio.DBusCallFlags.NONE, -1, None, None)

    def _set_tip(self, text):
        if text == self.tip:
            return
        self.tip = text
        self.bus.emit_signal(None, ITEM_PATH, ITEM, "NewToolTip", None)
        self.bus.emit_signal(None, MENU_PATH, MENU, "ItemsPropertiesUpdated", self.GLib.Variant(
            "(a(ia{sv})a(ias))", ([(self.STATE, self._items()[self.STATE])], [])))

    def _property(self, _bus, _sender, _path, interface, name):
        variant = self.GLib.Variant
        if interface == MENU:
            return {"Version": variant("u", 3), "Status": variant("s", "normal"),
                    "TextDirection": variant("s", "ltr"), "IconThemePath": variant("as", [])}[name]
        return {"Category": variant("s", "ApplicationStatus"), "Id": variant("s", "splitframe"),
                "Title": variant("s", "Splitframe"), "Status": variant("s", "Active"),
                "IconName": variant("s", "splitframe"), "ItemIsMenu": variant("b", False),
                "ToolTip": variant("(sa(iiay)ss)", ("splitframe", [], "Splitframe", self._state())),
                "Menu": variant("o", MENU_PATH)}[name]

    def _state(self):
        text = self.tip.split(": ", 1)[-1]
        return text[:1].upper() + text[1:]

    def _items(self):
        """The menu: number -> properties."""
        def item(label, **more):
            # An underscore would mark the next letter as the item's shortcut.
            return {"label": self.GLib.Variant("s", label.replace("_", "__")), **more}
        ticked = self.lid()
        lid = {} if ticked is None else {self.LID: item(
            self.lid_label, **{"toggle-type": self.GLib.Variant("s", "checkmark"),
                               "toggle-state": self.GLib.Variant("i", int(ticked))})}
        return {self.STATE: item(self._state(), enabled=self.GLib.Variant("b", False)),
                self.SHOW: item("Show QR code and status"), **lid, self.OPTIONS: item("Options..."),
                self.LOG: item("Open log"), 5: {"type": self.GLib.Variant("s", "separator")},
                self.QUIT: item("Quit Splitframe")}

    def _call(self, _bus, _sender, _path, _interface, method, parameters, invocation):
        variant, args, items = self.GLib.Variant, parameters.unpack(), self._items()
        root = {"children-display": variant("s", "submenu")}
        answer = None
        if method == "Activate":
            self._act(self.SHOW)
        elif method == "ProvideXdgActivationToken":
            self.token = args[0]
        elif method == "GetLayout":
            parent, depth, _names = args
            children = [variant("(ia{sv}av)", (i, p, [])) for i, p in items.items()] if parent == 0 and depth else []
            answer = variant("(u(ia{sv}av))", (1, (parent, root if parent == 0 else items.get(parent, {}), children)))
        elif method == "GetGroupProperties":
            wanted = args[0] or [0, *items]
            answer = variant("(a(ia{sv}))", ([(i, root if i == 0 else items[i]) for i in wanted if i == 0 or i in items],))
        elif method == "GetProperty":
            value = (root if args[0] == 0 else items.get(args[0], {})).get(args[1])
            if value is None:
                invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "no such property")
                return
            answer = variant("(v)", (value,))
        elif method == "Event":
            if args[1] == "clicked":
                self._act(args[0])
        elif method == "EventGroup":
            for number, event, _data, _time in args[0]:
                if event == "clicked":
                    self._act(number)
            answer = variant("(ai)", ([n for n, *_ in args[0] if n != 0 and n not in items],))
        elif method == "AboutToShow":
            answer = variant("(b)", (True,))  # the tick may have changed, also on the status page
        elif method == "AboutToShowGroup":
            answer = variant("(aiai)", ([0] if 0 in args[0] else [], []))
        invocation.return_value(answer)

    # --- notifications: a click opens the status page

    def _notify(self, title, text):
        variant, call = self.GLib.Variant, self.Gio.DBusCallFlags.NONE
        try:
            if self.markup is None:
                able = self.bus.call_sync(NOTIFICATIONS, NOTIFICATIONS_PATH, NOTIFICATIONS, "GetCapabilities", None, None,
                                          call, 2000, None).unpack()[0]
                self.markup = "body-markup" in able
            # The text can have a tablet's name in it, which anyone on the network can choose.
            body = html.escape(text, quote=False) if self.markup else text
            self.shown.add(self.bus.call_sync(
                NOTIFICATIONS, NOTIFICATIONS_PATH, NOTIFICATIONS, "Notify",
                variant("(susssasa{sv}i)", ("Splitframe", 0, "splitframe", title, body, ["default", "Open Splitframe"],
                                            {"desktop-entry": variant("s", "splitframe")}, -1)),
                None, call, 2000, None).unpack()[0])
        except self.GLib.Error:
            linux.notify(title, text)

    def _notification_event(self, _bus, _sender, _path, _interface, signal, parameters):
        args = parameters.unpack()
        if not args or args[0] not in self.shown:
            return
        if signal == "ActivationToken":
            self.token = args[1]
        elif signal == "ActionInvoked":
            self._act(self.SHOW)
        elif signal == "NotificationClosed":
            self.shown.discard(args[0])
