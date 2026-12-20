#!/usr/bin/env python3
"""Run btmusic.py against mock_bluez.py inside a 45x10 pty and print screen snapshots.

Needs: dbus-daemon, python3-dbus, python3-gi, pyte (pip). Usage: python3 tests/run_mock_test.py
"""
import fcntl
import os
import pty
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import time

import pyte

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "src", "btmusic.py")
COLS, ROWS = 45, 10


def start_bus(tmp, name):
    p = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address=1",
                          "--nopidfile"], stdout=subprocess.PIPE)
    return p, p.stdout.readline().decode().strip()


def main():
    tmp = tempfile.mkdtemp()
    home = os.path.join(tmp, "home")
    os.makedirs(home)
    sysbus, sys_addr = start_bus(tmp, "system")
    sessbus, sess_addr = start_bus(tmp, "session")
    env = dict(os.environ, HOME=home, DBUS_SYSTEM_BUS_ADDRESS=sys_addr,
               DBUS_SESSION_BUS_ADDRESS=sess_addr, MOCK_OBEX_ROOT=os.path.join(home, ".cache/obexd"),
               TERM="st-256color")
    mock = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_bluez.py")], env=env)
    time.sleep(0.8)

    screen = pyte.Screen(COLS, ROWS)
    stream = pyte.ByteStream(screen)
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe(sys.executable, [sys.executable, APP], env)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))

    def pump(seconds):
        end = time.time() + seconds
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], 0.05)
            if r:
                try:
                    stream.feed(os.read(fd, 65536))
                except OSError:
                    return

    def snap(label):
        print("---- %s " % label + "-" * (COLS - 6 - len(label)))
        for line in screen.display:
            print("|" + line + "|")

    def send(keys):
        os.write(fd, keys)

    pump(2.0); snap("pairing prompt")
    send(b"y"); pump(1.6); snap("receiving")
    pump(2.4); snap("saved")
    pump(1.5); snap("unknown device prompt")
    send(b"n"); pump(0.8); snap("rejected")
    send(b"7"); pump(0.6); snap("hidden")
    send(b"\x7f"); pump(0.5); snap("delete prompt")
    send(b"n"); pump(0.3)
    send(b"8"); pump(1.0)
    snap("after quit")
    try:
        _, status = os.waitpid(pid, 0)
        print("app exit status:", status)
    except ChildProcessError:
        pass
    music = os.path.join(home, "Music", "Bluetooth")
    print("Music dir:", os.listdir(music))
    for p in (mock, sysbus, sessbus):
        p.terminate()
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
