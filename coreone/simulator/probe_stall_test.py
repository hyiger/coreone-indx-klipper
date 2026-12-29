#!/usr/bin/env python3
"""Run only in a disposable simulator container with the stock profile."""
import concurrent.futures
import json
import os
from pathlib import Path
import runpy
import signal
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from client import ACTIVITY, URL, request, require_idle


def script(code):
    req = Request(URL + "/printer/gcode/script",
                  data=json.dumps({"script": code}).encode(),
                  headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=120) as response:
        if json.load(response)["result"] != "ok":
            raise RuntimeError("G-code failed")


def height():
    return request("/printer/objects/query?probe=last_z_result")[
        "status"]["probe"]["last_z_result"]


def main():
    data = Path.home() / "coreone-sim-data"
    if (not (data / ".indx-simulator").is_file()
            or request("/printer/info")["config_file"] != str(data / "config/printer.cfg")):
        raise SystemExit("Wrong printer")
    require_idle(request(ACTIVITY)["status"])
    hardware = runpy.run_path(str(Path(__file__).with_name("simctl")))["hardware"]
    # Only signal this container's virtual MCU, never a host process.
    pids = [int(p.parent.name) for p in Path("/proc").glob("[0-9]*/cmdline")
            if p.read_bytes().split(b"\0")[:3] == [
                b"/opt/build/mcu/klipper.elf", b"-I", bytes(data / "comms/mcu")]]
    pid, = pids
    script("G28\nT0\nG90\nG1 X100 Y100 Z2 F3000\nPROBE")
    reference = height()
    contact = hardware(data, "status")["z"]
    print("Baseline height", reference, "at virtual Z", contact)
    for delay in (.030, .060, .100):
        script("G90\nG1 Z1 F600\nM400")
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            probe = pool.submit(script, "PROBE")
            deadline = time.monotonic() + 12.
            while hardware(data, "status")["z"] > contact + .025:
                if probe.done() or time.monotonic() > deadline:
                    raise RuntimeError("Missed the approach to contact")
                time.sleep(.001)
            os.kill(pid, signal.SIGSTOP)
            try:
                time.sleep(delay)
            finally:
                os.kill(pid, signal.SIGCONT)
            try:
                probe.result()
            except HTTPError as error:
                message = json.load(error)["error"]["message"]
                if not any(t in message.lower() for t in (
                        "trigger analog", "timeout", "sensor reported errors",
                        "timer too close", "shutdown")):
                    raise RuntimeError(message) from error
                print(delay, "s pause rejected:", message)
                if request("/printer/info")["state"] != "ready":
                    return
            else:
                result = height()
                if abs(result - reference) > .0001:
                    raise RuntimeError("Silent height error: %s vs %s" % (result, reference))
                print(delay, "s pause returned the reference height")


if __name__ == "__main__":
    main()
