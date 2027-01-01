#!/usr/bin/env python3
# Long-running local Core One simulator. GPLv3.
import argparse
import collections
import configparser
import contextlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "coreone/test/indx"))
import extension_sim
import machine_sim
from hardware import LiveHead, LiveMachine, saved_distances
from run_bed_test import bed_shape
from printer import DEMO, SLICER_FILE, initialize, slicer_bundle, web_config, write_config

DEFAULT = Path.home() / "coreone-sim-data"
AMBIENT = 25.


class Machine:
    def __init__(self, data, gpio, rate):
        self.data = data
        self.comms = data / "comms"
        self.head = LiveHead(str(self.comms / "puppybus"))
        self.ext = self.head.extension = extension_sim.ExtensionSim()
        self.head.config_log = collections.deque(maxlen=64)
        self.ext.sensor_request_times = collections.deque(maxlen=64)
        self.machine = m = LiveMachine(gpio, self.head, [(0., 0.)] * 8)
        self.mcu_starts = m.mem[machine_sim.MCU_STARTS]
        m.bed_shape, m.bed_edges = bed_shape, machine_sim.BED_SHEET
        m.fixed_phase = True
        m.set_drivers_restart(True)
        m.set_vent("closed")
        self.head.force_at_func = m.contact_force
        self.head.known_until = m.known_until
        m.set_nozzle_pressure(0.05, -50000.)
        # Use the extension board's discovery, digest and sampling protocol.
        self.ext.nodes = {1: (3, 1)}
        self.ext.digest_request = (3, 0x5a17c0de)
        self.ext.sensor_signal = m.coil_signal
        self.ext.sensor_clock_lag = m.clock_lag
        self.ext.sensor_config_log = collections.deque(maxlen=64)
        self.rate = rate
        self.plate = self.bed = self.chamber = AMBIENT
        self.chamber_override = None
        self.bed_file = (self.comms / "bed").open("w+b", buffering=0)
        self.last = time.monotonic()
        self.write_bed()
        variables = configparser.ConfigParser()
        variables.read(data / "config/variables.cfg")
        distances = saved_distances(data)
        for i in range(8):
            value = variables.get("Variables", "fil_tool%d" % i, fallback="'---'")
            if value.strip("'\"") not in ("---", ""):
                self.filament(i, True)
                m.get_filament(i).retracted = distances.get(i, 0.)
        self.control = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.control.bind(str(self.comms / "control"))
        self.control.settimeout(.011)

    def filament(self, tool, present):
        if tool not in range(8):
            raise ValueError("Use a tool from 0 to 7")
        with self.machine.lock:
            if present:
                if self.machine.get_filament(tool) is None:
                    self.machine.set_filament(tool)
            else:
                self.machine.filaments.pop(tool, None)
        with self.ext.lock:
            self.ext.filament_sensors[tool] = (
                extension_sim.FS_HAS_FILAMENT if present else extension_sim.FS_NO_FILAMENT)

    def write_bed(self):
        os.pwrite(self.bed_file.fileno(), b"%08d\n" % (self.bed * 1000), 0)

    def update(self):
        starts = self.machine.mem[machine_sim.MCU_STARTS]
        if starts != self.mcu_starts:
            # Reset just the extension electronics, including a latched
            # sensor overflow. Keep the bed, filament and head in place.
            with self.ext.lock:
                self.ext.power_on()
                self.ext.halted = False
            self.mcu_starts = starts
        now = time.monotonic()
        dt, self.last = now - self.last, now
        # Use the PWM pin of the Linux MCU, not a UI temperature target.
        power = self.machine.mem[machine_sim.OUT_LEVEL + 30]
        self.plate += dt * (power * self.rate - (self.plate - AMBIENT) * .0045)
        # The thermistor trails the heating element. Feeding the immediate
        # PWM ripple to the PID derivative can keep M190 waiting forever.
        self.bed += min(dt / 4., 1.) * (self.plate - self.bed)
        self.write_bed()
        with self.ext.lock:
            fans = self.ext.config[:3]
            # Both chamber tachs share FAN2. FAN3 drives the filter.
            self.ext.fan_rpm = [fans[1] * 20, fans[1] * 20, fans[2] * 12]
            vent = self.machine.vent == "open"
            cooling = .002 + (.004 if vent else 0.) + sum(fans) * .00003
            self.chamber += dt * (.001 * (self.bed - self.chamber)
                                  - cooling * (self.chamber - AMBIENT))
            self.ext.temperature = (self.chamber if self.chamber_override is None
                                    else self.chamber_override)

    def command(self, line):
        args = line.split()
        m = self.machine
        if len(args) == 2 and args[0] in ("insert", "remove"):
            self.filament(int(args[1]), args[0] == "insert")
        elif line == "center":
            m.push_head(125., 105.)
        elif len(args) == 2 and args[0] == "dock":
            dock = int(args[1])
            if dock not in range(len(m.docks)):
                raise ValueError("Use a dock from 0 to 7")
            with m.lock:
                if m.motors_enabled():
                    raise ValueError("the motors hold the head")
                # Match the coarse virtual motor phases used by the
                # calibration fixture in run_macro_calibration_test.py.
                dx, dy = m.dock_seat(dock)
                sx, sy = m.nearest_in_step(dx, dy)
                x, y = m.docks[dock]
                m.move_dock(dock, x + sx - dx, y + sy - dy)
                m.push_head_into_dock(dock)
        elif line == "clear-bed":
            with m.lock:
                m.print_top.clear()
                m.printed.clear()
                m.printed_box.clear()
                m.first_layer.clear()
        elif line in ("door open", "door closed"):
            m.mem[machine_sim.IN_LEVEL + 32] = int(line == "door open")
        elif line in ("fan stalled", "fan ok"):
            self.head.heatbreak_fan_stalled = line == "fan stalled"
        elif line == "fail-pick":
            m.fail_pickups = 3
        elif len(args) == 2 and args[0] == "chamber":
            val = None if args[1] == "auto" else float(args[1])
            if val is not None and not 0 <= val <= 85:
                raise ValueError("Chamber range is 0 to 85 C")
            with self.ext.lock:
                self.chamber_override = val
                self.ext.temperature = self.chamber if val is None else val
        elif line != "status":
            raise ValueError("Use status, insert N, remove N, dock N, center, door open|closed, "
                             "chamber C|auto, fan stalled|ok, fail-pick or clear-bed")
        with m.lock:
            return dict(xy=m.position(), z=m.z_position(), tool=m.head_nozzle,
                        nozzle=round(self.head.temp, 2), bed=round(self.bed, 2),
                        feedrate=round(self.head.feedrate, 3),
                        retracted={i: round(f.retracted, 4) for i, f in m.filaments.items()},
                        chamber=round(self.ext.temperature, 2), vent=m.vent,
                        sensors=self.ext.filament_sensors, printed_mm=m.printed.copy(),
                        events=m.events[-10:], warnings=m.violations[-5:],
                        max_fifo_gap_ms=round(self.head.max_fifo_gap * 1000., 3),
                        dropped_samples=self.head.samples_dropped)

    def run(self, children):
        last_check = time.monotonic()
        while True:
            try:
                msg, client = self.control.recvfrom(256)
            except socket.timeout:
                pass
            else:
                try:
                    reply = self.command(msg.decode())
                except ValueError as error:
                    reply = {"error": str(error)}
                if client:
                    with contextlib.suppress(OSError):
                        self.control.sendto(json.dumps(reply).encode(), client)
            self.update()
            if self.last - last_check >= 1.:
                for proc in children:
                    if proc.poll() is not None:
                        raise RuntimeError("Child exited: %s (%s)" % (proc.args, proc.returncode))
                for device in (self.head, self.machine):
                    if not device.thread.is_alive():
                        raise RuntimeError("%s failed" % type(device).__name__)
                with self.machine.lock:
                    del self.machine.events[:-64]
                    del self.machine.violations[:-32]
                last_check = self.last

    def close(self):
        for thread in (self.machine, self.head):
            thread.stop()
        os.close(self.head.master_fd)
        os.close(self.head.slave_fd)
        self.machine.mem.release()
        self.machine.map.close()
        self.machine.file.close()
        self.bed_file.close()
        self.control.close()


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def web_server(args, data):
    """The command of the one address: start page, Dockside and Moonraker."""
    dockside = args.dockside.resolve()
    if not (dockside / "app/index.html").is_file():
        raise SystemExit("No Dockside in %s. Name its folder with --dockside." % dockside)
    nginx = shutil.which("nginx", path=os.environ.get("PATH", "") + ":/usr/sbin")
    if nginx is None:
        raise SystemExit("--web needs the nginx web server")
    folder = data / "comms/web"
    folder.mkdir(exist_ok=True)
    write_config(folder / "nginx.conf", web_config(data, dockside))
    write_config(folder / SLICER_FILE, slicer_bundle())
    # Something to print from Dockside's Files without a slicer
    gcodes = data / "gcodes"
    if not any(gcodes.iterdir()):
        shutil.copyfile(DEMO, gcodes / "demo-two-tools.gcode")
    return [nginx, "-e", "stderr", "-c", folder / "nginx.conf"]


