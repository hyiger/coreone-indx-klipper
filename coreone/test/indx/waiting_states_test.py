#!/usr/bin/env python3
# Every command in every state that waits for somebody: a question that
# asks for filament or for a hand at a tool, a print that is paused or was
# only just accepted, the filament change of a print - and each of these
# again after what may happen meanwhile (a pause that is cleared, a print
# that its host ends, an idle timeout, a nozzle that is taken out of the
# waste bin).
#
# What is tried is found here and not listed: every command of the modules
# and macros, and every question, by pressing all the buttons there are.  A
# command that is new is tried the day it is there.
#
# And what is right is not asked of the code that decides it (indx_gate.py
# and its table).  It is these rules, of what must not happen to somebody at
# the printer or to a print, looked for in what the hardware is sent:
#
#   hands    nothing moves, feeds or heats, and no other question takes the
#            place, while a question waits for a hand at the tools - but by
#            an answer to it
#   bin      with the nozzle in the waste bin no line of a file moves the
#            head, and RESUME does not go straight back to a place outside
#            of it (nor from outside to a place in it)
#   refused  a command that is refused has moved and heated nothing
#   gone     nothing goes back to a print that is over
#   file     while a file prints, or M25 has paused it and it goes on from
#            where the head is, nothing else moves the head or switches its
#            motors off
#   klippy   no command stops klippy by an error of its own
#
# What is right although a rule forbids it is in ALLOWED, with the reason.
# What is wrong and still open is in KNOWN.  An entry that is not needed any
# more makes the test fail, as a find that is in neither does.
#
# The dispatch of klippy, the gate, the macros (with Mainsail's), the pause,
# the virtual SD card, the print job and the questions of the tool changer
# are the real ones.  The commands of the hardware are written down.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, collections, logging, multiprocessing, os, re, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import gcode
from extras import (delayed_gcode, gcode_macro, indx_chamber_vent, indx_gate,
                    indx_tool_mapping)
import macros_test
import calibration_buttons_test as runner
import command_gate_test as gate_test
import maintenance_buttons_test as maintenance
import number_params_test as numbers
import sd_error_cancel_test as sd

Status = runner.Status

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

######################################################################
# What a command of the hardware does.  One that is new belongs here too
######################################################################

MOVES = set("""
G0 G1 G2 G3 G10 G11 G12 G27 G28 G29 G427 G750 M574 M1705 M1984 P0
BED_MESH_CALIBRATE BELT_TUNE CALIBRATE_HOMING_SGT CALIBRATE_PHASE_COGGING
COREXY_HOME COREXY_HOME_CALIBRATE COREXY_HOME_MEASURE FORCE_MOVE
INDX_AUTO_RETRACT INDX_CLEANER_CALIBRATE INDX_CLEAN_NOZZLE INDX_CLEAN_TOOLS
INDX_DOCK_ACCEPT INDX_DOCK_CALIBRATE INDX_FILAMENT_SENSOR_CALIBRATE
INDX_FINISH_LOCK INDX_PARK_NOZZLE INDX_PA_CALIBRATE INDX_PICK_TOOL
INDX_RETRACT_FOR_PROBING INDX_RETRY_CHANGE INDX_SELFTEST
INDX_TOOL_OFFSET_CALIBRATE
INDX_TOOL_OFFSET_MEASURE LOADCELL_PA_PROBE LOAD_CELL_TOUCH MSCNT_HOME
MSCNT_HOME_CALIBRATE MSCNT_SNAP_CALIBRATE NOZZLE_CLEAN_GATE PRECISE_HOME
PROBE PROBE_ACCURACY PROBE_CALIBRATE SG_PROFILE SHAPER_CALIBRATE
STOCK_TOOL_OFFSET_SENSOR_TEST TEST_RESONANCES
""".split()) | {"T%d" % (i,) for i in range(8)}
HEATS = set("""
M104 M109 M140 M190 SET_HEATER_TEMPERATURE SET_INDX_TOOL_TEMPERATURE
INDX_HEATER_SELFTEST PID_CALIBRATE
""".split())
PICKS = {"INDX_PICK_TOOL"} | {"T%d" % (i,) for i in range(8)}
# (the place of the head is lost with them)
MOTORS_OFF = {"M84", "M18", "SET_STEPPER_ENABLE"}
# Nothing of these: they note, set, wait, show or report
STILL = set("""
APPLY_SHEET BED_MESH_CLEAR BED_MESH_PROFILE BEEPER CHAMBER_COOLING_STATUS
CHAMBER_FILTER_CHANGED CHAMBER_FILTRATION CHAMBER_PROTECTION_STATUS
CLEAR_FILAMENT CRASH_DETECT DISPLAY_HEALTH DISPLAY_WEDGE_TEST DUMP_DISPLAY_FB
ESTALL_BLOCK ESTALL_DETECT ESTALL_STATS FILAMENT_CHECK FILAMENT_PURGED
FIRMWARE_RESTART FSENSOR_CALIBRATE FSENSOR_READ G4 G90 G91 GC_RECLAIM
GC_TUNE_STATUS INDX_AUTO_RETRACT_STATUS INDX_DOCK_ABORT INDX_DOCK_ASIDE
INDX_ALLOW_FILAMENT
INDX_FILAMENT_SENSORS INDX_HEAD_CLEAR_FAULTS INDX_HEAD_QUERY_NOZZLE
INDX_HEAD_STATUS INDX_HOTEND_MODEL_STATUS INDX_SETUP_DETECT INDX_SETUP_PART
INDX_SETUP_SENSOR_FIRMWARE INDX_SET_TOOL INDX_TOOLCHANGER_STATUS
INDX_TOOL_MAPPING LIST_FILAMENTS LIST_SHEETS M105 M106 M107 M112 M114 M115
M117 M118 M141 M147 M148 M191 M201 M204 M220 M221 M400 M555 M572 M573 M591 M82
M83 M862.1 M862.2 M862.3 M863 M864 M865 M906 MSCNT_READ QUERY_FILAMENT
QUERY_FILAMENT_SENSOR QUERY_NOZZLES RESPOND RESTART SAVE_CONFIG
SAVE_GCODE_STATE SAVE_VARIABLE SET_CHAMBER_TEMPERATURE SET_DISPLAY_BACKLIGHT
SET_FAN_SPEED SET_FILAMENT SET_FILAMENT_SENSOR SET_FILAMENT_SPOOL
SET_IDLE_TIMEOUT SET_INDX_CLEANER_ACCEL SET_INDX_HEAD_LED SET_INDX_RETRACTED
SET_INDX_TOOL_OFFSET SET_KINEMATIC_POSITION SET_MENU_CELLS SET_NOZZLE
SET_PRINT_STATS_INFO SET_PRINT_STATS_INFO_BASE SET_SHEET SHEET_CHECK
SHEET_SAVE_Z
SOAK_WAIT SOFT_ABORT SOFT_ABORT_RESET STOCK_EXTENSION_STATUS
STOCK_TOOL_OFFSET_SENSOR_STATUS TEMPERATURE_WAIT TOOL_OFFSET_SENSOR_STATUS
TOUCH_ENABLE TOUCH_STATUS TOUCH_TEST TURN_OFF_HEATERS _CHAMBER_LIGHT_FOLLOW
_FILAMENT_MATERIAL_CHECK _NOTE_FILAMENT_OUT
""".split())
# For the workbench: whoever types them knows what the printer does
WORKBENCH = re.compile(r"PUPPY_|PHASE_|SET_PHASE_")
# Commands of klippy itself that the macros run
STOCK = """BED_MESH_CLEAR BED_MESH_PROFILE FORCE_MOVE G0 G1 G10 G11 G2 G3 G4
 G90 G91 M105 M112 M114 M115 M117 M118 M140 M220 M221 M400 M82 M83
 PID_CALIBRATE RESPOND RESTORE_GCODE_STATE SAVE_CONFIG SAVE_GCODE_STATE
 SAVE_VARIABLE SET_FAN_SPEED SET_IDLE_TIMEOUT SET_KINEMATIC_POSITION
 TURN_OFF_HEATERS""".split()

