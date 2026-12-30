#!/usr/bin/env python3
"""Run only in a disposable simulator container with the stock profile."""
import concurrent.futures
import itertools
import json
import os
from pathlib import Path
import runpy
import signal
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from client import ACTIVITY, URL, request, require_idle

# What a VM or a busy host keeps waiting: everything, or one process.
# The boards may also go on before the MCU has made up for the pause.
PAUSES = (("all", ("mcu", "klippy", "boards"), 0.),
          ("all, boards first", ("boards", "klippy", "mcu"), .005),
          ("mcu", ("mcu",), 0.),
          ("boards", ("boards",), 0.))
# Klipper only queues about 100 ms of motion while it homes or probes. The
# pause of the MCU is some 20 ms longer when the boards go on first.
DELAYS = .030, .055, .070
# A motor step of Z in mm. The contact is found to the step.
STEP = .01
APPROACH = "G90\nG1 X100 Y100 Z1 F600\nM400"
PROBE = "G90\nG1 X100 Y100 Z2 F3000\nPROBE"
TOUCH = "LOAD_CELL_TOUCH AXIS=Y DISTANCE=12 SPEED=20\n" + PROBE
# The pause begins when this axis is that near to the end of the move (mm)
MOVES = (("probe", "PROBE", "z", .05),
         # The first, fast touch of a home, 8 mm/s
         ("home", "G28 Z\n" + PROBE, "z", .15),
         # A move that meets nothing, as the first step of G28. The host
         # has less time to keep it going when its last steps are sent.
         ("touch", TOUCH, "y", 1.2), ("touch", TOUCH, "y", .4))


def script(code):
    req = Request(URL + "/printer/gcode/script",
                  data=json.dumps({"script": code}).encode(),
                  headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=120) as response:
            result = json.load(response)["result"]
    except HTTPError as error:
        result = json.load(error)["error"]["message"]
    if result != "ok":
        raise RuntimeError(result)


def height():
    return request("/printer/objects/query?probe=last_z_result")[
        "status"]["probe"]["last_z_result"]


def restart():
    print("Klipper stopped:", request("/printer/info")["state_message"],
          flush=True)
    urlopen(Request(URL + "/printer/firmware_restart", data=b"{}", headers={
        "Content-Type": "application/json"}), timeout=60).close()
    deadline = time.monotonic() + 60.
    while request("/printer/info")["state"] != "ready":
        if time.monotonic() > deadline:
            raise SystemExit("Klipper does not start again")
        time.sleep(.5)


def find_processes(data):
    # Only signal this container's simulator, never a host process.
    found = {}
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = path.read_bytes().split(b"\0")
        except OSError:
            continue
        name = None
        if args[:3] == [b"/opt/build/mcu/klipper.elf", b"-I",
                        bytes(data / "comms/mcu")]:
            name = "mcu"
        elif len(args) > 1:
            name = {b"klippy_sim.py": "klippy",
                    b"run.py": "boards"}.get(args[1].rsplit(b"/")[-1])
        if name is not None:
            if name in found:
                raise SystemExit("Found two of " + name)
            found[name] = int(path.parent.name)
    if len(found) != 3:
        raise SystemExit("Found only %s" % (sorted(found),))
    return found


def pause(pids, names, delay, between):
    try:
        for name in names:
            os.kill(pids[name], signal.SIGSTOP)
        time.sleep(delay)
    finally:
        for name in names:
            os.kill(pids[name], signal.SIGCONT)
            time.sleep(between)


def main(only):
    data = Path.home() / "coreone-sim-data"
    if (not (data / ".indx-simulator").is_file()
            or request("/printer/info")["config_file"] != str(data / "config/printer.cfg")):
        raise SystemExit("Wrong printer")
    require_idle(request(ACTIVITY)["status"])
    hardware = runpy.run_path(str(Path(__file__).with_name("simctl")))["hardware"]

    def position(axis):
        status = hardware(data, "status")
        # How far it is from the end in the direction of the move
        return status["z"] if axis == "z" else -status["xy"][1]

    def prepare():
        script("G28\nT0\n" + PROBE)
        return find_processes(data)

    # Pause when the axis has come as far as 'start'
    def run(code, axis, start, pids, names, delay, between):
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            job = pool.submit(script, code)
            deadline = time.monotonic() + 30.
            while position(axis) > start:
                if job.done() or time.monotonic() > deadline:
                    job.result()
                    raise RuntimeError("Missed the end of the move")
                time.sleep(.001)
            pause(pids, names, delay, between)
            job.result()

    pids = prepare()
    reference = height()
    ends = {"z": position("z"), "y": position("y") - 12.}
    print("Baseline height", reference, "at virtual Z", ends["z"], flush=True)
    failed = 0
    for (label, names, between), delay, (what, code, axis, before) in (
            itertools.product(PAUSES, DELAYS, MOVES)):
        if only and label not in only:
            continue
        # The machine that runs this may add a longer pause of its own.
        # Only what fails twice counts.
        for attempt in range(2):
            try:
                script(APPROACH)
                run(code, axis, ends[axis] + before, pids, names, delay,
                    between)
                error = height() - reference
                good = abs(error) < STEP / 2
                result = "%+.4f mm" % (error,)
            except RuntimeError as err:
                good, result = False, str(err).split("\n")[0]
            print("%-5s %-17s %3d ms: %s%s" % (
                what, label, delay * 1000, result,
                "" if good else "  FAILED"), flush=True)
            if good:
                break
            if request("/printer/info")["state"] != "ready":
                restart()
            pids = prepare()
        failed += not good
    if failed:
        sys.exit("%d pauses spoiled the measurement" % (failed,))


if __name__ == "__main__":
    main(sys.argv[1:])
