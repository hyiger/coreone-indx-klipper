#!/usr/bin/env python3
"""Check the one address of a simulator started with --web, from outside its
container: the start page, Dockside, Moonraker, and a file sent the way a
slicer sends it.  The last step starts the demo print (--no-print skips it).

    python3 web_test.py [--no-print] [localhost:17125]
"""
import argparse
import base64
import http.client
import json
import os
from pathlib import Path
import socket
import time
import uuid

DEMO = Path(__file__).resolve().parents[1] / "test/indx/print_two_tools.gcode"


def check(condition, message):
    if not condition:
        raise SystemExit("FAILED: " + message)


def ask(address, path, host=None, method="GET", body=None, kind=None):
    conn = http.client.HTTPConnection(address, timeout=20)
    try:
        conn.putrequest(method, path, skip_host=host is not None)
        if host is not None:
            conn.putheader("Host", host)
        if body is not None:
            conn.putheader("Content-Type", kind)
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        reply = conn.getresponse()
        return reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read()
    finally:
        conn.close()


def result(address, path):
    status, _, body = ask(address, path)
    check(status == 200, "%s answered %d: %s" % (path, status, body[:200]))
    return json.loads(body)["result"]


def wait_ready(address):
    last = "no answer"
    for _ in range(90):
        try:
            status, _, body = ask(address, "/printer/info")
            if status == 200:
                info = json.loads(body)["result"]
                if info["state"] == "ready":
                    return info
                last = info["state"]
            else:
                # (401 here would mean that Moonraker does not trust the caller)
                last = "HTTP %d" % status
        except (OSError, ValueError, KeyError) as error:
            last = str(error)
        time.sleep(1)
    raise SystemExit("FAILED: the simulated printer isn't ready (%s)" % last)


def websocket(address):
    host, _, port = address.rpartition(":")
    with socket.create_connection((host, int(port)), timeout=10) as sock:
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall(("GET /websocket HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
                      "Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                      "Sec-WebSocket-Key: %s\r\nOrigin: http://%s\r\n\r\n"
                      % (address, key, address)).encode())
        return sock.recv(64).split(b"\r\n")[0].decode()


def upload(address, name, data, start):
    boundary = uuid.uuid4().hex
    fields = [("root", "gcodes")] + ([("print", "true")] if start else [])
    body = b"".join(b'--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n'
                    % (boundary.encode(), key.encode(), value.encode())
                    for key, value in fields)
    body += (b'--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\n'
             b"Content-Type: application/octet-stream\r\n\r\n"
             % (boundary.encode(), name.encode())) + data + b"\r\n--%s--\r\n" % boundary.encode()
    status, _, reply = ask(address, "/server/files/upload", method="POST", body=body,
                           kind="multipart/form-data; boundary=" + boundary)
    check(status in (200, 201), "the upload answered %d: %s" % (status, reply[:200]))
    return json.loads(reply)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-print", action="store_true")
    parser.add_argument("address", nargs="?", default="localhost:17125")
    args = parser.parse_args()
    address = args.address

    # (a container that was just started needs a moment)
    for attempt in range(60):
        try:
            status, _, body = ask(address, "/")
            break
        except OSError as error:
            check(attempt < 59, "no answer at %s (%s)" % (address, error))
            time.sleep(1)
    check(status == 200 and b"Core One INDX simulator" in body, "no start page at /")
    print("start page: ok")

    # A redirect names no port: the container does not know the published one.
    for path, goal in (("/dockside", "/dockside/"),
                       ("/dockside/", "/dockside/app/?printer=%s&control=1" % address),
                       ("/dockside/look", "/dockside/app/?printer=%s" % address)):
        status, headers, _ = ask(address, path)
        check(status == 302 and headers.get("location") == goal,
              "%s leads to %s (%d)" % (path, headers.get("location"), status))
    status, headers, body = ask(address, "/dockside/app/")
    check(status == 200 and b"Dockside" in body, "no Dockside at /dockside/app/")
    status, headers, _ = ask(address, "/dockside/app/app.js")
    check(status == 200 and "javascript" in headers.get("content-type", ""),
          "Dockside's script is served as %s (%d)" % (headers.get("content-type"), status))
    status, _, body = ask(address, "/dockside/version")
    version = body.decode().strip()
    check(status == 200 and len(version) == 40 and set(version) <= set("0123456789abcdef"),
          "no version of Dockside (%d)" % status)
    print("Dockside %s: ok" % version[:7])

    # PrusaSlicer's file names the address that it was fetched at
    status, headers, body = ask(address, "/coreone-indx-simulator.ini")
    text = body.decode()
    check(status == 200 and "attachment" in headers.get("content-disposition", ""),
          "PrusaSlicer's file is not offered as a download (%d)" % status)
    check("\nprint_host = %s\n" % address in text and "@HOST@" not in text,
          "PrusaSlicer's file does not name %s" % address)
    check("\n[printer:" in text and "\nhost_type = moonraker\n" in text
          and "\ngcode_flavor = klipper\n" in text, "PrusaSlicer's file is not whole")
    print("PrusaSlicer's file: ok")

    info = wait_ready(address)
    check(info["config_file"].endswith("/coreone-sim-data/config/printer.cfg"),
          "this is not the simulator: " + info["config_file"])
    print("Moonraker, trusted without a key: ok (%s)" % info["software_version"])

    line = websocket(address)
    check(" 101 " in line + " ", "the WebSocket answered: " + line)
    print("WebSocket: ok")

    # Only the computer's own names are served, so that the page of another
    # site cannot reach Moonraker under a name of its own.
    status, _, _ = ask(address, "/printer/info", host="printer.example:17125")
    check(status == 403, "a foreign name got %d, not 403" % status)
    for name in ("127.0.0.1:17125", "localhost"):
        status, _, _ = ask(address, "/printer/info", host=name)
        check(status == 200, "the name %s got %d" % (name, status))
    print("names: ok")

    files = [f["path"] for f in result(address, "/server/files/list?root=gcodes")]
    check(files, "no file to print in the list")
    print("files: ok (%s)" % ", ".join(sorted(files)[:3]))

    if args.no_print:
        return
    reply = upload(address, "sent-by-web-test.gcode", DEMO.read_bytes(), True)
    check(reply.get("print_started") is True, "the print was not started: %s" % reply)
    for _ in range(20):
        stats = result(address, "/printer/objects/query?print_stats")["status"]["print_stats"]
        if stats["state"] == "printing" and stats["filename"] == "sent-by-web-test.gcode":
            break
        time.sleep(.5)
    else:
        raise SystemExit("FAILED: the print isn't running: %s" % stats)
    print("upload as a slicer, print started: ok")


if __name__ == "__main__":
    main()