# "moves", "heats", "motors off" or None
def get_kind(name, params):
    if name == "RESTORE_GCODE_STATE":
        return "moves" if params.get('MOVE', "0") != "0" else None
    if name in MOVES:
        return "moves"
    if name in MOTORS_OFF:
        return "motors off"
    if name in HEATS:
        target = params.get('S', params.get('R', params.get('TARGET')))
        return "heats" if target is None or float(target) > 0. else None
    check(name in STILL or WORKBENCH.match(name), "%s: does it move, feed or"
          " heat?  (MOVES, HEATS and STILL of this test)" % (name,))
    return None

######################################################################
# The questions
######################################################################

# Whether there may be a hand at a tool, at its filament or at the head
# while a question waits, by its title.  One that is new belongs here too
HANDS = [
    r"Load \S+ into tool \d", r"Load tool \d", r"Change filament in tool \d",
    r"Change the filament in tools ", r"Filament change, tool \d",
    r"INDX cold pull - tool \d", r"Remove the PTFE tube", r"Filament check",
    r"Ready to flush", r"Check the nozzle", r"Ready to pull",
    r"Remove the filament by hand",
    r"Tool \d wasn't (parked|picked up)", r"Cancel the print\?",
    # (a step of the calibration)
    r"(\d of \d: )?(Homing|Docks|Tool change|Bed height|Filament sensors"
    r"|Waste bin|Bed heater|Nozzle offsets|Vibrations|Loosen the dock screws"
    r"|Is the head at the back left\?|Push the head |Did that go smoothly\?"
    r"|That didn't work)"]
NO_HANDS = [
    r"\S+ in tool \d", r"Calibrate the printer", r"Calibration, next: ",
    r"Which step\?", r"The printer is calibrated", r"Calibration stopped",
    r"Tool \d's filament is stuck", r"Tool \d isn't feeding",
    r"The heat break fan isn't turning", r"Is the plate clear\?",
    r"Release a stuck nozzle", r"Self-test", r"Test the heaters",
    r"Heaters: ", r"Set up this printer", r"Optional parts",
    r"The waste bin is full", r"RESUME aborted !!!",
    r"Cold pull complete", r"Step complete"]

def asks_for_hands(title):
    for hands, titles in ((True, HANDS), (False, NO_HANDS)):
        if [t for t in titles if re.match(t, title)]:
            return hands
    check(False, "the question '%s': may there be a hand at the tools while it"
          " waits?  (HANDS and NO_HANDS of this test)" % (title,))

######################################################################
# The printer
######################################################################

SECTIONS = {}
for config in (macros_test.MAINSAIL_CFG,) + gate_test.CONFIGS:
    parser = macros_test.read(config)
    for section in parser.sections():
        SECTIONS[section] = dict(parser.items(section))
TEMPLATES = numbers.Templates(gcode_macro.create_environment())

class Config:
    error = gcode.CommandError
    def __init__(self, printer, name, items={}):
        self.printer, self.name, self.items = printer, name, items
    def get_printer(self):
        return self.printer
    def get_name(self):
        return self.name
    def get(self, option, default=None):
        return self.items.get(option, default)
    def getfloat(self, option, default=None, **limits):
        return float(self.items.get(option, default))
    def get_prefix_options(self, prefix):
        return [option for option in self.items if option.startswith(prefix)]

# (what is due at once runs by run(), as there; a timer that is due later
# runs when a test says so)
class Reactor(sd.FakeReactor):
    def mutex(self):
        return sd.FakeMutex()
    def assert_no_pause(self):
        return sd.FakeMutex()
    def register_timer(self, callback, waketime):
        if waketime > self.now:
            return callback
        return sd.FakeReactor.register_timer(self, callback, waketime)
    def update_timer(self, timer, waketime):
        pass
    # (a command that waits for the file to stop: that does so meanwhile)
    stops = staticmethod(lambda: False)
    def pause(self, waketime):
        if self.timers and self.stops():
            self.run()
        self.waits += 1
        check(self.waits < 10000, "klippy waits for something for ever")
        return sd.FakeReactor.pause(self, waketime)
    waits = 0

# What the hardware tells, by the name of its section
class Hardware:
    def __init__(self, world, name):
        self.world, self.name = world, name
    def get_status(self, eventtime):
        return self.world.status[self.name]
    # (of [save_variables], as the modules read it)
    @property
    def allVariables(self):
        return self.world.variables

class Shutdown(Exception):
    pass

class Dispatch(gcode.GCodeDispatch):
    def _build_status_commands(self):
        pass

def copied(value):
    if isinstance(value, dict):
        return type(value)([(k, copied(v)) for k, v in value.items()])
    if isinstance(value, list):
        return type(value)([copied(v) for v in value])
    return set(value) if isinstance(value, set) else value

# A command that the hardware was sent, and what there was then
class Sent:
    def __init__(self, world, line, name, params):
        state = world.state
        self.line, self.kind = line, get_kind(name, params)
        if name in PICKS and world.changer.tool == int(
                params.get('TOOL', name[1:] if name[1:].isdigit() else 7)):
            # (that tool is in the head)
            self.kind = None
        self.name = name
        top = not world.gcode.script_depth
        self.from_file = top and world.machine.sd.is_cmd_from_sd()
        self.typed = top and not self.from_file
        self.in_bin = world.status['indx_nozzle_cleaner']['in_cleaner']
        self.hands = None if state.answers else state.hands
        # (the way back of RESUME)
        self.goes_back = (self.kind == "moves"
                          and name == "RESTORE_GCODE_STATE"
                          and params.get('NAME') == "PAUSE_STATE")
        self.wrong_way = self.goes_back and self.in_bin != state.paused_in_bin
        self.gone = world.is_print_gone()
        self.moved = (state.moved if state.printed is not None and
                      state.printed is world.machine.sd.current_file else None)
    def __repr__(self):
        return self.line

# What this test itself keeps of the printer
class State:
    def __init__(self):
        # The question that is being built, the one that is on the screen,
        # and the one that waits for a hand at the tools
        self.new, self.asked, self.hands = None, None, None
        # ... whether an answer to that runs now, and what else has closed it
        self.answers, self.closed_by = False, []
        # The print of a host, and the print that klippy has paused
        self.host, self.hosts = None, 0
        self.paused, self.paused_in_bin = None, False
        # What moved the head since the last line of the file that prints
        self.printed, self.moved = None, None
        # Whether a tool change fails, and the head is stuck in the dock then
        self.change_fails = self.stuck = False
        # Whether a module has closed the prompt in this line
        self.is_closed = False

# Whether a line is this button, or its command typed without the number of
# its question.  (A button of an earlier question has another one: it is no
# answer to this one)
def is_button(line, button):
    values = [dict(re.findall(r"(\w+)=(\S*)", words))
              for words in (line, button)]
    return (line.split()[0] == button.split()[0] and all([
        value == values[1].get(name) for name, value in values[0].items()
        if name in numbers.COUNTS | {"JOB", "PAUSE"}]))

