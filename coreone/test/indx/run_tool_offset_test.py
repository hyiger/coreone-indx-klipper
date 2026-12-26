#!/usr/bin/env python3
# Run the INDX tool offset calibration against a simulated machine
#
# As run_toolchanger_test.py, with more of a machine: a bed that the
# nozzle can touch (the load cell of head_sim.py feels it), nozzles
# that are not quite where the head is, and the tool offset sensor of
# sensor_sim.py with a coil that sees the nozzle pass.
#
#   run_tool_offset_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import glob, json, os, re, subprocess, sys, threading, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import machine_sim, run_toolchanger_test, sensor_sim, telemetry_test
from run_sim_test import Session, TestFailure, check, wait_for

TELEMETRY_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..",
                                              "telemetry"))
TOOLS = (0, 1, 2)
# Where the nozzles are relative to the head
NOZZLE_OFFSETS = [(0.14, -0.10, 0.), (-0.16, 0.20, -0.12),
                  (0.05, 0.08, 0.08), (0., 0., 0.)]
NOMINAL_SENSOR = (257., 9.)
XY_TOLERANCE = 0.035
# A sensor that is kept waiting, for a test: how often and for how long
STALL_PERIOD = 0.3
STALL_TIME = 0.05
Z_TOLERANCE = 0.03
# The motors of the simulated machine make steps of 0.04mm, which puts
# the head up to 0.02mm from where it was sent, in X and in Y. Two
# nozzles that are sent to the same place can be 0.04mm apart for that
# alone; the rest is for the error of the offsets (checked on its own)
PLACE_TOLERANCE = 0.04 + 0.015
# How far a nozzle gets into the bed before the probe stops it
PROBE_DEPTH = 0.06
# Where a measurement leaves the head: the middle of the travel in X and Y
# (sim_toolchanger.cfg)
END_POSITION = ((-1. + 262.) / 2., (-34.5 + 208.) / 2.)

Z_HOMING = """endstop_pin: probe:z_virtual_endstop
position_min: -2
homing_speed: 4
second_homing_speed: 2
homing_retract_dist: 1
"""

# The printer config: sim_toolchanger.cfg with a Z that homes with the
# nozzle, the sections of sim_tool_offset.cfg and docks that are known
def build_config(cfg):
    with open(os.path.join(TEST_DIR, "sim_tool_offset.cfg")) as f:
        extra = f.read()
    old = "endstop_pin: gpio15\nposition_endstop: 0\n"
    marker = "# (the last section"
    check(old in cfg and marker in cfg, "sim_toolchanger.cfg changed")
    cfg = cfg.replace(old, Z_HOMING).replace(marker, extra + "\n" + marker)
    # Nozzles are only cleaned where a test asks for it
    old = "[indx_nozzle_cleaner]\n"
    check(old in cfg, "sim_toolchanger.cfg changed")
    cfg = cfg.replace(old, old + "clean_before_measuring: False\n")
    for i, x in enumerate(machine_sim.NOMINAL_DOCK_X[:len(NOZZLE_OFFSETS)]):
        cfg += "dock%d_position: %.1f, %.1f\n" % (
            i, x, machine_sim.NOMINAL_DOCK_Y)
    return cfg

class OffsetSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

# How a probe ends that did not get its load cell samples in time
LATE_SAMPLES = ["Trigger analog error: MONITOR",
                "Lost communication with the INDX head",
                "Load cell sensor reported errors while probing"]
# The micro-controller reads the samples of the head every 2ms, and a
# probe gives up when it got none for 11ms to 14ms. That does not happen
# unless the simulated head sees 6ms or more between two reads (it notes
# the longest such time). Such a wait is needed for the simulation to be
# at fault, but it does not prove it: there are waits without harm, when
# no probe waits for samples or when it is the process of the
# micro-controller that is kept waiting (its clock stands still then).
LATE_GAP = 0.006

def mean(values):
    return sum(values) / len(values)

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

