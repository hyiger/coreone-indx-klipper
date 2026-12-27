#!/usr/bin/env python3
# Run the Klipper INDX tool changer against a simulated machine
#
# As run_sim_test.py, but with a printer: the micro-controller gets the
# motors and end stops of gpio_sim.c (built as a shared object and
# preloaded), and machine_sim.py looks after docks and nozzles.
#
#   run_toolchanger_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, json, math, os, re, select, subprocess, sys, tempfile
import threading, time, tty

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import head_sim, machine_sim
from run_sim_test import Session, TestFailure, check, wait_for

# How far each dock is from where it is expected - the third one too
# far to be accepted
DOCK_ERRORS = [(0.4, -0.3), (-0.5, 0.6), (1.6, 0.), (0., 0.), (0.2, 0.2),
               (-0.2, -0.4), (0.6, 0.1), (-0.3, 0.2)]
CALIBRATED_DOCKS = (0, 1, 7)
SAFE_Y_OFFSET = 28.6
# How far the head goes from the front of the last dock after a tool
# change that would leave it there (as in indx_toolchanger.py)
LAST_DOCK_CLEARANCE = 40.

def near(a, b, tolerance):
    return all([abs(x - y) <= tolerance for x, y in zip(a, b)])

class Tests:
    def __init__(self, args, workdir, session_class=Session, mcu_env={},
                 dock_errors=DOCK_ERRORS):
        self.args = args
        bus_path = os.path.join(workdir, "puppybus")
        self.sim = head_sim.HeadSim(bus_path)
        self.sim.nozzle = False
        self.sim.start()
        # The state of the simulated machine is memory that this program
        # and the micro-controller share, mapped from a file. That file
        # should be in memory: a write to a mapped file on a disk waits
        # while the system writes that page out, which was seen to stop
        # the micro-controller for 0.1s at a time.
        self.shm_file = None
        gpio_state = os.path.join(workdir, "gpio_state")
        if os.access("/dev/shm", os.W_OK | os.X_OK):
            fd, gpio_state = tempfile.mkstemp(prefix="indx_gpio_state.",
                                              dir="/dev/shm")
            os.close(fd)
            self.shm_file = gpio_state
        self.machine = machine_sim.MachineSim(gpio_state, self.sim,
                                              dock_errors)
        self.machine.start()
        self.state_file = os.path.join(workdir, "toolchanger.state")
        # The "bed" of the heater self-test
        self.bed_file = os.path.join(workdir, "bed_temp")
        self.bed_temp = 25.
        self.bed_rate = 0.          # degrees per second at full power
        self.bed_powers = []
        self.bed_fd = None
        self.write_bed_temp()
        # A micro-controller that makes steps must not be kept waiting
        # (by more than 1ms) - have it run with real-time priority
        mcu_args = []
        try:
            if not subprocess.call(["chrt", "-f", "1", "true"],
                                   stderr=subprocess.DEVNULL):
                mcu_args = ["-r"]
        except OSError:
            pass
        if not mcu_args:
            print("no real-time priority for the micro-controller - it may"
                  " stop with 'Stepper too far in past' on a busy machine")
        self.gcode_dir = os.path.join(workdir, "gcodes")
        if not os.path.isdir(self.gcode_dir):
            os.mkdir(self.gcode_dir)
        self.session = session_class(
            args, workdir, bus_path, cfg_name="sim_toolchanger.cfg",
            cfg_values={"STATE_FILE": self.state_file,
                        "BED_TEMP_FILE": self.bed_file,
                        "GCODE_DIR": self.gcode_dir,
                        "VARS_FILE": os.path.join(workdir, "variables.cfg")},
            mcu_env=dict(mcu_env, LD_PRELOAD=args.gpio_sim,
                         GPIO_SIM_STATE=gpio_state), mcu_args=mcu_args)
        self.z_origin = 0.
    def write_bed_temp(self):
        # (klippy keeps the file open: it is written in place, and in
        # one piece)
        if self.bed_fd is None:
            self.bed_fd = os.open(self.bed_file, os.O_WRONLY | os.O_CREAT)
        os.pwrite(self.bed_fd, b"%08d\n" % (self.bed_temp * 1000.,), 0)
    def changer(self):
        return self.session.api.query("indx_toolchanger")
    def model(self):
        return self.session.api.query("indx_hotend_model")
    # The compensation that an idle nozzle is to get
    def idle_compensation(self):
        raw = self.session.api.query("indx_head")['nozzle_temp_raw']
        return 0.15 * (raw - 25.) * (-11. * 1.7 / 160. - 0.12)
    # Run a script and return the feedrates that the model saw meanwhile
    def watch_feedrate(self, script, timeout=30.):
        api = self.session.api
        feedrates = []
        done = threading.Event()
        def watch():
            while not done.is_set():
                feedrates.append(self.model()['feedrate'])
                time.sleep(0.010)
        thread = threading.Thread(target=watch)
        thread.start()
        try:
            api.gcode_ok(script, timeout)
        finally:
            done.set()
            thread.join()
        return feedrates
    def wait_checked(self):
        wait_for(lambda: self.changer()['state'] != "unchecked", 5.,
                 "the check of the head")
        return self.changer()
    def gcode_error(self, script, text, timeout=60.):
        err = self.session.api.gcode(script, timeout)
        check(err is not None and text in err,
              "'%s' should fail with '%s' and not '%s'" % (script, text, err))
    def check_clean(self):
        violations = self.machine.take_violations()
        check(not violations, "; ".join(violations))
    # Where a simulated motor is once it stands.  (The motors may be
    # some milliseconds behind what klippy takes for the end of a move,
    # more on a machine that keeps the micro-controller waiting.)
    def settled(self, read):
        pos = read()
        for i in range(50):
            time.sleep(0.02)
            last, pos = pos, read()
            if pos == last:
                break
        return pos
    def check_head_at(self, pos, what, tolerance=0.1):
        head = self.settled(self.machine.position)
        check(near(head, pos, tolerance), "%s: the head is at %.2f, %.2f and"
              " not at %.2f, %.2f" % ((what,) + head + tuple(pos)))
    def dock_front(self, dock):
        x, y = self.changer()['docks'][dock]
        return x, y + SAFE_Y_OFFSET
    def take_events(self):
        with self.machine.lock:
            events = self.machine.events
            self.machine.events = []
        return events
    def home(self):
        api = self.session.api
        api.gcode_ok("G28 X Y", 60.)
        api.gcode_ok("SET_KINEMATIC_POSITION Z=10 SET_HOMED=z")
        # Where the Z motor is when the nozzle is at zero
        self.z_origin = self.machine.z_position() - 10.
    def z_position(self):
        return self.settled(self.machine.z_position) - self.z_origin
    def e_position(self):
        return self.settled(self.machine.e_position)
    def stored_state(self):
        with open(self.state_file) as f:
            return json.load(f)
    def restart_klippy(self, state=None):
        self.session.stop_klippy()
        if state is not None:
            with open(self.state_file, "w") as f:
                json.dump(state, f)
        self.session.start_klippy()
        self.session.wait_state("ready")
        return self.wait_checked()

    def test_startup(self):
        api = self.session.api
        self.session.wait_state("ready")
        status = self.wait_checked()
        check(status['state'] == "ready" and status['tool'] == -1
              and status['docks'] == [None] * 8, "state %s" % (status,))
        self.gcode_error("M104 S200", "no nozzle")
        self.gcode_error("SET_HEATER_TEMPERATURE HEATER=extruder TARGET=200",
                         "no nozzle")
        self.home()
        self.gcode_error("T0", "isn't calibrated")
        api.gcode_ok("G1 X120 Y100 F18000")
        api.gcode_ok("M400")
        self.check_head_at((120., 100.), "after homing", 0.15)
        self.check_clean()

    def test_calibration(self):
        api, machine = self.session.api, self.machine
        for dock in CALIBRATED_DOCKS:
            api.gcode_ok("INDX_DOCK_CALIBRATE DOCK=%d" % (dock,), 60.)
            wait_for(lambda: not machine.motors_enabled(), 1.,
                     "the motors to be turned off")
            check(machine.lock_pos <= machine_sim.LOCK_SLACK,
                  "the head is not open (%.2f)" % (machine.lock_pos,))
            self.gcode_error("T0", "being calibrated")
            machine.push_head_into_dock(dock)
            lost = machine.lost_steps()
            api.gcode_ok("INDX_DOCK_ACCEPT", 60.)
            found = self.changer()['docks'][dock]
            check(found is not None and near(found, machine.docks[dock], 0.15),
                  "dock %d found at %s, is at %s"
                  % (dock, found, machine.docks[dock]))
            check(machine.lost_steps() > lost, "the head did not stall")
            self.check_clean()
        # A head that was not put into the dock
        api.gcode_ok("INDX_DOCK_CALIBRATE DOCK=3", 60.)
        self.gcode_error("INDX_DOCK_ACCEPT", "didn't come to a stop")
        self.gcode_error("INDX_DOCK_ACCEPT", "No dock is being calibrated")
        # ... at the last dock: the head may not be left in front of it,
        # as homing from there goes straight to the back
        api.gcode_ok("INDX_DOCK_CALIBRATE DOCK=7", 60.)
        self.gcode_error("INDX_DOCK_ACCEPT", "didn't come to a stop")
        wait_for(lambda: machine.position()[0] < machine.docks[7][0] - 30.,
                 5., "the head to step aside from the last dock")
        # A dock that is not where it belongs
        api.gcode_ok("INDX_DOCK_CALIBRATE DOCK=2", 60.)
        machine.push_head_into_dock(2)
        self.gcode_error("INDX_DOCK_ACCEPT", "from where it is expected")
        # Giving up
        api.gcode_ok("INDX_DOCK_CALIBRATE DOCK=3", 60.)
        api.gcode_ok("INDX_DOCK_ABORT")
        status = self.changer()
        check(status['calibrating'] is None and status['docks'][2] is None
              and status['docks'][3] is None, "state %s" % (status,))
        # ... does not take the head out of the dock
        check(status['head_in_dock'] == 3, "state %s" % (status,))
        for command in ("G28 X Y", "T0", "INDX_DOCK_CALIBRATE DOCK=2"):
            self.gcode_error(command, "may still be in dock 3")
        check(not machine.motors_enabled(), "the motors hold the head")
        self.check_clean()
        # The positions go to the config file
        found = status['docks']
        self.session.firmware_restart("gcode/script",
                                      {"script": "SAVE_CONFIG"})
        self.session.wait_state("ready")
        status = self.wait_checked()
        check(status['tool'] == -1, "state %s" % (status,))
        api = self.session.api
        # The restart does not either
        check(status['head_in_dock'] == 3 and self.stored_state() == {
            'tool': None, 'changing': False, 'head_in_dock': 3},
              "state %s" % (status,))
        self.gcode_error("G28 X Y", "may still be in dock 3")
        self.gcode_error("INDX_DOCK_ASIDE DOCK=2", "dock 3 is the one waiting")
        api.gcode_ok("INDX_DOCK_ASIDE DOCK=3")
        check(self.changer()['head_in_dock'] is None and self.stored_state()
              == {'tool': None, 'changing': False}, "still in the dock")
        for dock in range(8):
            if dock in CALIBRATED_DOCKS:
                check(near(status['docks'][dock], found[dock], 0.001),
                      "dock %d was not stored" % (dock,))
            else:
                check(status['docks'][dock] is None, "dock %d" % (dock,))

    def test_tool_change(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        self.home()
        lost = machine.lost_steps()
        self.take_events()
        # Nothing is known about the lock after a restart
        machine.close_lock()
        api.gcode_ok("M104 T0 S200")
        check(sim.target == 0, "a parked tool is heated")
        api.gcode_ok("G1 X100 Y100 Z5 F18000")
        # No tool -> tool: the head stays at the dock
        api.gcode_ok("T0", 60.)
        check(self.take_events() == ["picked 0"], "pick")
        status = self.changer()
        check(status['tool'] == 0 and not status['head_open'],
              "state %s" % (status,))
        check(self.stored_state() == {'tool': 0, 'changing': False},
              "stored state %s" % (self.stored_state(),))
        # What a record of the printer gets to know of the change
        first, stats = status['last_change'], status['stats']
        check(first['from_tool'] == -1 and first['to_tool'] == 0
              and first['completed'] and first['park_time'] == 0.
              and 1. < first['pickup_time'] <= first['duration'] < 60.,
              "record of the pick: %s" % (first,))
        self.check_head_at(self.dock_front(0), "after the first pick")
        check(abs(self.z_position() - 5.) < 0.02,
              "Z is at %.3f" % (self.z_position(),))
        wait_for(lambda: sim.target == 200, 1., "the target of tool 0")
        # Tool -> tool: the head comes back
        api.gcode_ok("G1 X100 Y100 F18000")
        api.gcode_ok("G1 E2 F600")
        start = time.monotonic()
        api.gcode_ok("T1", 60.)
        taken = time.monotonic() - start
        check(self.take_events() == ["lock tight", "parked in 0", "picked 1"],
              "change")
        status = self.changer()
        change = status['last_change']
        check(change['id'] == first['id'] + 1 and change['from_tool'] == 0
              and change['to_tool'] == 1 and change['completed']
              and change['park_time'] > 1. and change['pickup_time'] > 1.
              and (change['park_time'] + change['pickup_time']
                   < change['duration'] < taken),
              "record of the change: %s (it took %.3fs)" % (change, taken))
        check(status['stats'] == dict(stats, changes=stats['changes'] + 1),
              "counts: %s after %s" % (status['stats'], stats))
        check(machine.dock_nozzles[0] == 0 and machine.head_nozzle == 1,
              "the nozzles are in the wrong places")
        self.check_head_at((100., 100.), "after the change")
        check(abs(self.z_position() - 5.) < 0.02,
              "Z is at %.3f" % (self.z_position(),))
        check(self.changer()['tool'] == 1 and sim.target == 0,
              "tool 1 is heated to %d" % (sim.target,))
        # Targets belong to tools
        api.gcode_ok("M104 T0 S215")
        check(sim.target == 0, "the target of a parked tool was applied")
        api.gcode_ok("M104 S180")
        wait_for(lambda: sim.target == 180, 1., "the target of tool 1")
        api.gcode_ok("M104 T1 S0")
        wait_for(lambda: sim.target == 0, 1., "no target")
        # Prusa's parameters: stay at the dock, no lift, no return of Z.
        # (Not in front of the last dock, though: a home from there goes
        # into what is behind it, so the head steps aside.)
        api.gcode_ok("T7 S1 L0 D0", 60.)
        x, y = self.dock_front(7)
        self.check_head_at((x - LAST_DOCK_CLEARANCE, y), "after a change to"
                           " the last tool without return")
        api.gcode_ok("G1 Z5")
        api.gcode_ok("T0 D0", 60.)
        check(abs(self.z_position() - 7.) < 0.02,
              "Z is at %.3f after a change without Z return"
              % (self.z_position(),))
        wait_for(lambda: sim.target == 215, 1., "the kept target of tool 0")
        # What a web interface sends for the heater of the head is a
        # target of the tool in the head as well
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=extruder TARGET=185")
        wait_for(lambda: sim.target == 185, 1., "the target of the heater")
        check(self.changer()['targets'][0] == 185., "the target of tool 0")
        api.gcode_ok("T1", 60.)
        check(sim.target == 0, "tool 1 is heated to %d" % (sim.target,))
        api.gcode_ok("T0", 60.)
        wait_for(lambda: sim.target == 185, 1., "the target of the heater"
                 " is kept")
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=extruder")
        wait_for(lambda: sim.target == 0, 1., "the heater is off")
        check(self.changer()['targets'] == [0.] * 8, "targets")
        api.gcode_ok("M104 S215")
        api.gcode_ok("P0", 60.)
        status = self.changer()
        check(status['tool'] == -1 and status['head_open']
              and sim.target == 0, "state %s" % (status,))
        check(machine.head_nozzle is None
              and machine.dock_nozzles == list(range(8)),
              "the nozzles are not back in their docks")
        self.gcode_error("M104 S200", "no nozzle")
        self.gcode_error("SET_HEATER_TEMPERATURE HEATER=extruder TARGET=200",
                         "no nozzle")
        api.gcode_ok("TURN_OFF_HEATERS")
        check(self.changer()['targets'] == [0.] * 8, "targets were kept")
        check(machine.lost_steps() == lost, "the motors lost steps")
        self.check_clean()

    # The menu of the screen, worked with its buttons, and what the
    # printer tells a screen
    def press(self, button, count=1):
        for i in range(count):
            self.machine.press_button(button)
    def wait_idle(self):
        api = self.session.api
        wait_for(lambda: api.query("idle_timeout")['state'] != "Printing",
                 10., "the printer to come to rest")
    def test_screen(self):
        api, machine = self.session.api, self.machine
        menu_running = lambda: api.query("menu")['running']
        status = self.changer()
        check(status['tool'] == -1 and not status['busy']
              and status['notice'] is None, "state %s" % (status,))
        # The filament of the nozzle that is in the head
        api.gcode_ok("SET_FILAMENT TYPE=PLA TOOL=1")
        status = api.query("filaments")
        check(status['active_tool'] == -1 and status['name'] == "---"
              and status['loaded'][1] == "PLA", "filaments %s" % (status,))
        self.gcode_error("SET_FILAMENT TYPE=PETG", "No tool is selected")
        # The menu: "Tools" is the last line of the main menu, its tools
        # follow the line that leads back. Tool 2 has no dock yet - that
        # is refused as it is from the console.
        self.wait_idle()
        check(not menu_running(), "the menu is open")
        self.press(machine_sim.BUTTON_CLICK)
        wait_for(menu_running, 2., "the menu")
        self.press(machine_sim.BUTTON_DOWN, 12)
        self.press(machine_sim.BUTTON_CLICK)
        self.press(machine_sim.BUTTON_DOWN, 3)
        pos = api.output_pos()
        self.press(machine_sim.BUTTON_CLICK)
        wait_for(lambda: "Dock 2 isn't calibrated" in api.output_since(pos),
                 5., "the refusal of a tool without a dock")
        check(self.changer()['tool'] == -1, "a tool without a dock")
        # Pick tool 1
        self.press(machine_sim.BUTTON_UP)
        seen_busy = []
        self.press(machine_sim.BUTTON_CLICK)
        def picked():
            status = self.changer()
            seen_busy.append(status['busy'])
            return status['tool'] == 1
        wait_for(picked, 60., "the tool that the menu picks")
        check(machine.head_nozzle == 1 and machine.dock_nozzles[1] is None,
              "the nozzle of the menu is in the head")
        check(True in seen_busy, "a tool change is reported")
        wait_for(lambda: not self.changer()['busy'], 10.,
                 "the end of the tool change")
        status = api.query("filaments")
        check(status['active_tool'] == 1 and status['name'] == "PLA",
              "filaments %s" % (status,))
        api.gcode_ok("SET_FILAMENT TYPE=PETG")
        check(api.query("filaments")['loaded'][1] == "PETG",
              "SET_FILAMENT is not for the tool in the head")
        # Park it: the line after the eight tools
        self.wait_idle()
        self.press(machine_sim.BUTTON_DOWN, 7)
        self.press(machine_sim.BUTTON_CLICK)
        wait_for(lambda: self.changer()['tool'] == -1, 60.,
                 "the menu to park the tool")
        check(machine.head_nozzle is None
              and machine.dock_nozzles == list(range(8)),
              "the nozzles are not back in their docks")
        check(api.query("filaments")['active_tool'] == -1,
              "the filament of an empty head")
        # Start the calibration of dock 3: the menu of the docks is the
        # last line. No tool is picked meanwhile.
        self.wait_idle()
        pos = api.output_pos()
        self.press(machine_sim.BUTTON_DOWN, 20)
        self.press(machine_sim.BUTTON_CLICK)
        self.press(machine_sim.BUTTON_DOWN, 4)
        self.press(machine_sim.BUTTON_CLICK)
        wait_for(lambda: self.changer()['calibrating'] == 3, 60.,
                 "the dock calibration of the menu")
        check(not machine.motors_enabled(), "the motors hold the head")
        self.wait_idle()
        self.press(machine_sim.BUTTON_BACK)
        self.press(machine_sim.BUTTON_UP, 20)
        self.press(machine_sim.BUTTON_DOWN)
        self.press(machine_sim.BUTTON_CLICK)
        wait_for(lambda: "is being calibrated" in api.output_since(pos), 5.,
                 "the refusal of a tool change")
        check(self.changer()['tool'] == -1, "a tool change in a calibration")
        # Give the calibration up: the line after the eight docks
        self.press(machine_sim.BUTTON_DOWN, 20)
        self.press(machine_sim.BUTTON_CLICK)
        self.press(machine_sim.BUTTON_UP, 20)
        self.press(machine_sim.BUTTON_DOWN, 9)
        self.press(machine_sim.BUTTON_CLICK)
        wait_for(lambda: self.changer()['calibrating'] is None, 5.,
                 "the menu to give the calibration up")
        # The same line tells then that the head is out of the dock, once
        # the screen says so: it is drawn every half second, and a line
        # does what it said when it was drawn
        time.sleep(1.5)
        self.press(machine_sim.BUTTON_CLICK)
        wait_for(lambda: self.changer()['head_in_dock'] is None, 5.,
                 "the menu to tell that the head is out of the dock")
        self.press(machine_sim.BUTTON_BACK, 3)
        wait_for(lambda: not menu_running(), 2., "the menu to close")
        # (the tests that follow start without a filament)
        api.gcode_ok("SET_FILAMENT TYPE=--- TOOL=1\nFILAMENT_PURGED TOOL=1")
        api.gcode_ok("G28 X Y", 60.)
        api.gcode_ok("G1 X100 Y100 F18000")
        self.take_events()
        self.check_clean()

    def test_fresh_lock(self):
        api, machine = self.session.api, self.machine
        self.take_events()
        api.gcode_ok("T1", 60.)
        api.gcode_ok("G92 E0")
        start = self.e_position()
        # An extrusion that is refused tightens nothing
        self.gcode_error("G1 E60 F1800", "Extrude only move too long")
        # A retraction right after a pick would open the lock
        api.gcode_ok("G1 E-1 F1800")
        api.gcode_ok("M400")
        check(self.take_events() == ["picked 1", "lock tight"], "lock")
        moved = self.e_position() - start
        check(abs(moved + 1.) < 0.02,
              "the extruder moved by %.3f" % (moved,))
        # A purge in the nozzle cleaner tightens the lock as well (it does
        # not go through the moves of g-code): the retraction after it
        # needs nothing done first
        api.gcode_ok("T0", 60.)
        api.gcode_ok("G750 E2 F5")
        api.gcode_ok("G92 E0")
        start = self.e_position()
        with machine.lock:
            machine.e_peak = start
        api.gcode_ok("G1 E-1 F1800")
        api.gcode_ok("M400")
        moved = self.e_position() - start
        check(abs(moved + 1.) < 0.02 and machine.e_peak - start < 0.1,
              "after a purge the extruder moved by %.3f, with %.3f forth"
              " first" % (moved, machine.e_peak - start))
        check(self.take_events() == ["parked in 1", "picked 0", "lock tight"],
              "lock after a purge")
        api.gcode_ok("T1", 60.)
        api.gcode_ok("G92 E0")
        api.gcode_ok("G1 E1.5 F1800")
        self.check_clean()

    def test_offsets(self):
        api = self.session.api
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=0 X=0.5 Y=-0.3 Z=0.2")
        # With a bed mesh that has a slope of 0.1mm per mm along X here.
        # It is looked up where the nozzle is - at X100, where it is 0,
        # with either tool - and not where the tool head is.
        api.gcode_ok("BED_MESH_PROFILE LOAD=slope")
        api.gcode_ok("G1 X100 Y100 Z5 F18000")
        for tool, pos in ((0, (99.5, 100.3, 4.8)), (1, (100., 100., 5.)),
                          (0, (99.5, 100.3, 4.8))):
            api.gcode_ok("T%d" % (tool,), 60.)
            self.check_head_at(pos[:2], "with tool %d" % (tool,))
            check(abs(self.z_position() - pos[2]) < 0.02,
                  "Z is at %.3f with tool %d" % (self.z_position(), tool))
            gcode_pos = api.query("gcode_move")['gcode_position']
            check(near(gcode_pos[:3], (100., 100., 5.), 0.001),
                  "g-code position %s with tool %d" % (gcode_pos, tool))
        api.gcode_ok("G1 X104")
        api.gcode_ok("M400")
        self.check_head_at((103.5, 100.3), "on the slope of the mesh")
        check(abs(self.z_position() - 5.2) < 0.02,
              "Z is at %.3f on the slope of the mesh" % (self.z_position(),))
        # An offset that changes moves the lookup with it
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=0 X=1.5")
        api.gcode_ok("G1 X104 Z5")
        api.gcode_ok("M400")
        self.check_head_at((102.5, 100.3), "with another offset")
        check(abs(self.z_position() - 5.2) < 0.02,
              "Z is at %.3f with another offset" % (self.z_position(),))
        api.gcode_ok("BED_MESH_CLEAR")
        # At the end of an axis the next nozzle may not reach the place
        # of the last one: the head goes as far as it can
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=0 X=0.5")
        for tool, start, head, pos in (
                (1, "X262.5 Y207.7", (262., 207.7), (262., 207.7, 5.)),
                (0, "Y208", (261.5, 208.), (262., 207.7, 5.))):
            api.gcode_ok("G1 %s Z5 F18000" % (start,))
            api.gcode_ok("T%d" % (tool,), 60.)
            self.check_head_at(head, "in the corner with tool %d" % (tool,))
            gcode_pos = api.query("gcode_move")['gcode_position']
            check(near(gcode_pos[:3], pos, 0.001),
                  "g-code position %s in the corner with tool %d"
                  % (gcode_pos, tool))
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=0 X=0 Y=0 Z=0")
        api.gcode_ok("G1 X100 Y100 Z5 F18000")
        api.gcode_ok("M400")
        self.check_head_at((100., 100.), "without an offset")
        self.check_clean()

    def test_retries(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("P0", 60.)
        self.take_events()
        stats = self.changer()['stats']
        machine.fail_pickups = 1
        pos = api.output_pos()
        api.gcode_ok("T0", 90.)
        check(self.take_events() == ["pickup failed", "picked 0"], "pick")
        check("Trying again" in api.output_since(pos), "no report")
        machine.fail_parks = 1
        pos = api.output_pos()
        api.gcode_ok("P0", 90.)
        check(self.take_events() == ["park failed", "parked in 0"], "park")
        check("Parking it again" in api.output_since(pos), "no report")
        self.check_clean()
        counted = dict(stats, changes=stats['changes'] + 2,
                       pickup_retries=stats['pickup_retries'] + 1,
                       park_retries=stats['park_retries'] + 1)
        check(self.changer()['stats'] == counted,
              "counts: %s, not %s" % (self.changer()['stats'], counted))
        # A dock without a nozzle
        machine.fail_pickups = 100
        self.gcode_error("T0", "Couldn't pick up tool 0", 120.)
        machine.fail_pickups = 0
        status = self.changer()
        check(status['tool'] == -1 and not status['head_open'],
              "state %s" % (status,))
        change = status['last_change']
        check(status['stats']['failed_changes'] == stats['failed_changes'] + 1
              and status['stats']['changes'] == counted['changes']
              and status['stats']['pickup_retries'] > counted['pickup_retries']
              and not change['completed'] and change['to_tool'] == 0
              and 1. < change['pickup_time'] <= change['duration'],
              "record of a failed pick: %s" % (status,))
        self.gcode_error("M104 S200", "no nozzle")
        api.gcode_ok("T0", 90.)
        # A nozzle that does not come off
        machine.fail_parks = 100
        self.gcode_error("P0", "Couldn't park tool 0", 120.)
        machine.fail_parks = 0
        check(self.changer()['tool'] == 0 and machine.head_nozzle == 0,
              "state %s" % (self.changer(),))
        api.gcode_ok("P0", 90.)
        check(machine.dock_nozzles == list(range(8)), "nozzles")
        self.take_events()
        self.check_clean()

    def test_restart(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("T1", 60.)
        api.gcode_ok("G1 E2 F600")
        # The tool is known after a restart, the position is not
        self.session.firmware_restart()
        self.session.wait_state("ready")
        status = self.wait_checked()
        check(status['state'] == "ready" and status['tool'] == 1,
              "state %s" % (status,))
        api = self.session.api
        api.gcode_ok("M104 S200")
        api.gcode_ok("T0", 90.)
        check(machine.head_nozzle == 0, "no change after a restart")
        self.check_clean()
        # A change that did not come to its end, in the last dock (behind
        # which the waste bin is): nothing homes before the head is out
        status = self.restart_klippy({'tool': None, 'changing': True,
                                      'head_in_dock': 7})
        check(status['state'] == "unknown_nozzle"
              and status['head_in_dock'] == 7, "state %s" % (status,))
        api = self.session.api
        self.gcode_error("G28 X Y", "may still be in dock 7")
        api.gcode_ok("INDX_DOCK_ASIDE DOCK=7")
        check(self.stored_state() == {'tool': None, 'changing': True},
              "stored state %s" % (self.stored_state(),))
        # ... and which nozzle is it?
        self.gcode_error("T1", "doesn't know which")
        self.gcode_error("P0", "doesn't know which")
        self.gcode_error("INDX_SET_TOOL TOOL=-1", "There is a nozzle")
        api.gcode_ok("INDX_SET_TOOL TOOL=0")
        api.gcode_ok("P0", 90.)
        self.gcode_error("INDX_SET_TOOL TOOL=0", "There is no nozzle")
        check(machine.dock_nozzles == list(range(8)), "nozzles")
        # A nozzle that was taken out while the printer was off
        status = self.restart_klippy({'tool': 7, 'changing': False})
        check(status['state'] == "ready" and status['tool'] == -1,
              "state %s" % (status,))
        check(self.stored_state()['tool'] is None, "stored state")
        # ... and one that was put in
        machine.dock_nozzles[1] = None
        machine.insert_nozzle(1)
        status = self.restart_klippy()
        check(status['state'] == "unknown_nozzle", "state %s" % (status,))
        self.session.api.gcode_ok("INDX_SET_TOOL TOOL=1")
        self.take_events()
        self.check_clean()

    def test_park_nozzle(self):
        api, machine = self.session.api, self.machine
        # A nozzle that is not known (it is the one of dock 1)
        status = self.restart_klippy({'tool': None, 'changing': True})
        check(status['state'] == "unknown_nozzle", "state %s" % (status,))
        api = self.session.api
        self.gcode_error("INDX_PARK_NOZZLE", "Say which dock")
        self.gcode_error("INDX_PARK_NOZZLE DOCK=3", "isn't calibrated")
        # Dock 0 holds a nozzle: the head has to come to a stop at it
        lost = machine.lost_steps()
        self.gcode_error("INDX_PARK_NOZZLE DOCK=0", "Dock 0 isn't free",
                         90.)
        self.check_clean()
        check(machine.head_nozzle == 1
              and machine.dock_nozzles == [0, None] + list(range(2, 8)),
              "the nozzles after a dock that was not free")
        status = self.changer()
        check(status['state'] == "unknown_nozzle" and not status['busy'],
              "state %s" % (status,))
        homed = api.query("toolhead")['homed_axes']
        check('x' not in homed and 'y' not in homed,
              "X and Y are still homed after a stop (%s)" % (homed,))
        # Homing lost steps too, a push into the dock would lose many
        pushed = (machine.lost_steps() - lost) / (2. * 25.)
        check(pushed < 3., "%.2fmm of steps were lost" % (pushed,))
        x, y = self.changer()['docks'][0]
        self.check_head_at((x, y + SAFE_Y_OFFSET + 25.),
                           "after a dock that was not free", 1.)
        # Its own dock is free
        self.take_events()
        api.gcode_ok("INDX_PARK_NOZZLE DOCK=1", 90.)
        check(self.take_events() == ["parked in 1"], "park")
        check(machine.head_nozzle is None
              and machine.dock_nozzles == list(range(8)), "nozzles")
        status = self.changer()
        check(status['state'] == "ready" and status['tool'] == -1
              and status['head_open'], "state %s" % (status,))
        self.check_head_at(self.dock_front(1), "after parking")
        self.gcode_error("INDX_PARK_NOZZLE DOCK=1", "no nozzle")
        self.check_clean()
        # A tool that is known goes the same way, with Prusa's command
        api.gcode_ok("T0", 90.)
        self.take_events()
        api.gcode_ok("M1984", 90.)
        check(self.take_events() == ["parked in 0"], "park of a known tool")
        api.gcode_ok("T7", 90.)
        self.gcode_error("M1984 T1", "Dock 1 isn't free", 90.)
        self.check_clean()
        check(self.changer()['tool'] == 7, "the tool after a stop")
        api.gcode_ok("M1984 T7", 90.)
        check(machine.dock_nozzles == list(range(8)), "nozzles")
        x, y = self.dock_front(7)
        self.check_head_at((x - LAST_DOCK_CLEARANCE, y), "after the last"
                           " tool was parked")
        self.check_clean()
        # What the check is for: a nozzle that is told to be another one
        # is pushed into a nozzle
        api.gcode_ok("T1", 90.)
        self.restart_klippy({'tool': 0, 'changing': False})
        api = self.session.api
        api.gcode("P0", 240.)
        violations = machine.take_violations()
        check(any(["dock 0, which holds one" in v for v in violations]),
              "a push into a nozzle went unnoticed (%s)" % (violations,))
        # Back to tool 1 in the head
        with machine.lock:
            machine.dock_nozzles[1] = None
        machine.insert_nozzle(1)
        self.restart_klippy({'tool': 1, 'changing': False})
        self.session.api.gcode_ok("G28 X Y", 60.)
        check(self.changer()['tool'] == 1, "tool")
        self.take_events()
        self.check_clean()

    # Run a script and return the heater targets that the head got
    # meanwhile, in their order
    # What the head was told during a command, as a list of the values
    # of something in its configuration (repeats left out).  The list
    # starts with what was set before the command.
    def config_mark(self):
        with self.sim.lock:
            return max(len(self.sim.config_log) - 1, 0)
    def config_history(self, mark, key):
        # (what the command set last is on its way to the head)
        time.sleep(0.3)
        with self.sim.lock:
            log = [config for t, config in self.sim.config_log[mark:]]
        res = []
        for config in log:
            value = key(config)
            if not res or res[-1] != value:
                res.append(value)
        return res
    def watch_targets(self, script, timeout=30.):
        mark = self.config_mark()
        self.session.api.gcode_ok(script, timeout)
        return self.config_history(mark, lambda c: c['target'])
    def cleaner_pos(self, x, y):
        origin = machine_sim.CLEANER_ORIGIN
        return origin[0] + x, origin[1] + y
    def take_cleaner(self):
        machine = self.machine
        with machine.lock:
            res = machine.purged, machine.brush_strokes
            machine.purged = 0.
            machine.brush_strokes = 0
        return res

    def test_cleaner(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        check(self.changer()['tool'] == 1, "no tool")
        self.home()
        api.gcode_ok("G1 X120 Y100 F18000")
        # A move in the coordinates of the cleaner puts the nozzle
        # there, not the tool head
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=1 X=0.4 Y=-0.3")
        api.gcode_ok("G750 X-12 Y40")
        self.check_head_at(self.cleaner_pos(-12.4, 40.3), "G750")
        gcode_pos = api.query("gcode_move")['gcode_position']
        check(near(gcode_pos[:2], self.cleaner_pos(-12., 40.), 0.001),
              "g-code position %s after G750" % (gcode_pos,))
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=1 X=0 Y=0")
        api.gcode_ok("G1 X120 Y100 F18000")
        self.take_cleaner()
        # A sequence starts with the way into the bin, around its wall
        api.gcode_ok("G12", 60.)
        self.check_head_at(self.cleaner_pos(0., 96.5), "after G12")
        seen = self.take_cleaner()
        check(seen == (0., 8), "'clean': %s" % (seen,))
        status = api.query("indx_nozzle_cleaner")
        check(status['sequence_counts']['enter_cleaner'] == 1
              and status['sequence_counts']['clean'] == 1
              and status['running'] is None, "status %s" % (status,))
        # ... a second one does not
        api.gcode_ok("INDX_CLEAN_NOZZLE SEQUENCE=quick_clean", 60.)
        seen = self.take_cleaner()
        check(seen == (0., 2), "'quick_clean': %s" % (seen,))
        api.gcode_ok("G12 S90", 60.)
        counts = api.query("indx_nozzle_cleaner")['sequence_counts']
        check(counts['enter_cleaner'] == 1
              and counts['enter_cleaner_from_inside'] == 1,
              "counts %s" % (counts,))
        # Purging: into the bin, slower with a flexible filament
        start = time.monotonic()
        api.gcode_ok("G12 S20", 60.)
        duration = time.monotonic() - start
        purged, strokes = self.take_cleaner()
        check(abs(purged - 25.) < 0.1, "%.2fmm were purged" % (purged,))
        api.gcode_ok("SET_FILAMENT TYPE=FLEX TOOL=1")
        start = time.monotonic()
        api.gcode_ok("INDX_CLEAN_NOZZLE SEQUENCE=purge_clean", 60.)
        flex_duration = time.monotonic() - start
        purged, strokes = self.take_cleaner()
        check(abs(purged - 25.) < 0.1, "%.2fmm of flexible filament were"
              " purged" % (purged,))
        check(4. < flex_duration - duration < 9.,
              "the purges took %.1fs and %.1fs" % (duration, flex_duration))
        # The blob is shaken off with an acceleration of its own
        accel = api.query("toolhead")['max_accel']
        api.gcode_ok("G12 S30", 60.)
        check(api.query("toolhead")['max_accel'] == accel, "acceleration")
        # Out of the bin, once
        api.gcode_ok("G12 S91", 60.)
        self.check_head_at(self.cleaner_pos(-12., 99.5), "after the exit")
        api.gcode_ok("G12 S91", 60.)
        counts = api.query("indx_nozzle_cleaner")['sequence_counts']
        check(counts['exit_cleaner'] == 1, "counts %s" % (counts,))
        self.gcode_error("G12 S5", "unknown sequence")
        self.gcode_error("INDX_CLEAN_NOZZLE SEQUENCE=wash", "Unknown")
        self.check_clean()
        # A straight line into the bin is what the simulation objects to
        api.gcode_ok("G1 X%.2f Y%.2f F18000" % self.cleaner_pos(-12., 50.))
        api.gcode_ok("G1 X%.2f F18000" % (self.cleaner_pos(0., 50.)[0],))
        api.gcode_ok("M400")
        violations = machine.take_violations()
        check(len(violations) == 1 and "wall" in violations[0],
              "through the wall: %s" % (violations,))
        api.gcode_ok("G12 S91", 60.)
        self.check_clean()
        # A tool change knows the bin.  A nozzle that is inside it when
        # it is to be parked leaves by the cleaner's way out first - a
        # park goes to its dock in a straight line, and from in there
        # that is through the wall (the first printer's nozzle went that
        # way, 2026-12-14)
        api.gcode_ok("G12 S20", 60.)
        self.take_cleaner()
        self.take_events()
        exits = api.query("indx_nozzle_cleaner")['sequence_counts'][
            'exit_cleaner']
        machine.max_wall_push = 0.
        api.gcode_ok("P0 S1", 90.)
        check(self.take_events() == ["parked in 1"],
              "tool 1 was not parked from inside the bin")
        counts = api.query("indx_nozzle_cleaner")['sequence_counts']
        check(counts['exit_cleaner'] == exits + 1
              and machine.max_wall_push <= 0.,
              "a park from inside the bin: %d exits before, counts %s, the"
              " nozzle %.2fmm in a wall"
              % (exits, counts, machine.max_wall_push))
        self.check_clean()
        # ... and a change that returns to where it began does not take
        # the new nozzle back into the bin
        api.gcode_ok("T1 S1", 90.)
        api.gcode_ok("G12 S90", 60.)
        api.gcode_ok("T0", 90.)
        check(not near(self.settled(machine.position),
                       self.cleaner_pos(0., 99.5), 20.),
              "a tool change from inside the bin went back into it: the"
              " head is at %.2f, %.2f" % self.settled(machine.position))
        check(machine.max_wall_push <= 0., "that change put the nozzle"
              " %.2fmm into a wall" % (machine.max_wall_push,))
        self.check_clean()
        # The last dock is to the right of the bin's corner: from the
        # cleaner's exit the straight line to it is through the wall
        # (past its front end by a hair, on the first printer's shorter
        # bin).  The nozzle goes around the corner, with P0 ...
        api.gcode_ok("T7 S1", 90.)
        api.gcode_ok("G12 S90", 60.)
        api.gcode_ok("G12 S91", 60.)
        machine.max_wall_push = 0.
        api.gcode_ok("P0 S1", 90.)
        check(machine.max_wall_push <= 0., "the park of the last tool from"
              " the cleaner's exit put the nozzle %.2fmm into a wall"
              % (machine.max_wall_push,))
        self.check_clean()
        # ... and back from that dock to where the change began: to the
        # cleaner's exit, to the bed beside the bin, and to behind the
        # cleaner (from another dock too)
        def goes_back(tool, new_tool, x, y):
            api.gcode_ok("T%d S1" % (tool,), 90.)
            api.gcode_ok("G1 X200 Y100 F18000")
            api.gcode_ok("G1 X%.2f F18000" % (
                min(x, self.cleaner_pos(-12., 0.)[0]),))
            api.gcode_ok("G1 Y%.2f F18000\nG1 X%.2f F18000\nM400" % (y, x))
            self.check_clean()
            machine.max_wall_push = 0.
            api.gcode_ok("T%d" % (new_tool,), 90.)
            what = "T%d with a return to %.1f, %.1f" % (new_tool, x, y)
            check(machine.max_wall_push <= 0., "%s put the nozzle %.2fmm into"
                  " a wall" % (what, machine.max_wall_push))
            pos = api.query("gcode_move")['gcode_position']
            check(near(pos[:2], (x, y), 0.01), "%s: the nozzle is at %.2f,"
                  " %.2f" % (what, pos[0], pos[1]))
            self.check_clean()
        x, y = self.cleaner_pos(-12., 99.5)
        goes_back(0, 7, x, y)
        goes_back(0, 7, 240., 195.)
        goes_back(0, 7, 100., 100.)
        goes_back(0, 7, 255., 200.)
        goes_back(0, 1, 255., 200.)
        # ... and with the G27 of a print's tool change
        api.gcode_ok("T7 S1", 90.)
        api.gcode_ok("G12 S90", 60.)
        api.gcode_ok("G12 S91", 60.)
        machine.max_wall_push = 0.
        api.gcode_ok("G27 W3", 60.)
        self.check_head_at(self.dock_front(7), "G27 from the cleaner's exit")
        check(machine.max_wall_push <= 0., "G27 of the last tool from the"
              " cleaner's exit put the nozzle %.2fmm into a wall"
              % (machine.max_wall_push,))
        self.check_clean()
        # ... and from over a print, where the way of the last tool is
        # around the corner too: the nozzle is up and its filament back
        # before anything moves sideways
        api.gcode_ok("G1 X100 Y100 Z0.4 F18000")
        api.gcode_ok("M400")
        start = self.settled(machine.position)
        z0, e0 = self.z_position(), self.e_position()
        low, done = [], []
        def watch():
            while not done:
                x, y = machine.position()
                z = machine.z_position() - self.z_origin
                e = machine.e_position()
                if (max(abs(x - start[0]), abs(y - start[1])) > 1.
                    and (z < z0 + 2. - 0.05 or e > e0 - 8. + 0.05)):
                    low.append((x, y, z, e))
                time.sleep(0.005)
        thread = threading.Thread(target=watch)
        thread.start()
        try:
            api.gcode_ok("G27 W3 Z2 P2 R8 V20", 60.)
            api.gcode_ok("M400")
        finally:
            done.append(True)
            thread.join()
        check(not low, "G27 of the last tool from over the bed moved"
              " sideways before the nozzle was up and the filament back:"
              " at %s (it began at %.2f, %.2f, Z %.2f, E %.2f)"
              % (low[:1], start[0], start[1], z0, e0))
        self.check_head_at(self.dock_front(7), "G27 from over the bed")
        check(abs(self.z_position() - z0 - 2.) < 0.02
              and abs(self.e_position() - e0 + 8.) < 0.02,
              "after it Z is at %.3f and the extruder went by %.3fmm"
              % (self.z_position(), self.e_position() - e0))
        self.check_clean()
        api.gcode_ok("T1", 90.)
        self.take_events()
        self.take_cleaner()
        # Before a nozzle is measured: purged hot, wiped where the
        # filament is soft, cooled down for probing and wiped once more
        api.gcode_ok("SET_FILAMENT TYPE=ASA TOOL=1")
        self.take_cleaner()
        quick = api.query("indx_nozzle_cleaner")['sequence_counts'][
            'quick_clean']
        targets = self.watch_targets("INDX_CLEAN_NOZZLE FOR_PROBING=1", 240.)
        check(targets == [0, 260, 170, 150], "targets %s" % (targets,))
        purged, strokes = self.take_cleaner()
        check(abs(purged - 25.) < 0.1 and strokes == 24 + 2
              and api.query("indx_nozzle_cleaner")['sequence_counts'][
                  'quick_clean'] == quick + 1,
              "%.2fmm purged, %d strokes" % (purged, strokes))
        # (the temperature that the head reports and regulates on is not
        # the one of the nozzle: indx_hotend_model.py corrects it)
        temp = api.query("indx_head")['nozzle_temp']
        check(abs(temp - 150.) < 4., "the nozzle is at %.1f" % (temp,))
        self.check_head_at(self.cleaner_pos(-10.35, -8.), "after cleaning")
        # (a pause goes by that, until the nozzle is in the cleaner again)
        probing_temp = lambda: api.query("indx_nozzle_cleaner")['probing_temp']
        check(probing_temp() == 150., "ready for probing at %s"
              % (probing_temp(),))
        api.gcode_ok("M104 S0")
        wait_for(lambda: sim.target == 0, 5., "the heater to be off")
        api.gcode_ok("SET_FILAMENT TYPE=--- TOOL=1")
        self.check_clean()
        # All the nozzles, one after the other
        self.take_events()
        targets = self.watch_targets("INDX_CLEAN_TOOLS TOOLS=0,7 TEMP=200",
                                     240.)
        check(probing_temp() is None, "still ready for probing at %s"
              % (probing_temp(),))
        check(targets == [0, 200, 0, 200, 0], "targets %s" % (targets,))
        check(self.take_events() == ["parked in 1", "picked 0", "parked in 0",
                                     "picked 7", "parked in 7"],
              "tools were not cleaned one by one")
        purged, strokes = self.take_cleaner()
        check(purged == 0. and strokes == 48,
              "%.2fmm purged, %d strokes" % (purged, strokes))
        check(self.changer()['targets'] == [0.] * 8, "targets")
        self.gcode_error("INDX_CLEAN_TOOLS", "No tool to clean")
        self.gcode_error("INDX_CLEAN_TOOLS TOOLS=3", "isn't calibrated")
        api.gcode_ok("T1", 90.)
        # A nozzle that is lost while it is heated for cleaning: the
        # wait for it ends with an error (it holds up all other g-code,
        # and with that what is done about a lost nozzle)
        errors = []
        thread = threading.Thread(target=lambda: errors.append(
            api.gcode("INDX_CLEAN_TOOLS TOOLS=1 TEMP=200", 120.)))
        thread.start()
        wait_for(lambda: sim.target == 200, 60., "the nozzle to be heated")
        sim.stuck_temp = 40.
        machine.remove_nozzle()
        thread.join()
        check(errors[0] is not None and "turned off while the nozzle was"
              " heating" in errors[0], "cleaning without a nozzle: %s"
              % (errors[0],))
        wait_for(lambda: self.changer()['tool'] == -1, 5., "the tool state")
        check(sim.target == 0, "the heater is on (%d)" % (sim.target,))
        sim.stuck_temp = None
        machine.set_dock_nozzle(1, 1)
        api.gcode_ok("T1", 90.)
        self.take_events()
        self.take_cleaner()
        self.check_clean()

    # What the g-code of a print has around a tool change: M109 with
    # the R and C of Prusa's firmware, and G27 - to the dock of the tool,
    # with the filament pulled back on the way
    def test_print_commands(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        before = self.changer()['tool']
        self.home()
        api.gcode_ok("T0", 90.)
        # (the head gets a target of the heater with its next reading)
        def wait_target(target):
            wait_for(lambda: sim.target == target, 2.,
                     "a target of %d (it is %d)" % (target, sim.target))
        # R sets a target and waits for the nozzle to cool down to it
        api.gcode_ok("M104 S150")
        api.gcode_ok("M106 S255")
        api.gcode_ok("M109 R85", 240.)
        wait_target(85)
        check(abs(sim.temp - 85.) < 3.5, "after M109 R85: %.1fC" % (sim.temp,))
        api.gcode_ok("M107")
        # C waits for a temperature on the way up, and leaves the target
        api.gcode_ok("M104 S120")
        api.gcode_ok("M109 C100", 90.)
        wait_target(120)
        check(96.5 < sim.temp < 121.,
              "after M109 C100: %.1fC, target %d" % (sim.temp, sim.target))
        # ... but not for one that the nozzle is not on its way to
        start = time.monotonic()
        api.gcode_ok("M109 C200", 90.)
        check(time.monotonic() - start < 3. and sim.target == 120,
              "M109 C200 with a target of 120 took %.1fs (target %d)"
              % (time.monotonic() - start, sim.target))
        api.gcode_ok("M109 S120", 90.)
        api.gcode_ok("M104 S0")
        # G27: to the front of the dock, Z up on a ramp and the filament
        # back by the time the head is there
        api.gcode_ok("M83")
        api.gcode_ok("G1 X100 Y100 Z5 F18000")
        api.gcode_ok("G1 E3 F600")
        api.gcode_ok("M400")
        e = machine.e_position()
        api.gcode_ok("G27 W3 Z2 P2 R8 V20 A30", 60.)
        self.check_head_at(self.dock_front(0), "after G27")
        check(abs(machine.e_position() - (e - 8.)) < 0.02,
              "the extruder went by %.3fmm with G27 R8"
              % (machine.e_position() - e,))
        check(abs(self.z_position() - 7.) < 0.02,
              "Z is at %.3f after G27 Z2 P2 from 5" % (self.z_position(),))
        gcode_pos = api.query("gcode_move")['gcode_position']
        check(near(gcode_pos[:3], self.dock_front(0) + (7.,), 0.001),
              "g-code position %s after G27" % (gcode_pos,))
        # From where it is already: the retraction alone
        api.gcode_ok("G27 W3 R2 V20", 60.)
        self.check_head_at(self.dock_front(0), "after a second G27")
        check(abs(machine.e_position() - (e - 10.)) < 0.02,
              "the extruder is at %.3fmm after another G27 R2"
              % (machine.e_position() - e,))
        self.gcode_error("G27", "W3")
        api.gcode_ok("G1 E10 F600")
        api.gcode_ok("M82")
        # What else a file that was sliced for Prusa's firmware has
        # (indx_gcode.py).  Checks and settings of that firmware are
        # taken without a word ...
        pos = api.output_pos()
        for script in ('M862.3 P "COREONEINDX"', 'M862.6 P"INDX lock"',
                       "M862.1 T0 P0.4 A0 F1", "M574 S0 V35 T215 F4.2",
                       "M573 R", "M591 S0", "M569 S0 E", "M141 S0", "M77",
                       "G29 G", "G29 P3.2", "G29 A"):
            api.gcode_ok(script)
        out = api.output_since(pos)
        check("Unknown" not in out and "!!" not in out,
              "g-code of Prusa's firmware: %s" % (out,))
        api.gcode_ok("M555 X10 Y12 W100 H80")
        area = api.query("indx_gcode")['print_area']
        check(near(area, (10., 12., 110., 92.), 0.001), "M555: %s" % (area,))
        # ... pressure advance is set ...
        api.gcode_ok("M572 S0.027")
        advance = api.query("extruder")['pressure_advance']
        check(abs(advance - 0.027) < 1e-6, "M572: %s" % (advance,))
        api.gcode_ok("M572 S0")
        api.gcode_ok("M906 P1")
        api.gcode_ok("M906 P0")
        # ... and a print gets the acceleration that it asks for (M204)
        # up to the limit that it sets (M201), and never more than the
        # configuration has
        def accel():
            return api.query("toolhead")['max_accel']
        config_accel = accel()
        api.gcode_ok("M204 S1250")
        check(accel() == 1250., "M204 S1250: %s" % (accel(),))
        api.gcode_ok("M204 S%d" % (config_accel + 3000.,))
        check(accel() == config_accel, "M204 above the configuration: %s"
              % (accel(),))
        api.gcode_ok("M201 X2000 Y2500 Z200 E2500")
        check(accel() == 2000. and api.query("indx_gcode")['accel_limit']
              == 2000., "M201: %s" % (accel(),))
        api.gcode_ok("M204 P1500 T900")
        check(accel() == 900., "M204 P T: %s" % (accel(),))
        api.gcode_ok("M201 X%d Y%d" % (config_accel + 3000.,
                                         config_accel + 3000.))
        api.gcode_ok("M204 S%d" % (config_accel,))
        check(accel() == config_accel, "the acceleration is %s, the"
              " configuration has %s" % (accel(), config_accel))
        # ... "M84 E" is the motor of the extruder alone, and "M106 P6"
        # is not the print fan but the fan of the docks
        api.gcode_ok("M84 E")
        homed = api.query("toolhead")['homed_axes']
        check(homed == "xyz", "homed axes '%s' after M84 E" % (homed,))
        def fans():
            return (api.query("fan")['speed'],
                    api.query("fan_generic dock_fan")['speed'])
        def check_fans(want, msg):
            api.gcode_ok("M400")
            check(near(fans(), want, 0.01), "the print fan and the fan of"
                  " the docks are at %s %s" % (fans(), msg))
        check_fans((0., 0.), "before M106")
        api.gcode_ok("M106 P6 S255")
        check_fans((0., 1.), "after M106 P6 S255")
        api.gcode_ok("M106 S128")
        check_fans((128. / 255., 1.), "after M106 S128")
        api.gcode_ok("M106 P6 S100")
        check_fans((128. / 255., 100. / 255.), "after M106 P6 S100")
        # (as little as Prusa's firmware gives it, "R" is not for this
        # fan, and other fans of that firmware are not there)
        api.gcode_ok("M106 P6 S5")
        check_fans((128. / 255., 0.09), "after M106 P6 S5")
        api.gcode_ok("M106 P6 R")
        api.gcode_ok("M106 P3 S255")
        api.gcode_ok("M107 P4")
        check_fans((128. / 255., 0.09), "after M106 P6 R, M106 P3 and"
                   " M107 P4")
        api.gcode_ok("M106 P6")
        check_fans((128. / 255., 1.), "after M106 P6")
        # No print is on: the fan runs until it is told otherwise
        time.sleep(2.5)
        check_fans((128. / 255., 1.), "a while after M106 P6")
        api.gcode_ok("M107 P6")
        check_fans((128. / 255., 0.), "after M107 P6")
        api.gcode_ok("M106 P6 S255")
        api.gcode_ok("M107")
        check_fans((0., 1.), "after M107")
        api.gcode_ok("M106 P6 S0")
        check_fans((0., 0.), "after M106 P6 S0")
        api.gcode_ok("M84 X")
        homed = api.query("toolhead")['homed_axes']
        check(homed == "z", "homed axes '%s' after M84 X" % (homed,))
        self.home()
        api.gcode_ok("P0", 90.)
        if before >= 0:
            api.gcode_ok("T%d" % (before,), 90.)
        self.check_clean()
    # The vent of the chamber, whose lever is moved with tool 3
    # (indx_chamber_vent.py)
    def test_vent(self):
        api, machine = self.session.api, self.machine
        def state():
            return api.query("indx_chamber_vent")['state']
        def moved(script, events, what):
            self.take_events()
            api.gcode_ok(script, 120.)
            # (a lock gets tight on the way, or not)
            seen = [e for e in self.take_events() if e != "lock tight"]
            check(seen == events, "%s: %s and not %s" % (what, seen, events))
            self.check_clean()
        def there_and_back(tool, vent):
            return (["parked in %d" % (tool,), "picked 3", "vent " + vent,
                     "parked in 3", "picked %d" % (tool,)])
        check(self.changer()['tool'] == 1 and state() == "unknown",
              "no tool, or the vent is known: %s" % (state(),))
        self.home()
        machine.set_vent("closed")
        self.take_events()
        # The tool that moves it has to have a dock
        self.gcode_error("M870 O", "Dock 3 isn't calibrated")
        check(self.take_events() == [], "a vent without a dock")
        api.gcode_ok("INDX_DOCK_CALIBRATE DOCK=3", 90.)
        wait_for(lambda: not machine.motors_enabled(), 1.,
                 "the motors to be turned off")
        machine.push_head_into_dock(3)
        api.gcode_ok("INDX_DOCK_ACCEPT", 60.)
        self.home()
        api.gcode_ok("T1", 90.)
        # Open, and everything as before: the tool, where it was, and
        # the acceleration
        api.gcode_ok("G1 X120 Y100 Z5 F18000")
        api.gcode_ok("M204 S2500")
        accel = api.query("toolhead")['max_accel']
        moved("M870 O", there_and_back(1, "open"), "M870 O")
        check(state() == "open" and self.changer()['tool'] == 1,
              "after M870 O: %s" % (state(),))
        self.check_head_at((120., 100.), "after M870 O")
        check(abs(self.z_position() - 5.) < 0.02,
              "Z is at %.3f after M870 O" % (self.z_position(),))
        check(api.query("toolhead")['max_accel'] == accel,
              "the acceleration after M870 O: %s" % (api.query("toolhead"),))
        # The next move of g-code starts from there
        api.gcode_ok("G1 X110 F18000")
        api.gcode_ok("M400")
        self.check_head_at((110., 100.), "a move after M870 O")
        # What a print wants: as it is, not known, closed, open again
        moved('CHAMBER_VENT PRINT="PLA,PETG,PLA,"', [], "a vent that is open")
        moved('CHAMBER_VENT PRINT="WOOD,"', [], "a filament without numbers")
        moved('CHAMBER_VENT PRINT=""', [], "a print without filaments")
        moved('CHAMBER_VENT PRINT="PLA,ASA,"', there_and_back(1, "closed"),
              "a print with ASA")
        moved('CHAMBER_VENT PRINT_END=1', [], "a print that had it closed")
        moved('CHAMBER_VENT PRINT="PLA,"', there_and_back(1, "open"),
              "a print of PLA")
        moved('CHAMBER_VENT PRINT_END=1', there_and_back(1, "closed"),
              "the end of that print")
        self.check_head_at((110., 100.), "after the print")
        # Out of the waste bin, and not back into it
        api.gcode_ok("G12 S90", 60.)
        moved("M870 O", there_and_back(1, "open"), "from the waste bin")
        check(machine.position()[1] < 5., "the head is at %.1f, %.1f"
              % machine.position())
        api.gcode_ok("G1 Y100 F18000")
        # Its own tool stays in the head, and an empty head empty
        api.gcode_ok("T3", 90.)
        moved("M870 C", ["vent closed"], "with tool 3")
        check(self.changer()['tool'] == 3, "tool 3 is gone")
        api.gcode_ok("P0", 90.)
        moved("M870 O", ["picked 3", "vent open", "parked in 3"],
              "with an empty head")
        # With the motors off it homes first
        api.gcode_ok("M84")
        moved("M870 C", ["picked 3", "vent closed", "parked in 3"],
              "without a home")
        # Moved by hand, or by request only
        moved("CHAMBER_VENT STATE=open", [], "by hand")
        check(state() == "open", "by hand: %s" % (state(),))
        api.gcode_ok("CHAMBER_VENT CONTROL=manual")
        pos = api.output_pos()
        moved('CHAMBER_VENT PRINT="ASA,"', [], "control: manual")
        out = api.output_since(pos)
        check("should be closed for this print (ASA" in out
              and state() == "closed", "control: manual: %s" % (out,))
        api.gcode_ok("CHAMBER_VENT CONTROL=off")
        moved('CHAMBER_VENT PRINT="PLA,"', [], "control: off")
        check(state() == "closed", "control: off: %s" % (state(),))
        api.gcode_ok("CHAMBER_VENT CONTROL=automatic")
        self.gcode_error("M870 O C", "not both")
        self.gcode_error("CHAMBER_VENT CONTROL=ajar", "CONTROL must be one of")
        self.gcode_error("CHAMBER_VENT STATE=ajar", "STATE must be one of")
        # As it was for the tests that follow
        machine.set_vent(None)
        self.home()
        api.gcode_ok("G1 X120 Y100 Z5 F18000")
        api.gcode_ok("T1", 90.)
        self.take_events()
        self.check_clean()
    def test_tool_mapping(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        check(self.changer()['tool'] == 1, "no tool")
        self.home()
        pos = api.output_pos()
        api.gcode_ok("M863")
        out = api.output_since(pos)
        check("Tool 7 -> 7" in out and "Enabled: 0" in out, "M863: %s" % (out,))
        # The tool of a g-code is another one
        api.gcode_ok("M863 M P7 L0")
        api.gcode_ok("T0", 90.)
        check(machine.head_nozzle == 0, "a mapping that is not enabled")
        api.gcode_ok("M863 E1")
        api.gcode_ok("T0", 90.)
        check(machine.head_nozzle == 7 and self.changer()['tool'] == 7,
              "T0 is tool 7")
        api.gcode_ok("M104 T0 S200")
        wait_for(lambda: sim.target == 200, 1., "the target of g-code T0")
        check(self.changer()['targets'][7] == 200., "targets")
        # A tool serves one g-code tool: nothing is behind T7 now
        self.gcode_error("T7", "isn't mapped")
        self.gcode_error("M104 T7 S200", "isn't mapped")
        # The commands of the menu name the tools of the printer, whatever
        # the mapping is
        api.gcode_ok("SET_INDX_TOOL_TEMPERATURE TOOL=0 TARGET=190")
        check(self.changer()['targets'][0] == 190. and sim.target == 200,
              "the target of tool 0 of the printer")
        # No tool takes a target that the head does not, in its dock or
        # in the head (max_temp of the extruder is above that)
        self.gcode_error("SET_INDX_TOOL_TEMPERATURE TOOL=0 TARGET=310",
                         "out of range")
        self.gcode_error("M104 T0 S310", "above the INDX head's limit")
        targets = self.changer()['targets']
        check(targets[0] == 190. and targets[7] == 200. and sim.target == 200,
              "targets that were refused are not kept: %s" % (targets,))
        api.gcode_ok("SET_INDX_TOOL_TEMPERATURE TOOL=0 TARGET=0")
        api.gcode_ok("SET_INDX_TOOL_TEMPERATURE TOOL=7 TARGET=0")
        wait_for(lambda: sim.target == 0, 1., "the target of tool 7")
        check(self.changer()['targets'] == [0.] * 8, "targets")
        self.gcode_error("INDX_PICK_TOOL", "TOOL")
        self.gcode_error("INDX_PICK_TOOL TOOL=8", "TOOL")
        api.gcode_ok("INDX_PICK_TOOL TOOL=0", 90.)
        check(machine.head_nozzle == 0 and self.changer()['tool'] == 0,
              "tool 0 of the printer is picked")
        status = api.query("indx_tool_mapping")
        check(status['enabled']
              and status['gcode_to_tool'] == [7, 1, 2, 3, 4, 5, 6, -1],
              "status %s" % (status,))
        pos = api.output_pos()
        api.gcode_ok("M863")
        out = api.output_since(pos)
        check("Tool 0 -> 7" in out and "Tool 7 -> <none>" in out
              and "Enabled: 1" in out, "M863: %s" % (out,))
        self.gcode_error("M863 M P8 L0", "P")
        api.gcode_ok("M863 E0")
        api.gcode_ok("M104 T7 S150")
        check(self.changer()['targets'][7] == 150.,
              "a mapping that was disabled")
        api.gcode_ok("M104 T7 S0")
        # Joined spools: 0, then 1, then 7. The mapping that is switched
        # off is still stored (T0 is tool 7), and must not count in a join.
        check(api.query("indx_tool_mapping")['gcode_to_tool']
              == [7, 1, 2, 3, 4, 5, 6, -1], "the stored mapping")
        api.gcode_ok("M864 J A0 B1")
        api.gcode_ok("M864 J A0 B7")
        self.gcode_error("M864 J A7 B0", "Invalid join")
        self.gcode_error("M864 J A1 B1", "Invalid join")
        pos = api.output_pos()
        api.gcode_ok("M864")
        out = api.output_since(pos)
        check("When tool 0 runs out, tool 1 takes over" in out
              and "When tool 1 runs out, tool 7 takes over" in out,
              "M864: %s" % (out,))
        # The filament of tool 0 runs out in a print
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=1 X=0.5 Y=-0.3 Z=0.2")
        api.gcode_ok("M104 S210")
        api.gcode_ok("M82\nG92 E12\nG1 X100 Y80 Z5 E12.5 F6000")
        wait_for(lambda: sim.target == 210, 5., "the target of tool 0")
        self.take_events()
        self.take_cleaner()
        targets = self.watch_targets("INDX_SPOOL_JOIN", 120.)
        check(targets == [210, 0, 210], "targets %s" % (targets,))
        check(self.take_events() == ["parked in 0", "picked 1", "lock tight"],
              "the change of a join")
        purged, strokes = self.take_cleaner()
        check(abs(purged - 25.) < 0.1 and strokes == 8,
              "%.2fmm purged, %d strokes" % (purged, strokes))
        # The print goes on where it was, with the nozzle of tool 1
        self.check_head_at((99.5, 80.3), "after a join")
        check(abs(self.z_position() - 4.8) < 0.02,
              "Z is at %.3f after a join" % (self.z_position(),))
        gcode_pos = api.query("gcode_move")['gcode_position']
        check(near(gcode_pos, (100., 80., 5., 12.5), 0.001),
              "g-code position %s after a join" % (gcode_pos,))
        check(api.query("gcode_move")['absolute_extrude'], "M82 was lost")
        status = self.changer()
        check(status['tool'] == 1 and status['targets'][:2] == [0., 210.],
              "state %s" % (status,))
        status = api.query("indx_tool_mapping")
        check(status['enabled'] and status['join_count'] == 1
              and status['gcode_to_tool'] == [1, -1, 2, 3, 4, 5, 6, 7],
              "status %s" % (status,))
        check(api.query("save_variables")['variables']['join_unload'] == 1,
              "the unload script did not run")
        # The g-code still asks for T0
        api.gcode_ok("T0", 90.)
        check(machine.head_nozzle == 1, "T0 is the joined tool")
        # ... which runs out while the print purges in the waste bin: the
        # new nozzle goes on where the old one was, in and out by the
        # cleaner's way
        api.gcode_ok("G12 S90\nG12 S30\nM400", 60.)
        x, y = self.settled(machine.position)
        check(x > 255. and y > 145., "not at the purge: %.2f, %.2f" % (x, y))
        api.gcode_ok("INDX_SPOOL_JOIN", 120.)
        self.check_head_at((x + 0.5, y - 0.3), "after a join in the bin")
        check(machine.head_nozzle == 7
              and api.query("indx_tool_mapping")['gcode_to_tool'][0] == 7,
              "the second join")
        check(api.query("save_variables")['variables']['join_unload'] == 17,
              "the unload script of the second join")
        self.gcode_error("INDX_SPOOL_JOIN", "No spool is joined to tool 7")
        self.check_clean()
        api.gcode_ok("M864 R")
        api.gcode_ok("M863 R")
        status = api.query("indx_tool_mapping")
        check(not status['enabled']
              and status['gcode_to_tool'] == list(range(8)), "reset")
        api.gcode_ok("M104 S0")
        api.gcode_ok("M83")
        api.gcode_ok("SET_INDX_TOOL_OFFSET TOOL=1 X=0 Y=0 Z=0")
        api.gcode_ok("T1", 90.)
        check(self.changer()['targets'] == [0.] * 8, "targets")
        self.take_events()
        self.take_cleaner()
        self.check_clean()
    # A join while the nozzle is colder than it prints: before the first
    # layer it is cleaned as for the probe, and right after a pick it
    # purges at the temperature of the filament.  Both leave the print at
    # its own temperature and place.  (The machine notices a filament that
    # is pushed into a nozzle that is too cold for it.)
    def test_cold_join(self):
        api, machine = self.session.api, self.machine
        api.gcode_ok("SET_FILAMENT TYPE=PLA TOOL=1")
        for temp, targets, strokes in (
                (120, [120, 0, 120, 215, 170, 150, 120], 24 + 2),
                (175, [175, 0, 175, 215, 175], 8)):
            api.gcode_ok("M863 R\nM864 R\nT0", 90.)
            api.gcode_ok("M864 J A0 B1")
            machine.set_filament(1, melt_temp=200.)
            api.gcode_ok("M104 S%d" % (temp,))
            api.gcode_ok("G1 X100 Y80 Z5 F6000\nM400", 30.)
            wait_for(lambda: self.sim.target == temp, 5., "the target")
            self.take_events()
            self.take_cleaner()
            joins = api.query("indx_tool_mapping")['join_count']
            seen = self.watch_targets("INDX_SPOOL_JOIN", 240.)
            what = "a join at %d" % (temp,)
            check(seen == targets, "%s: targets %s" % (what, seen))
            check(self.take_events() == ["parked in 0", "picked 1",
                                         "lock tight"], what + ": the change")
            purged = self.take_cleaner()
            check(abs(purged[0] - 25.) < 0.1 and purged[1] == strokes,
                  "%s: %.2fmm purged, %d strokes" % ((what,) + purged))
            self.check_head_at((100., 80.), what)
            check(abs(self.z_position() - 5.) < 0.02
                  and self.changer()['targets'][1] == temp
                  and not api.query("indx_nozzle_cleaner")['in_cleaner']
                  and api.query("indx_tool_mapping")['join_count']
                  == joins + 1, "%s: Z %.3f, %s"
                  % (what, self.z_position(), self.changer()))
            self.check_clean()
        with machine.lock:
            del machine.filaments[1]
        api.gcode_ok("M104 S0\nM863 R\nM864 R")
        api.gcode_ok("SET_FILAMENT TYPE=--- TOOL=1")

    # Run the heater self-test, with a bed that follows its heater.
    # Returns the error, the heater targets and what the head was told
    # meanwhile.
    def run_selftest(self, params="", timeout=180.):
        api, sim = self.session.api, self.sim
        self.bed_powers = []
        mark = self.config_mark()
        done = threading.Event()
        def watch():
            last = time.monotonic()
            while not done.is_set():
                now = time.monotonic()
                if now >= last + 0.2:
                    power = api.query("heater_generic test_bed")['power']
                    if not self.bed_powers or self.bed_powers[-1] != power:
                        self.bed_powers.append(power)
                    self.bed_temp += ((self.bed_rate * power
                                       - (self.bed_temp - 25.) * 0.002)
                                      * (now - last))
                    self.write_bed_temp()
                    last = now
                time.sleep(0.010)
        thread = threading.Thread(target=watch)
        thread.start()
        try:
            err = api.gcode("INDX_HEATER_SELFTEST " + params, timeout)
        finally:
            done.set()
            thread.join()
        targets = self.config_history(mark, lambda c: c['target'])
        configs = self.config_history(
            mark, lambda c: (c['selftest'], c['fan']))
        return err, targets, configs
    def test_heater_selftest(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        def status():
            return api.query("indx_heater_selftest")
        check(self.changer()['tool'] == 1, "no tool")
        check(status()['nozzle'] == "untested" and status()['bed']
              == "untested" and not status()['running'], "status")
        # A coil that takes too much current is turned off at once
        sim.heater_current_ma = 2800
        err, targets, configs = self.run_selftest("BED=0")
        check(err is not None and "the heater coil drew 2.80A" in err,
              "too much current: %s" % (err,))
        check(targets == [0, 290, 0] and sim.temp < 250.,
              "targets %s, the nozzle got to %.0f" % (targets, sim.temp))
        check(status()['nozzle'] == "failed" and status()['bed']
              == "untested", "status %s" % (status(),))
        sim.heater_current_ma = 2100
        # No heat without the fan of the heat break
        sim.heatbreak_fan_stalled = True
        err, targets, configs = self.run_selftest("BED=0")
        check(err is not None and "nozzle skipped" in err
              and "isn't turning (0 rpm)" in err, "no fan: %s" % (err,))
        check(targets == [0] and (1, 0) in configs,
              "targets %s, head %s" % (targets, configs))
        sim.heatbreak_fan_stalled = False
        # A heater whose power does not arrive in the nozzle: the model
        # of the hotend finds that, and this once it is no reason to
        # stop the printer
        sim.heater_efficiency = 0.3
        err, targets, configs = self.run_selftest("BED=0")
        sim.heater_efficiency = 1.
        check(err is not None and "nozzle failed" in err
              and "thermal runaway" in err, "weak heater: %s" % (err,))
        check(targets == [0, 290, 0], "targets %s" % (targets,))
        api.gcode_ok("G4 P3000")
        check(self.session.state()[0] == "ready"
              and not self.model()['runaway_pending'], "klippy stopped")
        # A coil that takes too little current: only known at the end
        sim.heater_current_ma = 1200
        err, targets, configs = self.run_selftest("BED=0")
        check(err is not None and "drew only 1.20A" in err,
              "too little current: %s" % (err,))
        sim.heater_current_ma = 2100
        # (it got all the way up; it is cooling by now, and the reading
        # that was at 290C is not the temperature of the nozzle)
        check(sim.temp > 265., "the nozzle is at %.0f" % (sim.temp,))
        # The test itself.  The nozzle is hot, and it is being heated:
        # it is turned off and cooled down first, with the fans.  The bed
        # is heated with all its power.
        api.gcode_ok("M104 S220")
        wait_for(lambda: sim.target == 220, 1., "the target of the nozzle")
        self.bed_rate = 2.
        pos = api.output_pos()
        err, targets, configs = self.run_selftest()
        out = api.output_since(pos)
        check(err is None, "the self-test failed: %s" % (err,))
        check(targets == [220, 0, 290, 0], "targets %s" % (targets,))
        check(configs == [(0, 0), (1, 0), (1, 255), (1, 0), (0, 0)],
              "head %s" % (configs,))
        check(self.bed_powers == [0., 0.8, 0.], "the power of the bed: %s"
              % (self.bed_powers,))
        check("nozzle passed - 290C after" in out
              and "coil current 2.10A" in out and "bed passed" in out
              and "nozzle cooling down" in out, "report: %s" % (out,))
        check(status()['nozzle'] == "passed" and status()['bed'] == "passed"
              and not status()['running'], "status %s" % (status(),))
        bed = api.query("heater_generic test_bed")
        check(bed['target'] == 0. and 50. < self.bed_temp < 70.,
              "the bed: %s, %.1fC" % (bed, self.bed_temp))
        check(self.changer()['targets'] == [0.] * 8, "targets")
        # (the heater has its own control back)
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=test_bed TARGET=30")
        wait_for(lambda: api.query("heater_generic test_bed")['power'] == 0.,
                 3., "the control of the bed")
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=test_bed TARGET=0")
        # A bed that heats too little fails, and so does one that does
        # not heat at all
        def set_bed(temp):
            self.bed_temp = temp
            self.write_bed_temp()
            wait_for(lambda: abs(api.query("heater_generic test_bed")
                                 ['temperature'] - temp) < 0.2, 8., "the bed")
        self.bed_rate = 0.6
        set_bed(39.5)
        err, targets, configs = self.run_selftest("NOZZLE=0")
        check(err is not None and "bed failed" in err
              and "at full power (50C to 75C is expected)" in err,
              "a weak bed: %s" % (err,))
        check(targets == [0] and configs == [(0, 0)], "the nozzle was used")
        self.bed_rate = 0.
        set_bed(30.)
        err, targets, configs = self.run_selftest("NOZZLE=0")
        check(err is not None and "it isn't heating (less than 2C in 8s)"
              in err, "a dead bed: %s" % (err,))
        check(self.session.state()[0] == "ready", "klippy stopped")
        check(api.query("heater_generic test_bed")['target'] == 0., "target")
        self.gcode_error("INDX_HEATER_SELFTEST NOZZLE=0 BED=0", "No heater")
        # Without a nozzle in the head, one is picked
        api.gcode_ok("P0", 90.)
        self.take_events()
        err, targets, configs = self.run_selftest("BED=0")
        check(err is None, "the self-test failed: %s" % (err,))
        check(self.take_events()[:1] == ["picked 0"]
              and self.changer()['tool'] == 0, "no tool was picked")
        err, targets, configs = self.run_selftest("BED=0 TOOL=1")
        check(err is None and self.changer()['tool'] == 1,
              "the self-test of tool 1: %s" % (err,))
        # A nozzle that falls off is not a heater that is broken
        self.take_events()
        done = threading.Event()
        def remove():
            while not done.is_set():
                if sim.target == 290 and sim.temp > 200.:
                    sim.stuck_temp = 40.
                    machine.remove_nozzle()
                    return
                time.sleep(0.010)
        thread = threading.Thread(target=remove)
        thread.start()
        try:
            err, targets, configs = self.run_selftest("BED=0")
        finally:
            done.set()
            thread.join()
        check(err is not None and "nozzle skipped - the nozzle left the"
              " head" in err, "a lost nozzle: %s" % (err,))
        check(self.session.state()[0] == "ready" and sim.target == 0,
              "klippy stopped")
        sim.stuck_temp = None
        wait_for(lambda: self.changer()['tool'] == -1, 20., "the tool state")
        # Back to tool 1 in the head
        machine.insert_nozzle(1)
        self.restart_klippy({'tool': 1, 'changing': False})
        self.session.api.gcode_ok("G28 X Y", 60.)
        check(self.changer()['tool'] == 1, "tool")
        wait_for(lambda: sim.temp < 100., 120., "the nozzle to cool down")
        self.take_events()
        self.check_clean()

    def test_hotend_model(self):
        api, sim = self.session.api, self.sim
        check(self.changer()['tool'] == 1, "no tool")
        wait_for(lambda: self.model()['active'], 2., "the model")
        status = self.model()
        check(status['tool'] == 1 and status['filament'] is None
              and status['heat_capacity'] == 5.8, "model %s" % (status,))
        api.gcode_ok("SET_FILAMENT TYPE=PETG-CF TOOL=1")
        wait_for(lambda: self.model()['heat_capacity'] == 4.3, 1.,
                 "the filament of the tool")
        check(self.model()['filament'] == "PETG", "the name of the filament")
        # A hot nozzle that does nothing: its reading is too low
        api.gcode_ok("M109 S215", 60.)
        wait_for(lambda: abs(self.model()['compensation']
                             - self.idle_compensation()) < 0.1, 5.,
                 "the compensation of an idle nozzle")
        check(self.idle_compensation() < -5., "the compensation is small")
        wait_for(lambda: abs(sim.target_compensation
                             - self.model()['compensation']) < 0.05, 1.,
                 "the compensation at the head")
        def corrected():
            head = api.query("indx_head")
            return (abs(head['nozzle_temp'] - head['nozzle_temp_raw']
                        + self.idle_compensation()) < 0.3
                    and abs(api.query("extruder")['temperature']
                            - head['nozzle_temp']) < 1.
                    and abs(head['nozzle_temp'] - 215.) < 2.)
        wait_for(corrected, 40., "the head to regulate on the corrected"
                 " temperature")
        status = self.model()
        check(abs(status['modelled_temp'] - status['reference_temp']) < 20.,
              "the model is off: %s" % (status,))
        pos = api.output_pos()
        api.gcode_ok("INDX_HOTEND_MODEL_STATUS")
        out = api.output_since(pos)
        check("compensation -" in out and "PETG" in out,
              "status report '%s'" % (out,))
        # Extrusion is seen - but not the way back from a retraction
        api.gcode_ok("G92 E0")
        sim.feedrate, sim.heat_capacity = 10., 4.3
        feedrates = self.watch_feedrate("G1 E40 F600\nM400")
        sim.feedrate = 0.
        check(abs(max(feedrates) - 10.) < 0.2,
              "feedrate of %.2f seen" % (max(feedrates),))
        api.gcode_ok("G4 P1000\nM400")
        feedrates = self.watch_feedrate(
            "G1 E39 F1800\nG4 P300\nG1 E40 F1800\nG4 P300\nM400")
        check(max(feedrates) < 0.01,
              "a retraction was taken for an extrusion of %.2f mm/s"
              % (max(feedrates),))
        # No nozzle, no compensation
        api.gcode_ok("P0", 60.)
        wait_for(lambda: not self.model()['active'], 1., "the model to stop")
        wait_for(lambda: sim.target_compensation == 0., 1.,
                 "the compensation to be taken back")
        check(self.model()['compensation'] == 0., "compensation")
        api.gcode_ok("T1", 60.)
        wait_for(lambda: self.model()['active']
                 and self.model()['tool'] == 1, 2., "the model to start")
        wait_for(lambda: abs(self.model()['compensation']
                             - self.idle_compensation()) < 0.2, 5.,
                 "the compensation of the nozzle that was picked")
        api.gcode_ok("M104 S0")
        check(self.session.state()[0] == "ready"
              and not self.model()['runaway_pending'], "a runaway")
        self.take_events()
        self.check_clean()

    def test_lost_tool(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        check(self.changer()['tool'] == 1, "no tool")
        api.gcode_ok("M104 S200")
        wait_for(lambda: sim.target == 200, 1., "the target")
        # ... while a file is printed
        print_state = lambda: api.query("print_stats")['state']
        with open(os.path.join(self.gcode_dir, "lost.gcode"), "w") as f:
            f.write("G4 P250\n" * 240)
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=lost.gcode")
        wait_for(lambda: print_state() == "printing", 2., "the print", api)
        pos = api.output_pos()
        lost = self.changer()['stats']['lost_nozzles']
        machine.remove_nozzle()
        wait_for(lambda: sim.target == 0, 15., "the heater to be turned off",
                 api)
        wait_for(lambda: self.changer()['tool'] == -1, 2., "the tool state",
                 api)
        check("lost its nozzle" in api.output_since(pos), "no report")
        check(self.changer()['notice'] == "The head lost the nozzle of T1",
              "no notice for a screen")
        check(self.changer()['stats']['lost_nozzles'] == lost + 1,
              "the lost nozzle was not counted")
        # The print is paused, and g-code is taken as before
        wait_for(lambda: print_state() == "paused", 2., "the print to pause",
                 api)
        self.gcode_error("M104 S200", "no nozzle", 10.)
        # ... and goes on with its tool, not without one
        self.gcode_error("RESUME", "paused with tool 1, and there's no tool"
                         " in the head", 10.)
        check(print_state() == "paused"
              and api.query("pause_resume")['paused_tool'] == 1,
              "print %s, %s" % (print_state(), api.query("pause_resume")))
        api.gcode_ok("CANCEL_PRINT", 10.)
        check(print_state() == "cancelled", "print %s" % (print_state(),))
        self.gcode_error("M104 S200", "no nozzle")
        check(self.stored_state()['tool'] is None, "stored state")
        # ... while the printer is moved by g-code of the API (as a
        # user types it): nothing is paused.  (A pause that no print
        # ends would have the next one "already paused".)
        paused = lambda: api.query("pause_resume")['is_paused']
        # (a print of a host is a run of moves: short ones, many to the
        # five seconds of a look)
        def lose_nozzle(send, done, what):
            machine.set_dock_nozzle(1, 1)
            api.gcode_ok("T1", 60.)
            machine.remove_nozzle()
            deadline = time.monotonic() + 30.
            while not done():
                check(time.monotonic() < deadline, what)
                send("G1 X100 Y100 F1200")
                send("G1 X102 Y100 F1200")
        check(not paused(), "paused before")
        lose_nozzle(api.gcode_ok, lambda: self.changer()['tool'] == -1,
                    "the lost nozzle was not noticed")
        self.wait_idle()
        check(not paused(), "a move by hand was paused")
        # ... and while a host prints a file itself, which sends its
        # g-code to the pseudo-terminal of klippy: it is told to stop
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
            lose_nozzle(send_stream, paused, "the host was not told to stop")
            check(self.changer()['tool'] == -1, "the tool state")
            out = api.output_since(pos)
            check("lost its nozzle" in out and "action:paused" in out,
                  "the host was not told: %s" % (out,))
        finally:
            os.close(fd)
        api.gcode_ok("CLEAR_PAUSE")
        check(not paused(), "the pause stays")
        # (the host's print is over: its host says so)
        api.gcode_ok("HOST_PRINT STATE=end")
        check(not self.changer()['print_active'], "the host's print stays")
        self.wait_idle()
        self.gcode_error("M104 S200", "no nozzle")
        # (g-code is taken for that of such a host for two more looks
        # for a lost nozzle, which are five seconds apart)
        time.sleep(11.)

    def test_runaway(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        # The nozzle falls off, and with it the reading: that is found
        # sooner than by the look for a lost tool, and it is no reason to
        # stop the printer
        api.gcode_ok("T0", 60.)
        check(self.changer()['notice'] is None, "the notice of a lost"
              " nozzle stays")
        api.gcode_ok("M109 S215", 60.)
        pos = api.output_pos()
        sim.stuck_temp = 40.
        machine.remove_nozzle()
        start = time.monotonic()
        wait_for(lambda: self.changer()['tool'] == -1, 4.,
                 "the nozzle to be found missing")
        took = time.monotonic() - start
        check(took < 4. and sim.target == 0,
              "the heater is on (%d)" % (sim.target,))
        check("lost its nozzle (tool 0)" in api.output_since(pos),
              "no report")
        wait_for(lambda: not self.model()['runaway_pending'], 1.,
                 "the runaway to be dropped")
        check(self.session.state()[0] == "ready", "klippy stopped")
        self.gcode_error("M104 S200", "no nozzle")
        check(sim.temp < 300., "the nozzle got %.0fC hot" % (sim.temp,))
        sim.stuck_temp = None
        # The same while a print waits for the nozzle to get hot: the
        # wait ends (it holds up all other g-code), the print is paused
        machine.set_dock_nozzle(0, 0)
        api.gcode_ok("T0", 60.)
        print_state = lambda: api.query("print_stats")['state']
        with open(os.path.join(self.gcode_dir, "heat.gcode"), "w") as f:
            f.write("M109 S215\n" + "G4 P250\n" * 240)
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=heat.gcode")
        wait_for(lambda: sim.target == 215, 2., "the target", api)
        sim.stuck_temp = 40.
        machine.remove_nozzle()
        wait_for(lambda: self.changer()['tool'] == -1, 6.,
                 "the nozzle to be found missing during M109", api)
        wait_for(lambda: print_state() == "paused", 2., "the print to pause",
                 api)
        check(sim.target == 0, "the heater is on (%d)" % (sim.target,))
        api.gcode_ok("CANCEL_PRINT", 10.)
        check(self.session.state()[0] == "ready", "klippy stopped")
        sim.stuck_temp = None
        # A reading that no longer follows a nozzle that is there
        api.gcode_ok("T7", 60.)
        api.gcode_ok("M109 S215", 60.)
        check(self.session.state()[0] == "ready", "klippy stopped")
        sim.stuck_temp = 150.
        msg = wait_for(
            lambda: self.session.state()[0] == "shutdown"
            and self.session.state()[1], 5., "a shutdown")
        check("thermal runaway" in msg, "reason: %s" % (msg,))
        wait_for(lambda: sim.target == 0, 1., "the heater to be turned off")
        check(sim.temp < 300., "the nozzle got %.0fC hot" % (sim.temp,))
        sim.stuck_temp = None

    # Klipper's resonance tester takes the head's accelerometer for one
    def test_accelerometer(self):
        api, sim = self.session.api, self.sim
        g = head_sim.ACCEL_1G
        sim.accel_func = lambda t: (
            0.2 * g * math.sin(2. * math.pi * 40. * t), -g, 0.)
        pos = api.output_pos()
        err = api.gcode("MEASURE_AXES_NOISE")
        sim.accel_func = lambda t: head_sim.ACCEL_REST
        if err is not None and "numpy" in err:
            print("     (klippy's python has no numpy: no noise measured)")
            return
        check(err is None, "MEASURE_AXES_NOISE failed: %s" % (err,))
        found = re.search(r"accelerometer: ([0-9.]+) \(x\), ([0-9.]+) \(y\),"
                          r" ([0-9.]+) \(z\)", api.output_since(pos))
        check(found is not None, "no noise: %s" % (api.output_since(pos),))
        x, y, z = [float(v) for v in found.groups()]
        check(x > 100. and y < 1. and z < 1.,
              "a vibration along x measured as %s" % ((x, y, z),))
        check(not sim.accel_enabled, "the head still sends samples")
    # What the later tests need of the earlier ones
    def setup_tool(self):
        self.session.api.gcode_ok("T1", 90.)
        self.take_events()
    def get_setup_tests(self):
        return [self.test_startup, self.test_calibration, self.setup_tool]
    def get_tests(self):
        return [self.test_startup, self.test_accelerometer,
                self.test_calibration,
                self.test_tool_change, self.test_screen,
                self.test_fresh_lock,
                self.test_offsets, self.test_retries, self.test_restart,
                self.test_park_nozzle, self.test_cleaner,
                self.test_print_commands, self.test_vent,
                self.test_tool_mapping, self.test_cold_join,
                self.test_heater_selftest,
                self.test_hotend_model, self.test_lost_tool,
                self.test_runaway]
    # What the clock of the micro-controller did before the motors were
    # last turned off - which a micro-controller that finds itself late
    # ("Stepper too far in past") does at once.  It is late when its
    # clock goes on by a lot between two looks, or when it is kept from
    # its timers for long (it sleeps when there is nothing to do).
    def report_clock_trace(self):
        trace = self.machine.clock_trace()
        if not trace:
            return
        with open(os.path.join(self.session.workdir, "clock_trace.txt"),
                  "w") as f:
            for step, lost, kind, slept in trace:
                f.write("%.6f %.6f %s%s\n" % (step, lost, kind,
                                              ", slept" if slept else ""))
        awake = longest = 0.
        for step, lost, kind, slept in trace:
            awake = step if slept else awake + step
            longest = max(longest, awake)
        step, lost, kind, slept = max(trace)
        print("in its last %d looks at that clock with a motor on, it went"
              " on by up to %.6fs at once (%s; %.6fs not counted), and the"
              " micro-controller was awake for up to %.6fs"
              % (len(trace), step, kind, lost, longest))
    def run(self):
        tests = self.get_tests()[:self.args.count]
        if self.args.start is not None:
            # (for work on a test: the tests before it are left out,
            # but for what they leave behind)
            names = [t.__name__ for t in tests]
            check(self.args.start in names, "no such test")
            tests = (self.get_setup_tests()
                     + tests[names.index(self.args.start):])
        failed = 0
        head_trace = []
        try:
            self.session.start()
            for test in tests:
                name = test.__name__
                start = time.monotonic()
                try:
                    test()
                except TestFailure as e:
                    failed += 1
                    print("FAIL %s: %s" % (name, e))
                    head_trace = self.sim.trace_lines()
                    # Each test builds on the ones before it
                    break
                else:
                    print("ok   %s (%.1fs)" % (name, time.monotonic() - start))
                sys.stdout.flush()
        finally:
            self.session.stop()
            self.machine.stop()
            print("the clock of the micro-controller skipped %.3fs in %d"
                  " stalls" % self.machine.clock_lost())
            if failed:
                self.report_clock_trace()
            self.sim.stop()
            print("the simulated head was kept waiting for up to %.3fs (%d"
                  " times for more than %.3fs)"
                  % (self.sim.max_stall, self.sim.stalls,
                     head_sim.STALL_NOTED_TIME))
            if failed:
                sim = self.sim
                print("the simulated head: %s, faults 0x%x, requests %s, %d"
                      " starts of its firmware, %d watchdog resets, %d merged"
                      " requests; what it saw up to the failure (seconds"
                      " before it, its mode, the request, what it did):"
                      % (sim.mode, sim.faults, sim.requests, sim.app_starts,
                         sim.watchdog_resets, sim.merged_requests))
                for line in head_trace:
                    print("  " + line)
            if self.shm_file is not None:
                os.remove(self.shm_file)
        return failed

def main(tests_class=Tests, prefix="indx_toolchanger_"):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mcu", required=True,
                        help="klipper.elf built for the linux process mcu")
    parser.add_argument("--gpio-sim", required=True,
                        help="gpio_sim.c built as a shared object")
    parser.add_argument("--python", default=sys.executable,
                        help="python interpreter for klippy")
    parser.add_argument("--workdir", help="directory for logs and sockets")
    parser.add_argument("--count", type=int,
                        help="only run this many tests (each test builds on"
                        " the ones before it)")
    parser.add_argument("--start", help="start with this test, after the"
                        " calibration of the docks")
    args = parser.parse_args()
    args.mcu = os.path.abspath(args.mcu)
    args.gpio_sim = os.path.abspath(args.gpio_sim)
    workdir = args.workdir
    if workdir is None:
        workdir = tempfile.mkdtemp(prefix=prefix)
    os.makedirs(workdir, exist_ok=True)
    failed = tests_class(args, workdir).run()
    print("%s - logs are in %s" % ("FAILED" if failed else "PASSED", workdir))
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