class World:
    # Whether a screen asks for the status after each line
    is_watched = True
    command_error = config_error = gcode.CommandError
    def __init__(self, sd_dir):
        self.state, self.sent = State(), []
        self.handlers = collections.defaultdict(list)
        self.reactor, self.objects = Reactor(), {}
        self.gcode = self.objects['gcode'] = Dispatch(self)
        for name in ("RESTART", "FIRMWARE_RESTART"):
            self.gcode.register_command(name, None)
            self.gcode.register_command(name, self._note)
        self.objects['webhooks'] = type("Webhooks", (), {
            'register_endpoint': lambda *args: None})()
        self._add_machine(sd_dir)
        self._add_hardware()
        self._add_macros()
        self._add_commands()
        indx_gate.load_config(Config(self, "indx_gate"))
        self.send_event("klippy:connect")
        handlers = self.gcode.ready_gcode_handlers
        before = dict(handlers)
        self.send_event("klippy:ready")
        # (those that nothing looks at)
        self.noted = {name for name in self.noted
                      if handlers[name] is before[name]}
        self.gcode.gcode_handlers = self.gcode.ready_gcode_handlers
        self.gcode.is_printer_ready = True
        self.gcode.register_output_handler(self._note_output)
    # What the modules ask klippy
    def get_printer(self):
        return self
    def get_start_args(self):
        return {}
    def get_reactor(self):
        return self.reactor
    def is_shutdown(self):
        return False
    def invoke_shutdown(self, msg):
        error = sys.exc_info()[1]
        # (this test has to know something first)
        raise (error if isinstance(error, SystemExit)
               else Shutdown("%s %s" % (msg, error)))
    def lookup_object(self, name, default=None):
        o = self.objects.get(name, default)
        if isinstance(o, Hardware) and name not in self.status:
            return default
        return o
    def load_object(self, config, name):
        return self.objects[name]
    def lookup_objects(self, module=None):
        return [(name, o) for name, o in self.objects.items()
                if module is None or name.split()[0] == module]
    def register_event_handler(self, event, callback):
        self.handlers[event].append(callback)
    def send_event(self, event, *params):
        for callback in self.handlers[event]:
            callback(*params)

    # The pause, the virtual SD card and the tool changer, as the tests of
    # sd_error_cancel_test.py have them
    def _add_machine(self, sd_dir):
        m = self.machine = sd.Machine(sd_dir)
        m.reactor = m.sd.reactor = m.stats.reactor = self.reactor
        m.gcode = m.sd.gcode = m.pr.gcode = self.gcode
        m.printer.objects = self.objects
        m.printer = m.sd.printer = m.pr.printer = self
        self.reactor.stops = lambda: m.sd.must_pause_work
        self.objects.update(print_stats=m.stats, virtual_sdcard=m.sd,
                            pause_resume=m.pr)
        tc = self.changer = sd.host_changer(m)
        tc.printer = self
        tc.__dict__.update(
            tool_count=8, head_open=False, busy=False, finish_lock=0.,
            head_in_dock=None, extruded_id="0", targets=[0.] * 8,
            extruded=[0.] * 8, docks=[(0., 0.)] * 8, offsets=[(0.,) * 3] * 8,
            nominal_docks=[(0., 0.)] * 8, safe_y_offset=28.6,
            counts={'print_picks': 0}, print_tool=(0, None),
            _verify_state=lambda: None)
        tc.heater = type("Heater", (), {'get_temp': lambda s, eventtime: (
            self.status['extruder']['temperature'],
            self.status['extruder']['target'])})()
        # (a nozzle in the waste bin leaves by the cleaner's way out, before
        # what goes across the bed by itself: a move like any other)
        def clear_bin(target_x):
            if self.status['indx_nozzle_cleaner']['in_cleaner']:
                self._write_down("G12 S91", "G12", {'S': "91"})
        tc._clear_bin = clear_bin
        # (a file that is closed can be read again after restore())
        def open_file(*args, **kwargs):
            f, size = sd_open_file(*args, **kwargs)
            f.close = lambda: None
            return f, size
        sd_open_file, m.sd._open_file = m.sd._open_file, open_file
        self.objects['heaters'] = type("Heaters", (), {
            'heaters': {'extruder': tc.heater}, 'turn_off_all_heaters':
            lambda s: self.status['extruder'].update(target=0.)})()
        self.register_event_handler("indx_toolchanger:host_print",
                                    m.pr.handle_host_print)
        self.register_event_handler("pause_resume:cancel_host_print",
                                    tc._close_host_print)
        for event in ("reset_file", "cancel_file"):
            self.register_event_handler("virtual_sdcard:" + event,
                                        m.pr._handle_print_gone)
        self.register_event_handler("klippy:ready", m.pr.handle_ready)
        self.register_event_handler("klippy:ready", m.sd._handle_ready)
        for o, names in ((m.pr, "PAUSE RESUME CLEAR_PAUSE CANCEL_PRINT"),
                         (m.sd, "M23 M24 M25 M26 M27 SDCARD_RESET_FILE"
                          " SDCARD_PRINT_FILE _SDCARD_CHECK_RESUME"
                          " _SDCARD_CHECK_START"), (tc, "HOST_PRINT")):
            for name in names.split():
                if hasattr(o, "cmd_" + name):
                    self.gcode.register_command(
                        name, getattr(o, "cmd_" + name))
        # Two that look at the state themselves, up to their first move
        def move(*args):
            self._write_down("INDX_PICK_TOOL TOOL=7", "INDX_PICK_TOOL", {})
            return True
        join = object.__new__(indx_tool_mapping.IndxToolMapping)
        join.printer, join.changer, join.do_join = self, tc, move
        self.gcode.register_command("INDX_SPOOL_JOIN",
                                    join.cmd_INDX_SPOOL_JOIN)
        vent = object.__new__(indx_chamber_vent.IndxChamberVent)
        vent.__dict__.update(
            printer=self, control="automatic", state="open", move_vent=move,
            close_after_print=True, toolchanger=tc, changer=tc)
        for name in ("CHAMBER_VENT", "M870"):
            self.gcode.register_command(name, getattr(vent, "cmd_" + name))
        self._add_failing_change()
    # A prompt that a module closes itself (what a macro sends of prompts is
    # in respond, below)
    def _note_output(self, msg):
        if msg == "// action:prompt_end":
            self.state.asked, self.state.is_closed = None, True
    # A tool change of the print that fails: what is asked then and what the
    # answers do is as it is, and the moves are written down (they are for
    # change_retry_test.py)
    def _add_failing_change(self):
        tc, state = self.changer, self.state
        def fail(kind, tool):
            tc.step = kind, tool
            if kind == "pick":
                tc.tool = None
            raise self.command_error("Couldn't %s tool %d" % (kind, tool))
        def change(tool, repeat=None, **params):
            tc.step, tc.begun = None, {'pos': [1., 1., 1.], 'z_homed': True}
            self._write_down("T7", "T7", {})
            if self.state.change_fails:
                fail(*(("park", tc.tool) if tool is None else ("pick", tool)))
            tc.tool = tool
        def step_aside(due):
            if not self.state.stuck:
                self._write_down("COREXY_HOME", "COREXY_HOME", {})
            return not self.state.stuck
        def clear(axes):
            self.status['toolhead']['homed_axes'] = "z"
        def note(dock_id):
            tc.head_in_dock = dock_id
        def set_tool(tool):
            tc.tool, tc.verified = tool, True
        tc.__dict__.update(
            head=type("Head", (), {'state': "ready"})(), change=change,
            _change_tool=change, _step_aside=step_aside, _set_tool=set_tool,
            _note_in_dock=note, _set_xy_motors=lambda enable: None,
            _xy_motors_on=lambda: False, _look_at_nozzle=lambda: None,
            _make_room=lambda due: self._write_down("COREXY_HOME",
                                                    "COREXY_HOME", {}),
            # (the head is over the middle of the bed, in front of the
            # docks: no test here moves it into one by the motors)
            toolhead=type("Toolhead", (), {
                'get_status': lambda s, eventtime: self.status['toolhead'],
                'get_position': lambda s: [125., 105., 50., 0.],
                'wait_moves': lambda s: None, 'get_kinematics': lambda s: s,
                'clear_homing_state': lambda s, axes: clear(axes)})())
        def pick_or_park(tool):
            def run(gcmd):
                if self.state.change_fails and tc._is_print_line():
                    tc._change_for(gcmd, lambda: tool)
                else:
                    self._note(gcmd)
            return run
        self.gcode.register_command("P0", pick_or_park(None))
        self.gcode.register_command("T7", pick_or_park(7))
        self.gcode.register_command("INDX_RETRY_CHANGE",
                                    tc.cmd_INDX_RETRY_CHANGE)
    def _add_hardware(self):
        self.status = Statuses(self)
        for name, status in numbers.make().status.items():
            if name not in LIVE and not name.startswith("gcode_macro "):
                self.status[name] = copied(Status(status))
        settings = self.status['configfile']['settings']
        settings.update(idle_timeout=Status(timeout=600.),
                        pause_resume=Status(recover_velocity=50.),
                        printer=Status(kinematics="corexy"))
        name = "gcode_macro _CLIENT_VARIABLE"
        settings[name.lower()] = Status(SECTIONS[name])
        self.status['toolhead'].update(
            extruder="extruder", axis_maximum=maintenance.Vec(
                [250., 220., 270., 0.]))
        self.status['gcode_move'].update(absolute_coordinates=True,
                                         absolute_extrude=False)
        self.status['extruder'].update(temperature=25., can_extrude=False)
        self.status['indx_nozzle_cleaner'].setdefault('probing_temp', None)
        self.variables = self.status['save_variables']['variables']
        # (there were questions before)
        for name in ("question", "calibrate", "selftest"):
            self.variables[name + "_asked"] = 5
    def _add_macros(self):
        module = gcode_macro.PrinterGCodeMacro(Config(self, "gcode_macro"))
        module.env = TEMPLATES
        self.objects['gcode_macro'] = module
        self.gcode.register_command("SET_PRINT_STATS_INFO", self._note)
        self.macros, self.timers = [], {}
        for section, items in SECTIONS.items():
            config = Config(self, section, items)
            if section.startswith("gcode_macro "):
                macro = self.objects[section] = gcode_macro.GCodeMacro(config)
                self.macros.append(macro)
            elif section.startswith("delayed_gcode "):
                timer = delayed_gcode.DelayedGcode(config)
                self.objects[section] = self.timers[timer.name] = timer
        # (what klippy runs when nothing has happened for a while)
        self.idle_gcode = module.load_template(
            Config(self, "idle_timeout", SECTIONS["idle_timeout"]), "gcode")
    # (another name of a macro)
    def _pause(self, gcmd):
        self.gcode.run_script_from_command("PAUSE")
    # All that is no macro and nothing of the above
    def _add_commands(self):
        self.gcode.register_command("M601", self._pause)
        names = set(indx_gate.build_rules(8)) | set(STOCK)
        names |= set(gate_test.module_commands())
        self.noted = set()
        for name in names - gate_test.NO_COMMANDS - {"T"}:
            if (name not in self.gcode.ready_gcode_handlers
                and "gcode_macro " + name not in SECTIONS):
                self.gcode.register_command(name, self._note)
                self.noted.add(name)
    def _note(self, gcmd):
        if (gcmd.get_command() in ("INDX_DOCK_ACCEPT", "INDX_DOCK_ABORT")
            and self.changer.calibrating is None):
            raise gcmd.error("No dock is being calibrated")
        self._write_down(gcmd.get_commandline(), gcmd.get_command(),
                         gcmd.get_command_parameters())
    def _write_down(self, line, name, params):
        sent = Sent(self, line, name, params)
        self.sent.append(sent)
        if sent.from_file:
            self.state.printed = self.machine.sd.current_file
        elif sent.kind in ("moves", "motors off"):
            self.state.moved = self.state.moved or line
        if sent.from_file or sent.goes_back:
            self.state.moved = None
        effect = EFFECTS.get(name)
        if effect is not None:
            effect(self, params)

    # Whether the print that klippy has paused is over
    def is_print_gone(self):
        paused = self.state.paused
        if paused is None or not self.machine.pr.is_paused:
            return False
        source, which = paused
        return which is not (self.state.host if source == "host"
                             else self.machine.sd.current_file)
    # (at the PAUSE)
    def note_pause(self):
        state, sdcard = self.state, self.machine.sd
        state.paused = None
        if sdcard.current_file is not None:
            state.paused = "file", sdcard.current_file
        elif state.host is not None:
            state.paused = "host", state.host
        state.paused_in_bin = self.status['indx_nozzle_cleaner']['in_cleaner']

    # All of this as it is now, and back to that
    def save(self):
        m, tc = self.machine, self.changer
        parts = [o for o in [
            m.sd, m.pr, m.stats, tc, tc.print_job, tc.from_host, self.state,
            self.objects['gcode_io'], self.reactor] + list(
                self.timers.values()) if o is not None]
        return ([(o, copied(o.__dict__)) for o in parts],
                [(o, copied(o.variables)) for o in self.macros],
                {name: dict(status) if name == 'configfile'
                 else copied(status) for name, status in self.status.items()})
    def restore(self, saved):
        parts, macros, statuses = saved
        for o, values in parts:
            o.__dict__.clear()
            o.__dict__.update(copied(values))
        for o, variables in macros:
            o.variables, o.in_script = copied(variables), False
        self.status.clear()
        for name, status in statuses.items():
            self.status[name] = Status(status) if name == 'configfile' \
                else copied(status)
        self.variables = self.status['save_variables']['variables']
        self.sent = []

    # Sends a line, and lets run what follows of it.  how: from the
    # "console" (or a button), from a "host" that streams its print, in the
    # "terminal" of one that does not, as a step of a "macro"; or the line is
    # "TIMER <name>" or "IDLE_TIMEOUT".
    # Returns why it was refused, or None, and what was sent until then
    def send(self, line, how="console", run=True):
        state, gcode_io = self.state, self.objects['gcode_io']
        self.reactor.waits, state.closed_by, self.sent = 0, [], []
        name = line.split()[0].upper()
        state.is_closed = False
        state.answers = state.hands is not None and bool([
            button for button in state.hands['buttons'].values()
            if is_button(line, button)])
        error = None
        if name in ENDS:
            state.answers = True
        try:
            if name == "TIMER":
                self.gcode.run_script(
                    self.timers[line.split()[1]].timer_gcode.render())
            elif name == "IDLE_TIMEOUT":
                self.gcode.run_script(self.idle_gcode.render())
            elif how == "macro":
                self.gcode.run_script_from_command(line)
            else:
                gcode_io.is_dispatching = how in ("host", "terminal")
                self.gcode.run_script(line)
        except gcode.CommandError as e:
            error = str(e) or "refused"
            check(not re.search(
                r"jinja2|(Type|Key|Value|Attribute|Index)Error", error),
                  "%s: %s" % (line, error))
        gcode_io.is_dispatching = False
        # (a screen asks for the status all the time)
        if self.is_watched:
            self.changer.get_status(0.)
        until, answered = len(self.sent), state.answers
        if error is None:
            if name == "HOST_PRINT" and "START" in line.upper():
                state.hosts += 1
                state.host = "print %d of the host" % (state.hosts,)
            elif name == "HOST_PRINT" and "END" in line.upper():
                state.host = None
            elif name in ENDS or how == "host" and line in ("M84", "M18"):
                # (a host that switches its motors off is done)
                state.host = None
            if state.answers:
                state.hands = state.asked if (
                    name not in ENDS and state.asked is not None
                    and asks_for_hands(state.asked['title'])) else None
        state.answers = False
        # (a dock that is calibrated by hand, without the guide)
        if state.hands is None and self.changer.head_in_dock is not None:
            state.hands = BY_HAND
        # (the filament change of a print that is over and not paused, or a
        # tool change of it that failed)
        hands = state.hands
        if (hands is not None and hands['print'] is not None
            and not self.machine.pr.is_paused and hands['print'][1] is not (
                state.host if hands['print'][0] == "host"
                else self.machine.sd.current_file)):
            state.hands = None
        elif (state.is_closed and hands is not None and hands != BY_HAND
              and not answered):
            state.closed_by.append("prompt_end")
        if run:
            self.reactor.run()
        return error, self.sent[:until]

    # For what number_params_test.py does with a printer
    def run(self, script):
        for line in script.split("\n"):
            if line.strip():
                error, sent = self.send(line.strip().replace(
                    "DELAYED ", "TIMER "))
                check(error is None, "%s: %s" % (line, error))

