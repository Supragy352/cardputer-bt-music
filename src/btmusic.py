#!/usr/bin/python3
"""BT Music - receive music files from a phone over Bluetooth on the CardputerZero.

Runs inside the APPLaunch built-in terminal (45x10 cells). Uses BlueZ on the
system bus for pairing/visibility and obexd (Object Push Profile) on the
session bus to receive files, so the phone needs no app: Share > Bluetooth.
"""

import os
import re
import shutil
import signal
import subprocess
import sys
import termios
import time

import dbus
import dbus.service
import dbus.mainloop.glib
from gi.repository import GLib

APP_NAME = "BT Music"
MUSIC_DIR = os.path.expanduser(os.environ.get("BTMUSIC_DIR", "~/Music/Bluetooth"))
AUDIO_EXT = {".mp3", ".m4a", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wav",
             ".wma", ".amr", ".mid", ".midi", ".3gp", ".mka"}

BLUEZ = "org.bluez"
OBEX = "org.bluez.obex"
AGENT_PATH = "/cc/btmusic/agent"
OBEX_AGENT_PATH = "/cc/btmusic/obexagent"
OPP_UUID = "00001105-0000-1000-8000-00805f9b34fb"
OBEXD_CANDIDATES = ["/usr/libexec/bluetooth/obexd", "/usr/lib/bluetooth/obexd",
                    "/usr/libexec/obexd", "/usr/bin/obexd"]
# Players tried in order; first one installed wins.
PLAYERS = [
    ["mpv", "--no-video", "--really-quiet"],
    ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"],
    ["mpg123", "-q"],
    ["gst-play-1.0", "-q"],
    ["cvlc", "--play-and-exit", "--quiet"],
    ["aplay", "-q"],
]

# Key column centres for the 4..8 keys under the screen (docs: x=49..273 px, 7 px cells).
KEY_COLS = [7, 15, 23, 31, 39]


def human_size(n):
    n = float(n or 0)
    for unit in ("B", "K", "M", "G"):
        if n < 1024 or unit == "G":
            return ("%d%s" % (n, unit)) if unit == "B" else ("%.1f%s" % (n, unit))
        n /= 1024.0
    return "?"


def safe_name(name):
    name = os.path.basename(str(name or "")).replace("\x00", "")
    name = re.sub(r"[\r\n\t/\\]", "_", name).strip().lstrip(".")
    return name or "received_%d" % int(time.time())


def unique_path(folder, name):
    base, ext = os.path.splitext(name)
    path = os.path.join(folder, name)
    i = 1
    while os.path.exists(path):
        path = os.path.join(folder, "%s (%d)%s" % (base, i, ext))
        i += 1
    return path


class Prompt:
    def __init__(self, title, lines, on_yes, on_no, key=None):
        self.title = title
        self.lines = lines
        self.on_yes = on_yes
        self.on_no = on_no
        self.key = key  # used to cancel a prompt from BlueZ's Cancel()


