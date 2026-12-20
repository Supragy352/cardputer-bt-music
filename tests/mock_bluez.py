#!/usr/bin/env python3
"""Fake BlueZ (system bus) + obexd (session bus) for testing btmusic.py off-device.

Scenario after both agents register:
  1. phone asks to pair -> RequestConfirmation (app must answer)
  2. paired phone pushes "Song One.mp3" with progress -> auto-accepted
  3. unknown device pushes "photo.jpg" -> app prompts (test answers no)
"""
import os
import sys

import dbus
import dbus.service
import dbus.mainloop.glib
from gi.repository import GLib

PROPS = "org.freedesktop.DBus.Properties"
log = lambda *a: print("[mock]", *a, file=sys.stderr, flush=True)  # noqa: E731


class PropObj(dbus.service.Object):
    def __init__(self, bus, path, iface, props):
        super().__init__(bus, path)
        self.iface, self.props = iface, props

    @dbus.service.method(PROPS, in_signature="ss", out_signature="v")
    def Get(self, iface, key):
        return self.props[key]

    @dbus.service.method(PROPS, in_signature="s", out_signature="a{sv}")
    def GetAll(self, iface):
        return self.props

    @dbus.service.method(PROPS, in_signature="ssv", out_signature="")
    def Set(self, iface, key, value):
        log("Set", self.iface, key, value)
        self.update(**{key: value})

    def update(self, **kw):
        self.props.update(kw)
        self.PropertiesChanged(self.iface, kw, [])

    @dbus.service.signal(PROPS, signature="sa{sv}as")
    def PropertiesChanged(self, iface, changed, invalidated):
        pass


class Root(dbus.service.Object):
    def __init__(self, bus, objs):
        super().__init__(bus, "/")
        self.objs = objs

    @dbus.service.method("org.freedesktop.DBus.ObjectManager", out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self):
        return {o.__dbus_object_path__: {o.iface: o.props} for o in self.objs}


class Mgr(dbus.service.Object):
    def __init__(self, bus, path, iface, cb):
        super().__init__(bus, path)
        self.cb = cb
        self._iface = iface

    @dbus.service.method("org.bluez.AgentManager1", in_signature="os", sender_keyword="sender")
    def RegisterAgent(self, path, cap, sender=None):
        log("RegisterAgent", path, cap)
        self.cb("pair", (sender, path))

    @dbus.service.method("org.bluez.AgentManager1", in_signature="o")
    def RequestDefaultAgent(self, path):
        log("RequestDefaultAgent", path)

    @dbus.service.method("org.bluez.AgentManager1", in_signature="o")
    def UnregisterAgent(self, path):
        log("UnregisterAgent", path)


class ObexMgr(dbus.service.Object):
    def __init__(self, bus, cb):
        super().__init__(bus, "/org/bluez/obex")
        self.cb = cb

    @dbus.service.method("org.bluez.obex.AgentManager1", in_signature="o", sender_keyword="sender")
    def RegisterAgent(self, path, sender=None):
        log("obex RegisterAgent", path)
        self.cb("obex", (sender, path))

    @dbus.service.method("org.bluez.obex.AgentManager1", in_signature="o")
    def UnregisterAgent(self, path):
        log("obex UnregisterAgent", path)


def main():
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    sysbus, sess = dbus.SystemBus(), dbus.SessionBus()
    sys_name = dbus.service.BusName("org.bluez", sysbus)  # noqa: F841
    sess_name = dbus.service.BusName("org.bluez.obex", sess)  # noqa: F841
    root_dir = os.environ["MOCK_OBEX_ROOT"]
    os.makedirs(root_dir, exist_ok=True)

    adapter = PropObj(sysbus, "/org/bluez/hci0", "org.bluez.Adapter1", {
        "Address": "AA:BB:CC:00:11:22", "Alias": "cardputerzero", "Powered": False,
        "Discoverable": False, "DiscoverableTimeout": dbus.UInt32(180), "Pairable": False})
    phone = PropObj(sysbus, "/org/bluez/hci0/dev_11_22_33_44_55_66", "org.bluez.Device1", {
        "Address": "11:22:33:44:55:66", "Alias": "Nothing Phone (3a)", "Paired": False,
        "Trusted": False})
    stranger = PropObj(sysbus, "/org/bluez/hci0/dev_99_88_77_66_55_44", "org.bluez.Device1", {
        "Address": "99:88:77:66:55:44", "Alias": "Stranger", "Paired": False, "Trusted": False})
    Root(sysbus, [adapter, phone, stranger])
    agents = {}
    state = {"n": 0}

    def on_reg(kind, path):
        agents[kind] = path
        if len(agents) == 2:
            GLib.timeout_add(800, step_pair)

    Mgr(sysbus, "/org/bluez", "org.bluez.AgentManager1", on_reg)
    ObexMgr(sess, on_reg)

    def step_pair():
        agent = dbus.Interface(sysbus.get_object(*agents["pair"]),
                               "org.bluez.Agent1")
        log("calling RequestConfirmation")
        agent.RequestConfirmation(phone.__dbus_object_path__, dbus.UInt32(123456),
                                  reply_handler=lambda: (log("pair: accepted"),
                                                         phone.update(Paired=True),
                                                         GLib.timeout_add(800, push, phone, "Song One.mp3", 3_000_000)),
                                  error_handler=lambda e: log("pair: rejected", e.get_dbus_name()),
                                  timeout=60)
        return False

    def push(dev, name, size):
        state["n"] += 1
        n = state["n"]
        spath = "/org/bluez/obex/server/session%d" % n
        tpath = spath + "/transfer%d" % n
        PropObj(sess, spath, "org.bluez.obex.Session1",
                {"Source": "AA:BB:CC:00:11:22", "Destination": dev.props["Address"], "Target": "00001105"})
        default = os.path.join(root_dir, name)
        t = PropObj(sess, tpath, "org.bluez.obex.Transfer1",
                    {"Status": "queued", "Session": dbus.ObjectPath(spath), "Name": name,
                     "Type": "audio/mpeg", "Size": dbus.UInt64(size),
                     "Transferred": dbus.UInt64(0), "Filename": default})
        agent = dbus.Interface(sess.get_object(*agents["obex"]),
                               "org.bluez.obex.Agent1")
        log("AuthorizePush", name)

        def ok(path):
            log("push accepted ->", path)
            target = path if os.path.isabs(path) else os.path.join(root_dir, path)
            t.update(Status="active")
            steps = [0]

            def prog():
                steps[0] += 1
                done = min(size, size * steps[0] // 6)
                t.update(Transferred=dbus.UInt64(done))
                if done >= size:
                    with open(target, "wb") as f:
                        f.write(b"\0" * 1024)
                    t.update(Status="complete")
                    if name.endswith(".mp3"):
                        GLib.timeout_add(1500, push, stranger, "photo.jpg", 200_000)
                    return False
                return True
            GLib.timeout_add(400, prog)

        agent.AuthorizePush(dbus.ObjectPath(tpath), reply_handler=ok,
                            error_handler=lambda e: log("push rejected", name, e.get_dbus_name()),
                            timeout=60)
        return False

    log("ready")
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