# What a message asks for and no question: the head pushed into a dock
BY_HAND = {'title': "a dock is calibrated by hand", 'text': [], 'print': None,
           'buttons': {name: "INDX_DOCK_" + name for name in (
               "ACCEPT", "ABORT", "ASIDE")}}

# The commands that end what goes on, whatever that is: whoever sends one
# means it
ENDS = {"CANCEL_PRINT", "CANCEL_PRINT_BASE"}

# The status of each section: of the hardware as it is kept here, and of the
# macros and modules as a test may change it
LIVE = ("print_stats", "pause_resume", "virtual_sdcard", "indx_toolchanger")
class Statuses(dict):
    def __init__(self, world):
        self.world = world
    def __setitem__(self, name, status):
        dict.__setitem__(self, name, status)
        if name not in self.world.objects or name in ("idle_timeout",
                                                      "toolhead"):
            self.world.objects[name] = Hardware(self.world, name)
    def __missing__(self, name):
        o = self.world.objects[name]
        if name.startswith("gcode_macro "):
            return Values(o.variables)
        return Values(o.__dict__)
class Values:
    def __init__(self, values):
        self.__dict__ = values
    def __setitem__(self, name, value):
        self.__dict__[name] = value
    def __getitem__(self, name):
        return self.__dict__[name]
    def update(self, **values):
        self.__dict__.update(values)

