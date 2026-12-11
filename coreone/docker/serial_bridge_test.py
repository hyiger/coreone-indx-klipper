#!/usr/bin/env python3
# Test serial_bridge.py: a server whose serial port is away, and clients
# that leave it meanwhile
#
#   serial_bridge_test.py
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, select, socket, struct, subprocess, sys, tempfile, time, tty

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
BRIDGE = os.path.join(TEST_DIR, "serial_bridge.py")
# Longer than the server waits between two looks at its port
SETTLE_TIME = 1.2


def check(ok, what):
    if not ok:
        print("FAIL %s" % (what,))
        sys.exit(1)


def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def connect(port):
    end = time.monotonic() + 5.
    while 1:
        try:
            return socket.create_connection(("127.0.0.1", port), timeout=5.)
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.05)


def read_fd(fd, count):
    data = b""
    while len(data) < count and select.select([fd], [], [], 5.)[0]:
        data += os.read(fd, count - len(data))
    return data


def main():
    workdir = tempfile.mkdtemp(prefix="serial_bridge_test_")
    device = os.path.join(workdir, "port")
    log_path = os.path.join(workdir, "serve.log")
    port = free_port()
    with open(log_path, "wb") as log:
        server = subprocess.Popen(
            [sys.executable, BRIDGE, "serve", device,
             "--listen", "127.0.0.1:%d" % (port,)], stderr=log)
    try:
        # A client that closes its connection while the port is away ...
        sock = connect(port)
        time.sleep(SETTLE_TIME)
        sock.close()
        time.sleep(SETTLE_TIME)
        check(server.poll() is None, "the server ended when a client left")
        # ... and one that resets it
        sock = connect(port)
        time.sleep(SETTLE_TIME)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                        struct.pack("ii", 1, 0))
        sock.close()
        time.sleep(SETTLE_TIME)
        check(server.poll() is None, "the server ended when a client reset"
              " its connection")
        # ... and one that had sent something before it left: that was
        # for a board that is not there, and hides nothing
        sock = connect(port)
        sock.sendall(b"for a board that is gone")
        time.sleep(SETTLE_TIME)
        sock.close()
        time.sleep(SETTLE_TIME)
        check(server.poll() is None, "the server ended when a client that"
              " had sent something left")
        # The port comes back: the next client gets it
        master, slave = os.openpty()
        tty.setraw(slave)
        os.symlink(os.ttyname(slave), device)
        sock = connect(port)
        sock.sendall(b"to the board")
        check(read_fd(master, 12) == b"to the board",
              "nothing reached the port")
        os.write(master, b"from the board")
        sock.settimeout(5.)
        data = b""
        while len(data) < 14:
            more = sock.recv(14 - len(data))
            check(more, "the server closed the connection")
            data += more
        check(data == b"from the board", "nothing came from the port")
        sock.close()
    finally:
        server.terminate()
        server.wait()
    with open(log_path) as f:
        check("Traceback" not in f.read(), "the server reported an error"
              " (%s)" % (log_path,))
    for path in (log_path, device):
        os.remove(path)
    os.rmdir(workdir)
    print("ok   serial bridge")


if __name__ == "__main__":
    main()
