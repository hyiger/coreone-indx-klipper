#!/usr/bin/env python3
# Carry a serial port over TCP, for a Klipper host in a container that
# cannot be given the USB port (Docker Desktop on macOS).  Runs where
# there are POSIX terminals: macOS and Linux, not a Python for Windows.
#
#   serial_bridge.py serve /dev/cu.usbmodemXXXX     where the board is
#   serial_bridge.py attach HOST:PORT /tmp/mcu      where klippy runs
#
# "serve" offers the port to one TCP client at a time; "attach" makes a
# pseudo terminal, links it at the given path and joins it to the
# server.  Both sides keep trying when the other end goes away, as it
# does on every FIRMWARE_RESTART (the board leaves the USB bus and
# comes back).  Python 3 only, no packages.
#
# Copyright (C) 2026  hyiger
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, errno, logging, os, select, socket, sys, time
try:
    import termios, tty
except ImportError:
    # (Windows: see main())
    termios = tty = None

DEFAULT_PORT = 5577
RETRY_TIME = 0.5
CHUNK = 4096
# How much may wait for an end that does not take it; its source is not
# read meanwhile
BUFFER = 65536
# An end that takes nothing of what waits for it for this long is lost
# (Klipper gives up on a board within seconds)
STALL_TIME = 30.


def split_address(text, default_host):
    host, sep, port = text.rpartition(":")
    if not sep:
        return default_host, int(text)
    return host or default_host, int(port)


def pump(fd_a, fd_b):
    # Copy both ways until either end fails or closes; says which did.
    # Each direction has its own buffer: an end that takes nothing holds
    # up its own source only, the other direction goes on, and an end
    # that fails meanwhile is still noticed.
    peer = {fd_a: fd_b, fd_b: fd_a}
    # What waits to be written to each end, and since when without any
    # of it being taken
    pending = {fd_a: b"", fd_b: b""}
    stuck_since = {fd_a: None, fd_b: None}
    # An end that has closed: what it had sent is still passed on
    closed = None
    while 1:
        if closed is not None:
            if not pending[peer[closed]]:
                return closed
            readers, writers = [], [peer[closed]]
        else:
            readers = [fd for fd in peer if len(pending[peer[fd]]) < BUFFER]
            writers = [fd for fd in peer if pending[fd]]
        now = time.monotonic()
        timeout = None
        for fd in writers:
            left = stuck_since[fd] + STALL_TIME - now
            if left <= 0.:
                return fd if closed is None else closed
            timeout = left if timeout is None else min(timeout, left)
        readable, writable = select.select(readers, writers, [], timeout)[:2]
        for fd in writable:
            try:
                done = os.write(fd, pending[fd])
            except BlockingIOError:
                continue
            except OSError:
                return fd if closed is None else closed
            if done:
                pending[fd] = pending[fd][done:]
                stuck_since[fd] = time.monotonic() if pending[fd] else None
        for fd in readable:
            try:
                data = os.read(fd, CHUNK)
            except BlockingIOError:
                continue
            except OSError:
                data = b""
            if not data:
                closed = fd
                break
            other = peer[fd]
            if not pending[other]:
                stuck_since[other] = time.monotonic()
            pending[other] += data


def open_serial(device):
    fd = os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        tty.setraw(fd)
        termios.tcflush(fd, termios.TCIOFLUSH)
    except Exception:
        os.close(fd)
        raise
    return fd


def tune(sock):
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    sock.setblocking(False)


def client_gone(client):
    # A client that closed or reset its connection while the port was
    # away.  What it sent meanwhile is read and dropped: it was for a
    # board that is not there, and left unread it would hide that the
    # client has closed.
    try:
        while select.select([client], [], [], 0.)[0]:
            if not client.recv(CHUNK):
                return True
    except BlockingIOError:
        return False
    except OSError:
        return True
    return False


def serve(device, listen):
    host, port = split_address(listen, "127.0.0.1")
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((host, port))
    server.listen(1)
    logging.info("offering %s on %s:%d", device, host, port)
    waiting = False
    while 1:
        client, peer = server.accept()
        logging.info("client %s:%d", peer[0], peer[1])
        try:
            tune(client)
        except OSError:
            # (some systems refuse the options of a connection that was
            # reset already)
            client.close()
            continue
        while 1:
            try:
                fd = open_serial(device)
            except OSError as e:
                if not waiting:
                    logging.info("waiting for %s (%s)", device, e.strerror)
                    waiting = True
                # A client that left while the port is away is not
                # waited for (and what one sends meanwhile is dropped)
                if client_gone(client):
                    break
                time.sleep(RETRY_TIME)
                continue
            waiting = False
            logging.info("%s open", device)
            failed = pump(fd, client.fileno())
            os.close(fd)
            # Either way the client starts over: what it sent meanwhile
            # was for a board that is gone
            logging.info("%s", "serial port lost" if failed == fd
                         else "client left")
            break
        client.close()


def attach(address, link):
    host, port = split_address(address, "127.0.0.1")
    master, slave = os.openpty()
    tty.setraw(slave)
    os.set_blocking(master, False)
    # The other side of the terminal stays open here, so that it is not
    # reported as hung up whenever klippy closes it
    try:
        os.unlink(link)
    except OSError as e:
        if e.errno != errno.ENOENT:
            raise
    os.symlink(os.ttyname(slave), link)
    logging.info("%s is %s", link, os.ttyname(slave))
    waiting = False
    while 1:
        try:
            sock = socket.create_connection((host, port), timeout=5.)
        except OSError as e:
            if not waiting:
                logging.info("waiting for %s:%d (%s)", host, port, e)
                waiting = True
            time.sleep(RETRY_TIME)
            continue
        waiting = False
        try:
            tune(sock)
        except OSError:
            sock.close()
            time.sleep(RETRY_TIME)
            continue
        # What was written while nobody listened is not for this session
        termios.tcflush(master, termios.TCIOFLUSH)
        logging.info("joined to %s:%d", host, port)
        pump(master, sock.fileno())
        sock.close()
        logging.info("connection lost")
        time.sleep(RETRY_TIME)


def main():
    parser = argparse.ArgumentParser(
        description="Carry a serial port over TCP for a Klipper host")
    sub = parser.add_subparsers(dest="mode", required=True)
    p_serve = sub.add_parser("serve", help="offer a serial port over TCP")
    p_serve.add_argument("device", help="the serial port of the board")
    p_serve.add_argument("--listen", default="127.0.0.1:%d" % DEFAULT_PORT,
                         metavar="[HOST:]PORT",
                         help="where to listen (default %(default)s; only"
                         " this computer can reach that)")
    p_attach = sub.add_parser("attach", help="join a served port to a"
                              " pseudo terminal")
    p_attach.add_argument("address", metavar="HOST:PORT")
    p_attach.add_argument("link", help="path the terminal is linked at,"
                          " the 'serial' of [mcu]")
    args = parser.parse_args()
    if termios is None:
        parser.error("this needs a system with POSIX terminals (macOS,"
                     " Linux); it does not run under a Python for Windows")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s serial_bridge: %(message)s")
    try:
        if args.mode == "serve":
            serve(args.device, args.listen)
        else:
            attach(args.address, args.link)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