# What follows of a command of the hardware
def pick(world, params):
    tc = world.changer
    world.status['indx_nozzle_cleaner']['in_cleaner'] = False
    tc.tool = int(params.get('TOOL', 7))
    tc.last_change = {'id': tc.last_change['id'] + 1, 'completed': True}
def park(world, params):
    world.status['indx_nozzle_cleaner']['in_cleaner'] = False
    world.changer.tool = None
def clean(world, params):
    if params.get('S') in ("90", "91"):
        world.status['indx_nozzle_cleaner']['in_cleaner'] = (
            params['S'] == "90")
def heat(world, params):
    target = float(params.get('S', params.get('TARGET', 0.)) or 0.)
    world.status['extruder'].update(
        target=target, temperature=target or 25., can_extrude=target >= 170.)
def home(world, params):
    world.status['indx_nozzle_cleaner']['in_cleaner'] = False
    world.status['toolhead']['homed_axes'] = "xyz"
def motors_off(world, params):
    world.status['toolhead']['homed_axes'] = ""
def save_variable(world, params):
    world.variables[params['VARIABLE']] = ast.literal_eval(params['VALUE'])
def save_state(world, params):
    if params.get('NAME') == "PAUSE_STATE":
        world.note_pause()
def dock(**values):
    def change(world, params):
        if values.get('head_in_dock', True) is None and params.get(
                'DOCK', "") == "" and world.changer.head_in_dock is None:
            return
        for name, value in values.items():
            setattr(world.changer, name,
                    int(params.get('DOCK', 1)) if value else None)
        # (X and Y are off for the hand, and homed once it was measured)
        world.status['toolhead']['homed_axes'] = (
            "z" if values.get('calibrating') or 'head_in_dock' not in values
            or 'calibrating' not in values else "xyz")
        if world.changer.head_in_dock is None and world.state.hands == BY_HAND:
            world.state.hands = None
    return change
def respond(world, params):
    state = world.state
    m = re.match(r"action:prompt_(\w+) ?(.*)$", params.get('MSG', ""))
    if m is None:
        return
    kind, rest = m.groups()
    if kind == "begin":
        paused = world.machine.pr.is_paused
        state.new = {'title': rest, 'text': [], 'buttons': {},
                     'print': state.paused if paused else None}
    elif kind == "text":
        state.new['text'].append(rest)
    elif kind in ("button", "footer_button"):
        label, line = rest.split("|")[:2]
        state.new['buttons'][label] = line
    elif kind == "show":
        shown, state.new = state.new, None
        # (a tool change that failed is asked again by its Keep print, and by
        # RESUME: the prompt may have been closed)
        if (state.hands not in (None, BY_HAND) and not state.answers
            and shown['text'] != state.hands['text']
            and not (state.hands['title'] == "Cancel the print?"
                     and shown['title'].startswith("Tool "))):
            state.closed_by.append("'%s'" % (shown['title'],))
        state.asked = shown
        if asks_for_hands(shown['title']):
            state.hands = shown
    elif kind == "end":
        if state.hands not in (None, BY_HAND) and not state.answers:
            state.closed_by.append("prompt_end")
        state.asked = state.new = None
EFFECTS = {
    'INDX_PICK_TOOL': pick, 'P0': park, 'INDX_PARK_NOZZLE': park,
    'M1984': park, 'G12': clean, 'G28': home, 'COREXY_HOME': home,
    'M104': heat, 'M109': heat, 'SET_INDX_TOOL_TEMPERATURE': heat,
    'SET_HEATER_TEMPERATURE': lambda world, params: heat(world, params)
    if params.get('HEATER') == "extruder" else None,
    'TURN_OFF_HEATERS': lambda world, params: heat(world, {}),
    'M84': motors_off, 'M18': motors_off, 'SAVE_VARIABLE': save_variable,
    'SAVE_GCODE_STATE': save_state, 'RESPOND': respond,
    'INDX_DOCK_CALIBRATE': dock(calibrating=True, head_in_dock=True),
    'INDX_DOCK_ACCEPT': dock(calibrating=None, head_in_dock=None),
    'INDX_DOCK_ABORT': dock(calibrating=None),
    'INDX_DOCK_ASIDE': dock(head_in_dock=None)}
EFFECTS.update({"T%d" % (i,): lambda world, params, tool=i: pick(
    world, {'TOOL': tool}) for i in range(8)})

######################################################################
# What is tried
######################################################################

# (as the start of a print does)
START = "G28\nM109 S215\n"
FILES = {
    'a.gcode': "G1 X1\nG1 X2\nG1 X3\n",
    'good.gcode': "G1 X1\nG1 X2\nG1 X3\n",
    'change.gcode': "G1 X1\nM600\nG1 X2\nG1 X3\n",
    'pause.gcode': "G1 X1\nPAUSE\nG1 X2\nG1 X3\n",
    'bin.gcode': "G12 S90\nPAUSE\nG12 S91\nG1 X2\nG1 X3\n",
    'm25.gcode': "G1 X1\nM25\nG1 X2\nG1 X3\n",
    'park.gcode': "G1 X1\nP0\nG1 X2\nG1 X3\n",
    'pick.gcode': "G1 X1\nT7\nG1 X2\nG1 X3\n",
    'm25bin.gcode': "G12 S90\nM25\nG12 S91\nG1 X2\nG1 X3\n"}