class Tests(run_toolchanger_test.Tests):
    def __init__(self, args, workdir, session_class=OffsetSession):
        link = os.path.join(workdir, "canfd")
        run_toolchanger_test.Tests.__init__(
            self, args, workdir, session_class=session_class,
            mcu_env={"CANFD_PORT_DEVICE": link}, dock_errors=[(0., 0.)] * 8)
        machine = self.machine
        machine.nozzle_offsets = (NOZZLE_OFFSETS + [(0., 0., 0.)] * 8)[:8]
        self.sim.force_func = machine.nozzle_force
        self.sensor = sensor_sim.SensorSim(link, signal=machine.coil_signal,
                                           clock_lag=machine.clock_lag)
        self.sensor.start()
        self.log_state = None
        self.home_height = 0.
        self.home_error = [0., 0.]
        self.calibration_home_error = [0., 0.]
        self.sensor_found = None
        self.found_average = [0., 0.]
        self.offset_moved = {}
        self.max_moved = 0.
        self.errors = {}
        self.late_probes = 0
        self.late_gap = self.probe_gap = 0.
    def sensor_status(self):
        return self.session.api.query("tool_offset_sensor")
    def offset_status(self):
        return self.session.api.query("indx_tool_offset")
    def wait_sensor(self, state, timeout=10.):
        wait_for(lambda: self.sensor_status()['state'] == state, timeout,
                 "sensor state '%s' (it is '%s')"
                 % (state, self.sensor_status()['state']))
    # What klippy logged since the last call
    def take_log(self):
        text, self.log_state = read_log(self.session.log_path,
                                        self.log_state)
        return text
    def run_script(self, script, timeout=60.):
        api = self.session.api
        pos = api.output_pos()
        err = api.gcode(script, timeout)
        return err, api.output_since(pos)
    # How often the bed was probed at each place (the line of the Z
    # probes is at Y20; the sensor is somewhere else)
    def bed_probe_counts(self, out):
        counts = {}
        for x, y in re.findall(r"probe: at ([-0-9.]+),([-0-9.]+) bed will",
                               out):
            if abs(float(y) - 20.) < 1.:
                counts[x] = counts.get(x, 0) + 1
        return counts
    # Keep the largest deviations, for the report at the end
    def note_error(self, what, got, expected):
        error = max([abs(g - e) for g, e in zip(got, expected)])
        self.errors[what] = max(self.errors.get(what, 0.), error)
    def nozzle(self):
        self.session.api.gcode_ok("M400")
        time.sleep(0.05)
        return self.machine.nozzle_position()
    def true_offsets(self, tools=TOOLS):
        offsets = [self.machine.nozzle_offsets[t] for t in tools]
        average = [mean([o[axis] for o in offsets]) for axis in range(2)]
        return offsets, average

    def test_sensor(self):
        api, sensor = self.session.api, self.sensor
        self.session.wait_state("ready")
        self.wait_checked()
        # The bootloader of the sensor gets a node id and is told to
        # start, and then the application gets its id and is configured
        self.wait_sensor("ready")
        status = self.sensor_status()
        check(sensor.app_starts == 1 and sensor.allocations == 2,
              "%d starts, %d allocations" % (sensor.app_starts,
                                             sensor.allocations))
        check(sensor.config_log and sensor.config_log[0] == (False, False),
              "first configuration %s" % (sensor.config_log[:1],))
        check(status['node_id'] == 1 and not status['measuring'],
              "status %s" % (status,))
        err, out = self.run_script("TOOL_OFFSET_SENSOR_STATUS")
        check(err is None and "Tool offset sensor: ready" in out
              and sensor_sim.cy.TOS_NAME in out and "bus: ok" in out,
              "status report: %s %s" % (err, out))
        # It watches the heartbeat of the master
        time.sleep(4.)
        status = self.sensor_status()
        check(sensor.master_heartbeats >= 6 and not sensor.faults
              and status['state'] == "ready" and not status['faults'],
              "after 4s: %d heartbeats, faults %x, status %s"
              % (sensor.master_heartbeats, sensor.faults, status))
        # A sensor that waits in its bootloader is started
        sensor.boot = "wait"
        sensor.reset()
        wait_for(lambda: sensor.app_starts == 2, 10., "the second start")
        self.wait_sensor("ready")
        check(sensor_sim.cy.COMMAND_START_APPLICATION in sensor.commands,
              "commands %s" % (sensor.commands,))
        # One without firmware is reported (it can not be helped here)
        sensor.boot = "none"
        sensor.reset()
        self.wait_sensor("no_firmware")
        sensor.boot = "auto"
        sensor.reset()
        self.wait_sensor("ready")
        # Unplugged and back
        sensor.silent = True
        self.wait_sensor("offline")
        sensor.silent = False
        self.wait_sensor("ready")
        wait_for(lambda: "heartbeat_missing" in self.sensor_status()['faults'],
                 3., "the sensor reporting that it missed the master")
        starts = sensor.app_starts
        sensor.reset()
        wait_for(lambda: sensor.app_starts > starts, 10., "the restart")
        self.wait_sensor("ready")
        check(not self.sensor_status()['faults'],
              "faults %s" % (self.sensor_status()['faults'],))
        check(self.session.state()[0] == "ready", "klippy still ready")

    # Homing puts the head where klippy believes it to be, give or
    # take a step: what is left is seen by every nozzle alike, as if
    # the sensor were somewhere else. (Compared is where klippy has
    # the motors, which is up to half a step from where it sent the
    # head.)
    def home(self):
        self.session.api.gcode_ok("G28 X Y", 60.)
        self.note_home_error()
        check(max([abs(e) for e in self.home_error]) < 0.05,
              "after homing the head is off by %.3f, %.3f"
              % tuple(self.home_error))
    def note_home_error(self):
        api = self.session.api
        api.gcode_ok("G1 X100 Y100 F12000")
        api.gcode_ok("M400")
        time.sleep(0.05)
        err, out = self.run_script("GET_POSITION")
        m = re.search(r"kinematic: X:([-0-9.]+) Y:([-0-9.]+)", out)
        check(err is None and m is not None,
              "GET_POSITION: %s\n%s" % (err, out))
        self.home_error = [real - float(believed) for real, believed in
                           zip(self.machine.position(), m.groups())]
    # What homing has moved by since the sensor was found
    def home_moved(self):
        return [now - before for now, before
                in zip(self.home_error, self.calibration_home_error)]
    # A home can end a step of each motor from where the one before it
    # did, which is 0.04mm of Y, and it does so in one run of a few. So
    # that every run has offsets that are measured after such a home,
    # klippy is told that the head is two steps further that way than
    # it is.
    def shift_home(self, dist=0.08):
        api = self.session.api
        if self.home_moved()[1] < 0.:
            dist = -dist
        y = api.query("toolhead")['position'][1]
        api.gcode_ok("SET_KINEMATIC_POSITION Y=%.3f SET_HOMED=xy"
                     % (y - dist,))
        self.note_home_error()
    # The load cell probe gives up when samples come late or get lost,
    # as it should. A simulation is not a real-time system: now and
    # then the micro-controller or the simulated head is kept waiting
    # for 10ms and more (on a virtual machine, for one, when it gets no
    # CPU). A command that ends that way is run again, and counted - but
    # only if the simulated head was kept waiting during it: a probe
    # that gives up while the head was asked for its samples in time is
    # a failure. (A calibration measures a tool again by itself after
    # such an end, once: it is run again when that was not enough.)
    def run_probing(self, func):
        for attempt in range(3):
            self.sim.max_fifo_gap = 0.
            err, out = func()
            gap = self.sim.max_fifo_gap
            if err is None:
                self.probe_gap = max(self.probe_gap, gap)
            if (err is None or gap < LATE_GAP
                or not any([msg in err for msg in LATE_SAMPLES])):
                break
            self.late_probes += 1
            self.late_gap = max(self.late_gap, gap)
        return err, out
    # For what a test does while a command runs: wait for something
    # that the command leads to, but not for longer than it runs
    def wait_while_running(self, cond, ended):
        while not cond():
            if ended.wait(0.05):
                return False
        return True
    def home_z(self):
        api = self.session.api
        def home_z():
            # (homing that fails turns the motors off)
            if 'x' not in api.query("toolhead")['homed_axes']:
                self.home()
            api.gcode_ok("G1 X100 Y100 F12000")
            return api.gcode("G28 Z", 60.), None
        err, out = self.run_probing(home_z)
        if err is not None:
            raise TestFailure("'G28 Z' failed: %s" % (err,))
    def test_homing(self):
        api = self.session.api
        self.home()
        api.gcode_ok("T0", 60.)
        # Z homes with the nozzle on the bed
        self.home_z()
        api.gcode_ok("G1 Z2 F600")
        x, y, height = self.nozzle()
        # (the load cell triggers when the nozzle already presses on
        # the bed - a nozzle is a little lower than its Z)
        check(-PROBE_DEPTH < height - 2. < 0.,
              "the nozzle is %.3fmm above the bed and not 2" % (height,))
        self.home_height = height
        # A probe result is for the place of the nozzle, not of the tool
        # head: what probes a list of points (a bed mesh) goes by it to
        # put the nozzle on them, and notes the heights for those places
        offset = self.changer()['offsets'][0]
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=0 X=2 Y=-1")
        api.gcode_ok("G1 X100 Y100 Z2 F6000")
        err, out = self.run_probing(lambda: self.run_script("PROBE"))
        check(err is None, "probing failed: %s" % (err,))
        pos = api.query("probe")['last_probe_position']
        check(run_toolchanger_test.near(pos[:2], (100., 100.), 0.001),
              "probed at %s with the nozzle at 100, 100" % (pos,))
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=0 X=%.6f Y=%.6f"
                     % tuple(offset[:2]))
        api.gcode_ok("G1 Z2 F600")
        self.check_clean()

    # The record for Grafana (coreone/telemetry): the collector reads this
    # Klipper while a tool is changed, and what the dashboard asks for
    # has to be in what it wrote
    def test_telemetry(self):
        api = self.session.api
        sink = telemetry_test.UdpSink()
        cmd = [sys.executable, os.path.join(TELEMETRY_DIR,
                                            "klipper_telemetry.py"),
               "--socket", self.session.api_path, "--interval", "0.25",
               "--printer", "simulated one", "--udp", sink.address]
        # (to look at the dashboard: a server to write this record to)
        influx = os.environ.get("TELEMETRY_TEST_INFLUX")
        if influx:
            cmd += ["--influx", influx, "--database", "klipper"]
        lines = []
        def take():
            lines.extend(sink.lines())
        log = open(os.path.join(self.session.workdir, "telemetry.log"), "w")
        proc = subprocess.Popen(cmd, stderr=log)
        try:
            for script in ("M104 S60", "G4 P1500", "T1", "G4 P1500", "T0",
                           "M104 S0", "G4 P1500"):
                errors = []
                thread = threading.Thread(
                    target=lambda: errors.append(api.gcode(script, 60.)))
                thread.start()
                while thread.is_alive():
                    take()
                check(errors == [None], "'%s' failed: %s" % (script, errors))
                check(proc.poll() is None, "the collector ended")
            changer = self.changer()
            head = api.query("indx_head")
        finally:
            proc.terminate()
            proc.wait()
            log.close()
        take()
        try:
            points = telemetry_test.merge_lines(lines)
        except SystemExit as e:
            raise TestFailure(str(e))
        series = {}
        for key in sorted(points, key=lambda k: k[2]):
            measurement, tags, timestamp = key
            check(dict(tags).get('printer') == "simulated one",
                  "tags %s" % (tags,))
            series.setdefault(measurement, []).append(points[key])
        def values(measurement, field):
            return [p[field] for p in series.get(measurement, [])
                    if field in p]
        # The tool changes, each once, as the tool changer reports them
        changes = [(p['from_tool'], p['to_tool'], p['completed'])
                   for p in series.get("klipper_indx_tool_change", [])]
        check(changes == [(0., 1., 1.), (1., 0., 1.)],
              "tool changes in the record: %s" % (changes,))
        last = series["klipper_indx_tool_change"][-1]
        check(all([abs(last[k] - changer['last_change'][k]) < 1e-6
                   for k in ('duration', 'park_time', 'pickup_time')]),
              "the last change: %s, not %s" % (last, changer['last_change']))
        tools = values("klipper_indx_toolchanger", "tool")
        check(tools[0] == 0. and tools[-1] == 0. and 1. in tools
              and -1. in tools, "tools %s" % (sorted(set(tools)),))
        counts = values("klipper_indx_toolchanger", "stats_changes")
        check(counts[-1] == counts[0] + 2 == changer['stats']['changes'],
              "counted changes: %s to %s" % (counts[0], counts[-1]))
        # The head: its temperature and its bus
        temps = values("klipper_indx_head", "nozzle_temp")
        check(len(temps) > 40 and max(temps) > min(temps) + 5.
              and max(temps) < 70., "nozzle temperatures %.1f to %.1f in"
              " %d samples" % (min(temps), max(temps), len(temps)))
        reports = values("klipper_indx_head", "status_reports")
        check(reports == sorted(reports) and reports[-1] > reports[0] + 100,
              "status reports: %s to %s" % (reports[0], reports[-1]))
        answers = values("klipper_indx_head", "bus_response_time")
        # (in seconds; a simulated micro-controller that is kept waiting
        # finds an answer late, so there is no closer limit to check)
        check(0. < max(answers) <= head['bus_response_time_peak'] < 1.,
              "answers of up to %.6fs, %.6fs since the start"
              % (max(answers), head['bus_response_time_peak']))
        check(values("klipper_collector", "connected")
              == [1.] * len(series["klipper_collector"]), "connected")
        # The dashboard
        with open(os.path.join(TELEMETRY_DIR, "grafana", "dashboards",
                               "klipper-indx.json")) as f:
            dashboard = json.load(f)
        queries = [(panel['title'], target['query'])
                   for panel in dashboard['panels']
                   for target in panel.get('targets', [])]
        check(len(queries) > 25, "%d queries" % (len(queries),))
        for title, query in queries:
            match = re.match(r'^SELECT (.*) FROM "([^"]+)" WHERE'
                             r' \("printer" =~ /\^\$printer\$/\)'
                             r' AND \$timeFilter', query)
            check(match is not None, "'%s' asks: %s" % (title, query))
            fields = re.findall(r'"([^"]+)"', match.group(1))
            check(fields, "'%s' asks for nothing: %s" % (title, query))
            for field in fields:
                check(values(match.group(2), field),
                      "'%s' asks for '%s' of %s, which is not in the record"
                      % (title, field, match.group(2)))
        self.check_clean()

    def parse_measured(self, out):
        m = re.search(r"The nozzle is at x=(-?[0-9.]+) y=(-?[0-9.]+)", out)
        check(m is not None, "no result in: %s" % (out,))
        return float(m.group(1)), float(m.group(2))
    def expected_measured(self, tool, sensor_position=NOMINAL_SENSOR):
        return [o + assumed - real + e for o, assumed, real, e in zip(
            self.machine.nozzle_offsets[tool], sensor_position,
            machine_sim.SENSOR_POSITION, self.home_error)]
    def test_measure(self):
        api, sensor = self.session.api, self.sensor
        # Not with a sensor that has no firmware
        sensor.boot = "none"
        sensor.reset()
        self.wait_sensor("no_firmware")
        err, out = self.run_script("INDX_TOOL_OFFSET_MEASURE")
        check(err is not None and "firmware" in err,
              "measuring without sensor firmware: %s" % (err,))
        sensor.boot = "auto"
        sensor.reset()
        self.wait_sensor("ready")
        sensor.config_log = []
        self.take_log()
        api.gcode_ok("M104 S50")
        err, out = self.run_probing(
            lambda: self.run_script("INDX_TOOL_OFFSET_MEASURE"))
        check(err is None, "measuring failed: %s" % (err,))
        measured = self.parse_measured(out)
        expected = self.expected_measured(0)
        self.note_error("nozzle from sensor", measured, expected)
        # (A simulated sensor that is not served in time takes a sample
        # late, of a nozzle that has moved on.  That is the simulation's
        # fault, and it shows here if it mattered.)
        check(run_toolchanger_test.near(measured, expected, XY_TOLERANCE),
              "measured %.3f, %.3f - the nozzle is at %.3f, %.3f (the"
              " simulated sensor was up to %.3fs late with a sample)"
              % (measured + tuple(expected) + (sensor.max_sample_delay,)))
        # The sensor measured, with the right channel, and is off again
        check((False, True) in sensor.config_log
              and (True, False) not in sensor.config_log
              and sensor.config_log[-1] == (False, False)
              and not self.sensor_status()['measuring'],
              "sensor configurations %s" % (sensor.config_log[-4:],))
        # The heater was off for it, and is on again
        check(api.query("extruder")['target'] == 50.,
              "target %s" % (api.query("extruder")['target'],))
        api.gcode_ok("M104 S0")
        # The sweeps were compared with the motion as it was planned,
        # and the sample period is the real one, not what the sensor
        # believes. (Only the median is checked: the simulated
        # micro-controller's clock stands still while its process is
        # kept waiting and makes up for that afterwards, which can
        # spoil one sweep - that one then has a low confidence and is
        # repeated.)
        log = self.take_log()
        sweeps = re.findall(r"sweep \d+ along (\w) at .*samples every"
                            r" ([0-9.]+)s, (\w+) motion", log)
        check(len(sweeps) >= 2 and all([s[2] == "planned" for s in sweeps]),
              "sweeps %s" % (sweeps,))
        period = sensor_sim.SAMPLE_PERIOD_US * 1e-6 * sensor.clock_scale
        fitted = sorted([float(s[1]) for s in sweeps])[len(sweeps) // 2]
        check(abs(fitted / period - 1.) < 0.002,
              "sample periods %s, really %.6f" % (sweeps, period))
        # The head is not left above the sensor, in front of the bin, but
        # where a home may start: in the middle of X and Y
        x, y, height = self.nozzle()
        check(abs(x - END_POSITION[0]) < 2. and abs(y - END_POSITION[1]) < 2.
              and height > 3., "the nozzle is left at %.1f, %.1f, %.2f above"
              " what is below it" % (x, y, height))
        # Lost samples: the sweep is made again
        done = threading.Event()
        def lose_frames():
            wait_for(lambda: sensor.config_log[-1] == (False, True), 30.,
                     "the start of the sensor")
            time.sleep(1.5)
            sensor.drop_data_frames = 2
            done.set()
        def measure_losing_frames():
            done.clear()
            thread = threading.Thread(target=lose_frames)
            thread.start()
            res = self.run_script("INDX_TOOL_OFFSET_MEASURE")
            thread.join()
            return res
        err, out = self.run_probing(measure_losing_frames)
        check(err is None and done.is_set(),
              "measuring with lost samples failed: %s" % (err,))
        measured = self.parse_measured(out)
        check(run_toolchanger_test.near(measured, expected, XY_TOLERANCE),
              "measured %.3f, %.3f after lost samples" % measured)
        check("were lost" in self.take_log(), "no lost samples noticed")
        # A simulation that is kept waiting (which a loaded computer does
        # to it at times): the sensor then takes its samples late, of a
        # nozzle that has moved on by a millimeter or more.  They have to
        # be of where the nozzle was when they were due, or it is the
        # simulation that puts the result off.
        delay = sensor.max_sample_delay
        sensor.stall_period, sensor.stall_time = STALL_PERIOD, STALL_TIME
        err, out = self.run_probing(
            lambda: self.run_script("INDX_TOOL_OFFSET_MEASURE"))
        sensor.stall_period = 0.
        check(err is None, "measuring with a late sensor failed: %s" % (err,))
        check(sensor.max_sample_delay > STALL_TIME / 2.,
              "the sensor was not late (%.3fs)" % (sensor.max_sample_delay,))
        sensor.max_sample_delay = delay
        measured = self.parse_measured(out)
        self.note_error("nozzle from a late sensor", measured, expected)
        check(run_toolchanger_test.near(measured, expected, XY_TOLERANCE),
              "measured %.3f, %.3f with a sensor that is late - the nozzle"
              " is at %.3f, %.3f" % (measured + tuple(expected)))
        # A nozzle that is too hot for the sensor
        api.gcode_ok("M109 S120", 60.)
        err, out = self.run_script("INDX_TOOL_OFFSET_MEASURE")
        check(err is not None and "too hot" in err,
              "measuring a hot nozzle: %s" % (err,))
        self.check_clean()

    # A calibration puts what its nozzles have in common down to the
    # sensor only when that is a lot (sensor_position_update), as it is
    # the first time. After that the sensor stays where it was found,
    # and an offset that is measured after another home comes with
    # what that home ended off by.
    def check_offsets(self, tools=TOOLS, measured=None):
        if measured is None:
            measured = tools
        offsets = self.changer()['offsets']
        position = self.offset_status()['sensor_position']
        found = (self.sensor_found is None
                 or not run_toolchanger_test.near(position, self.sensor_found,
                                                  0.0005))
        if found:
            check(set(tools) <= set(measured),
                  "the sensor was found with tools %s, checked are %s"
                  % (measured, tools))
            self.sensor_found = list(position)
            self.found_average = self.true_offsets(measured)[1]
            self.calibration_home_error = list(self.home_error)
            self.offset_moved = {}
        moved = self.home_moved()
        self.max_moved = max([self.max_moved] + [abs(m) for m in moved])
        for tool in measured:
            self.offset_moved[tool] = moved
        true, average = self.true_offsets(tools)[0], self.found_average
        for tool, real in zip(tools, true):
            got = offsets[tool]
            tool_moved = self.offset_moved.get(tool, [0., 0.])
            expected = [r - a + m
                        for r, a, m in zip(real, average, tool_moved)]
            self.note_error("nozzle from nozzle", got[:2], expected)
            check(run_toolchanger_test.near(got[:2], expected, XY_TOLERANCE),
                  "tool %d: offset %s, the nozzle is at %s (average %s,"
                  " homing moved by %s)"
                  % (tool, got, real, average, tool_moved))
            z = got[2] - offsets[tools[0]][2]
            check(abs(z - (real[2] - true[0][2])) < Z_TOLERANCE,
                  "tool %d: Z offset %.3f, the nozzle is at %.3f"
                  % (tool, z, real[2] - true[0][2]))
        if found:
            # What the nozzles have in common was put down to the
            # sensor, and with it what homing was off by
            expected = [real - a - e for real, a, e in
                        zip(machine_sim.SENSOR_POSITION, average,
                            self.home_error)]
            self.note_error("sensor position", position, expected)
            check(run_toolchanger_test.near(position, expected,
                                            XY_TOLERANCE),
                  "sensor at %s, expected %s (homing was off by %s)"
                  % (position, expected, self.home_error))
        return offsets
    def test_calibrate(self):
        api = self.session.api
        # (the nozzle is at 120C: it is cooled to the probing
        # temperature first, with the fan)
        fan_seen = []
        done = threading.Event()
        def watch_fan():
            while not done.is_set():
                fan_seen.append(api.query("fan")['speed'])
                time.sleep(0.2)
        def calibrate():
            api.gcode_ok("T0", 60.)
            api.gcode_ok("M109 S120", 60.)
            del fan_seen[:]
            done.clear()
            thread = threading.Thread(target=watch_fan)
            thread.start()
            try:
                return self.run_script("INDX_TOOL_OFFSET_CALIBRATE"
                                       " TOOLS=0,1,2", 600.)
            finally:
                done.set()
                thread.join()
        err, out = self.run_probing(calibrate)
        check(err is None, "calibration failed: %s\n%s" % (err, out))
        check(max(fan_seen) == 1. and fan_seen[-1] == 0.,
              "fan speeds %s" % (sorted(set(fan_seen)),))
        counts = self.bed_probe_counts(out)
        check(1 in counts.values(), "the bed is probed once at a place: %s"
              % (counts,))
        offsets = self.check_offsets()
        # A tool that was not measured stays where it was: its offset
        # follows the sensor, which was found in another place
        position = self.offset_status()['sensor_position']
        moved = [new - old for new, old in zip(position, NOMINAL_SENSOR)]
        check(offsets[0][2] == 0. and offsets[3][2] == 0.
              and run_toolchanger_test.near(offsets[3][:2], moved, 0.001),
              "offsets %s, sensor moved by %s" % (offsets, moved))
        # The tool that was in the head is back in it, with the target
        # that it had
        status = self.changer()
        check(status['tool'] == 0 and status['targets'][:3] == [120., 0., 0.]
              and api.query("extruder")['target'] == 120.,
              "after the calibration: %s, heater target %s"
              % (status, api.query("extruder")['target']))
        api.gcode_ok("M104 S0")
        check(not self.offset_status()['running'], "still running")
        # The same g-code position is the same place for every nozzle
        places = []
        for tool in TOOLS:
            api.gcode_ok("T%d" % (tool,), 60.)
            api.gcode_ok("G1 X120 Y60 Z1.5 F9000")
            places.append(self.nozzle())
        for tool, place in zip(TOOLS, places):
            check(run_toolchanger_test.near(place[:2], places[0][:2],
                                            PLACE_TOLERANCE)
                  and abs(place[2] - places[0][2]) < Z_TOLERANCE
                  and abs(place[2] - 1.5) < 0.08,
                  "nozzle %d is at %.3f, %.3f, %.3f - nozzle 0 at"
                  " %.3f, %.3f, %.3f" % ((tool,) + place + places[0]))
        # Homing Z with a nozzle that is longer or shorter
        for tool in (1, 2):
            api.gcode_ok("T%d" % (tool,), 60.)
            self.home_z()
            api.gcode_ok("G1 Z2 F600")
            x, y, height = self.nozzle()
            check(abs(height - self.home_height) < Z_TOLERANCE,
                  "nozzle %d is %.3fmm above the bed, nozzle 0 was %.3f"
                  % (tool, height, self.home_height))
        self.check_clean()

    def test_save(self):
        offsets = self.changer()['offsets']
        position = self.offset_status()['sensor_position']
        sensor = self.sensor
        starts = sensor.app_starts, sensor.allocations
        self.session.firmware_restart("gcode/script",
                                      {"script": "SAVE_CONFIG"})
        self.session.wait_state("ready")
        status = self.wait_checked()
        # (klippy restarts, the micro-controller and the sensor do not:
        # the sensor is taken over with the node id that it has)
        self.wait_sensor("ready")
        check((sensor.app_starts, sensor.allocations) == starts,
              "the sensor started over: %d starts, %d allocations, were %s"
              % (sensor.app_starts, sensor.allocations, starts))
        self.log_state = None
        self.take_log()
        check(status['tool'] == 2
              and run_toolchanger_test.near(
                  sum(status['offsets'], []), sum(offsets, []), 0.001),
              "offsets after a restart: %s, were %s" % (status, offsets))
        check(run_toolchanger_test.near(
            self.offset_status()['sensor_position'], position, 0.001),
            "sensor position after a restart: %s, was %s"
            % (self.offset_status()['sensor_position'], position))
        self.home()
        self.shift_home()
        self.home_z()
        # Measured from where the sensor is now known to be, a nozzle
        # is where its offset says - but for what homing does: the head
        # was homed again, and that can end a step from where it did
        # when the sensor was found
        err, out = self.run_probing(
            lambda: self.run_script("INDX_TOOL_OFFSET_MEASURE"))
        check(err is None, "measuring failed: %s" % (err,))
        measured = self.parse_measured(out)
        moved = self.home_moved()
        expected = [o + m for o, m in zip(offsets[2], moved)]
        self.note_error("nozzle after a restart", measured, expected)
        check(run_toolchanger_test.near(measured, expected, XY_TOLERANCE),
              "measured %.3f, %.3f - the offset is %s, and homing moved by"
              " %.3f, %.3f" % (measured + (offsets[2],) + tuple(moved)))
        self.check_clean()

    def test_outlier(self):
        api, machine = self.session.api, self.machine
        # A nozzle that is not seated: all tools are measured again,
        # and by then it is fine
        good = list(machine.nozzle_offsets)
        done, ended = threading.Event(), threading.Event()
        def calibrate():
            api.gcode_ok("T2", 60.)
            machine.nozzle_offsets[2] = (good[2][0] + 0.7,) + good[2][1:]
            done.clear()
            ended.clear()
            pos = api.output_pos()
            def reseat():
                if self.wait_while_running(
                        lambda: "Measuring all tools again"
                        in api.output_since(pos), ended):
                    machine.nozzle_offsets[2] = good[2]
                    done.set()
            thread = threading.Thread(target=reseat)
            thread.start()
            try:
                return self.run_script("G427", 600.)
            finally:
                ended.set()
                thread.join()
                machine.nozzle_offsets[2] = good[2]
        err, out = self.run_probing(calibrate)
        check(err is None and done.is_set(),
              "calibration failed: %s\n%s" % (err, out))
        check("Tool 2 is the furthest off" in out, "no outlier in: %s" % (out,))
        # (every tool that has a dock was measured)
        self.check_offsets(tools=(0, 1, 2, 3))
        check(self.changer()['tool'] == 2, "tool %s" % (self.changer(),))
        self.check_clean()

    def test_cleaned(self):
        api = self.session.api
        # The nozzles are purged and wiped before they are measured, and
        # the bed is probed three times at each place
        before = {}
        def calibrate():
            api.gcode_ok("T2", 60.)
            self.take_cleaner()
            before.update(api.query("indx_nozzle_cleaner")['sequence_counts'])
            return self.run_script("INDX_TOOL_OFFSET_CALIBRATE TOOLS=0,1"
                                   " CLEAN=1 SAMPLES=3", 900.)
        err, out = self.run_probing(calibrate)
        check(err is None, "calibration failed: %s\n%s" % (err, out))
        counts = self.bed_probe_counts(out)
        check(len(counts) >= 2 and all([c % 3 == 0
                                        for c in counts.values()]),
              "three samples at each place: %s" % (counts,))
        purged, strokes = self.take_cleaner()
        counts = api.query("indx_nozzle_cleaner")['sequence_counts']
        # (once per tool and pass: a pass may be repeated)
        cleaned = counts['purge_clean'] - before['purge_clean']
        check(cleaned >= 2 and cleaned % 2 == 0
              and abs(purged - 25. * cleaned) < 0.1 * cleaned
              and strokes == 24 * cleaned
              and counts['deep_clean'] - before['deep_clean'] == cleaned
              and counts['exit_cleaner'] - before['exit_cleaner'] == cleaned,
              "%d nozzles cleaned: %.2fmm purged, %d strokes, %s (were %s)"
              % (cleaned, purged, strokes, counts, before))
        # (tool 2 has what it was given before)
        self.check_offsets(measured=(0, 1))
        status = self.changer()
        check(status['tool'] == 2 and status['targets'] == [0.] * 8
              and api.query("extruder")['target'] == 0.,
              "after the calibration: %s, heater target %s"
              % (status, api.query("extruder")['target']))
        check(not self.offset_status()['running'], "still running")
        self.check_clean()

    def test_failure(self):
        api, sensor = self.session.api, self.sensor
        before = self.changer()['offsets']
        position = self.offset_status()['sensor_position']
        # The sensor goes away while the second tool is measured
        ended = threading.Event()
        def calibrate():
            sensor.silent = False
            self.wait_sensor("ready")
            ended.clear()
            pos = api.output_pos()
            def unplug():
                if (self.wait_while_running(
                        lambda: "Tool 0: x=" in api.output_since(pos), ended)
                    and self.wait_while_running(
                        lambda: sensor.config_log[-1] == (False, True),
                        ended)):
                    time.sleep(1.0)
                    sensor.silent = True
            thread = threading.Thread(target=unplug)
            thread.start()
            try:
                return self.run_script("INDX_TOOL_OFFSET_CALIBRATE"
                                       " TOOLS=0,1 Z=0", 600.)
            finally:
                ended.set()
                thread.join()
        err, out = self.run_probing(calibrate)
        check(err is not None and "Tool 1:" in err
              and "does not answer" in err,
              "calibration without sensor: %s" % (err,))
        check("Measuring it again" in out, "no second attempt: %s" % (out,))
        # Nothing has changed, and the head is out of the way
        status = self.changer()
        check(status['offsets'] == before and status['tool'] == 1
              and self.offset_status()['sensor_position'] == position
              and not self.offset_status()['running'],
              "after a failed calibration: %s" % (status,))
        x, y, height = self.nozzle()
        check(abs(x - END_POSITION[0]) < 2. and abs(y - END_POSITION[1]) < 2.
              and height > 8., "after a failed calibration the nozzle is at"
              " %.1f, %.1f, %.2f above what is below it" % (x, y, height))
        check(api.query("extruder")['target'] == 0., "heater left on")
        check(self.session.state()[0] == "ready", "klippy still ready")
        sensor.silent = False
        self.wait_sensor("ready")
        self.check_clean()
        # A cleaning that fails while the nozzle is in the waste bin (its
        # filament wants more than the head heats to, which max_temp of the
        # extruder is above): the head leaves by
        # the way out of the cleaner, and not through its wall
        api.gcode_ok("SET_FILAMENT TYPE=PVB TOOL=0")
        api.gcode_ok("M865 SPVB T310")
        exits = api.query("indx_nozzle_cleaner")['sequence_counts'][
            'exit_cleaner']
        err, out = self.run_script("INDX_TOOL_OFFSET_CALIBRATE TOOLS=0,1"
                                   " CLEAN=1", 600.)
        check(err is not None and "310" in err, "a cleaning at 310C: %s"
              % (err,))
        self.check_clean()
        counts = api.query("indx_nozzle_cleaner")['sequence_counts']
        x, y, height = self.nozzle()
        check(counts['exit_cleaner'] == exits + 1
              and abs(x - END_POSITION[0]) < 2.
              and abs(y - END_POSITION[1]) < 2.,
              "after a cleaning that failed the nozzle is at %.1f, %.1f (%s)"
              % (x, y, counts))
        check(self.changer()['offsets'] == before
              and api.query("extruder")['target'] == 0.,
              "after a cleaning that failed: %s" % (self.changer(),))
        api.gcode_ok("M865 SPVB R")
        api.gcode_ok("CLEAR_FILAMENT TOOL=0")

    # Z alone is measured without the sensor (XY=0): for a printer whose
    # sensor is not in reach.  X and Y stay what they were.
    def test_z_only(self):
        api, sensor = self.session.api, self.sensor
        before = self.changer()['offsets']
        position = self.offset_status()['sensor_position']
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=1 Z=%.3f"
                     % (before[1][2] + 0.31,))
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=2 Z=%.3f"
                     % (before[2][2] - 0.27,))
        self.gcode_error("INDX_TOOL_OFFSET_CALIBRATE TOOLS=1 XY=0",
                         "two or more tools")
        self.gcode_error("INDX_TOOL_OFFSET_CALIBRATE TOOLS=0,1 XY=0 Z=0",
                         "only Z is left to measure")
        # (with the first tool in the head already, and its nozzle in the
        # waste bin)
        tool = self.changer()['tool']
        def calibrate():
            api.gcode_ok("T0\nG12 S90\nG12 S30\nM400", 120.)
            x, y = self.settled(self.machine.position)
            check(x > 255. and y > 120., "not in the waste bin: %.1f, %.1f"
                  % (x, y))
            return self.run_script(
                "INDX_TOOL_OFFSET_CALIBRATE TOOLS=0,1,2 XY=0 CLEAN=0", 600.)
        sensor.silent = True
        try:
            err, out = self.run_probing(calibrate)
        finally:
            sensor.silent = False
        api.gcode_ok("T%d" % (tool,) if tool >= 0 else "P0", 90.)
        check(err is None, "calibration of Z alone failed: %s\n%s"
              % (err, out))
        check("Tool 1: z=" in out and "x=" not in out.split("Tool offsets:")[0],
              "what was measured: %s" % (out,))
        offsets = self.changer()['offsets']
        true = self.true_offsets()[0]
        for tool in TOOLS:
            check(offsets[tool][:2] == before[tool][:2],
                  "tool %d: X and Y went from %s to %s"
                  % (tool, before[tool][:2], offsets[tool][:2]))
            z = offsets[tool][2] - offsets[0][2]
            check(abs(z - (true[tool][2] - true[0][2])) < Z_TOLERANCE,
                  "tool %d: Z offset %.3f, the nozzle is at %.3f"
                  % (tool, z, true[tool][2] - true[0][2]))
        check(self.offset_status()['sensor_position'] == position
              and offsets[0][2] == before[0][2],
              "the sensor went from %s to %s, the Z of the first tool from"
              " %s to %s" % (position, self.offset_status()['sensor_position'],
                             before[0][2], offsets[0][2]))
        self.wait_sensor("ready")
        self.check_clean()

    # A nozzle is changed for another one: its tool is measured against
    # one that keeps its offsets, and the others are left alone
    def test_changed_nozzle(self):
        api, machine = self.session.api, self.machine
        def stale():
            return api.query("indx_nozzles")['stale_offsets']
        check(not any(stale()), "stale offsets: %s" % (stale(),))
        err, out = self.run_script("INDX_TOOL_OFFSET_CALIBRATE STALE=1")
        check(err is None and "were all measured with the nozzles" in out,
              "with nothing to measure: %s '%s'" % (err, out))
        before = self.changer()['offsets']
        position = self.offset_status()['sensor_position']
        old = machine.nozzle_offsets[2]
        delta = (0.21, -0.13, 0.08)
        try:
            # The nozzle of tool 2 is a wider one, and sits elsewhere
            machine.nozzle_offsets[2] = tuple(
                [o + d for o, d in zip(old, delta)])
            api.gcode_ok("SET_NOZZLE TOOL=2 DIAMETER=0.6")
            check(stale() == [t == 2 for t in range(8)],
                  "stale offsets: %s" % (stale(),))
            # A file that was sliced for the nozzle of before is stopped,
            # one for this nozzle is told that the tool is not measured
            self.gcode_error("M862.1 T2 P0.4 A0 F1",
                             "Tool 2 nozzle mismatch: the file needs 0.40 mm")
            err, out = self.run_script("M862.1 T2 P0.6 A0 F1")
            check(err is None and "Warning: Tool 2: its nozzle has been changed"
                  in out, "M862.1 for the new nozzle: %s '%s'" % (err, out))
            err, out = self.run_script("M862.1 T1 P0.4 A0 F1")
            check(err is None and not out.strip(),
                  "M862.1 for another tool: %s '%s'" % (err, out))
            self.gcode_error("INDX_TOOL_OFFSET_CALIBRATE STALE=1"
                             " REFERENCE=2", "can't be the reference")
            err, out = self.run_probing(lambda: self.run_script(
                "INDX_TOOL_OFFSET_CALIBRATE STALE=1 CLEAN=0", 600.))
            check(err is None, "the stale tool was not measured: %s\n%s"
                  % (err, out))
            check("Tool 0: x=" in out and "Tool 2: x=" in out
                  and "Tool 1: x=" not in out,
                  "what was measured: %s" % (out,))
            offsets = self.changer()['offsets']
            for tool in range(8):
                if tool != 2:
                    check(offsets[tool] == before[tool],
                          "tool %d went from %s to %s"
                          % (tool, before[tool], offsets[tool]))
            moved = [a - b for a, b in zip(offsets[2], before[2])]
            self.note_error("changed nozzle", moved[:2], delta[:2])
            check(run_toolchanger_test.near(moved[:2], delta[:2],
                                            XY_TOLERANCE)
                  and abs(moved[2] - delta[2]) < Z_TOLERANCE,
                  "the offsets of tool 2 moved by %s, its nozzle by %s"
                  % (moved, delta))
            check(self.offset_status()['sensor_position'] == position,
                  "the sensor went from %s to %s"
                  % (position, self.offset_status()['sensor_position']))
            check(not any(stale()), "stale offsets: %s" % (stale(),))
            err, out = self.run_script("M862.1 T2 P0.6 A0 F1")
            check(err is None and not out.strip(),
                  "M862.1 after the calibration: %s '%s'" % (err, out))
        finally:
            # (the nozzle of before, for the tests that follow)
            machine.nozzle_offsets[2] = old
            api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=2 X=%.3f Y=%.3f Z=%.3f"
                         % tuple(before[2]))
            api.gcode_ok("SET_NOZZLE TOOL=2 DIAMETER=0.4 KEEP_OFFSET=1")
        check(not any(stale()), "stale offsets at the end: %s" % (stale(),))
        self.wait_sensor("ready")
        self.check_clean()
        # The purge of the cleaner goes with the area of the nozzle: its
        # 25mm take 6.25s through 0.4mm (4mm/s) and 16s through 0.25mm
        api.gcode_ok("T1 S1", 90.)
        api.gcode_ok("G12 S90", 60.)
        durations = []
        try:
            for diameter in (0.4, 0.25):
                api.gcode_ok("SET_NOZZLE TOOL=1 DIAMETER=%.2f KEEP_OFFSET=1"
                             % (diameter,))
                api.gcode_ok("G12 S20", 120.)
                start = time.monotonic()
                api.gcode_ok("G12 S20", 120.)
                durations.append(time.monotonic() - start)
        finally:
            api.gcode_ok("SET_NOZZLE TOOL=1 DIAMETER=0.4 KEEP_OFFSET=1")
        check(8. < durations[1] - durations[0] < 12.,
              "the purges through 0.4mm and 0.25mm took %.1fs and %.1fs"
              % tuple(durations))
        api.gcode_ok("G12 S91", 60.)
        check(not any(stale()), "stale offsets after the purges: %s"
              % (stale(),))
        self.check_clean()

    def cool_nozzle(self):
        api = self.session.api
        api.gcode_ok("M104 S0")
        wait_for(lambda: api.query("extruder")['temperature'] < 60., 300.,
                 "a nozzle that is cool enough for the sensor")
    # Several measurements of the nozzle in the head, and how far they
    # are apart
    def test_repeat(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("T1", 60.)
        self.cool_nozzle()
        expected = self.expected_measured(
            1, self.offset_status()['sensor_position'])
        # From the exit of the cleaner, and from the cleaner itself: the
        # straight line to the sensor is through the wall of the waste
        # bin - the way to the sensor is around its corner
        for script in ("G12 S90\nG12 S91", "G12 S90\nG750 X0 Y87 F100"):
            api.gcode_ok(script, 60.)
            self.check_clean()
            err, out = self.run_probing(lambda: self.run_script(
                "INDX_TOOL_OFFSET_MEASURE", 300.))
            check(err is None, "measuring after '%s' failed: %s"
                  % (script.replace("\n", ", "), err))
            self.check_clean()
            measured = self.parse_measured(out)
            check(run_toolchanger_test.near(measured, expected, XY_TOLERANCE),
                  "after '%s': measured %.3f, %.3f - the nozzle is at %.3f,"
                  " %.3f" % ((script.replace("\n", ", "),) + measured
                            + tuple(expected)))
        err, out = self.run_probing(lambda: self.run_script(
            "INDX_TOOL_OFFSET_MEASURE REPEAT=3", 300.))
        check(err is None, "measuring three times failed: %s" % (err,))
        result = self.offset_status()['last_result']
        measured = self.parse_measured(out)
        check("3 measurements:" in out and "measurement 3 of 3" in out
              and len(result['samples']) == 3 and not result['repick'],
              "three measurements: %s\n%s" % (result, out))
        self.note_error("nozzle from sensor", measured, expected)
        check(run_toolchanger_test.near(measured, expected, XY_TOLERANCE)
              and max(result['spread']) < XY_TOLERANCE
              and max(result['deviation']) <= max(result['spread']),
              "measured %.3f, %.3f (%s) - the nozzle is at %.3f, %.3f"
              % (measured + (result,) + tuple(expected)))
        # Each after a new pickup: a nozzle that seats 0.2mm further
        # along X the second time
        good = list(machine.nozzle_offsets)
        changes = self.changer()['last_change']['id']
        done, ended = threading.Event(), threading.Event()
        def reseat():
            if self.wait_while_running(lambda: machine.head_nozzle is None,
                                       ended):
                machine.nozzle_offsets[1] = (good[1][0] + 0.2,) + good[1][1:]
                done.set()
        def measure():
            done.clear()
            ended.clear()
            thread = threading.Thread(target=reseat)
            thread.start()
            try:
                return self.run_script(
                    "INDX_TOOL_OFFSET_MEASURE REPEAT=2 REPICK=1", 300.)
            finally:
                ended.set()
                thread.join()
                machine.nozzle_offsets[1] = good[1]
        err, out = self.run_probing(measure)
        check(err is None and done.is_set(),
              "measuring after a new pickup failed: %s\n%s" % (err, out))
        result = self.offset_status()['last_result']
        status = self.changer()
        check("each after a new pickup" in out and result['repick']
              and abs(result['spread'][0] - 0.2) < XY_TOLERANCE
              and result['spread'][1] < XY_TOLERANCE,
              "after a new pickup: %s\n%s" % (result, out))
        check(status['tool'] == 1 and status['last_change']['id'] == changes + 2,
              "tool %s after %d tool changes"
              % (status['tool'], status['last_change']['id'] - changes))
        # The lock of the nozzle that was picked again was made tight
        # before it was measured
        check(not status['lock_pending'], "the lock was left as picked")
        # ... and the motor of the extruder, which a tool change leaves
        # on, was off for the probes
        check(not api.query("stepper_enable")['steppers']['extruder'],
              "the motor of the extruder is on after a probe")
        # A load cell that moves while the top of the sensor is probed
        # (as it does on the printer after a pickup): the probe ends in
        # the air, which is not where the top was before, and is made
        # again
        sensor_xy = machine_sim.SENSOR_POSITION
        def over_sensor():
            pos = machine.nozzle_position()
            return (pos is not None and abs(pos[0] - sensor_xy[0]) < 1.
                    and abs(pos[1] - sensor_xy[1]) < 5. and 2. < pos[2] < 3.)
        def push():
            if self.wait_while_running(over_sensor, ended):
                self.sim.force_counts += 30000
                done.set()
        def measure_pushed():
            done.clear()
            ended.clear()
            thread = threading.Thread(target=push)
            thread.start()
            try:
                return self.run_script("INDX_TOOL_OFFSET_MEASURE", 300.)
            finally:
                ended.set()
                thread.join()
        err, out = self.run_probing(measure_pushed)
        self.sim.force_counts = 0
        check(err is None and done.is_set(),
              "measuring with a load cell that moves failed: %s\n%s"
              % (err, out))
        measured = self.parse_measured(out)
        check("Probing it again" in out
              and len(re.findall(r"probe: at", out)) == 2
              and run_toolchanger_test.near(measured, expected, XY_TOLERANCE),
              "a probe that ended in the air: measured %.3f, %.3f\n%s"
              % (measured + (out,)))
        self.check_clean()

    # The first tool is measured once more after the last one
    def test_closing(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("T0", 60.)
        self.cool_nozzle()
        err, out = self.run_probing(lambda: self.run_script(
            "INDX_TOOL_OFFSET_CALIBRATE TOOLS=0,1,2 Z=0 CLEAN=0", 600.))
        check(err is None, "calibration failed: %s\n%s" % (err, out))
        closing = self.offset_status()['last_result'].get('closing')
        check("Tool 0 measured again" in out and closing is not None
              and max([abs(c) for c in closing]) < XY_TOLERANCE,
              "closing measurement %s in: %s" % (closing, out))
        self.check_offsets()
        # Not with CLOSE=0, and not for G427 (which is Prusa's)
        for script in ("INDX_TOOL_OFFSET_CALIBRATE TOOLS=0,1 Z=0 CLEAN=0"
                       " CLOSE=0", "G427"):
            err, out = self.run_probing(lambda: self.run_script(script, 600.))
            check(err is None and "measured again" not in out
                  and 'closing' not in self.offset_status()['last_result'],
                  "%s: %s\n%s" % (script, err, out))
        # A first tool that is somewhere else at the end (as if the
        # machine had moved under all of them): nothing is kept of that
        # pass, and all tools are measured again
        good = list(machine.nozzle_offsets)
        done, ended = threading.Event(), threading.Event()
        def calibrate():
            api.gcode_ok("T0", 60.)
            done.clear()
            ended.clear()
            pos = api.output_pos()
            def move():
                if self.wait_while_running(
                        lambda: "Tool 2: x=" in api.output_since(pos), ended):
                    machine.nozzle_offsets[0] = (
                        (good[0][0], good[0][1] + 0.2) + good[0][2:])
                    done.set()
            thread = threading.Thread(target=move)
            thread.start()
            try:
                return self.run_script(
                    "INDX_TOOL_OFFSET_CALIBRATE TOOLS=0,1,2 Z=0 CLEAN=0",
                    900.)
            finally:
                ended.set()
                thread.join()
        err, out = self.run_probing(calibrate)
        check(err is None and done.is_set(),
              "calibration failed: %s\n%s" % (err, out))
        closing = self.offset_status()['last_result'].get('closing')
        check("from where it was measured at the start" in out
              and "Measuring all tools again" in out
              and max([abs(c) for c in closing]) < XY_TOLERANCE,
              "closing measurement %s in: %s" % (closing, out))
        # (the nozzle of tool 0 stays where it was moved to)
        self.check_offsets()
        # If it stays that way, the calibration fails and the offsets
        # are what they were
        before = self.changer()['offsets']
        def calibrate_moving():
            api.gcode_ok("T0", 60.)
            ended.clear()
            pos = api.output_pos()
            def move():
                seen = 0
                while not ended.is_set():
                    count = api.output_since(pos).count("Tool 2: x=")
                    if count > seen:
                        seen = count
                        y = machine.nozzle_offsets[0][1] + 0.2
                        machine.nozzle_offsets[0] = (
                            (good[0][0], y) + good[0][2:])
                    time.sleep(0.05)
            thread = threading.Thread(target=move)
            thread.start()
            try:
                return self.run_script(
                    "INDX_TOOL_OFFSET_CALIBRATE TOOLS=0,1,2 Z=0 CLEAN=0",
                    900.)
            finally:
                ended.set()
                thread.join()
        err, out = self.run_probing(calibrate_moving)
        check(err is not None
              and "from where it was measured at the start" in err,
              "a calibration that does not close: %s\n%s" % (err, out))
        check(self.changer()['offsets'] == before,
              "offsets went from %s to %s"
              % (before, self.changer()['offsets']))
        machine.nozzle_offsets[0] = good[0]
        self.check_clean()

    def get_tests(self):
        return [self.test_sensor, self.test_homing, self.test_telemetry,
                self.test_measure,
                self.test_calibrate, self.test_save, self.test_outlier,
                self.test_cleaned, self.test_failure, self.test_z_only,
                self.test_changed_nozzle, self.test_repeat,
                self.test_closing]
    def run(self):
        try:
            return run_toolchanger_test.Tests.run(self)
        finally:
            if self.errors:
                print("largest errors: %s" % (", ".join(
                    ["%s %.3fmm" % (what, self.errors[what])
                     for what in sorted(self.errors)]),))
            print("offsets were measured after a home that had ended up to"
                  " %.3fmm from the one that the sensor was found with"
                  % (self.max_moved,))
            if self.late_probes:
                print("%d probes were repeated: the simulation was late"
                      " with load cell samples (the simulated head was"
                      " not asked for them for up to %.3fs)"
                      % (self.late_probes, self.late_gap))
            print("in the probes that worked, the simulated head was not"
                  " asked for its samples for up to %.3fs"
                  % (self.probe_gap,))
            print("the simulated sensor was up to %.3fs late with a sample"
                  % (self.sensor.max_sample_delay,))
            self.sensor.stop()

if __name__ == "__main__":
    if sys.argv[1:] == ["--print-config"]:
        # (for klippy's batch mode, see run_tests.sh)
        with open(os.path.join(TEST_DIR, "sim_toolchanger.cfg")) as f:
            sys.stdout.write(build_config(f.read()))
        sys.exit(0)
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_tool_offset_")