def launch(args, stack):
    data = args.data.resolve()
    comms = data / "comms"
    if len(os.fsencode(comms / "klippy.sock")) > 107:
        raise SystemExit("Choose a shorter --data path for the API socket")
    initialize(data, args.fresh, stack)
    web = web_server(args, data) if args.web else None
    for name in ("mcu", "gcode", "klippy.sock", "control", "tool.state",
                 "puppybus", "canfd", "moonraker.sock"):
        path = comms / name
        path.unlink(missing_ok=True)
        stack.callback(path.unlink, missing_ok=True)
    gpio = stack.enter_context(tempfile.NamedTemporaryFile(dir="/dev/shm"))
    sim = Machine(data, gpio.name, args.bed_rate)
    stack.callback(sim.close)
    for device in (sim.head, sim.machine):
        device.start()
    build = args.build.resolve()
    env = dict(os.environ, GPIO_SIM_STATE=gpio.name, INDX_SIM_POWER_ON="1",
               LD_PRELOAD=str(build / "gpio_sim.so"), PUPPYBUS_DEVICE=str(comms / "puppybus"))
    children = []
    def start(argv, **kw):
        p = subprocess.Popen(argv, **kw)
        children.append(p)
        stack.callback(stop, p)
    start([build / "mcu/klipper.elf", "-I", comms / "mcu"], env=env)
    for _ in range(100):
        if (comms / "mcu").exists():
            break
        time.sleep(.05)
    else:
        raise RuntimeError("No virtual MCU serial port")
    start([sys.executable, Path(__file__).with_name("klippy_sim.py"), data / "config/printer.cfg",
           "-I", comms / "gcode", "-a", comms / "klippy.sock",
           "-l", data / "logs/klippy.log"])
    start([args.moon_python, "-m", "moonraker", "-d", data])
    if web:
        start(web)
    print("INDX simulator starting in", data, flush=True)
    sim.run(children)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--moon-python", required=True)
    parser.add_argument("--bed-rate", type=float, default=.68)
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--web", action="store_true",
                        help="serve the start page, Dockside and Moonraker on port 8080, "
                             "for a published port of the container")
    parser.add_argument("--dockside", type=Path, default=Path("/opt/dockside"),
                        help="the folder with Dockside's app, for --web")
    args = parser.parse_args()
    if not .1 <= args.bed_rate <= 2.:
        parser.error("Bed rate must be 0.1 to 2 degrees C per second")
    os.umask(0o077)
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    try:
        with contextlib.ExitStack() as stack:
            launch(args, stack)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