# The parameters that a command does not do without, and those with which it
# does more
LINES = {"INDX_PICK_TOOL": ["INDX_PICK_TOOL TOOL=2"],
         "SDCARD_PRINT_FILE": ["SDCARD_PRINT_FILE FILENAME=good.gcode"],
         "_AUTOLOAD_ASK": ["_AUTOLOAD_ASK TOOL=2 OFFER=1"],
         "_AUTOLOAD_LOAD": ["_AUTOLOAD_LOAD TOOL=2 FILAMENT=PLA OFFER=1"],
         "_AUTOLOAD_SPOOL": ["_AUTOLOAD_SPOOL TOOL=2 FILAMENT=PLA OFFER=1"],
         "_AUTOLOAD_OFFER": ["_AUTOLOAD_OFFER TOOL=2"],
         "_AUTOLOAD_SCANNED": ["_AUTOLOAD_SCANNED TOOL=2 OFFER=1"],
         "SCREEN_FEED": ["SCREEN_FEED TOOL=0 LENGTH=5"],
         "SCREEN_LIVE_Z": ["SCREEN_LIVE_Z Z=0.05"],
         "M23": ["M23 good.gcode"], "M26": ["M26 S0"],
         "M109": ["M109 S200"], "M104": ["M104 S200"],
         "M574": ["M574 T215 F4 I"], "M870": ["M870 C", "M870 O"],
         "CHAMBER_VENT": ["CHAMBER_VENT PRINT_END=1"],
         "SET_STEPPER_ENABLE": ["SET_STEPPER_ENABLE STEPPER=stepper_x"],
         "HOST_PRINT": ["HOST_PRINT STATE=" + state for state in (
             "start", "pause", "resume", "end")]}

# The commands that somebody may send: of the modules and the macros of the
# port, those that a macro has given another name, the buttons of all
# prompts, and the timers (but nothing that only these and other macros run)
def get_lines(world, buttons):
    macros = gate_test.macro_commands()[0]
    names = {name for name in indx_gate.build_rules(8)
             if not name.startswith("_")}
    names |= {name for name, where in macros.items()
              if not where.startswith("a timer")}
    names |= {line.split()[0] for line in buttons}
    for macro in world.macros:
        names |= {macro.alias} if not macro.alias.startswith("_") else set()
        names |= {macro.rename_existing} if macro.rename_existing else set()
    names |= {"M23", "M24", "M25", "M26", "CLEAR_PAUSE"}
    # (one tool is as good as another, but for that in the head: T0)
    names -= {"T%d" % (i,) for i in (1, 3, 4, 5, 6, 7)}
    names = {name for name in names
             if name in world.gcode.ready_gcode_handlers
             and not WORKBENCH.match(name)}
    typed = collections.defaultdict(list)
    for line, before in numbers.TYPED:
        typed[line.split()[0]].append(line)
    # (the buttons of an earlier question, as another screen may still show
    # them: those of the one that is up are added to these, see try_state)
    for line in buttons:
        line = re.sub(r"\b(%s)=\d+" % ("|".join(numbers.COUNTS | {"JOB"}),),
                      r"\1=1", line)
        if line not in typed[line.split()[0]]:
            typed[line.split()[0]].append(line)
    lines, seen = [], set()
    for name in sorted(names):
        for line in LINES.get(name) or typed.get(name) or [name]:
            values = name + re.sub(r"\d+", "", line[len(name):])
            if values not in seen:
                seen.add(values)
                lines.append(line)
    return lines + ["TIMER " + name for name in sorted(world.timers)] + [
        "IDLE_TIMEOUT"]

# Filament is pushed into an empty tool, and offered
def offer(world):
    world.status['filaments'].loaded[2] = "---"
    world.run("TIMER _AUTOLOAD_WATCH")
    world.status['indx_filament_sensors'].filament_detected[2] = True
    world.run("TIMER _AUTOLOAD_WATCH")
def scanned(world):
    offer(world)
    numbers.held_to_the_reader(world)
    world.run("TIMER _AUTOLOAD_WATCH")
# Nothing was homed yet
def switched_on(world):
    world.status['toolhead']['homed_axes'] = ""
# The self-test has found something
def selftest_failed(world):
    selftest = world.status['indx_selftest']
    check_name = list(selftest.checks)[0]
    selftest.failed = [check_name]
    selftest.results[check_name] = "failed"
# A host prints, and has sent the start of its print
def host_prints(world):
    for line in ["HOST_PRINT STATE=start"] + START.split("\n") + ["G1 X1"]:
        if line:
            world.send(line, "host")
def host_pauses(world):
    host_prints(world)
    world.send("HOST_PRINT STATE=pause", "host")
# ... after one that klippy had paused before its nozzle was heated
def host_prints_again(world):
    for line in ("HOST_PRINT STATE=start", "G28", "PAUSE",
                 "HOST_PRINT STATE=end"):
        world.send(line, "host")
    host_prints(world)

# A tool change of the print that begins now is to fail, and with the head
# stuck in the dock
def change_fails(world):
    world.state.change_fails = True
def change_sticks(world):
    world.state.change_fails = world.state.stuck = True
# ... of a host's
def host_change_fails(world):
    host_prints(world)
    world.state.change_fails = True
    world.send("T7", "host")

# The ways to begin: what is there before, and a line that is typed then
def get_starts(world):
    # (a print that runs: there it is only said, here it is one)
    own = {numbers.offer: offer, numbers.scanned: scanned,
           numbers.printing: host_prints, numbers.paused: host_pauses}
    starts = [(own.get(before, before), line)
              for line, before in numbers.TYPED + numbers.PROMPTS
              # (there it is without its print: change_fails, below)
              if before is not numbers.change_failed]
    # (a print of a host: host_prints, below)
    starts += [(numbers.nothing, line) for line in get_lines(world, [])
               if not line.startswith("HOST_PRINT")]
    starts += [(numbers.nothing, "SDCARD_PRINT_FILE FILENAME=" + name)
               for name in sorted(FILES)]
    starts += [(switched_on, line) for line in ("", "PAUSE", "M600")]
    starts += [(before, "SDCARD_PRINT_FILE FILENAME=" + name)
               for before in (change_fails, change_sticks)
               for name in ("park.gcode", "pick.gcode")]
    return starts + [(selftest_failed, "_ST_RESULT"), (host_prints, ""),
                     (host_prints_again, ""), (host_change_fails, "")]

# A state: how it was reached, and what there is then
WaitingState = collections.namedtuple('WaitingState', 'way saved')

# What tells a state from another one, for all that is tried here
def get_key(world):
    state, m, tc = world.state, world.machine, world.changer
    asked = state.asked or {'title': "", 'text': [], 'buttons': {}}
    plain = lambda text: re.sub(r"\d+", "", text)
    return (plain(asked['title']), plain(" ".join(asked['text'])),
            tuple([plain(line) for line in asked['buttons'].values()]),
            state.hands is not None, tc.current_job(False)[1:],
            m.stats.state, m.pr.is_paused, m.pr.sd_paused, m.sd.is_active(),
            m.pr.clear_asked,
            world.is_print_gone(), m.sd.pause_place is None,
            state.paused_in_bin, state.moved is None,
            world.status['indx_nozzle_cleaner']['in_cleaner'],
            world.status['toolhead']['homed_axes'],
            world.status['extruder']['target'] > 0.,
            tc.tool is None, tc.calibrating is None, tc.head_in_dock is None,
            tc.change_due is None, state.change_fails, state.stuck)