class PairAgent(dbus.service.Object):
    """org.bluez.Agent1 - confirms pairing on the Cardputer screen."""

    IFACE = "org.bluez.Agent1"

    def __init__(self, app, bus):
        super().__init__(bus, AGENT_PATH)
        self.app = app

    @dbus.service.method(IFACE, in_signature="", out_signature="")
    def Release(self):
        pass

    @dbus.service.method(IFACE, in_signature="o", out_signature="s")
    def RequestPinCode(self, device):
        raise dbus.DBusException("Rejected", name="org.bluez.Error.Rejected")

    @dbus.service.method(IFACE, in_signature="o", out_signature="u")
    def RequestPasskey(self, device):
        raise dbus.DBusException("Rejected", name="org.bluez.Error.Rejected")

    @dbus.service.method(IFACE, in_signature="os", out_signature="")
    def DisplayPinCode(self, device, pincode):
        self.app.flash("PIN for %s: %s" % (self.app.device_name(device), pincode), 30)

    @dbus.service.method(IFACE, in_signature="ouq", out_signature="")
    def DisplayPasskey(self, device, passkey, entered):
        self.app.flash("Code for %s: %06d" % (self.app.device_name(device), passkey), 30)

    @dbus.service.method(IFACE, in_signature="ou", out_signature="",
                         async_callbacks=("ok", "err"))
    def RequestConfirmation(self, device, passkey, ok, err):
        name = self.app.device_name(device)
        self.app.ask(Prompt(
            "Pair with this phone?",
            [name, "Code: %06d" % passkey, "Check the phone shows", "the same code."],
            lambda: (self.app.trust(device), ok()),
            lambda: err(dbus.DBusException("Rejected", name="org.bluez.Error.Rejected")),
            key="agent"))

    @dbus.service.method(IFACE, in_signature="o", out_signature="",
                         async_callbacks=("ok", "err"))
    def RequestAuthorization(self, device, ok, err):
        name = self.app.device_name(device)
        self.app.ask(Prompt(
            "Pair with this phone?", [name],
            lambda: (self.app.trust(device), ok()),
            lambda: err(dbus.DBusException("Rejected", name="org.bluez.Error.Rejected")),
            key="agent"))

    @dbus.service.method(IFACE, in_signature="os", out_signature="",
                         async_callbacks=("ok", "err"))
    def AuthorizeService(self, device, uuid, ok, err):
        if self.app.device_prop(device, "Paired") or self.app.device_prop(device, "Trusted"):
            ok()
            return
        name = self.app.device_name(device)
        self.app.ask(Prompt(
            "Allow this phone?", [name, "wants to connect."],
            lambda: (self.app.trust(device), ok()),
            lambda: err(dbus.DBusException("Rejected", name="org.bluez.Error.Rejected")),
            key="agent"))

    @dbus.service.method(IFACE, in_signature="", out_signature="")
    def Cancel(self):
        self.app.cancel_prompt("agent")


class ObexAgent(dbus.service.Object):
    """org.bluez.obex.Agent1 - accepts incoming Object Push transfers."""

    IFACE = "org.bluez.obex.Agent1"

    def __init__(self, app, bus):
        super().__init__(bus, OBEX_AGENT_PATH)
        self.app = app

    @dbus.service.method(IFACE, in_signature="", out_signature="")
    def Release(self):
        pass

    @dbus.service.method(IFACE, in_signature="o", out_signature="s",
                         async_callbacks=("ok", "err"))
    def AuthorizePush(self, transfer, ok, err):
        self.app.authorize_push(transfer, ok, err)

    @dbus.service.method(IFACE, in_signature="", out_signature="")
    def Cancel(self):
        self.app.cancel_prompt("push")


