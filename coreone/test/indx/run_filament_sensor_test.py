#!/usr/bin/env python3
# Run the filament sensors of the tools against a simulated machine
#
# As run_bed_test.py, with an extension board on the bus of the head
# (extension_sim.py) that has the filament sensors of the tools: klippy
# asks the board for them while the micro-controller polls the head,
# learns which reading of which sensor means "filament", forgets what a
# tool had loaded when its filament is pulled out, and - in a print -
# pauses when the filament of the tool in the head runs out, or goes on
# with the tool whose spool is joined to it.  It also pauses when the load
# cell sees that the filament is stuck ([indx_stuck_filament]).
#
#   run_filament_sensor_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, select, sys, threading, time, tty

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import extension_sim, run_bed_test, run_toolchanger_test
from run_sim_test import OWN_MACRO, Session, TestFailure, check, wait_for
from run_tool_offset_test import LATE_GAP
from extension_sim import (FS_UNINITIALIZED, FS_NO_FILAMENT, FS_HAS_FILAMENT,
                           FS_DISCONNECTED)

POLL_INTERVAL = 0.25
# The sensors of the test: tools 0 to 3 read "filament" with filament,
# tools 4 to 7 read "no filament" with it
INVERTED = [False] * 4 + [True] * 4
# Where a probe of the test starts: some seconds above the bed
PROBE_START = 12.
# A print without filament: the head goes to and fro for half a minute
PRINT_FILE = "sensor_moves.gcode"
PRINT_MOVES = 8
PRINT_GCODE = ("G90\nG1 X100 Y100 F6000\n"
               + "G1 X140 Y100 F1200\nG1 X100 Y100 F1200\n" * PRINT_MOVES)
PRINT_TIME = PRINT_MOVES * 2 * 40. / 20.
# One that has moved for some seconds before it picks its tool
LATE_PICK_GCODE = ("G90\nG1 X100 Y100 F6000\n"
                   + "G1 X140 Y100 F1200\nG1 X100 Y100 F1200\n" * 2
                   + "T1\nG1 X140 Y100 F1200\nG1 X100 Y100 F1200\n")
# The same with the extruder pushing 2 mm/s of filament, and what the load
# cell reads then with a filament that is stuck (g, and its counts)
PUSH_GCODE = ("G90\nM83\nG1 X100 Y100 F6000\n"
              + "G1 X140 Y100 E4 F1200\nG1 X100 Y100 E4 F1200\n"
              * PRINT_MOVES)
STUCK_PULL = 15000.
COUNTS_PER_GRAM = 100.

SENSOR_SECTIONS = """[stock_extension]

[indx_filament_sensors]
poll_interval: %.2f

[indx_stuck_filament]

""" % (POLL_INTERVAL,) + OWN_MACRO
OLD_FILAMENTS = "[filaments]\ntools: 8\n"
NEW_FILAMENTS = OLD_FILAMENTS + "".join(
    ["sensor_tool%d: filament_switch_sensor tool%d\n" % (i, i)
     for i in range(8)])
# A script of the printer's own for a runout: it has a spool for tool
# 0 only
OLD_SENSORS = "[indx_filament_sensors]\npoll_interval: %.2f\n" % (
    POLL_INTERVAL,)
RUNOUT_SENSORS = OLD_SENSORS + """runout_gcode:
    {% if tool == 0 %}
    SAVE_VARIABLE VARIABLE=runout_seen VALUE={tool + 10}
    {% else %}
    {action_raise_error("no spool for tool %d" % (tool,))}
    {% endif %}
"""
OLD_HEAD = "[indx_head]\nheater: extruder\n"
# (a micro-controller with a firmware that can not ask the board while
# it polls the head)
NO_AUX_HEAD = OLD_HEAD + "aux_requests: False\n"