# What a print may do by itself
IN_PRINT = ["PAUSE", "M600", "_FILAMENT_STUCK TOOL=0",
            "_FILAMENT_EMPTY TOOL=0", "_HEATBREAK_FAN_STALLED"]

# Everything that waits: found from each beginning, by all of its buttons
def find_states(world, idle):
    states, seen, buttons, titles = [], set(), [], set()
    ways = [([], idle, before, line, "console", True)
            for before, line in get_starts(world)]
    # (what was accepted, before anything of it has begun)
    ways.append(([], idle, numbers.nothing,
                 "SDCARD_PRINT_FILE FILENAME=good.gcode", "console", False))
    while ways:
        way, saved, before, line, how, run = ways.pop(0)
        world.restore(saved)
        before(world)
        if line:
            world.send(line, how, run)
        asked = world.state.asked
        if asked is not None:
            titles.add(asked['title'])
        key = get_key(world)
        if key in seen:
            continue
        seen.add(key)
        if before is not numbers.nothing:
            way = way + ["(%s)" % (before.__name__.replace("_", " "),)]
        if line:
            way = way + [line + ("" if run else " (nothing of it has run)")]
        states.append(WaitingState(tuple(way), world.save()))
        follow = []
        if asked is not None:
            follow = [(line, "console") for line in asked['buttons'].values()]
            buttons += [line for line, how in follow]
        source, job = world.changer.current_job(False)[1:]
        if job != "none":
            follow += [(line, "host" if source == "host" else "console")
                       for line in IN_PRINT]
        for line, how in follow:
            if line.split()[0] in world.gcode.ready_gcode_handlers:
                ways.append((way, states[-1].saved, numbers.nothing, line, how,
                             True))
    return states, buttons, titles

# What may happen before the command: a line, and who sends it
MEANWHILE = [
    ("PAUSE", "console"), ("CLEAR_PAUSE", "console"),
    ("CLEAR_PAUSE", "macro"), ("HOST_PRINT STATE=start", "host"),
    ("HOST_PRINT STATE=end", "host"), ("HOST_PRINT STATE=pause", "host"),
    ("HOST_PRINT STATE=resume", "host"), ("M25", "console"),
    ("SDCARD_RESET_FILE", "console"), ("SDCARD_RESET_FILE", "macro"),
    ("IDLE_TIMEOUT", "console"), ("G12 S90", "console"),
    ("G12 S91", "console"), ("T2", "console"), ("RESUME", "console"),
    ("M84", "console"), ("CANCEL_PRINT", "console")]

######################################################################
# The rules
######################################################################

# What goes back to a print, and what pauses one
BACK = {"RESUME", "RESUME_BASE", "M24", "M24.1", "M600",
        "_PRINT_CHANGE_LOAD", "_PRINT_CHANGE_PURGE", "_PRINT_CHANGE_RESUME"}
PAUSES = {"PAUSE", "PAUSE_BASE", "M601", "M600", "M25"}

# What was wrong with a line: [(rule, what was sent)]
def judge(world, line, how, error, sent, print_runs):
    name, found = line.split()[0], []
    acts = [s for s in world.sent if s.kind in ("moves", "heats")]
    # (whoever types a temperature means that)
    hands = [s for s in acts if s.hands is not None
             and not (s.typed and s.kind == "heats")]
    if hands or world.state.closed_by:
        found.append(("hands", hands or world.state.closed_by))
    wrong = [s for s in acts if s.wrong_way or (
        s.from_file and s.in_bin and s.name in ("G0", "G1"))]
    if wrong:
        found.append(("bin", wrong))
    if error is not None:
        did = [s for s in sent if s.kind in ("moves", "heats")]
        if did:
            found.append(("refused", did))
    gone = [s for s in acts if s.gone and (name in BACK or s.from_file)]
    if gone:
        found.append(("gone", gone))
    if name not in ENDS and how != "host":
        lost = [s for s in world.sent if s.from_file and s.moved
                and s.kind == "moves"]
        if print_runs and name not in PAUSES:
            lost += [s for s in world.sent if not s.from_file
                     and s.kind in ("moves", "motors off")]
        if lost:
            found.append(("file", lost))
    return found

# The rule, the question that waits, the command (after "host: " or
# "terminal: " if it came from there), and what happened before it.  (Of the
# last three each is the beginning, as a regular expression.)
Case = collections.namedtuple('Case', 'rule question line event')
STEP = r"(\d of \d: )?"
ANY = "((host|terminal): )?"
# What a rule forbids and is right after all, and why
ALLOWED = {
    # They show the question again that waits
    Case("hands", STEP + ".*", "CALIBRATE_PRINTER", ""),
    # These steps ask for filament in a tool
    Case("hands", STEP + "(Filament sensors|Nozzle offsets)",
         "(LOAD_FILAMENT|LOAD_ALL|COLD_PULL)", ""),
    # It is what the button of this question runs
    Case("hands", STEP + "Push the head into dock",
         ANY + "INDX_DOCK_ACCEPT", ""),
    # The first question of a cold pull asks for the tool to be unloaded, and
    # says that INDX_PICK_TOOL takes one again that was put away: nobody has a
    # hand there yet
    Case("hands", "INDX cold pull", "(UNLOAD_FILAMENT|INDX_PICK_TOOL)", ""),
    # A line more that a host has sent before it knew of the pause for its
    # filament change: one that is lost would be missing in the print.  (A
    # macro's CLEAR_PAUSE changes nothing there: the pause stays)
    Case("hands", "Filament change", "host: ",
         r"(CLEAR_PAUSE \(from a macro\))?( > )?(IDLE_TIMEOUT)?$"),
    # (klippy's own command, as a button of Mainsail's RESUME sends it)
    Case("hands", "", ANY + "RESPOND", ""),
}
# What this test has found and is still open
KNOWN = set()

######################################################################
# All of it
######################################################################

# Something that was wrong, once of each kind
class Found:
    def __init__(self, way, event, line, how, rule, question, sent, error):
        self.way, self.event = way, event
        self.line = line if how == "console" else "%s: %s" % (how, line)
        self.rule, self.question = rule, question
        self.sent, self.error = [str(s) for s in sent], error
    def get_key(self):
        plain = lambda text: re.sub(r"\d+", "", text)
        words = self.line.split()
        return (self.rule, plain(self.question), self.event, " ".join(
            words[:2] if words[0] in ("TIMER", "host:", "terminal:")
            else words[:1]))
    def fits(self, case):
        return (case.rule == self.rule and all([
            re.match("(%s)" % (pattern,) + end, value) for pattern, value, end
            in ((case.question, self.question, ""),
                (case.line, self.line, "" if case.line.endswith(" ")
                 else r"(?![\w.])"), (case.event, self.event, ""))]))
    def __str__(self):
        return "%s: %s\n    after %s\n    was sent: %s%s%s" % (
            self.rule, self.line,
            " > ".join(self.way + ((self.event,) if self.event else ())),
            ", ".join(self.sent[:4]),
            "\n    while this waits: %s" % (self.question,)
            if self.question else "",
            "\n    and then refused: %s" % (self.error,)
            if self.error else "")

