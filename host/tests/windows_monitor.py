"""Turns the real Virtual Display Driver's monitor off and on, as the host does when a tablet leaves and
connects. Needs Windows with the driver installed; CI runs it after the setup. It changes the display
layout, so don't run it on a desktop in use.
"""
import argparse
import os
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..")]  # (the installed copy's Python doesn't look here by itself)
import smoke_stream

import splitframe_host as h


def show(title):
    print(f"-- {title}")
    for name, adapter, attached, primary in h.display_adapters():
        print(f"   {name} [{adapter}] attached={attached} primary={primary} place={h.display_place(name)}")
    print(f"   can be captured: {[(o[0], o[1], o[2]) for o in h.dxgi_outputs()]}", flush=True)


def on():
    """The driver's monitors that can be captured."""
    attached = [a[0] for a in h.display_adapters() if a[2] and h.TabletMonitor.ADAPTER.search(a[1])]
    return [o for o in h.dxgi_outputs() if o[1] in attached]


def wait_until(wanted, seconds, problem):
    began = time.monotonic()
    while bool(on()) != wanted:
        assert time.monotonic() - began < seconds, problem
        time.sleep(0.2)
    return time.monotonic() - began


def check_layout():
    monitor = h.TabletMonitor(os.path.join(tempfile.mkdtemp(prefix="splitframe-"), "monitor.json"))
    monitor.LINGER = 1.0

    show("at the start")
    assert monitor._ours(), "the driver isn't installed"
    if not on():
        monitor.acquire("setup")
        monitor.release("setup")
    assert on(), "the monitor isn't there"
    for turn in range(3):
        before = on()[0][2]
        monitor.turn_off() if turn == 0 else monitor.release("tablet")
        time.sleep(0 if turn == 0 else 3)
        show("turned off")
        assert not on(), "the monitor is still on the desktop"
        began = time.monotonic()
        monitor.acquire("tablet")
        show(f"turned on in {time.monotonic() - began:.1f} s")
        assert on(), "the monitor didn't come back"
        assert on()[0][2] == before, f"it came back at {on()[0][2]}, not {before}"
        assert "virtual display" in h.pick_output()[1]
    monitor.release("tablet")
    monitor.acquire("tablet again")  # a quick reconnect
    time.sleep(2)
    assert on(), "a quick reconnect turned it off"


def check_host(args):
    """The real host with a tablet that connects, leaves, and is there when the host is killed."""
    port = smoke_stream.PORT = 8796
    env = dict(os.environ, LOCALAPPDATA=tempfile.mkdtemp(prefix="splitframe-data-"))
    secret = None

    def start():
        host = subprocess.Popen([args.python, args.host_script, "--port", str(port), "--no-adb", "--no-discovery", "-v",
                                 "--encoder", "libx264"],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
        threading.Thread(target=lambda: [print("   host:", line.rstrip(), flush=True) for line in host.stdout],
                         daemon=True).start()
        smoke_stream.wait_for_port(port, 60)
        return host

    host = start()
    try:
        wait_until(False, 10, "the host left the monitor on without a tablet")
        for width, height in ((1920, 1200), (1200, 1920)):
            sock, reply, _ = smoke_stream.connect(secret, None, width=width, height=height, fps=30, audio=False)
            secret = reply.get("secret", secret)
            wait_until(True, 15, "the monitor didn't come on for the tablet")
            sock.settimeout(30)
            while True:  # until the first picture
                ptype, _flags, size = smoke_stream.struct.unpack(">BBI", smoke_stream.recv_exact(sock, 6))
                smoke_stream.recv_exact(sock, size)
                if ptype == 2:
                    break
            show(f"streaming to a {width}x{height} tablet")
            left, top, right, bottom = on()[0][2]
            assert (right - left, bottom - top) == (width, height), "wrong size"
            sock.close()
            print(f"   off {wait_until(False, 20, 'the monitor stayed after the tablet left'):.1f} s after it left")
        sock, _reply, _ = smoke_stream.connect(secret, None, width=1920, height=1200, fps=30, audio=False)
        wait_until(True, 15, "the monitor didn't come on again")
        host.kill()
        host.wait()
        host = start()
        wait_until(False, 10, "a host started after a crash left the monitor on")
    finally:
        host.kill()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default=sys.executable, help="Python to run the host with")
    ap.add_argument("--host-script", default=smoke_stream.HOST_SCRIPT)
    args = ap.parse_args()
    check_layout()
    check_host(args)
    print("OK")


if __name__ == "__main__":
    main()
