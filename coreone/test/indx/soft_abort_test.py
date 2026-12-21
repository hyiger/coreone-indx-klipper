#!/usr/bin/env python3
# coreone/soft-abort.sh against a socket that answers as klippy does
# (one JSON object per message, ended by 0x03): --info tells whether
# there is a soft_cancel/abort endpoint, and never sends an abort
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json, os, shutil, socket, subprocess, sys, tempfile, threading

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.normpath(os.path.join(TEST_DIR, "..", "..",
                                       "soft-abort.sh"))
ENDPOINT = "soft_cancel/abort"

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# A klippy with these endpoints: it notes the method of every request
class FakeKlippy:
    def __init__(self, path, endpoints):
        self.endpoints = endpoints
        self.methods = []
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(1)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
    def _serve(self):
        while 1:
            try:
                conn, addr = self.sock.accept()
            except OSError:
                return
            with conn:
                buf = b""
                while b"\x03" not in buf:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                if b"\x03" not in buf:
                    continue
                msg = json.loads(buf.split(b"\x03")[0])
                method = msg["method"]
                self.methods.append(method)
                if method == "list_endpoints":
                    reply = {"result": {"endpoints": self.endpoints}}
                elif method in self.endpoints:
                    reply = {"result": {}}
                else:
                    reply = {"error": {"error": "WebRequestError",
                                       "message": "No registered callback"
                                       " for path '%s'" % (method,)}}
                reply["id"] = msg["id"]
                conn.sendall(json.dumps(reply).encode() + b"\x03")
    def close(self):
        self.sock.close()

def run(path, *args):
    env = dict(os.environ, KLIPPY_UDS=path)
    p = subprocess.run(["bash", SCRIPT] + list(args), env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, timeout=30)
    return p.returncode, p.stdout + p.stderr

def main():
    # (a short path: the one of a socket has at most 104 bytes)
    tmp = tempfile.mkdtemp(prefix="sa")
    try:
        path = os.path.join(tmp, "klippy.sock")
        base = ["info", "list_endpoints", "gcode/script", "emergency_stop"]
        # With [soft_cancel]
        klippy = FakeKlippy(path, base + [ENDPOINT])
        code, out = run(path, "--info")
        check(code == 0 and ENDPOINT in out, "--info with the endpoint:"
              " %d %s" % (code, out))
        check(klippy.methods == ["list_endpoints"],
              "--info sent %s" % (klippy.methods,))
        code, out = run(path)
        check(code == 0 and klippy.methods[-1] == ENDPOINT,
              "an abort: %d %s, sent %s" % (code, out, klippy.methods))
        klippy.close()
        os.unlink(path)
        print("ok   with the endpoint")
        # Without it: --info says so, and what to do
        klippy = FakeKlippy(path, base)
        code, out = run(path, "--info")
        check(code == 4 and "[soft_cancel]" in out,
              "--info without the endpoint: %d %s" % (code, out))
        check(klippy.methods == ["list_endpoints"],
              "--info sent %s" % (klippy.methods,))
        code, out = run(path)
        check(code == 1 and "ERROR" in out,
              "an abort without the endpoint: %d %s" % (code, out))
        klippy.close()
        os.unlink(path)
        print("ok   without the endpoint")
        # No socket
        code, out = run(path, "--info")
        check(code == 1 and "no klippy socket" in out,
              "--info without a socket: %d %s" % (code, out))
        print("ok   without a socket")
    finally:
        shutil.rmtree(tmp)

if __name__ == "__main__":
    main()