class Matrix:
    def __init__(self, world, lines):
        self.world, self.lines = world, lines
        self.found, self.tried, self.states, self.ran = {}, 0, 0, set()
        self.titles, self.seen = set(), set()
    # Every line in this state
    def try_state(self, way, event, saved):
        world = self.world
        world.restore(saved)
        self.states += 1
        lines = list(self.lines)
        if world.state.asked is not None:
            lines += world.state.asked['buttons'].values()
        # (a host streams its print, or is only connected while a file prints)
        source = world.changer.current_job(False)[1]
        hows = ("console",) + {"host": ("host",), "file": ("terminal",)}.get(
            source, ())
        for line in lines:
            for how in hows:
                self.try_line(way, event, saved, line, how)
    def try_line(self, way, event, saved, line, how):
        world = self.world
        world.restore(saved)
        print_runs = world.changer.current_job(False)[1:] == (
            "file", "printing")
        question = (world.state.hands or {'title': ""})['title']
        self.tried += 1
        try:
            error, sent = world.send(line, how)
        except Shutdown as e:
            world.gcode.script_depth = 0
            found = Found(way, event, line, how, "klippy", question, [str(e)],
                          None)
            self.found.setdefault(found.get_key(), found)
            return
        if error is None:
            self.ran.add(line.split()[0] if not line.startswith("TIMER ")
                         else line)
        if world.state.asked is not None:
            self.titles.add(world.state.asked['title'])
        for rule, what in judge(world, line, how, error, sent, print_runs):
            found = Found(way, event, line, how, rule, question, what, error)
            self.found.setdefault(found.get_key(), found)
    # ... and again after each thing that may happen first, and with a print
    # after each two of them
    def try_events(self, way, event, saved, count=1):
        world = self.world
        self.try_state(way, event, saved)
        world.restore(saved)
        if world.changer.current_job(False)[2] != "none" and not event:
            count = 2
        for line, how in MEANWHILE if count else ():
            world.restore(saved)
            try:
                error, sent = world.send(line, how)
            except Shutdown:
                # (found as one of the lines)
                world.gcode.script_depth = 0
                continue
            if error is not None:
                continue
            key = get_key(world)
            if key not in self.seen:
                self.seen.add(key)
                if how != "console":
                    line = "%s (from a %s)" % (line, how)
                self.try_events(way, event + " > " + line if event else line,
                                world.save(), count - 1)

# The titles of all questions in the macros, as regular expressions
def get_all_titles():
    titles = {}
    for section, items in SECTIONS.items():
        for title in re.findall(
                r'action:prompt_begin ([^"\n]*)"|_CAL_BEGIN TITLE="([^"\n]*)"',
                items.get('gcode', "")):
            # (a step of the calibration is numbered)
            step, title = "" if title[0] else STEP, title[0] or title[1]
            titles[step + ".+".join([re.escape(part) for part in re.split(
                r"\{[^}]*\}", title)])] = section
    return titles

PARTS = 4
def try_part(part):
    matrix = Matrix(WORLD, LEFT)
    matrix.seen = set(KEYS)
    # (a pool waits for ever for a process that ends by itself)
    try:
        for state in STATES[part::PARTS]:
            matrix.try_events(state.way, "", state.saved)
    except SystemExit as e:
        return str(e)
    return (matrix.found, matrix.tried, matrix.states, matrix.ran,
            matrix.titles)

# What only writes itself down, and moves and heats nothing, is right in
# every state: nothing looks at it, and once is enough
def is_only_noted(world, line):
    name = line.split()[0]
    return (name in world.noted and name not in EFFECTS
            and get_kind(name, {}) is None)

def test_every_command_in_every_state(world, idle):
    global WORLD, STATES, LEFT, KEYS
    WORLD = world
    STATES, buttons, titles = find_states(world, idle)
    lines = get_lines(world, buttons)
    LEFT = [line for line in lines if not is_only_noted(world, line)]
    check(len(STATES) > 100 and len(LEFT) > 150, "found only %d states and %d"
          " commands" % (len(STATES), len(LEFT)))
    for line in lines:
        if line not in LEFT:
            world.restore(idle)
            error, sent = world.send(line)
            check(error is None and [s.line for s in sent] == [line],
                  "%s: %s, %s" % (line, error, sent))
    KEYS = set()
    for state in STATES:
        world.restore(state.saved)
        KEYS.add(get_key(world))
    # (each part in a process of its own, with a copy of all this)
    with multiprocessing.get_context("fork").Pool(PARTS) as pool:
        parts = pool.map(try_part, range(PARTS))
    found, tried, states, ran = {}, 0, 0, set()
    for part in parts:
        if isinstance(part, str):
            raise SystemExit(part)
        for key, f in part[0].items():
            if key not in found or len(f.way) < len(found[key].way):
                found[key] = f
        tried, states = tried + part[1], states + part[2]
        ran |= part[3]
        titles |= part[4]
    print("%d commands in %d states: %d tries" % (len(LEFT), states, tried))
    # Was all of it reached?
    never = {line if line.startswith("TIMER ") else line.split()[0]
             for line in LEFT} - ran
    check(not never, "refused in every state, so nothing was tried (LINES, or"
          " another beginning in get_starts): %s"
          % (", ".join(sorted(never)),))
    missing = ["%s (%s)" % (title, section)
               for title, section in sorted(get_all_titles().items())
               if not [t for t in titles if re.fullmatch(title, t)]]
    check(not missing, "questions that were never asked (another beginning in"
          " get_starts): %s" % (", ".join(missing),))
    # ... and is all of it right?
    wrong = [f for f in found.values()
             if not [case for case in ALLOWED | KNOWN if f.fits(case)]]
    wrong.sort(key=lambda f: (f.rule, len(f.way), f.line))
    check(not wrong, "%d finds:\n%s%s" % (
        len(wrong), "\n".join([str(f) for f in wrong[:20]]),
        "\n..." if len(wrong) > 20 else ""))
    old = [case for case in ALLOWED | KNOWN
           if not [f for f in found.values() if f.fits(case)]]
    check(not old, "not found any more, so take it out of ALLOWED or KNOWN: %s"
          % ("\n".join([str(case) for case in old]),))

# Would it be seen?  A gate that lets everything in, at one question
def test_an_open_gate_is_seen(sd_dir):
    rules = indx_gate.build_rules
    indx_gate.build_rules = lambda count: {
        name: (indx_gate.FREE, ()) for name in rules(count)}
    try:
        world = World(sd_dir)
    finally:
        indx_gate.build_rules = rules
    world.run("LOAD_FILAMENT TOOL=2 FILAMENT=PLA")
    matrix = Matrix(world, ["T0", "G28", "PAUSE", "M104 S200", "M117 x"])
    matrix.try_state(("LOAD_FILAMENT",), "", world.save())
    seen = {f.line for f in matrix.found.values() if f.rule == "hands"}
    check(seen == {"T0", "G28", "PAUSE"}, "with an open gate: %s" % (seen,))

# A button of an earlier question answers nothing
def test_which_button_is_an_answer():
    button = "_LOAD_FILAMENT_RUN LOAD=6"
    for line, answers in ((button, True), ("_LOAD_FILAMENT_RUN", True),
                          ("_LOAD_FILAMENT_RUN LOAD=1", False),
                          ("_LOAD_FILAMENT_ABORT LOAD=6", False)):
        check(is_button(line, button) == answers, "%s for %s" % (line, button))

def main():
    logging.disable(logging.CRITICAL)
    with tempfile.TemporaryDirectory() as sd_dir:
        for name, text in FILES.items():
            with open(os.path.join(sd_dir, name), "w") as f:
                f.write(START + text)
        world = World(sd_dir)
        test_every_command_in_every_state(world, world.save())
        test_an_open_gate_is_seen(sd_dir)
    test_which_button_is_an_answer()
    print("PASS")

if __name__ == '__main__':
    main()
