#!/usr/bin/env python3
# Run the Klipper INDX head support against a simulated head
#
# This starts head_sim.py (in this process), a Klipper micro-controller
# built for linux (make menuconfig -> "Linux process") that reaches the
# simulated head through a pseudo-tty, and klippy with sim.cfg.  It then
# checks the behaviour of the whole stack through klippy's API socket.
#
#   run_sim_test.py --mcu out/klipper.elf [--workdir DIR] [--only NAME]
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, glob, json, os, signal, socket, subprocess, sys, tempfile
import math, re, threading, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, TEST_DIR)
import head_sim

class TestFailure(Exception):
    pass

# How often a wait looks at the print that it waits for (seconds)
PRINT_LOOK_TIME = 0.1
# How long it goes on once that print is over: what follows from the end may
# take a moment (an error that cancels the print is "error" before that)
PRINT_OVER_TIME = 2.
# How print_stats says that a print of a file runs, from the command that
# starts it on: anything else, and it is over
PRINT_RUNS = ("printing", "paused")

# The longest path a Unix socket can have
MAX_SOCKET_PATH = 107

def check(cond, msg):
    if not cond:
        raise TestFailure(msg)

# Wait until func() says so.  What a print is to lead to, or its end, is
# waited for with the "printer" (its ApiClient) that runs it: once that print
# is over without it, it does not come any more, and the failure says how the
# print ended (#403).  A print that is paused is not over.  Without a
# "printer": what does not come from a print, comes after its end, or is the
# start of a print that something else starts.
def wait_for(func, timeout, msg, printer=None):
    endtime = time.monotonic() + timeout
    next_look = 0.
    over_since = None
    while 1:
        # (first the print, then what is waited for: that may come with the
        # end.  Not each time: klippy has a print to run.)
        over = False
        if printer is not None and time.monotonic() >= next_look:
            next_look = time.monotonic() + PRINT_LOOK_TIME
            if not printer.print_over():
                over_since = None
            elif over_since is None:
                over_since = time.monotonic()
            else:
                over = time.monotonic() > over_since + PRINT_OVER_TIME
        res = func()
        if res:
            return res
        if over:
            raise TestFailure("the print is over, waiting for %s: %s"
                              % (msg, printer.print_report()))
        if time.monotonic() > endtime:
            if printer is not None:
                msg = "%s: %s" % (msg, printer.print_report())
            raise TestFailure("timeout waiting for %s" % (msg,))
        time.sleep(0.01)

# What was added to klippy's log since the last read.  The state of a
# read is which file it was (its inode) and how far it got; None reads
# the log from its start.  At midnight klippy renames the log - the date
# is put after its name (queuelogger.py) - and starts a new one, which
# is shorter than the old one was: what is left of the old file comes
# first then, and the new one is read from its start.
def read_log(path, state):
    text = b""
    with open(path, "rb") as f:
        st = os.fstat(f.fileno())
        ident = (st.st_dev, st.st_ino)
        pos = 0
        if state is not None:
            old_ident, pos = state
            if old_ident != ident:
                for name in sorted(glob.glob(glob.escape(path) + ".*")):
                    old = os.stat(name)
                    if (old.st_dev, old.st_ino) == old_ident:
                        with open(name, "rb") as old_file:
                            old_file.seek(pos)
                            text = old_file.read()
                        break
                pos = 0
            elif st.st_size < pos:
                pos = 0
        f.seek(pos)
        text += f.read()
        state = (ident, f.tell())
    return text.decode("utf-8", "replace"), state

# Minimal client for klippy's API socket
class ApiClient:
    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(path)
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.next_id = 0
        self.results = {}
        self.gcode_output = []
        self.subscriptions = {}
        self.closed = False
        threading.Thread(target=self._reader, daemon=True).start()
        self.call("gcode/subscribe_output",
                  {"response_template": {"key": "gcode"}})
    def _reader(self):
        buf = b""
        while 1:
            try:
                data = self.sock.recv(65536)
            except OSError:
                data = b""
            if not data:
                break
            buf += data
            parts = buf.split(b"\x03")
            buf = parts.pop()
            for part in parts:
                msg = json.loads(part)
                with self.cond:
                    if "id" in msg:
                        self.results[msg["id"]] = msg
                    elif msg.get("key") == "gcode":
                        self.gcode_output.append(msg["params"]["response"])
                    elif msg.get("key") in self.subscriptions:
                        self.subscriptions[msg["key"]].append(msg["params"])
                    self.cond.notify_all()
        with self.cond:
            self.closed = True
            self.cond.notify_all()
    def send(self, method, params={}):
        with self.lock:
            self.next_id += 1
            msg_id = self.next_id
        msg = {"id": msg_id, "method": method, "params": params}
        self.sock.sendall(json.dumps(msg).encode() + b"\x03")
        return msg_id
    def wait(self, msg_id, timeout=10.):
        endtime = time.monotonic() + timeout
        with self.cond:
            while msg_id not in self.results:
                remaining = endtime - time.monotonic()
                if remaining <= 0. or self.closed:
                    raise TestFailure("no answer from klippy")
                self.cond.wait(remaining)
            return self.results.pop(msg_id)
    def call(self, method, params={}, timeout=10.):
        res = self.wait(self.send(method, params), timeout)
        if "error" in res:
            raise TestFailure("%s failed: %s" % (method, res["error"]))
        return res["result"]
    # Run a g-code script - returns its error message (None on success)
    def gcode(self, script, timeout=30.):
        res = self.wait(self.send("gcode/script", {"script": script}), timeout)
        if "error" in res:
            return res["error"].get("message", str(res["error"]))
        return None
    def gcode_ok(self, script, timeout=30.):
        err = self.gcode(script, timeout)
        check(err is None, "'%s' failed: %s" % (script, err))
    def query(self, obj):
        res = self.call("objects/query", {"objects": {obj: None}})
        return res["status"][obj]
    def subscribe(self, method, params, key):
        self.subscriptions[key] = []
        params = dict(params)
        params["response_template"] = {"key": key}
        self.call(method, params)
        return self.subscriptions[key]
    def output_since(self, pos):
        with self.lock:
            return "\n".join(self.gcode_output[pos:])
    def output_pos(self):
        with self.lock:
            return len(self.gcode_output)
    # The print of a file: is it over, and where and how it ended (or is).
    def print_over(self):
        return self.query("print_stats")["state"] not in PRINT_RUNS
    def print_report(self):
        stats = self.query("print_stats")
        sdcard = self.query("virtual_sdcard")
        pos, step = sdcard["file_position"], ""
        try:
            # (no file any more once it is cancelled or done)
            with open(sdcard["file_path"] or "", "rb") as f:
                before = f.read(pos)
                step = ", line %d: '%s'" % (
                    before.count(b"\n") + 1,
                    f.readline().decode(errors="replace").strip())
        except OSError:
            pass
        # What was said since that file was selected: its last errors
        with self.lock:
            said = "\n".join(self.gcode_output)
        said = said[max(0, said.rfind("File opened:")):].split("\n")
        errors = [line for line in said if line.startswith("!!")][-3:]
        if stats["message"] and stats["message"] not in "\n".join(errors):
            errors.append(stats["message"])
        return "'%s' is '%s' at byte %d of %d%s; %s" % (
            stats["filename"], stats["state"], pos, sdcard["file_size"], step,
            "its last errors: " + " / ".join(errors) if errors
            else "no errors, the last output: " + " / ".join(said[-3:]))
    def close(self):
        self.sock.close()

