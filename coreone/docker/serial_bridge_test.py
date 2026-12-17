#!/usr/bin/env python3
# Test serial_bridge.py: a server whose serial port is away, and clients
# that leave it meanwhile; and the copying itself, with an end that takes
# nothing
#
#   serial_bridge_test.py
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import contextlib, hashlib, io, os, select, socket, struct, subprocess, sys, tempfile
import threading, time, tty

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import serial_bridge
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


# Two ends (a and b) with pump() between them, as it has them: non-blocking
class Pumped:
    def __init__(self, small_b=False):
        self.a, self.a_inner = socket.socketpair()
        self.b, self.b_inner = socket.socketpair()
        if small_b:
            # (an end that holds little, so that a known amount is more
            # than it takes and less than pump() keeps for it)
            self.b_inner.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            self.b.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        for sock in (self.a_inner, self.b_inner):
            sock.setblocking(False)
        self.result, self.error = [], None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
    def _run(self):
        try:
            failed = serial_bridge.pump(self.a_inner.fileno(),
                                        self.b_inner.fileno())
            self.result.append("a" if failed == self.a_inner.fileno()
                               else "b")
        except BaseException as e:
            self.error = e
    def fill(self, sock):
        # Send until nothing more is taken for a while; what was sent
        sock.setblocking(False)
        sent, digest, idle_since = 0, hashlib.sha256(), time.monotonic()
        while time.monotonic() - idle_since < 0.5:
            block = os.urandom(4096)
            try:
                done = sock.send(block)
            except BlockingIOError:
                time.sleep(0.01)
                continue
            sent += done
            digest.update(block[:done])
            idle_since = time.monotonic()
            check(sent < 64 << 20, "pump() takes without bound what its"
                  " other end does not take")
        sock.setblocking(True)
        return sent, digest.hexdigest()
    # Which end pump() ended for (None: it runs)
    def ended(self, timeout):
        self.thread.join(timeout)
        check(self.error is None, "pump() failed: %r" % (self.error,))
        return self.result[0] if self.result else None
    # The ends that pump() does not have first: that ends it, and only then
    # its own may go
    def close(self):
        for sock in (self.a, self.b):
            sock.close()
        check(self.ended(5.) is not None and not self.thread.is_alive(),
              "pump() goes on after both ends have closed")
        for sock in (self.a_inner, self.b_inner):
            sock.close()


def recv_exactly(sock, count, timeout=5.):
    sock.settimeout(timeout)
    data = b""
    try:
        while len(data) < count:
            more = sock.recv(min(65536, count - len(data)))
            if not more:
                break
            data += more
    except socket.timeout:
        pass
    return data


def test_pump():
    # An end that takes nothing: the other direction goes on, and nothing
    # of what waits is lost or reordered
    p = Pumped()
    sent, digest = p.fill(p.a)
    p.b.sendall(b"the other way")
    check(recv_exactly(p.a, 13, 2.) == b"the other way",
          "nothing passes one way while the other way is full")
    for i in range(50):
        p.b.sendall(b"%04d" % (i,))
        check(recv_exactly(p.a, 4, 2.) == b"%04d" % (i,),
              "the other way stopped after %d messages" % (i,))
    got = recv_exactly(p.b, sent)
    check(len(got) == sent and hashlib.sha256(got).hexdigest() == digest,
          "of %d bytes that waited %d came out, or they changed"
          % (sent, len(got)))
    check(p.ended(0.2) is None, "pump() ended without a reason")
    # ... and afterwards both ways still work
    p.a.sendall(b"again")
    check(recv_exactly(p.b, 5, 2.) == b"again", "after the jam")
    p.a.close()
    check(p.ended(2.) == "a", "an end that closes: %s" % (p.result,))
    p.close()
    # An end sends its last bytes while the other takes nothing, and
    # closes: they arrive before the copying ends
    p = Pumped(small_b=True)
    block = os.urandom(48000)
    p.a.sendall(block + b"the last words")
    p.a.shutdown(socket.SHUT_WR)
    check(p.ended(0.5) is None, "ended with bytes still to pass on")
    got = recv_exactly(p.b, 48014)
    check(got == block + b"the last words",
          "of 48014 bytes before an end closed, %d came out" % (len(got),))
    check(p.ended(2.) == "a", "the end that closed: %s" % (p.result,))
    p.close()
    # The end that takes nothing goes away: noticed, although nothing
    # can be read from it and nothing more is read for it
    p = Pumped()
    p.fill(p.a)
    p.b.close()
    check(p.ended(2.) == "b", "the full end closed: %s" % (p.result,))
    p.close()
    # ... or just never takes anything again: it is given up
    stall_time = serial_bridge.STALL_TIME
    serial_bridge.STALL_TIME = 1.
    try:
        p = Pumped()
        p.b.sendall(b"still passes")
        check(recv_exactly(p.a, 12, 2.) == b"still passes", "before a jam")
        start = time.monotonic()
        p.fill(p.a)
        p.b.sendall(b"still passes")
        check(recv_exactly(p.a, 12, 2.) == b"still passes", "during a jam")
        check(p.ended(3.) == "b", "an end that takes nothing for good: %s"
              % (p.result,))
        check(time.monotonic() - start >= 1., "given up too early")
        p.close()
        # ... also when the other end has closed meanwhile (which of
        # the two is named depends on what was read before)
        p = Pumped()
        p.fill(p.a)
        p.a.close()
        check(p.ended(3.) is not None, "an end closed, the other takes"
              " nothing, and the copying goes on")
        p.close()
        # An end that is slow but takes what it gets is not given up
        p = Pumped()
        sent, digest = p.fill(p.a)
        got = b""
        while len(got) < sent:
            more = recv_exactly(p.b, min(8192, sent - len(got)))
            check(more, "a slow end got %d of %d bytes and then nothing"
                  % (len(got), sent))
            got += more
            time.sleep(0.02 if len(got) < 200000 else 0.)
        check(hashlib.sha256(got).hexdigest() == digest, "a slow end")
        check(p.ended(1.5) is None, "a slow end was given up")
        p.close()
    finally:
        serial_bridge.STALL_TIME = stall_time
    print("ok   serial bridge: an end that takes nothing")


# An error of pump() is one of the test, and not only a word of a thread
def test_error():
    real_pump = serial_bridge.pump
    def broken_pump(fd_a, fd_b):
        raise OSError("made up")
    serial_bridge.pump = broken_pump
    try:
        p = Pumped()
        for ask in (lambda: p.ended(2.), p.close):
            try:
                # (its "FAIL" is none of this test)
                with contextlib.redirect_stdout(io.StringIO()):
                    ask()
            except SystemExit as e:
                check(e.code == 1, "the exit status is %s" % (e.code,))
            else:
                check(False, "an error of pump() went unnoticed")
    finally:
        serial_bridge.pump = real_pump
    print("ok   serial bridge: an error of the copying is noticed")


def main():
    test_error()
    test_pump()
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