class App:
    def __init__(self):
        self.loop = GLib.MainLoop()
        self.rows, self.cols = 10, 45
        self.files = []
        self.sel = 0
        self.top = 0
        self.prompts = []
        self.message = ""
        self.message_until = 0
        self.transfers = {}  # path -> dict
        self.player = None
        self.playing = None
        self.player_cmd = self.find_player()
        self.adapter_path = None
        self.adapter_props = {}
        self.restore = {}
        self.children = []
        self.obex_ok = False
        self.status = "Starting..."
        self.inbuf = b""
        self.esc_timer = None
        self.old_term = None
        self.quitting = False
        self.dirty = True

    # ---------- terminal ----------
    def term_setup(self):
        fd = sys.stdin.fileno()
        if os.isatty(fd):
            self.old_term = termios.tcgetattr(fd)
            new = termios.tcgetattr(fd)
            new[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG)
            new[6][termios.VMIN] = 1
            new[6][termios.VTIME] = 0
            termios.tcsetattr(fd, termios.TCSANOW, new)
        try:
            size = os.get_terminal_size(sys.stdout.fileno())
            if size.columns >= 20 and size.lines >= 6:
                self.cols, self.rows = size.columns, size.lines
        except OSError:
            pass
        self.out("\033[?25l\033[2J")

    def term_restore(self):
        self.out("\033[0m\033[2J\033[H\033[?25h")
        if self.old_term:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, self.old_term)

    def out(self, s):
        try:
            sys.stdout.write(s)
            sys.stdout.flush()
        except (BrokenPipeError, OSError):
            pass

    # ---------- setup ----------
    def run(self):
        os.makedirs(MUSIC_DIR, exist_ok=True)
        self.term_setup()
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self.quit)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.quit)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGHUP, self.quit)
        GLib.io_add_watch(sys.stdin.fileno(), GLib.IO_IN | GLib.IO_HUP, self.on_input)
        GLib.timeout_add(200, self.tick)
        GLib.idle_add(self.start_bluetooth)
        self.refresh_files()
        try:
            self.loop.run()
        finally:
            self.cleanup()
            self.term_restore()

    def start_bluetooth(self):
        try:
            self.sysbus = dbus.SystemBus()
            self.setup_adapter()
            self.agent = PairAgent(self, self.sysbus)
            mgr = dbus.Interface(self.sysbus.get_object(BLUEZ, "/org/bluez"),
                                 "org.bluez.AgentManager1")
            mgr.RegisterAgent(AGENT_PATH, "DisplayYesNo")
            try:
                mgr.RequestDefaultAgent(AGENT_PATH)
            except dbus.DBusException:
                pass
        except dbus.DBusException as e:
            self.status = "Bluetooth error"
            self.flash(short_err(e), 60)
            return False
        except RuntimeError as e:
            self.status = "Bluetooth error"
            self.flash(str(e), 60)
            return False
        self.start_obex()
        return False

    def setup_adapter(self):
        om = dbus.Interface(self.sysbus.get_object(BLUEZ, "/"),
                            "org.freedesktop.DBus.ObjectManager")
        objs = om.GetManagedObjects()
        for path, ifaces in sorted(objs.items()):
            if "org.bluez.Adapter1" in ifaces:
                self.adapter_path = path
                self.adapter_props = dict(ifaces["org.bluez.Adapter1"])
                break
        if not self.adapter_path:
            raise RuntimeError("No Bluetooth adapter found")
        self.restore = {k: self.adapter_props.get(k) for k in
                        ("Discoverable", "DiscoverableTimeout", "Pairable")}
        self.adapter = dbus.Interface(self.sysbus.get_object(BLUEZ, self.adapter_path),
                                      "org.freedesktop.DBus.Properties")
        self.set_adapter("Powered", True)
        self.set_adapter("Pairable", True)
        self.set_adapter("DiscoverableTimeout", dbus.UInt32(0))
        self.set_adapter("Discoverable", True)
        self.sysbus.add_signal_receiver(
            self.on_bluez_props, dbus_interface="org.freedesktop.DBus.Properties",
            signal_name="PropertiesChanged", bus_name=BLUEZ, path_keyword="path")

    def set_adapter(self, key, value):
        try:
            self.adapter.Set("org.bluez.Adapter1", key, value)
            self.adapter_props[key] = value
        except dbus.DBusException as e:
            self.flash("Can't set %s: %s" % (key, short_err(e)), 8)

    def on_bluez_props(self, iface, changed, invalidated, path=None):
        if iface == "org.bluez.Adapter1" and path == self.adapter_path:
            self.adapter_props.update(changed)
            self.dirty = True

    def start_obex(self):
        """Connect to obexd on the session bus, starting it ourselves if needed."""
        try:
            self.sessbus = self.session_bus()
        except Exception as e:  # noqa: BLE001 - show any bus failure on screen
            self.status = "No session bus"
            self.flash(short_err(e), 60)
            return
        self.obex_agent = ObexAgent(self, self.sessbus)
        self.sessbus.add_signal_receiver(
            self.on_obex_props, dbus_interface="org.freedesktop.DBus.Properties",
            signal_name="PropertiesChanged", bus_name=OBEX, path_keyword="path")
        self.obex_tries = 0
        self.spawned_obexd = False
        GLib.idle_add(self.register_obex)

    def session_bus(self):
        if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            sock = "/run/user/%d/bus" % os.getuid()
            if os.path.exists(sock):
                os.environ["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + sock
            else:
                p = subprocess.Popen(["dbus-daemon", "--session", "--nofork",
                                      "--print-address=1", "--nopidfile"],
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self.children.append(p)
                addr = p.stdout.readline().decode().strip()
                if not addr:
                    raise RuntimeError("could not start dbus-daemon")
                os.environ["DBUS_SESSION_BUS_ADDRESS"] = addr
        return dbus.SessionBus()

    def register_obex(self):
        try:
            mgr = dbus.Interface(self.sessbus.get_object(OBEX, "/org/bluez/obex"),
                                 "org.bluez.obex.AgentManager1")
            mgr.RegisterAgent(OBEX_AGENT_PATH)
        except dbus.DBusException as e:
            name = e.get_dbus_name() or ""
            if name.endswith("AlreadyExists"):
                self.status = "Another receiver is active"
                self.flash("Close other Bluetooth file apps", 30)
                return False
            self.obex_tries += 1
            if not self.spawned_obexd and self.obex_tries >= 1:
                self.spawn_obexd()
            if self.obex_tries < 25:
                GLib.timeout_add(400, self.register_obex)
            else:
                self.status = "obexd not running"
                self.flash("Install bluez-obexd (see README)", 60)
            return False
        self.obex_ok = True
        self.status = "Ready"
        self.dirty = True
        return False

    def spawn_obexd(self):
        self.spawned_obexd = True
        exe = next((p for p in OBEXD_CANDIDATES if os.access(p, os.X_OK)), None)
        if not exe:
            return
        try:
            p = subprocess.Popen([exe, "-n", "-r", MUSIC_DIR],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.children.append(p)
        except OSError:
            pass

    # ---------- BlueZ helpers ----------
    def device_prop(self, device, key):
        try:
            props = dbus.Interface(self.sysbus.get_object(BLUEZ, device),
                                   "org.freedesktop.DBus.Properties")
            return props.Get("org.bluez.Device1", key)
        except dbus.DBusException:
            return None

    def device_name(self, device):
        return str(self.device_prop(device, "Alias") or self.device_prop(device, "Address")
                   or "Unknown device")

    def device_by_address(self, address):
        if not address:
            return "phone"
        try:
            om = dbus.Interface(self.sysbus.get_object(BLUEZ, "/"),
                                "org.freedesktop.DBus.ObjectManager")
            for path, ifaces in om.GetManagedObjects().items():
                dev = ifaces.get("org.bluez.Device1")
                if dev and str(dev.get("Address", "")).upper() == str(address).upper():
                    return dict(dev)
        except dbus.DBusException:
            pass
        return None

    def trust(self, device):
        try:
            props = dbus.Interface(self.sysbus.get_object(BLUEZ, device),
                                   "org.freedesktop.DBus.Properties")
            props.Set("org.bluez.Device1", "Trusted", True)
        except dbus.DBusException:
            pass

    # ---------- OBEX transfers ----------
    def authorize_push(self, transfer, ok, err):
        try:
            tprops = dbus.Interface(self.sessbus.get_object(OBEX, transfer),
                                    "org.freedesktop.DBus.Properties")
            props = tprops.GetAll("org.bluez.obex.Transfer1")
        except dbus.DBusException as e:
            err(e)
            return
        name = safe_name(props.get("Name"))
        size = int(props.get("Size", 0) or 0)
        filename = str(props.get("Filename", "") or "")
        address = None
        try:
            sprops = dbus.Interface(self.sessbus.get_object(OBEX, props.get("Session")),
                                    "org.freedesktop.DBus.Properties")
            address = sprops.Get("org.bluez.obex.Session1", "Destination")
        except (dbus.DBusException, TypeError):
            pass
        dev = self.device_by_address(address) if address else None
        who = str(dev.get("Alias")) if isinstance(dev, dict) and dev.get("Alias") else (address or "phone")
        info = {"name": name, "size": size, "transferred": 0, "status": "queued",
                "filename": filename, "from": who, "start": time.time()}

        def accept():
            self.transfers[str(transfer)] = info
            self.dirty = True
            # Return the default location; the file is moved to MUSIC_DIR when done.
            ok(filename or name)

        def reject():
            err(dbus.DBusException("Rejected", name="org.bluez.obex.Error.Rejected"))

        known = isinstance(dev, dict) and (dev.get("Paired") or dev.get("Trusted"))
        if known:
            accept()
        else:
            self.ask(Prompt("Receive file?", [name, human_size(size) + " from " + who],
                            accept, reject, key="push"))

    def on_obex_props(self, iface, changed, invalidated, path=None):
        if iface != "org.bluez.obex.Transfer1" or path not in self.transfers:
            return
        t = self.transfers[path]
        if "Transferred" in changed:
            t["transferred"] = int(changed["Transferred"])
        if "Size" in changed:
            t["size"] = int(changed["Size"])
        if "Filename" in changed:
            t["filename"] = str(changed["Filename"])
        if "Status" in changed:
            t["status"] = str(changed["Status"])
            if t["status"] == "complete":
                self.finish_transfer(path, t)
            elif t["status"] == "error":
                self.flash("Failed: " + t["name"], 6)
                del self.transfers[path]
        self.dirty = True

    def finish_transfer(self, path, t):
        src = t.get("filename") or ""
        saved = src
        if src and os.path.isfile(src) and os.path.dirname(os.path.abspath(src)) != os.path.abspath(MUSIC_DIR):
            try:
                saved = unique_path(MUSIC_DIR, safe_name(t["name"]))
                shutil.move(src, saved)
            except OSError as e:
                self.flash("Move failed: " + str(e), 8)
                saved = src
        del self.transfers[path]
        self.refresh_files(select=os.path.basename(saved) if saved else None)
        self.flash("Saved " + t["name"], 5)

    # ---------- prompts ----------
    def ask(self, prompt):
        self.prompts.append(prompt)
        self.dirty = True

    def cancel_prompt(self, key):
        self.prompts = [p for p in self.prompts if p.key != key]
        self.flash("Request cancelled", 3)

    def answer(self, yes):
        if not self.prompts:
            return
        p = self.prompts.pop(0)
        try:
            (p.on_yes if yes else p.on_no)()
        except dbus.DBusException:
            pass
        self.dirty = True

    def flash(self, text, seconds=4):
        self.message = text
        self.message_until = time.time() + seconds
        self.dirty = True

    # ---------- files / player ----------
    def refresh_files(self, select=None):
        try:
            entries = [e for e in os.scandir(MUSIC_DIR)
                       if e.is_file() and not e.name.startswith(".")]
        except OSError:
            entries = []
        entries.sort(key=lambda e: e.stat().st_mtime, reverse=True)
        old = self.files[self.sel][0] if self.files and self.sel < len(self.files) else None
        self.files = [(e.name, e.stat().st_size) for e in entries]
        names = [f[0] for f in self.files]
        want = select or old
        self.sel = names.index(want) if want in names else 0
        self.dirty = True

    def find_player(self):
        for cmd in PLAYERS:
            if shutil.which(cmd[0]):
                return cmd
        return None

    def toggle_play(self):
        if not self.files:
            return
        name = self.files[self.sel][0]
        if self.player and self.playing == name:
            self.stop_player()
            return
        self.stop_player()
        if not self.player_cmd:
            self.flash("No player: sudo apt install mpg123", 6)
            return
        ext = os.path.splitext(name)[1].lower()
        if self.player_cmd[0] == "mpg123" and ext not in (".mp3", ".mp2"):
            self.flash("mpg123 plays MP3 only; apt install mpv", 6)
            return
        if self.player_cmd[0] == "aplay" and ext != ".wav":
            self.flash("aplay plays WAV only; apt install mpv", 6)
            return
        try:
            self.player = subprocess.Popen(self.player_cmd + [os.path.join(MUSIC_DIR, name)],
                                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, start_new_session=True)
            self.playing = name
        except OSError as e:
            self.flash(str(e), 5)
        self.dirty = True

    def stop_player(self):
        if self.player:
            try:
                os.killpg(self.player.pid, signal.SIGTERM)
                self.player.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self.player.kill()
                except OSError:
                    pass
        self.player = None
        self.playing = None
        self.dirty = True

    def delete_selected(self):
        if not self.files:
            return
        name = self.files[self.sel][0]

        def yes():
            if self.playing == name:
                self.stop_player()
            try:
                os.remove(os.path.join(MUSIC_DIR, name))
                self.flash("Deleted " + name, 4)
            except OSError as e:
                self.flash(str(e), 5)
            self.refresh_files()

        self.ask(Prompt("Delete this file?", [name], yes, lambda: None, key="delete"))

    # ---------- input ----------
    def on_input(self, fd, cond):
        if cond & GLib.IO_HUP:
            self.quit()
            return False
        try:
            data = os.read(fd, 64)
        except OSError:
            return True
        if not data:
            self.quit()
            return False
        self.inbuf += data
        self.parse_input()
        return True

    def parse_input(self):
        if self.esc_timer:
            GLib.source_remove(self.esc_timer)
            self.esc_timer = None
        buf = self.inbuf
        while buf:
            if buf[0:1] == b"\x1b":
                if len(buf) == 1:
                    # Lone ESC: wait briefly in case an escape sequence follows.
                    self.esc_timer = GLib.timeout_add(80, self.lone_esc)
                    break
                m = re.match(rb"\x1b[\[O]([0-9;]*)([A-Za-z~])", buf)
                if m:
                    self.key({b"A": "up", b"B": "down", b"C": "right", b"D": "left",
                              b"~": "del" if m.group(1) == b"3" else ""}.get(m.group(2), ""))
                    buf = buf[m.end():]
                    continue
                if re.match(rb"\x1b[\[O][0-9;]*$", buf):
                    break  # incomplete sequence, wait for more
                self.key("esc")
                buf = buf[1:]
                continue
            ch = buf[0:1]
            buf = buf[1:]
            self.key({b"\r": "enter", b"\n": "enter", b" ": "enter", b"\x7f": "del",
                      b"\x08": "del", b"\x03": "quit"}.get(ch, ch.decode("latin-1").lower()))
        self.inbuf = buf

    def lone_esc(self):
        self.esc_timer = None
        self.inbuf = b""
        self.key("esc")
        return False

    def key(self, k):
        if not k:
            return
        if self.prompts:
            if k in ("y", "enter", "6"):
                self.answer(True)
            elif k in ("n", "esc", "8", "del"):
                self.answer(False)
            return
        if k in ("up", "f", "4", "k"):
            self.move(-1)
        elif k in ("down", "x", "5", "j"):
            self.move(1)
        elif k in ("enter", "6", "p"):
            self.toggle_play()
        elif k in ("7", "v", "d"):
            vis = bool(self.adapter_props.get("Discoverable"))
            if self.adapter_path:
                self.set_adapter("Discoverable", not vis)
                self.flash("Visible to phones" if not vis else "Hidden (paired phones still work)", 4)
        elif k == "del":
            self.delete_selected()
        elif k == "r":
            self.refresh_files()
            self.flash("Refreshed", 2)
        elif k in ("8", "q", "esc", "quit"):
            self.quit()
        self.dirty = True

    def move(self, d):
        if self.files:
            self.sel = max(0, min(len(self.files) - 1, self.sel + d))

    # ---------- drawing ----------
    def tick(self):
        if self.player and self.player.poll() is not None:
            self.player = None
            self.playing = None
            self.dirty = True
        if self.message and time.time() > self.message_until:
            self.message = ""
            self.dirty = True
        if self.transfers:
            self.dirty = True
        now = int(time.time())
        if now % 3 == 0 and getattr(self, "_last_scan", None) != now:
            self._last_scan = now
            before = list(self.files)
            self.refresh_files()
            self.dirty = self.dirty or before != self.files
        if self.dirty:
            self.draw()
        return True

    def fit(self, text, width):
        text = str(text)
        return text if len(text) <= width else text[:max(0, width - 1)] + "~"

    def draw(self):
        self.dirty = False
        W, H = self.cols, self.rows
        lines = []  # list of (text, sgr)

        alias = str(self.adapter_props.get("Alias", "") or "")
        vis = bool(self.adapter_props.get("Discoverable"))
        head = " %s  %s" % (APP_NAME, ("[visible] " + alias) if vis else "[hidden]")
        lines.append((head, "7;1"))

        # Line 2-3: status or active transfer.
        active = [t for t in self.transfers.values() if t["status"] in ("queued", "active")]
        if active:
            t = active[0]
            pct = int(100 * t["transferred"] / t["size"]) if t["size"] else 0
            bar_w = max(5, W - 17)
            fill = bar_w * pct // 100
            lines.append(("Receiving " + t["name"], "1;36"))
            el = max(1e-3, time.time() - t["start"])
            speed = human_size(t["transferred"] / el) + "/s"
            lines.append(("[" + "#" * fill + "." * (bar_w - fill) + "] %3d%% %s" % (pct, speed), "36"))
        elif self.message:
            lines.append((self.message, "1;33"))
            lines.append(("", ""))
        elif self.obex_ok:
            lines.append(("Phone: Share > Bluetooth > " + (alias or "this device"), "32"))
            lines.append(("Saving to " + MUSIC_DIR.replace(os.path.expanduser("~"), "~"), "2"))
        else:
            lines.append((self.status, "33"))
            lines.append(("", ""))

        body_h = H - len(lines) - 1
        body = []
        if self.prompts:
            p = self.prompts[0]
            body.append((" " + p.title, "7;33"))
            for l in p.lines:
                body.append(("  " + l, "1"))
            body = body[:body_h - 1]
            while len(body) < body_h - 1:
                body.append(("", ""))
            body.append(("  Y / Enter = yes     N / Esc = no", "1;32"))
        elif not self.files:
            body.append(("", ""))
            body.append(("  No music yet.", "2"))
            body.append(("  Send a song from your phone.", "2"))
        else:
            if self.sel < self.top:
                self.top = self.sel
            if self.sel >= self.top + body_h:
                self.top = self.sel - body_h + 1
            for i in range(self.top, min(len(self.files), self.top + body_h)):
                name, size = self.files[i]
                mark = "*" if name == self.playing else (" " if os.path.splitext(name)[1].lower() in AUDIO_EXT else "?")
                sz = human_size(size)
                text = mark + self.fit(name, W - len(sz) - 3).ljust(W - len(sz) - 3) + " " + sz
                body.append((text, "7" if i == self.sel else ""))
        while len(body) < body_h:
            body.append(("", ""))
        lines.extend(body[:body_h])

        # Bottom bar aligned with keys 4..8.
        play_label = "Stop" if self.playing else "Play"
        labels = ["4 Up", "5 Dn", "6 " + play_label, "7 Vis", "8 Quit"]
        if self.prompts:
            labels = ["", "", "6 Yes", "", "8 No"]
        bw = W - 1  # last row: never write the final cell
        bar = [" "] * bw
        for col, lab in zip(KEY_COLS, labels):
            start = max(0, min(bw - len(lab), col - len(lab) // 2))
            for j, c in enumerate(lab):
                if start + j < bw:
                    bar[start + j] = c
        lines.append(("".join(bar), "7"))

        buf = ["\033[H"]
        for row, (text, sgr) in enumerate(lines[:H]):
            width = W - 1 if row == H - 1 else W  # avoid scrolling on the last cell
            txt = self.fit(text, width).ljust(width)
            buf.append("\033[%d;1H" % (row + 1))
            buf.append(("\033[%sm" % sgr if sgr else "") + txt + "\033[0m")
        self.out("".join(buf))

    # ---------- shutdown ----------
    def quit(self, *_):
        if not self.quitting:
            self.quitting = True
            self.loop.quit()
        return False

    def cleanup(self):
        self.stop_player()
        for p in list(self.prompts):
            try:
                p.on_no()
            except Exception:  # noqa: BLE001
                pass
        self.prompts = []
        try:
            if self.obex_ok:
                dbus.Interface(self.sessbus.get_object(OBEX, "/org/bluez/obex"),
                               "org.bluez.obex.AgentManager1").UnregisterAgent(OBEX_AGENT_PATH)
        except Exception:  # noqa: BLE001
            pass
        try:
            dbus.Interface(self.sysbus.get_object(BLUEZ, "/org/bluez"),
                           "org.bluez.AgentManager1").UnregisterAgent(AGENT_PATH)
        except Exception:  # noqa: BLE001
            pass
        if self.adapter_path:
            for key in ("Discoverable", "DiscoverableTimeout", "Pairable"):
                val = self.restore.get(key)
                if val is not None:
                    try:
                        self.adapter.Set("org.bluez.Adapter1", key, val)
                    except Exception:  # noqa: BLE001
                        pass
        for p in self.children:
            try:
                p.terminate()
                p.wait(timeout=2)
            except Exception:  # noqa: BLE001
                pass


def short_err(e):
    if isinstance(e, dbus.DBusException):
        msg = e.get_dbus_message() or e.get_dbus_name() or str(e)
    else:
        msg = str(e)
    return msg.splitlines()[0][:80] if msg else "error"


if __name__ == "__main__":
    App().run()
