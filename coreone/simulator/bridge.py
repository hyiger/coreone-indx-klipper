#!/usr/bin/env python3
"""Connect a host serial client or a local Docker Desktop Moonraker client."""
import fcntl
import os
from pathlib import Path
import pty
import select
import socket
import socketserver
import subprocess
import sys
import tty


def relay(port, source, sink):
    while True:
        readable, _, _ = select.select([port, source], [], [])
        for fd in readable:
            data = os.read(fd, 16384)
            if not data:
                return
            dest = port if fd == source else sink
            while data:
                data = data[os.write(dest, data):]


def inside():
    path = (Path.home() / "coreone-sim-data/comms/gcode").resolve(strict=True)
    if path.parent != Path("/dev/pts"):
        raise SystemExit("Expected a virtual G-code port")
    with open(path, "r+b", buffering=0) as port:
        tty.setraw(port)
        relay(port.fileno(), 0, 1)


def forward(engine):
    # Docker Desktop can isolate the VM's loopback from the Mac. Use one
    # Docker stream per HTTP or WebSocket connection, with no published port.
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            subprocess.run([*engine, "exec", "-i", "coreone-sim", "python3",
                            "coreone/simulator/bridge.py", "--moonraker"],
                           stdin=self.request, stdout=self.request)

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True

    with Server(("127.0.0.1", 17125), Handler) as server:
        print("Moonraker on http://127.0.0.1:17125 (Ctrl-C to stop)", flush=True)
        server.serve_forever()


def outside(engine):
    folder = Path.home() / ".local/share/coreone-sim"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    link = folder / "gcode"
    with (folder / "serial.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        master, slave = pty.openpty()
        tty.setraw(slave)
        device = os.ttyname(slave)
        os.chmod(device, 0o600)
        if link.is_symlink():
            link.unlink()
        link.symlink_to(device)
        try:
            child = subprocess.Popen([*engine, "exec", "-i", "coreone-sim", "python3",
                                      "coreone/simulator/bridge.py", "--inside"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            print("Virtual G-code console at %s (Ctrl-C to stop)" % link, flush=True)
            try:
                relay(master, child.stdout.fileno(), child.stdin.fileno())
            finally:
                child.stdin.close()
                child.wait(timeout=5)
        finally:
            link.unlink(missing_ok=True)
            os.close(slave)
            os.close(master)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--inside"]:
            inside()
        elif sys.argv[1:] == ["--moonraker"]:
            with socket.create_connection(("127.0.0.1", 17125)) as sock:
                relay(sock.fileno(), 0, 1)
        elif sys.argv[1:2] == ["--forward"]:
            forward(sys.argv[2:])
        else:
            outside(sys.argv[1:])
    except KeyboardInterrupt:
        pass
    except (BrokenPipeError, ConnectionResetError):
        pass
    except BlockingIOError:
        raise SystemExit("Serial bridge already running")
    except OSError as error:
        raise SystemExit(str(error))