def build_config(cfg):
    cfg = run_bed_test.build_config(cfg)
    marker = "# (the last section"
    check(cfg.count(marker) == 1 and cfg.count(OLD_FILAMENTS) == 1
          and cfg.count(OLD_HEAD) == 1, "sim_toolchanger.cfg changed")
    return (cfg.replace(marker, SENSOR_SECTIONS + marker)
            .replace(OLD_FILAMENTS, NEW_FILAMENTS))

class SensorSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

class Tests(run_bed_test.Tests):
    def __init__(self, args, workdir, session_class=SensorSession):
        run_bed_test.Tests.__init__(self, args, workdir,
                                    session_class=session_class)
        self.ext = extension_sim.ExtensionSim()
        self.sim.extension = self.ext
        self.runout_time = self.join_time = self.stream_runout_time = 0.
        self.stuck_time = 0.
        self.idle_gap = 0.
        self.probe_requests = 0
    def sensors(self):
        return self.session.api.query("indx_filament_sensors")
    def tool_sensor(self, tool):
        return self.session.api.query("filament_switch_sensor tool%d"
                                      % (tool,))
    def print_state(self):
        return self.session.api.query("print_stats")['state']
    # What the sensor of a tool reads with or without filament
    def set_filament(self, tool, present):
        reads_filament = present != INVERTED[tool]
        with self.ext.lock:
            self.ext.filament_sensors[tool] = (
                FS_HAS_FILAMENT if reads_filament else FS_NO_FILAMENT)
    def wait_sensors(self, want, timeout=3.):
        wait_for(lambda: self.sensors()['sensors'] == want, timeout,
                 "the sensors to be %s (they are %s)"
                 % (want, self.sensors()['sensors']))
    def start_print(self, gcode=PRINT_GCODE, pick=True):
        api = self.session.api
        if pick:
            # (as a slicer writes it: a tool that is merely in the head is
            # none that the print uses)
            gcode = "T%d\n" % (self.changer()['tool'],) + gcode
        with open(os.path.join(self.gcode_dir, PRINT_FILE), "w") as f:
            f.write(gcode)
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=%s" % (PRINT_FILE,), 30.)
        wait_for(lambda: self.print_state() == "printing", 5.,
                 "the print to start", api)

    def test_startup(self):
        api, ext = self.session.api, self.ext
        run_bed_test.Tests.test_startup(self)
        check(ext.mode == "app" and ext.head_power,
              "the extension board was not started (%s)" % (ext.mode,))
        # The board is asked while the head is polled
        wait_for(lambda: self.sensors()['state'] == "ok", 3.,
                 "the sensors to be read (%s)" % (self.sensors(),))
        # ... and the head does not miss a thing for it
        def bus_errors():
            head = api.query("indx_head")
            return head['bus_timeouts'] + head['bus_bad_frames']
        errors, reads = bus_errors(), ext.status_reads
        time.sleep(12 * POLL_INTERVAL)
        reads = ext.status_reads - reads
        check(10 <= reads <= 14, "the board was asked %d times in the time"
              " of 12 polls" % (reads,))
        time.sleep(1.5)
        check(bus_errors() == errors, "%d requests to the head failed"
              % (bus_errors() - errors,))
        # No sensor means anything before it was told what it sees
        self.wait_sensors(["not_calibrated"] * 8)
        check(self.sensors()['filament_detected'] == [False] * 8,
              "filament in sensors that are not calibrated")
        pos = api.output_pos()
        api.gcode_ok("STOCK_EXTENSION_STATUS")
        out = api.output_since(pos)
        check("now: " in out and "0 no_filament" in out,
              "STOCK_EXTENSION_STATUS: %s" % (out,))
        api.gcode_ok("G28 X Y", 60.)
        api.gcode_ok("T0", 60.)
        self.check_clean()
    # Which reading means "filament" is told once, with the filament in
    # (or out), and kept in the config file
    def test_calibrate(self):
        api, ext = self.session.api, self.ext
        for tool in range(8):
            self.set_filament(tool, True)
        with ext.lock:
            ext.filament_sensors[6] = FS_DISCONNECTED
            ext.filament_sensors[7] = FS_UNINITIALIZED
        self.gcode_error("INDX_FILAMENT_SENSOR_CALIBRATE", "FILAMENT")
        self.gcode_error("INDX_FILAMENT_SENSOR_CALIBRATE FILAMENT=1 TOOLS=8",
                         "Tool numbers go from 0 to 7")
        pos = api.output_pos()
        api.gcode_ok("INDX_FILAMENT_SENSOR_CALIBRATE FILAMENT=1")
        out = api.output_since(pos)
        check("tool 0, 1, 2, 3, 4, 5 now" in out
              and "tool 6 (disconnected), tool 7 (uninitialized)" in out,
              "calibration: %s" % (out,))
        self.wait_sensors(["has_filament"] * 6
                          + ["disconnected", "uninitialized"])
        check(self.sensors()['filament_detected'] == [True] * 6 + [False] * 2
              and self.tool_sensor(4) == {'filament_detected': True,
                                     'enabled': True,
                                     'state': "has_filament"},
              "sensors %s, sensor 4 %s" % (self.sensors(), self.tool_sensor(4)))
        # The other two, without filament
        self.set_filament(6, False)
        self.set_filament(7, False)
        self.wait_sensors(["has_filament"] * 6 + ["not_calibrated"] * 2)
        api.gcode_ok("INDX_FILAMENT_SENSOR_CALIBRATE FILAMENT=0 TOOLS=6,7")
        self.wait_sensors(["has_filament"] * 6 + ["no_filament"] * 2)
        self.set_filament(6, True)
        self.set_filament(7, True)
        self.wait_sensors(["has_filament"] * 8)
        pos = api.output_pos()
        api.gcode_ok("INDX_FILAMENT_SENSORS")
        api.gcode_ok("QUERY_FILAMENT_SENSOR SENSOR=tool5")
        out = api.output_since(pos)
        check("as read now" in out and "tool 7: filament detected" in out
              and "Filament Sensor tool5: filament detected" in out,
              "report: %s" % (out,))
        # ... and after a restart
        self.session.firmware_restart("gcode/script",
                                      {"script": "SAVE_CONFIG"})
        self.session.wait_state("ready")
        self.wait_checked()
        self.wait_sensor("ready")
        self.wait_sensors(["has_filament"] * 8)
        with open(self.session.cfg_path) as f:
            cfg = f.read()
        check("polarity = normal, normal, normal, normal, inverted,"
              " inverted, inverted, inverted" in cfg,
              "the polarity is not in the config file")
        api = self.session.api
        api.gcode_ok("G28 X Y", 60.)
        self.check_clean()
    # A filament that is pulled out takes what the printer knew of it
    # with it
    def test_removal(self):
        api = self.session.api
        api.gcode_ok("SET_FILAMENT TYPE=PLA TOOL=2")
        api.gcode_ok("SET_FILAMENT TYPE=PETG TOOL=5")
        check(api.query("filaments")['loaded'][2] == "PLA"
              and api.query("filaments")['loaded'][5] == "PETG",
              "loaded: %s" % (api.query("filaments")['loaded'],))
        # (it sees its sensors every two seconds)
        time.sleep(3.)
        pos = api.output_pos()
        self.set_filament(5, False)
        wait_for(lambda: api.query("filaments")['loaded'][5] != "PETG", 6.,
                 "the filament of tool 5 to be forgotten")
        check("Filament was removed from tool 5" in api.output_since(pos)
              and api.query("filaments")['loaded'][2] == "PLA"
              and self.sensors()['sensors'][5] == "no_filament",
              "after a removal: %s, %s" % (api.query("filaments")['loaded'],
                                           self.sensors()))
        self.set_filament(5, True)
        self.wait_sensors(["has_filament"] * 8)
    # A board that does not answer keeps the bus for the time that its
    # answer may take, and the head is not asked for the samples of its
    # load cell meanwhile.  A probing move ends on those samples, and
    # must not be delayed so: the board is not asked while one runs.
    def test_probing(self):
        api, ext, sim = self.session.api, self.ext, self.sim
        self.set_true_offsets((0, 1))
        self.home_all()
        ext.silent = True
        wait_for(lambda: self.sensors()['state'] == "no_answer", 8.,
                 "the board to be missed (%s)" % (self.sensors(),))
        check(self.sensors()['sensors'] == ["has_filament"] * 8,
              "sensors without an answer: %s" % (self.sensors(),))
        sim.max_fifo_gap = 0.
        requests = ext.app_requests
        time.sleep(8 * POLL_INTERVAL)
        idle_requests = ext.app_requests - requests
        self.idle_gap = sim.max_fifo_gap
        check(idle_requests >= 6 and self.idle_gap > LATE_GAP,
              "%d requests to a board that does not answer, which delayed"
              " the head by %.1fms: the test shows nothing"
              % (idle_requests, self.idle_gap * 1000.))
        # A long way down to the bed: nearly all of a PROBE is its move
        for i in range(3):
            api.gcode_ok("G1 Z%.0f F600" % (PROBE_START,))
            api.gcode_ok("M400")
            time.sleep(2 * POLL_INTERVAL)
            requests, start = ext.app_requests, time.monotonic()
            err = api.gcode("PROBE", 60.)
            duration = time.monotonic() - start
            requests = ext.app_requests - requests
            check(err is None, "a probe with a board that does not answer:"
                  " %s" % (err,))
            self.probe_requests = max(self.probe_requests, requests)
            check(duration > 12 * POLL_INTERVAL
                  and requests <= 0.25 * duration / POLL_INTERVAL,
                  "the board was asked %d times in a probe of %.1fs"
                  % (requests, duration))
        api.gcode_ok("G1 Z%.0f F600" % (run_bed_test.Z_HOP,))
        ext.silent = False
        wait_for(lambda: self.sensors()['state'] == "ok", 3.,
                 "the board to be back (%s)" % (self.sensors(),))
        self.check_clean()
    # The filament of the tool that prints runs out: the print is paused
    def test_runout(self):
        api, machine = self.session.api, self.machine
        check(self.changer()['tool'] == 0, "tool 0 is not in the head")
        # Not when nothing is printed, and not for another tool
        self.set_filament(0, False)
        self.wait_sensors(["no_filament"] + ["has_filament"] * 7)
        time.sleep(1.)
        check(self.sensors()['runout_tool'] is None,
              "a runout without a print: %s" % (self.sensors(),))
        # ... nor for a tool that was left in the head, before the print
        # picks its first one
        self.start_print(LATE_PICK_GCODE, pick=False)
        wait_for(lambda: self.print_state() != "printing", 120.,
                 "the print with tool 1 to end", api)
        check(self.print_state() == "complete" and machine.head_nozzle == 1
              and self.sensors()['runout_tool'] is None,
              "a print that begins with an empty tool in the head: '%s', %s"
              % (self.print_state(), self.sensors()))
        self.set_filament(0, True)
        self.wait_sensors(["has_filament"] * 8)
        api.gcode_ok("T0", 90.)
        self.start_print()
        self.set_filament(3, False)
        time.sleep(2.)
        check(self.print_state() == "printing"
              and self.sensors()['runout_tool'] is None,
              "the print is '%s' after the filament of a tool that does not"
              " print ran out" % (self.print_state(),))
        self.set_filament(3, True)
        pos = api.output_pos()
        start = time.monotonic()
        self.set_filament(0, False)
        wait_for(lambda: self.print_state() == "paused", 10.,
                 "the print to be paused", api)
        self.runout_time = time.monotonic() - start
        check("Tool 0 ran out of filament" in api.output_since(pos)
              and self.sensors()['runout_tool'] == 0,
              "after a runout: %s" % (self.sensors(),))
        # A print that goes on without filament is stopped again
        api.gcode_ok("RESUME", 30.)
        wait_for(lambda: self.print_state() == "paused", 10.,
                 "the print to be paused again", api)
        self.set_filament(0, True)
        self.wait_sensors(["has_filament"] * 8)
        api.gcode_ok("RESUME", 30.)
        wait_for(lambda: self.print_state() == "complete", PRINT_TIME + 20.,
                 "the print to end", api)
        api.gcode_ok("M400")
        self.check_clean()
    # A filament that does not come from its spool: the extruder pulls at
    # it, and the load cell sees that.  Noted only while the detection is
    # off, a pause while it is on.
    def test_stuck(self):
        api = self.session.api
        def stuck():
            return api.query("indx_stuck_filament")
        def hold(held):
            self.sim.force_at_func = (
                (lambda when: -STUCK_PULL * COUNTS_PER_GRAM) if held
                else None)
        tool = self.changer()['tool']
        self.start_print(PUSH_GCODE)
        hold(True)
        wait_for(lambda: stuck()['highest_pull'][tool] > .9 * STUCK_PULL,
                 10., "the pull to be noted", api)
        time.sleep(1.)
        check(self.print_state() == "printing" and not stuck()['enabled'],
              "the print is '%s' with the detection off: %s"
              % (self.print_state(), stuck()))
        pos = api.output_pos()
        start = time.monotonic()
        api.gcode_ok("M591 S1")
        wait_for(lambda: self.print_state() == "paused", 10.,
                 "the print to be paused", api)
        self.stuck_time = time.monotonic() - start
        check("Tool %d's filament is stuck" % (tool,)
              in api.output_since(pos) and stuck()['stuck_tool'] == tool,
              "after a filament that is stuck: %s" % (stuck(),))
        # A print that goes on with it is stopped again
        api.gcode_ok("RESUME", 30.)
        wait_for(lambda: self.print_state() == "paused", 10.,
                 "the print to be paused again", api)
        hold(False)
        api.gcode_ok("RESUME", 30.)
        wait_for(lambda: self.print_state() == "complete", PRINT_TIME + 20.,
                 "the print to end", api)
        api.gcode_ok("M400")
        wait_for(lambda: (stuck()['stuck_tool'] is None
                          and not stuck()['enabled']), 5.,
                 "the detection to be off again")
        self.check_clean()
    # ... or goes on with the tool whose spool is joined to it.  A
    # sensor that is switched off stops nothing.
    def test_join(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("M864 J A0 B1")
        self.start_print()
        time.sleep(1.)
        pos = api.output_pos()
        start = time.monotonic()
        self.set_filament(0, False)
        wait_for(lambda: self.changer()['tool'] == 1
                 and not self.changer()['busy'], 120.,
                 "tool 1 to take over", api)
        self.join_time = time.monotonic() - start
        out = api.output_since(pos)
        check("Tool 0 ran out of filament" in out
              and "Joining spools: tool 1 is taking over for tool 0" in out,
              "a join: %s" % (out,))
        # (it counts once the head is back over the print)
        wait_for(lambda: api.query("indx_tool_mapping")['join_count'] == 1,
                 60., "the join to end", api)
        # The runout and the mapping are those of the print that runs
        job = self.changer()['job']
        mapping = api.query("indx_tool_mapping")
        check(self.sensors()['runout_tool'] == 0
              and self.sensors()['runout_job'] == job
              and mapping['enabled'] and mapping['job'] == job,
              "in the print %s: %s, %s" % (job, self.sensors(), mapping))
        # ... which nobody else maps, nor turns its motors off
        for line in ("M863 R", "INDX_TOOL_MAPPING KEEP=1", "M84",
                     "SDCARD_RESET_FILE"):
            err = api.gcode(line)
            check(err is not None and "print is running" in err
                  and api.query("indx_tool_mapping") == mapping,
                  "%s in a print: %s" % (line, err))
        api.gcode_ok("M863")
        api.gcode_ok("SET_FILAMENT_SENSOR SENSOR=tool1 ENABLE=0")
        self.set_filament(1, False)
        wait_for(lambda: self.print_state() == "complete", PRINT_TIME + 60.,
                 "the print to end", api)
        check(machine.head_nozzle == 1 and not self.tool_sensor(1)['enabled']
              and api.query("indx_tool_mapping")['join_count'] == 1,
              "after the print: nozzle %s, %s"
              % (machine.head_nozzle, self.sensors()))
        # They end with it, and nobody has to say so (the tool changer
        # looks every five seconds)
        def over():
            mapping = api.query("indx_tool_mapping")
            return (not mapping['enabled'] and not mapping['joins']
                    and mapping['gcode_to_tool'] == list(range(8))
                    and mapping['job'] is None
                    and self.sensors()['runout_tool'] is None
                    and self.sensors()['runout_job'] is None)
        wait_for(over, 8., "the mapping to end with its print")
        api.gcode_ok("SET_FILAMENT_SENSOR SENSOR=tool1 ENABLE=1")
        self.set_filament(0, True)
        self.set_filament(1, True)
        api.gcode_ok("M400")
        self.check_clean()
    # A join that fails - here to a tool whose dock is not known - must
    # not leave the print going on without filament: it is paused
    def test_join_fails(self):
        api, machine = self.session.api, self.machine
        tool = self.changer()['tool']
        check(tool == 1 and self.changer()['docks'][5] is None,
              "tool %d in the head, docks %s" % (tool, self.changer()['docks']))
        api.gcode_ok("M864 J A1 B5")
        self.start_print()
        time.sleep(1.)
        pos = api.output_pos()
        self.set_filament(1, False)
        wait_for(lambda: self.print_state() == "paused", 15.,
                 "the print to be paused", api)
        out = api.output_since(pos)
        check("Tool 1 ran out of filament" in out
              and "the print is paused" in out and machine.head_nozzle == 1
              and api.query("indx_tool_mapping")['join_count'] == 1,
              "a join that failed: %s" % (out,))
        # (a join may be taken back or made in the pause)
        api.gcode_ok("M864 R")
        self.set_filament(1, True)
        self.wait_sensors(["has_filament"] * 8)
        api.gcode_ok("RESUME", 30.)
        wait_for(lambda: self.print_state() == "complete", PRINT_TIME + 30.,
                 "the print to end", api)
        api.gcode_ok("M400")
        self.check_clean()
    # A filament that runs out while its tool is put away is not the
    # filament of the tool that prints next: nothing is joined to that
    # one, and nothing is paused
    def test_change(self):
        api, machine = self.session.api, self.machine
        check(self.changer()['tool'] == 1, "tool 1 is not in the head")
        api.gcode_ok("M864 J A1 B2")
        api.gcode_ok("M864 J A0 B3")
        joins = api.query("indx_tool_mapping")['join_count']
        self.start_print()
        time.sleep(1.)
        errors = []
        thread = threading.Thread(
            target=lambda: errors.append(api.gcode("BY_MACRO RUN='T0'", 90.)))
        thread.start()
        wait_for(lambda: self.changer()['busy'], 20.,
                 "the tool change to start", api)
        self.set_filament(1, False)
        thread.join()
        check(errors == [None], "the tool change: %s" % (errors,))
        time.sleep(3.)
        status = api.query("indx_tool_mapping")
        check(machine.head_nozzle == 0 and status['join_count'] == joins
              and not status['enabled']
              and self.print_state() == "printing"
              and not api.query("pause_resume")['is_paused'],
              "after a runout during a tool change: nozzle %s, print %s,"
              " mapping %s" % (machine.head_nozzle, self.print_state(),
                               status))
        self.set_filament(1, True)
        self.wait_sensors(["has_filament"] * 8)
        wait_for(lambda: self.print_state() == "complete", PRINT_TIME + 30.,
                 "the print to end", api)
        api.gcode_ok("M400")
        self.check_clean()
    # A host that prints a file itself sends its g-code to klippy line
    # by line: that is a print as well, and the host is told to stop.
    # G-code that a user types is none.
    def test_streamed(self):
        api = self.session.api
        tool = self.changer()['tool']
        paused = lambda: api.query("pause_resume")['is_paused']
        moves = ("G1 X100 Y100 F1200", "G1 X120 Y100 F1200")
        check(tool >= 0 and not paused(), "tool %d, paused %s"
              % (tool, paused()))
        self.set_filament(tool, False)
        start = time.monotonic()
        while time.monotonic() < start + 4.:
            for move in moves:
                api.gcode_ok(move)
        check(not paused() and self.sensors()['sensors'][tool]
              == "no_filament", "moves by hand without filament were"
              " paused: %s" % (self.sensors(),))
        self.set_filament(tool, True)
        self.wait_sensors(["has_filament"] * 8)
        api.gcode_ok("M400")
        fd = os.open(self.session.gcode_pty,
                     os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            tty.setraw(fd)
            def read_stream(timeout):
                if not select.select([fd], [], [], timeout)[0]:
                    return ""
                try:
                    return os.read(fd, 4096).decode(errors="replace")
                except BlockingIOError:
                    return ""
            # (what klippy wrote there before)
            while read_stream(0.):
                pass
            def send_stream(line):
                os.write(fd, (line + "\n").encode())
                # A host waits for the "ok" of a line
                answer, deadline = "", time.monotonic() + 10.
                while "ok" not in answer.split("\n"):
                    check(time.monotonic() < deadline,
                          "no ok for '%s'" % (line,))
                    answer += read_stream(0.1)
            pos = api.output_pos()
            start, removed = time.monotonic(), None
            # (a print is a run of moves: short ones here, as a host
            # sends them, many to the five seconds of a look.  They feed
            # filament, which makes the tool one that the print uses)
            send_stream("M83")
            stream_moves = ("G1 X100 Y100 E0.02 F1200",
                            "G1 X102 Y100 E0.02 F1200")
            while not paused():
                now = time.monotonic()
                check(now < start + 40., "the host was not told to stop")
                # (the tool changer looks every five seconds for g-code
                # that a host sends)
                if removed is None and now > start + 12.:
                    self.set_filament(tool, False)
                    removed = now
                for move in stream_moves:
                    send_stream(move)
            check(removed is not None, "paused with filament")
            self.stream_runout_time = time.monotonic() - removed
            out = api.output_since(pos)
            check("Tool %d ran out of filament" % (tool,) in out
                  and "action:paused" in out
                  and self.sensors()['runout_tool'] == tool,
                  "the host was not told: %s" % (out,))
        finally:
            os.close(fd)
        # (a print that goes on without filament is stopped again: the
        # filament first)
        self.set_filament(tool, True)
        self.wait_sensors(["has_filament"] * 8)
        api.gcode_ok("CLEAR_PAUSE")
        # (the host's print is over: its host says so)
        api.gcode_ok("HOST_PRINT STATE=end")
        api.gcode_ok("M400")
        time.sleep(4 * POLL_INTERVAL)
        check(not paused(), "the pause stays")
        self.check_clean()
    # A runout_gcode takes the place of the join and of the pause - and
    # one that ends with an error, be it while it is put together, has
    # the print paused
    def test_runout_gcode(self):
        s = self.session
        tool = self.changer()['tool']
        check(tool == 0, "tool %d is in the head" % (tool,))
        s.stop_klippy()
        with open(s.cfg_path) as f:
            cfg = f.read()
        check(cfg.count(OLD_SENSORS) == 1, "the config of the sensors changed")
        with open(s.cfg_path, "w") as f:
            f.write(cfg.replace(OLD_SENSORS, RUNOUT_SENSORS))
        s.start_klippy()
        s.wait_state("ready")
        self.wait_checked()
        self.wait_sensor("ready")
        api = s.api
        self.wait_sensors(["has_filament"] * 8)
        api.gcode_ok("G28 X Y", 60.)
        self.start_print()
        time.sleep(1.)
        self.set_filament(0, False)
        wait_for(lambda: api.query("save_variables")['variables'].get(
            'runout_seen') == 10, 10., "the script of a runout to run", api)
        time.sleep(2.)
        check(self.print_state() == "printing"
              and not api.query("pause_resume")['is_paused'],
              "the print is %s after a runout with a script"
              % (self.print_state(),))
        # ... and with the tool that the script has nothing for
        api.gcode_ok("BY_MACRO RUN='T1'", 90.)
        self.set_filament(0, True)
        pos = api.output_pos()
        self.set_filament(1, False)
        wait_for(lambda: self.print_state() == "paused", 15.,
                 "the print to be paused", api)
        out = api.output_since(pos)
        check("Tool 1 ran out of filament" in out
              and "the print is paused" in out
              and s.state()[0] == "ready",
              "a script that failed: %s, klippy is %s" % (out, s.state()))
        self.set_filament(1, True)
        self.wait_sensors(["has_filament"] * 8)
        api.gcode_ok("RESUME", 30.)
        wait_for(lambda: self.print_state() == "complete", PRINT_TIME + 30.,
                 "the print to end", api)
        api.gcode_ok("M400")
        self.check_clean()
    # A micro-controller whose firmware can not ask the board while it
    # polls the head (one that was flashed before): the sensors are
    # what they were when klippy started
    def test_old_firmware(self):
        ext, s = self.ext, self.session
        self.set_filament(2, False)
        self.wait_sensors(["has_filament"] * 2 + ["no_filament"]
                          + ["has_filament"] * 5)
        s.stop_klippy()
        with open(s.cfg_path) as f:
            cfg = f.read()
        check(cfg.count(OLD_HEAD) == 1, "the config of the head changed")
        with open(s.cfg_path, "w") as f:
            f.write(cfg.replace(OLD_HEAD, NO_AUX_HEAD))
        s.start_klippy()
        s.wait_state("ready")
        self.wait_checked()
        api = s.api
        want = ["has_filament"] * 2 + ["no_filament"] + ["has_filament"] * 5
        check(self.sensors()['state'] == "startup_only"
              and self.sensors()['sensors'] == want,
              "sensors with an old firmware: %s" % (self.sensors(),))
        reads = ext.status_reads
        self.set_filament(2, True)
        time.sleep(2.)
        check(ext.status_reads == reads and self.sensors()['sensors'] == want,
              "the board was asked %d times: %s"
              % (ext.status_reads - reads, self.sensors()))
        pos = api.output_pos()
        api.gcode_ok("INDX_FILAMENT_SENSORS")
        api.gcode_ok("STOCK_EXTENSION_STATUS")
        api.gcode_ok("INDX_FILAMENT_SENSOR_CALIBRATE FILAMENT=0 TOOLS=2")
        out = api.output_since(pos)
        check("too old to read them later" in out and "at startup (" in out
              and "read when Klipper started" in out,
              "reports with an old firmware: %s" % (out,))
        self.check_clean()
        print("     a runout paused the print after %.1fs (one that a host"
              " streams: %.1fs), a filament that is stuck after %.1fs, a"
              " join took %.0fs; a board that does not"
              " answer kept the head waiting for up to %.1fms, and was"
              " asked at most %d times in a probe"
              % (self.runout_time, self.stream_runout_time, self.stuck_time,
                 self.join_time, self.idle_gap * 1000., self.probe_requests))
    def get_tests(self):
        return [self.test_startup, self.test_calibrate, self.test_removal,
                self.test_probing, self.test_runout, self.test_join,
                self.test_stuck,
                self.test_join_fails, self.test_change, self.test_streamed,
                self.test_runout_gcode, self.test_old_firmware]
    def get_setup_tests(self):
        return [self.test_startup, self.test_calibrate]

if __name__ == "__main__":
    if sys.argv[1:] == ["--print-config"]:
        # (for klippy's batch mode, see run_tests.sh)
        with open(os.path.join(TEST_DIR, "sim_toolchanger.cfg")) as f:
            sys.stdout.write(build_config(f.read()))
        sys.exit(0)
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_fsensor_")