# A micro-controller process and a klippy process
# A macro of one's own: what it runs is not looked at (indx_gate.py), so a
# test can do with it what the printer refuses from a console:
# BY_MACRO RUN='<command>'
OWN_MACRO = "[gcode_macro BY_MACRO]\ngcode:\n    {params.RUN}\n\n"

class Session:
    def __init__(self, args, workdir, bus_path, cfg_name="sim.cfg",
                 cfg_values={}, mcu_env={}, mcu_args=[]):
        self.args = args
        self.workdir = workdir
        self.bus_path = bus_path
        self.cfg_name = cfg_name
        self.cfg_values = cfg_values
        self.mcu_env = mcu_env
        self.mcu_args = mcu_args
        self.mcu_serial = os.path.join(workdir, "mcu_serial")
        self.api_path = os.path.join(workdir, "klippy_api")
        self.log_path = os.path.join(workdir, "klippy.log")
        self.cfg_path = os.path.join(workdir, "printer.cfg")
        # Where a host would send its g-code (and not to the API)
        self.gcode_pty = os.path.join(workdir, "gcode_pty")
        self.mcu = self.klippy = self.api = None
    def start_mcu(self):
        if os.path.lexists(self.mcu_serial):
            os.unlink(self.mcu_serial)
        env = dict(os.environ, PUPPYBUS_DEVICE=self.bus_path, **self.mcu_env)
        self.mcu = subprocess.Popen(
            [self.args.mcu, "-I", self.mcu_serial] + self.mcu_args, env=env)
        wait_for(lambda: os.path.exists(self.mcu_serial), 5., "mcu")
    # The config is only written once: klippy may add to it (SAVE_CONFIG)
    def read_config(self):
        with open(os.path.join(TEST_DIR, self.cfg_name)) as f:
            return f.read()
    def write_config(self):
        cfg = self.read_config().replace("@MCU_SERIAL@", self.mcu_serial)
        for name, value in self.cfg_values.items():
            cfg = cfg.replace("@%s@" % (name,), value)
        with open(self.cfg_path, "w") as f:
            f.write(cfg)
    def start_klippy(self):
        if not os.path.exists(self.cfg_path):
            self.write_config()
        if os.path.exists(self.api_path):
            os.unlink(self.api_path)
        # klippy would end at once, and all its output is its log
        path_len = len(os.fsencode(self.api_path))
        check(path_len <= MAX_SOCKET_PATH,
              "the path of klippy's API socket has %d bytes and may have %d:"
              " use a shorter directory (--workdir, TMPDIR): %s"
              % (path_len, MAX_SOCKET_PATH, self.api_path))
        self.klippy = subprocess.Popen(
            [self.args.python, os.path.join(REPO_DIR, "klippy", "klippy.py"),
             self.cfg_path, "-l", self.log_path, "-a", self.api_path,
             "-I", self.gcode_pty],
            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        wait_for(lambda: os.path.exists(self.api_path), 10., "klippy api")
        time.sleep(0.1)
        self.api = ApiClient(self.api_path)
    def start(self):
        self.start_mcu()
        self.start_klippy()
    def state(self):
        info = self.api.call("info")
        return info["state"], info["state_message"]
    def wait_state(self, want, timeout=20.):
        def poll():
            state, msg = self.state()
            if state == want:
                return state, msg
            if state in ("ready", "shutdown", "error"):
                raise TestFailure("klippy is '%s' and not '%s': %s"
                                  % (state, want, msg))
        return wait_for(poll, timeout, "klippy state '%s'" % (want,))[1]
    # FIRMWARE_RESTART: klippy resets the micro-controller and starts
    # over within its process - only the API connection is new.
    def firmware_restart(self, method="gcode/firmware_restart", params={}):
        old = self.api
        old.send(method, params)
        with old.cond:
            check(old.cond.wait_for(lambda: old.closed, 10.),
                  "klippy did not restart")
        self.reconnect()
    # (to a klippy that started over)
    def reconnect(self):
        self.api.close()
        def connect():
            try:
                return ApiClient(self.api_path)
            except (OSError, TestFailure):
                return None
        self.api = wait_for(connect, 10., "klippy api after restart")
    def stop_klippy(self):
        if self.api is not None:
            self.api.close()
            self.api = None
        if self.klippy is not None:
            self.klippy.send_signal(signal.SIGCONT)
            self.klippy.terminate()
            self.klippy.wait()
            self.klippy = None
    def stop(self):
        self.stop_klippy()
        if self.mcu is not None:
            self.mcu.kill()
            self.mcu.wait()
            self.mcu = None

class Tests:
    def __init__(self, args, workdir):
        self.args = args
        self.workdir = workdir
        bus_path = os.path.join(workdir, "puppybus")
        # Start the head clock just short of where its 32bit counter
        # wraps, so that the wrap happens during the tests.
        self.sim = head_sim.HeadSim(bus_path,
                                    clock_offset_us=(1 << 32) - 12000000)
        self.sim.start()
        self.vars_path = os.path.join(workdir, "variables.cfg")
        self.session = Session(args, workdir, bus_path,
                               cfg_values={"VARS_FILE": self.vars_path})
    # LOAD_CELL_READ gives up when samples went missing while it took
    # its reading.  A simulated head that was kept waiting for as long
    # as the master waits for an answer loses a read of the fifo: the
    # reading is taken again then (once).
    def load_cell_read(self):
        sim, api = self.sim, self.session.api
        for attempt in range(2):
            last_gap, sim.max_fifo_gap = sim.max_fifo_gap, 0.
            pos = api.output_pos()
            err = api.gcode("LOAD_CELL_READ", 30.)
            gap = sim.max_fifo_gap
            sim.max_fifo_gap = max(gap, last_gap)
            if (err is None or attempt or gap <= 0.009
                or "errors while sampling" not in err):
                break
        check(err is None, "'LOAD_CELL_READ' failed: %s (the head was read"
              " every %.4fs at least)" % (err, gap))
        return api.output_since(pos)
    def head(self):
        return self.session.api.query("indx_head")
    def wait_target(self, target, timeout=1.):
        wait_for(lambda: self.sim.target == target, timeout,
                 "head target %d (is %d)" % (target, self.sim.target))
    # Keep klippy's main thread in a system call, as a write to a busy
    # disk does, while the other threads of klippy go on.  SAVE_VARIABLE
    # opens its file in the main thread, and that file is a named pipe
    # here: the open waits until somebody reads the pipe, which
    # end_main_stall() does.  (klippy puts a file in its place then.)
    def begin_main_stall(self):
        os.unlink(self.vars_path)
        os.mkfifo(self.vars_path)
        return self.session.api.send(
            "gcode/script", {"script": "SAVE_VARIABLE VARIABLE=stall VALUE=1"})
    def end_main_stall(self, msg_id):
        api = self.session.api
        with api.cond:
            kept = msg_id not in api.results
        fd = os.open(self.vars_path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            api.wait(msg_id)
        finally:
            os.close(fd)
        check(kept, "klippy's main thread was not kept: SAVE_VARIABLE did"
              " not wait for its file")

    def test_startup(self):
        sim, s = self.sim, self.session
        check(sim.mode == "bootloader", "head starts in its bootloader")
        s.start()
        s.wait_state("ready")
        check(sim.mode == "app" and sim.app_starts == 1,
              "host started the head firmware")
        head = self.head()
        check(head["state"] == "ready", "indx_head state %s" % (head,))
        check(head["hardware_type"] == 45, "hardware type reported")
        check(head["latched_faults"] == [] and head["faults"] == [],
              "reset cause was acknowledged: %s" % (head,))
        check(sim.faults == 0, "reset cause was cleared on the head")
        check(sim.loadcell_enabled, "load cell stream enabled")
        check(sim.target == 0 and sim.fan_pwm == 0, "outputs start off")

    def test_temperatures(self):
        api = self.session.api
        def temp_ok():
            t = api.query("heater_generic nozzle")["temperature"]
            return abs(t - self.sim.temp) < 0.5
        wait_for(temp_ok, 3., "nozzle temperature")
        t = api.query("temperature_sensor head_board")["temperature"]
        check(t == 38., "board temperature is %s" % (t,))
        head = self.head()
        check(abs(head["voltage"] - 24.1) < 0.001, "supply voltage")
        check(head["heatbreak_fan_ok"], "heat break fan state")

    def test_heating(self):
        sim, api = self.sim, self.session.api
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=215")
        self.wait_target(215)
        api.gcode_ok('TEMPERATURE_WAIT SENSOR="heater_generic nozzle"'
                     ' MINIMUM=210', timeout=30.)
        st = api.query("heater_generic nozzle")
        check(st["target"] == 215. and st["temperature"] > 209.,
              "heater status %s" % (st,))
        check(st["power"] > 0., "heater power is reported: %s" % (st,))
        # The target must keep being refreshed while heating
        start = len(sim.config_log)
        time.sleep(3.5)
        times = [t for t, cfg in sim.config_log[start:]]
        check(len(times) >= 3, "target refreshed (%d writes)" % (len(times),))
        gaps = [b - a for a, b in zip(times, times[1:])]
        check(max(gaps) < 1.5, "target refresh gaps %s" % (gaps,))
        check(self.session.state()[0] == "ready", "still ready")
        # A target that the heater would take (its max_temp leaves room
        # for an overshoot) and the head does not: the head would be sent
        # its highest target and the heater would wait for the other one
        err = api.gcode("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=310")
        check(err is not None and "above the INDX head's limit" in err,
              "a target above what the head takes: %s" % (err,))
        st = api.query("heater_generic nozzle")
        check(st["target"] == 215. and sim.target == 215,
              "the target stays: %s, the head has %s" % (st, sim.target))
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=300")
        self.wait_target(300)
        # Target above the limit of the heater
        err = api.gcode("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=330")
        check(err is not None, "over temperature target accepted")
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=0")
        self.wait_target(0)

    def test_fan(self):
        sim, api = self.sim, self.session.api
        api.gcode_ok("M106 S128")
        wait_for(lambda: sim.fan_pwm == 128, 2., "fan pwm 128")
        api.gcode_ok("M106")
        wait_for(lambda: self.head()["print_fan_rpm"] == 255 * 30, 2.,
                 "fan rpm report")
        api.gcode_ok("M107")
        wait_for(lambda: sim.fan_pwm == 0, 2., "fan off")

    def test_nozzle_and_leds(self):
        sim, api = self.sim, self.session.api
        for present in (False, True):
            sim.nozzle = present
            pos = api.output_pos()
            api.gcode_ok("INDX_HEAD_QUERY_NOZZLE")
            want = "present" if present else "absent"
            out = api.output_since(pos)
            check("nozzle: " + want in out, "nozzle query said '%s'" % (out,))
        api.gcode_ok("SET_INDX_HEAD_LED MODE=pulsing RED=1 GREEN=0.5 BLUE=0"
                     " BLUE2=1 DELAY=300")
        def leds_set():
            cfg = sim.last_config()
            return (cfg["led_mode"] == 3 and cfg["led_color"] == (255, 128, 0)
                    and cfg["led_color2"] == (0, 0, 255)
                    and cfg["led_delay"] == 300)
        wait_for(leds_set, 1., "led settings %s" % (sim.last_config(),))
        pos = api.output_pos()
        api.gcode_ok("INDX_HEAD_STATUS")
        check("INDX head: ready" in api.output_since(pos), "status report")

    # Find the time (in klippy "print time") of a step in the force
    def _find_step(self, batches, start, threshold):
        for batch in batches[start:]:
            for row in batch["data"]:
                if row[2] > threshold:
                    return row[0]
        return None

    def test_loadcell(self):
        sim, api = self.sim, self.session.api
        made_before = sim.samples_made
        sim.max_fifo_gap = 0.
        batches = api.subscribe("load_cell/dump_force",
                                {"load_cell": "load_cell_probe"}, "force")
        wait_for(lambda: len(batches) > 15, 5., "load cell data")
        # Reading while idle
        out = self.load_cell_read()
        check("0.0g" in out or "-0.0g" in out, "idle force: %s" % (out,))
        # Apply two force steps one second apart and compare when klippy
        # believes they happened with when they did.
        step_times = []
        for force in (20000, 0):
            start = len(batches)
            est = api.query("toolhead")["estimated_print_time"]
            sim.force_counts = force
            if force:
                found = wait_for(
                    lambda: self._find_step(batches, start, 10000), 2.,
                    "force step")
            else:
                def find_fall():
                    for batch in batches[start:]:
                        for row in batch["data"]:
                            if row[2] < 10000:
                                return row[0]
                found = wait_for(find_fall, 2., "force release")
            step_times.append((est, found))
            time.sleep(1.0 - (time.monotonic() % 1.0) * 0.)
        for est, found in step_times:
            check(-0.002 < found - est < 0.012,
                  "force step seen at %.4f, applied at about %.4f"
                  % (found, est))
        sim.force_counts = 20000
        time.sleep(0.6)
        out = self.load_cell_read()
        check("200.0g" in out, "loaded force: %s" % (out,))
        sim.force_counts = 0
        # Let the head clock wrap, then check the whole record: sample
        # times must advance at the rate of the head's ADC without gaps.
        wait_for(lambda: sim.clock_us() > (1 << 32) + 1500000, 20.,
                 "head clock wrap")
        rows = [row for batch in batches for row in batch["data"]]
        check(len(rows) > 2000, "only %d samples" % (len(rows),))
        diffs = [b[0] - a[0] for a, b in zip(rows, rows[1:])]
        period = 1. / 366.
        # (a simulated head that is kept waiting for 10ms loses a read
        # of the fifo, and the samples in it)
        late = sim.max_fifo_gap > 0.009
        gaps = [d for d in diffs if d >= period * 1.5]
        check(min(diffs) > period * 0.5 and (late or not gaps),
              "sample spacing %.6f .. %.6f, the head was read every %.4fs"
              " at least" % (min(diffs), max(diffs), sim.max_fifo_gap))
        duration = rows[-1][0] - rows[0][0]
        missing = sum([int(round(d / period)) - 1 for d in gaps])
        rate = (len(rows) - 1 + missing) / duration
        # The head clock runs 200ppm fast - klippy must see through that
        true_rate = 366. * sim.clock_scale
        check(abs(rate - true_rate) < 0.05,
              "sample rate %.4f instead of %.4f" % (rate, true_rate))
        st = api.query("load_cell_probe")
        # (klippy has to notice samples that are missing)
        check((late or st["overflows"] == 0)
              and st["overflows"] >= len(gaps),
              "overflows: %s, %d gaps" % (st, len(gaps)))
        check(sim.samples_dropped == 0, "head dropped samples")
        made = sim.samples_made - made_before
        check(abs(len(rows) - made) < 80, "samples lost on the way"
              " (%d of %d)" % (len(rows), made))

    def test_accelerometer(self):
        sim, api = self.sim, self.session.api
        g = head_sim.ACCEL_1G
        unit = 64. * 2. * 9806.65 / 32767.
        check(not sim.accel_enabled, "the head sends samples unasked")
        # At rest: gravity, on the z axis of the printer
        pos = api.output_pos()
        api.gcode_ok("ACCELEROMETER_QUERY")
        found = re.search(r"\(x, y, z\): ([-0-9.]+), ([-0-9.]+), ([-0-9.]+)",
                          api.output_since(pos))
        check(found is not None, "no values: %s" % (api.output_since(pos),))
        values = [float(v) for v in found.groups()]
        check(abs(values[0]) < 1. and abs(values[1]) < 1.
              and abs(values[2] - 9806.65) < unit,
              "at rest the accelerometer reads %s" % (values,))
        wait_for(lambda: not sim.accel_enabled, 2., "the samples to end")
        # A vibration along the x of the printer, and a push along its y
        # at a time that is known
        freq, amplitude = 40., 0.5 * g
        push = [None]
        def accel(t):
            x = amplitude * math.sin(2. * math.pi * freq * t)
            pushed = push[0] is not None and t >= push[0]
            return (x, -g, 0.25 * g if pushed else 0.)
        sim.accel_func = accel
        made_before = sim.accel_made
        # (from here on: the first batches count as well)
        sim.max_fifo_gap = 0.
        client = ApiClient(self.session.api_path)
        batches = client.subscribe(
            "indx_accelerometer/dump_indx_accelerometer",
            {"sensor": "indx_accelerometer"}, "accel")
        wait_for(lambda: len(batches) > 10, 5., "accelerometer data")
        est = api.query("toolhead")["estimated_print_time"]
        push[0] = time.monotonic()
        time.sleep(3.)
        # One fifo read is lost: klippy must notice
        late = sim.max_fifo_gap > 0.009
        sim.drop_function = 0x18
        time.sleep(1.)
        made = sim.accel_made - made_before
        client.close()
        wait_for(lambda: not sim.accel_enabled, 2., "the samples to end")
        sim.accel_func = lambda t: head_sim.ACCEL_REST
        rows = [row for batch in batches for row in batch["data"]]
        check(abs(len(rows) - made) < 400, "samples lost on the way"
              " (%d of %d)" % (len(rows), made))
        # Gravity stays where it is, the push is on y and came when it
        # was made
        check(all([abs(row[3] - 9806.65) < unit for row in rows]),
              "z is not gravity alone")
        pushed = [row[0] for row in rows if row[2] > 0.125 * 9806.65]
        check(pushed and all([abs(row[2] - 0.25 * 9806.65) < unit
                              for row in rows if row[0] > pushed[0]]),
              "the push along y is not there")
        check(-0.003 < pushed[0] - est < 0.012,
              "push seen at %.4f, made at about %.4f" % (pushed[0], est))
        # The vibration has its amplitude and its frequency - which says
        # that the times of the samples are right, at a rate that
        # neither the micro-controller nor the head knows: the chip has
        # a clock of its own.  (Klipper needs the first half second of a
        # recording to find that rate.)
        xs = [row[1] for row in rows if row[0] < pushed[0] + 2.5]
        steady = [row for row in rows
                  if pushed[0] < row[0] < pushed[0] + 2.5]
        check(abs(max(xs) - 0.5 * 9806.65) < 2. * unit
              and abs(min(xs) + 0.5 * 9806.65) < 2. * unit,
              "vibration from %.0f to %.0f" % (min(xs), max(xs)))
        rises = []
        for a, b in zip(steady, steady[1:]):
            if a[1] < 0. <= b[1]:
                rises.append(a[0] + (b[0] - a[0]) * a[1] / (a[1] - b[1]))
        measured = (len(rises) - 1) / (rises[-1] - rises[0])
        check(abs(measured - freq) < 0.02,
              "vibration of %.3fHz measured as %.3fHz" % (freq, measured))
        diffs = [b[0] - a[0] for a, b in zip(steady, steady[1:])]
        rate = (len(steady) - 1) / (steady[-1][0] - steady[0][0])
        true_rate = 1600. * sim.accel_rate_scale * sim.clock_scale
        check(abs(rate / true_rate - 1.) < 0.0005
              and min(diffs) > 0.5 / true_rate
              and max(diffs) < 1.5 / true_rate,
              "sample rate %.2f instead of %.2f, spacing %.6f .. %.6f"
              % (rate, true_rate, min(diffs), max(diffs)))
        check(batches[-1]["errors"] == 0, "errors: %d" % batches[-1]["errors"])
        # (a simulated head that is kept waiting for 10ms loses one too)
        check((late or all([b["overflows"] == 0 for b in batches
                            if b["data"][-1][0] < pushed[0] + 2.5]))
              and batches[-1]["overflows"] >= 1,
              "lost fifo reads: %s" % ([b["overflows"] for b in batches],))
        # The head holds 80ms of samples (less, here).  When it is not
        # read for longer, it marks the first sample after the gap
        sim.accel_queue_size = 32
        sim.accel_gaps = []
        client = ApiClient(self.session.api_path)
        batches = client.subscribe(
            "indx_accelerometer/dump_indx_accelerometer",
            {"sensor": "indx_accelerometer"}, "accel")
        wait_for(lambda: len(batches) > 5, 5., "accelerometer data")
        before = len(sim.accel_gaps)
        sim.fail_function = 0x18
        time.sleep(0.04)
        sim.fail_function = None
        # Every gap that the head marks is counted, and this is one.
        # (There may be another: the few samples that this head holds
        # leave it six to an answer for as long as samples of the load
        # cell wait as well, and a read that then takes 4ms - a
        # simulation is kept waiting for that long - overruns it again.)
        try:
            wait_for(lambda: before < len(sim.accel_gaps)
                     == batches[-1]["errors"], 2., "the gap")
        except TestFailure:
            raise TestFailure(
                "gaps marked after %s, %d before the reads failed: %d"
                " noticed" % (["%.4fs" % (gap,) for gap in sim.accel_gaps],
                              before, batches[-1]["errors"]))
        client.close()
        sim.accel_queue_size = head_sim.ACCEL_QUEUE
        wait_for(lambda: not sim.accel_enabled, 2., "the samples to end")
        check(self.session.state()[0] == "ready", "klippy stopped")
        check(api.query("indx_accelerometer")["clipped"] == 0,
              "samples at the limit")
        # Recording to a file - of a head that shakes more than the
        # 2g that the accelerometer measures, which the user is told
        sim.accel_func = lambda t: (
            3. * g * math.sin(2. * math.pi * 40. * t), -g, 0.)
        path = "/tmp/indx_accelerometer-simtest.csv"
        if os.path.exists(path):
            os.remove(path)
        api.gcode_ok("ACCELEROMETER_MEASURE")
        time.sleep(1.)
        pos = api.output_pos()
        api.gcode_ok("ACCELEROMETER_MEASURE NAME=simtest")
        sim.accel_func = lambda t: head_sim.ACCEL_REST
        wait_for(lambda: "hit the limit" in api.output_since(pos), 2.,
                 "a word about samples at the limit")
        # (the file is written by a process of its own, piece by piece)
        lines = []
        def recorded():
            if os.path.exists(path):
                with open(path) as f:
                    lines[:] = f.read().split("\n")
            return len(lines) > 1200
        try:
            wait_for(recorded, 5., "the recording")
        except TestFailure:
            raise TestFailure("a recording of %d lines" % len(lines))
        os.remove(path)
        check(lines[0] == "#time,accel_x,accel_y,accel_z",
              "a recording that starts with %s" % (lines[0],))
        err = api.gcode("ACCELEROMETER_DEBUG_READ REG=0x20")
        check(err is not None and "access" in err, "register read: %s" % err)

    def test_tap(self):
        sim, api = self.sim, self.session.api
        # A tap is detected by the micro-controller
        pos = api.output_pos()
        msg_id = api.send("gcode/script", {
            "script": "LOAD_CELL_TEST_TAP TAPS=1 TIMEOUT=5"})
        wait_for(lambda: "Tap the load cell" in api.output_since(pos), 2.,
                 "tap test start")
        # Taring takes a few 100ms and the trigger is armed 250ms later
        time.sleep(1.0)
        check("Tap Detected" not in api.output_since(pos), "false trigger")
        tap_time = time.monotonic()
        sim.force_counts = 30000
        wait_for(lambda: "Tap Detected" in api.output_since(pos), 1.,
                 "tap detection")
        latency = time.monotonic() - tap_time
        sim.force_counts = 0
        res = api.wait(msg_id)
        check("error" not in res, "tap test failed: %s" % (res,))
        # The micro-controller reports the trigger within milliseconds.
        # Klippy then asks it for the reason, and that question can
        # wait behind a queued "trsync_set_timeout" for up to the
        # report interval of the trsync (75ms) when nothing else is
        # being sent, as is the case here without steppers.
        check(latency < 0.2, "tap detected after %.3fs" % (latency,))
        # A force below the trigger does not count
        pos = api.output_pos()
        msg_id = api.send("gcode/script", {
            "script": "LOAD_CELL_TEST_TAP TAPS=1 TIMEOUT=1"})
        time.sleep(1.0)
        sim.force_counts = 4000
        res = api.wait(msg_id)
        sim.force_counts = 0
        check("error" in res and "Tap Detected" not in api.output_since(pos),
              "40g counted as a tap: %s" % (res,))
        # Samples that stop arriving must abort (and not hang) a probe
        time.sleep(0.3)
        msg_id = api.send("gcode/script", {
            "script": "LOAD_CELL_TEST_TAP TAPS=1 TIMEOUT=5"})
        time.sleep(1.0)
        sim.loadcell_stalled = True
        res = api.wait(msg_id, timeout=3.)
        sim.loadcell_stalled = False
        check("error" in res and "MONITOR" in str(res["error"]),
              "stalled load cell: %s" % (res,))
        time.sleep(0.3)
        # A lost fifo response during a probe loses samples: abort
        msg_id = api.send("gcode/script", {
            "script": "LOAD_CELL_TEST_TAP TAPS=1 TIMEOUT=5"})
        time.sleep(1.0)
        sim.drop_function = 0x18
        res = api.wait(msg_id, timeout=3.)
        # (whichever of the two checks in the micro-controller notices
        # the missing samples first reports it)
        check("error" in res and ("INDX head" in str(res["error"])
                                  or "MONITOR" in str(res["error"])),
              "lost response during probe: %s" % (res,))
        time.sleep(0.3)
        # A lost request loses no samples.  The probe either carries on
        # or stops on the delay - it must not report a tap.
        pos = api.output_pos()
        msg_id = api.send("gcode/script", {
            "script": "LOAD_CELL_TEST_TAP TAPS=1 TIMEOUT=2"})
        time.sleep(1.0)
        sim.drop_function = 0x04
        res = api.wait(msg_id, timeout=4.)
        check(sim.drop_function is None, "status response dropped")
        check("error" in res and "Tap Detected" not in api.output_since(pos),
              "lost status response during probe: %s" % (res,))
        check(self.session.state()[0] == "ready", "still ready")

    def test_bus_errors(self):
        sim, api = self.sim, self.session.api
        sim.corrupt_responses = 3
        sim.drop_responses = 3
        time.sleep(0.5)
        check(sim.corrupt_responses == 0 and sim.drop_responses == 0,
              "errors were injected")
        pos = api.output_pos()
        api.gcode_ok("INDX_HEAD_STATUS")
        out = api.output_since(pos)
        check("bus errors:" in out and "bus errors: 0 timeouts, 0 bad" not in
              out, "error counters: %s" % (out,))
        check(self.session.state()[0] == "ready", "survived bus errors")
        # The same in the status, for a record of the printer: counted by
        # the micro-controller and read once a second
        def counted():
            st = api.query("indx_head")
            return st["bus_timeouts"] >= 3 and st["bus_bad_frames"] >= 3
        wait_for(counted, 3., "bus errors in the status")
        st = api.query("indx_head")
        check("bus errors: %d timeouts, %d bad frames, %d exceptions"
              % (st["bus_timeouts"], st["bus_bad_frames"],
                 st["bus_exceptions"]) in out,
              "status %s, report %s" % (st, out))
        # (The time is that at which the micro-controller found the
        # answer, and here that is a process that may be kept waiting:
        # no limit on it holds every time.  What the time is worth is
        # checked on the emulated board, where time is counted.)
        # (The first is the longest since the last report: 0 when no
        # request was answered between two of them.)
        check(0. <= st["bus_response_time"] <= st["bus_response_time_peak"]
              < 1. and st["bus_response_time_peak"], "answer times: %s"
              % (st,))
        reports = st["status_reports"]
        time.sleep(0.5)
        check(api.query("indx_head")["status_reports"] >= reports + 3,
              "status reports are counted")
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=100")
        self.wait_target(100)
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=0")
        self.wait_target(0)

    def test_emergency_stop(self):
        sim, s = self.sim, self.session
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=200")
        s.api.gcode_ok("M106 S255")
        self.wait_target(200)
        wait_for(lambda: sim.fan_pwm == 255, 2., "fan on")
        s.api.send("emergency_stop")
        wait_for(lambda: sim.target == 0 and sim.fan_pwm == 0, 0.5,
                 "heater and fan off after emergency stop")
        check(s.state()[0] == "shutdown", "klippy shutdown")
        # The head must stay off, yet stay in contact with the mcu
        count, resets = sim.requests["config"], sim.watchdog_resets
        time.sleep(2.5)
        check(sim.target == 0, "heater stays off")
        check(sim.requests["config"] > count, "mcu keeps the head off")
        check(sim.mode == "app" and sim.watchdog_resets == resets,
              "the head's firmware is kept running")

    def test_restart(self):
        # FIRMWARE_RESTART: the head firmware is still running (there
        # is no reset pin in the simulation) and must be picked up again.
        sim, s = self.sim, self.session
        starts, resets = sim.app_starts, sim.watchdog_resets
        s.firmware_restart()
        s.wait_state("ready")
        # The bus is silent while the mcu restarts: the head's watchdog
        # may have restarted the head too.
        check(sim.app_starts - starts == sim.watchdog_resets - resets,
              "head firmware started %d times after %d watchdog resets"
              % (sim.app_starts - starts, sim.watchdog_resets - resets))
        head = self.head()
        check(head["state"] == "ready", "head ready after restart")
        check(head["latched_faults"] == [] and sim.faults == 0,
              "reset cause acknowledged: %s" % (head,))
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=150")
        self.wait_target(150)

    def test_host_restart(self):
        # RESTART: klippy starts over, the micro-controller keeps its
        # configuration and (until klippy is back) keeps polling the head.
        sim, s = self.sim, self.session
        starts = sim.app_starts
        check(sim.target == 150, "heating")
        s.firmware_restart("gcode/restart")
        check(sim.target == 0, "heater off over a host restart")
        s.wait_state("ready")
        check(sim.app_starts == starts, "head firmware was not restarted")
        check(self.head()["state"] == "ready", "head ready after restart")
        check(sim.target == 0 and sim.fan_pwm == 0, "outputs start off")
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=150")
        self.wait_target(150)
        sim.force_counts = 20000
        time.sleep(0.6)
        out = self.load_cell_read()
        sim.force_counts = 0
        check("200.0g" in out, "load cell after restart: %s" % (out,))

    def test_host_gone(self):
        # The host disappears without a word while the head idles.  The
        # mcu must keep the head's firmware running, yet stop sending
        # reports: a stream of them can stall the handshake of the next
        # host session (the host takes one for the acknowledgment of its
        # first message).
        sim, s = self.sim, self.session
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=0")
        self.wait_target(0)
        starts = sim.app_starts
        s.api.close()
        s.api = None
        s.klippy.kill()
        s.klippy.wait()
        s.klippy = None
        fd = os.open(s.mcu_serial, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        def listen(duration):
            count = 0
            endtime = time.monotonic() + duration
            while time.monotonic() < endtime:
                try:
                    count += len(os.read(fd, 4096))
                except BlockingIOError:
                    time.sleep(0.005)
            return count
        try:
            check(listen(0.3) > 0, "the mcu still reports at first")
            listen(1.2)
            polls = sim.requests["fifo"]
            count = listen(0.5)
            check(count == 0, "mcu sent %d bytes to no one" % (count,))
        finally:
            os.close(fd)
        check(sim.requests["fifo"] - polls > 100,
              "the head is still polled")
        s.start_klippy()
        s.wait_state("ready")
        check(sim.mode == "app" and sim.app_starts == starts,
              "head firmware was kept running")
        check(self.head()["state"] == "ready", "head ready for the new host")
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=150")
        self.wait_target(150)

    def test_main_stall(self):
        # klippy's main thread is kept in a blocking call while the
        # nozzle heats, and the rest of klippy goes on (#548).  A heater
        # on a pin rides that out, and so does this one: the reports of
        # the head and the refresh of its target need no main thread.
        sim, s = self.sim, self.session
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=150")
        self.wait_target(150)
        stall = self.begin_main_stall()
        try:
            time.sleep(4.5)
        finally:
            self.end_main_stall(stall)
        state, msg = s.state()
        check(state == "ready", "klippy is '%s' after its main thread was"
              " kept for 4.5s while the nozzle had a target: %s"
              % (state, msg.split("\n")[0]))
        self.wait_target(150, 2.)
        # A main thread that stays away longer no longer looks after the
        # heater: 5s after its last sign (MAX_MAINTHREAD_TIME of
        # heaters.py) the target is taken from the head, without a
        # shutdown, and the head has it again once that thread is back
        stall = self.begin_main_stall()
        begin = time.monotonic()
        try:
            wait_for(lambda: sim.target == 0, 8.,
                     "heater off without the main thread")
            delay = time.monotonic() - begin
            time.sleep(1.5)
            target = sim.target
        finally:
            self.end_main_stall(stall)
        check(3.5 < delay < 6.5, "heater off %.2fs after the main thread was"
              " kept" % (delay,))
        check(target == 0, "the heater does not stay off without the main"
              " thread (target %d)" % (target,))
        state, msg = s.state()
        check(state == "ready", "klippy is '%s' after its main thread was"
              " kept until the heater was off: %s"
              % (state, msg.split("\n")[0]))
        self.wait_target(150, 2.)

    def test_host_stall(self):
        # The host stops while heating: the mcu must turn the heater off
        sim, s = self.sim, self.session
        check(sim.target == 150, "heating")
        s.klippy.send_signal(signal.SIGSTOP)
        stop_time = time.monotonic()
        wait_for(lambda: sim.target == 0, 6., "heater off after host stall")
        delay = time.monotonic() - stop_time
        check(1.5 < delay < 4.5, "heater off %.2fs after the stall" % (delay,))
        s.klippy.send_signal(signal.SIGCONT)
        wait_for(lambda: s.state()[0] == "shutdown", 3.,
                 "klippy noticing the shutdown")
        msg = s.state()[1]
        check("INDX head update" in msg, "shutdown reason: %s" % (msg,))

    def test_comm_loss(self):
        # The head stops answering while heating
        sim, s = self.sim, self.session
        s.firmware_restart()
        s.wait_state("ready")
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=180")
        self.wait_target(180)
        resets = sim.watchdog_resets
        sim.silent = True
        msg = wait_for(lambda: s.state()[0] == "shutdown" and s.state()[1],
                       3., "shutdown on communication loss")
        check("INDX head communication lost" in msg, "reason: %s" % (msg,))
        # When it answers again, the first thing it hears is "heater off"
        sim.silent = False
        wait_for(lambda: sim.target == 0, 2., "heater off after comm loss")
        check(sim.watchdog_resets == resets, "head was reached in time")

    def test_head_watchdog(self):
        # A head that hears nothing restarts itself (which also turns
        # its heater off) - klippy must stop, and start it again later.
        sim, s = self.sim, self.session
        s.firmware_restart()
        s.wait_state("ready")
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=180")
        self.wait_target(180)
        starts, resets = sim.app_starts, sim.watchdog_resets
        sim.silent = True
        wait_for(lambda: sim.watchdog_resets > resets, 2., "head watchdog")
        check(sim.target == 0 and sim.mode == "bootloader", "head restarted")
        check(s.state()[0] == "shutdown", "klippy shutdown")
        sim.silent = False
        s.firmware_restart()
        s.wait_state("ready")
        check(sim.app_starts > starts, "head firmware started again")
        check(sim.faults == 0 and self.head()["latched_faults"] == [],
              "watchdog reset acknowledged")
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=180")
        self.wait_target(180)

    def test_undeliverable(self):
        # One type of request keeps failing while the others work.
        sim, s = self.sim, self.session
        check(sim.target == 180, "heating")
        # The heater target can not be written
        sim.fail_function = 0x10
        fail_time = time.monotonic()
        msg = wait_for(lambda: s.state()[0] == "shutdown" and s.state()[1],
                       3., "shutdown when the config can not be written")
        check("INDX head communication lost" in msg, "reason: %s" % (msg,))
        check(time.monotonic() - fail_time < 2.0, "took too long")
        check(sim.target == 180, "nothing could be delivered")
        sim.fail_function = None
        wait_for(lambda: sim.target == 0, 1., "heater off once reachable")
        # The status can not be read
        s.firmware_restart()
        s.wait_state("ready")
        sim.fail_function = 0x04
        msg = wait_for(lambda: s.state()[0] == "shutdown" and s.state()[1],
                       3., "shutdown when the status can not be read")
        sim.fail_function = None
        check("INDX head communication lost" in msg, "reason: %s" % (msg,))

    def test_thermal_fault(self):
        # The head stops on a thermal fault: it resets itself into its
        # bootloader and keeps the fault latched.
        sim, s = self.sim, self.session
        s.firmware_restart()
        s.wait_state("ready")
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=220")
        self.wait_target(220)
        sim.thermal_fault()
        wait_for(lambda: s.state()[0] == "shutdown", 3., "shutdown on fault")
        starts = sim.app_starts
        s.firmware_restart()
        s.wait_state("ready")
        check(sim.app_starts == starts + 1, "head firmware started again")
        head = self.head()
        check(head["latched_faults"] == ["nozzle_max_temp"],
              "latched faults: %s" % (head["latched_faults"],))
        check(sim.faults == head_sim.FAULT_NOZZLE_MAX_TEMP,
              "thermal fault left latched (0x%x)" % (sim.faults,))
        err = s.api.gcode("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=200")
        check(err is not None and "thermal fault" in err,
              "heating allowed after a thermal fault: %s" % (err,))
        time.sleep(0.3)
        check(sim.target == 0, "head heated after a thermal fault")
        # A fault that comes right back keeps the heater locked
        sim.sticky_faults = head_sim.FAULT_NOZZLE_MAX_TEMP
        err = s.api.gcode("INDX_HEAD_CLEAR_FAULTS")
        check(err is not None and "still reports" in err,
              "persisting fault cleared: %s" % (err,))
        err = s.api.gcode("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=200")
        check(err is not None and "thermal fault" in err,
              "heating allowed with a persisting fault: %s" % (err,))
        check(s.state()[0] == "ready", "still ready")
        sim.sticky_faults = 0
        s.api.gcode_ok("INDX_HEAD_CLEAR_FAULTS")
        check(sim.faults == 0, "faults cleared on the head")
        # The heater's control can not be replaced
        err = s.api.gcode("PID_CALIBRATE HEATER=nozzle TARGET=200")
        check(err is not None and "regulates" in err,
              "PID_CALIBRATE: %s" % (err,))
        check(sim.target == 0 and s.state()[0] == "ready", "still ready")
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=200")
        self.wait_target(200)
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=0")
        self.wait_target(0)

    def run(self):
        tests = [
            self.test_startup, self.test_temperatures, self.test_heating,
            self.test_fan, self.test_nozzle_and_leds, self.test_loadcell,
            self.test_accelerometer, self.test_tap, self.test_bus_errors, self.test_emergency_stop,
            self.test_restart, self.test_host_restart, self.test_host_gone,
            self.test_main_stall, self.test_host_stall,
            self.test_comm_loss, self.test_head_watchdog,
            self.test_undeliverable,
            self.test_thermal_fault]
        failed = 0
        try:
            for test in tests:
                name = test.__name__
                if self.args.only and self.args.only not in name:
                    if name != "test_startup":
                        continue
                start = time.monotonic()
                try:
                    test()
                except TestFailure as e:
                    failed += 1
                    print("FAIL %s: %s" % (name, e))
                    if name == "test_startup" or self.args.stop:
                        break
                else:
                    print("ok   %s (%.1fs)" % (name, time.monotonic() - start))
                sys.stdout.flush()
        finally:
            self.session.stop()
            self.sim.stop()
        return failed

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mcu", required=True,
                        help="klipper.elf built for the linux process mcu")
    parser.add_argument("--python", default=sys.executable,
                        help="python interpreter for klippy")
    parser.add_argument("--workdir", help="directory for logs and sockets")
    parser.add_argument("--only", help="only run tests matching this text")
    parser.add_argument("--stop", action="store_true",
                        help="stop at the first failure")
    args = parser.parse_args()
    args.mcu = os.path.abspath(args.mcu)
    workdir = args.workdir
    if workdir is None:
        workdir = tempfile.mkdtemp(prefix="indx_sim_")
    os.makedirs(workdir, exist_ok=True)
    failed = Tests(args, workdir).run()
    print("%s - logs are in %s" % ("FAILED" if failed else "PASSED", workdir))
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
