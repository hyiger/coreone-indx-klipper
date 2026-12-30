#!/usr/bin/env python3
"""Exercise a running local simulator. --demo also prints the sliced test file."""
import argparse
import json
import os
from pathlib import Path
import select
import subprocess
import time
import tty
from urllib.request import Request, urlopen

SIMCTL = Path(__file__).resolve().with_name("simctl")
DATA = Path.home() / "coreone-sim-data"
URL = "http://127.0.0.1:17125/printer/"


def check(condition, message):
    if not condition:
        raise SystemExit(message)


def query():
    with urlopen(URL + "objects/query?print_stats&webhooks&extruder=target"
                 "&heater_bed=target&indx_toolchanger=tool&virtual_sdcard=progress",
                 timeout=5) as f:
        status = json.load(f)["result"]["status"]
    check(status["webhooks"]["state"] == "ready", status["webhooks"]["state_message"])
    return status


def check_port(data):
    port = (data / "comms/gcode").resolve(strict=True)
    check(port.parent == Path("/dev/pts"), "Expected a virtual G-code port")
    with open(port, "r+b", buffering=0) as f:
        tty.setraw(f)
        f.write(b"M115\n")
        reply = b""
        end = time.monotonic() + 4.
        while time.monotonic() < end:
            if select.select([f], [], [], .25)[0]:
                reply += os.read(f.fileno(), 4096)
                if b"FIRMWARE_NAME:Klipper" in reply:
                    print("M115 answered on", port)
                    return
    raise SystemExit("No Klipper response on the G-code port")


def check_clock():
    payload = json.dumps({"script": "G4 P5000\nM400"}).encode()
    req = Request(URL + "gcode/script", data=payload,
                  headers={"Content-Type": "application/json"})
    start = time.monotonic()
    with urlopen(req, timeout=15) as f:
        check(json.load(f)["result"] == "ok", "Dwell command failed")
    elapsed = time.monotonic() - start
    print("5 s dwell and planner drain took %.2f s" % elapsed)
    # Klipper queues a short lead-in and M400 checks the queue periodically.
    check(4.95 <= elapsed <= 6., "Unexpected wall time for G4 followed by M400")


def demo(control):
    start = time.monotonic()
    subprocess.run([*control, "demo"], check=True)
    tools = set()
    last = None
    while True:
        s = query()
        p = s["print_stats"]
        elapsed = time.monotonic() - start
        tool = s["indx_toolchanger"]["tool"]
        tools.add(tool)
        progress = s["virtual_sdcard"]["progress"]
        state = p["state"], tool, p["info"]["current_layer"], int(progress * 10)
        if last != state:
            print("%.1f s  %s  T%d  layer %s  file %.1f%%" %
                  (elapsed, *state[:3], progress * 100.), flush=True)
            last = state
        if p["state"] == "complete":
            break
        check(p["state"] == "printing", p["message"] or p["state"])
        check(elapsed < 1200, "Demo timed out. Check the Dockside console.")
        time.sleep(.5)
    print("Elapsed %.2f s, Klipper %.2f s, filament %.2f mm" %
          (elapsed, p["total_duration"], p["filament_used"]))
    check(abs(elapsed - p["total_duration"]) <= 3., "Job duration differs from wall time")
    check({0, 1} <= tools and tool == -1, "Expected T0, T1 and a final park")
    check(p["filament_used"] > 0 and p["info"]["current_layer"] == 3,
          "Missing extrusion or last layer")
    check(s["extruder"]["target"] == s["heater_bed"]["target"] == 0,
          "Heaters left on")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--data", type=Path, default=DATA)
    args = parser.parse_args()
    control = [SIMCTL, "--data", args.data]
    def check_idle():
        if subprocess.run([*control, "idle"]).returncode:
            raise SystemExit(1)
    check_idle()
    check_port(args.data)
    check_idle()
    check_clock()
    if args.demo:
        # M400 can return before idle_timeout has seen an empty planner.
        # The upload still performs the complete idle check.
        for _ in range(20):
            with urlopen(URL + "objects/query?idle_timeout=state", timeout=4) as f:
                motion = json.load(f)["result"]["status"]["idle_timeout"]["state"]
            if motion != "Printing":
                break
            time.sleep(.1)
        demo(control)
