#!/usr/bin/env python3
# Every command of the port in every state of the printer: the one check
# in klippy/extras/indx_gate.py.
#
# 1. Each command that the port has, of its modules and of its macros, and
#    each button of a prompt has a rule in the table there.  A new one that
#    has none fails here.
# 2. Each of them in each state, through klippy's own dispatch: what is let
#    in while something waits is written down here once more, by state.  A
#    command that is refused has run nothing, and says what is going on.
# 3. Each question that the macros ask, with the real macros: its buttons
#    are let in while it is up, and the ones that do something are refused
#    once a print runs.
#    ... and what is always let in moves nothing behind them.
# 4. What a command runs itself is not checked.  A timer and a press on the
#    printer's own screen are, through their modules.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import contextlib, logging, os, re, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import gcode
from extras import delayed_gcode, filament_switch_sensor, ili9488_prompt
from extras import indx_gate, indx_toolchanger
import macros_test
import calibration_buttons_test as runner
import filament_stock_test
import maintenance_buttons_test as maintenance

EXTRAS = os.path.join(REPO_DIR, "klippy", "extras")
CONFIGS = tuple(os.path.join(macros_test.MACRO_DIR, name)
                for name in sorted(os.listdir(macros_test.MACRO_DIR))
                if name.endswith(".cfg") and name != "indx.cfg")

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

######################################################################
# 1. Every command has a rule
######################################################################

# The modules of klippy itself.  Any other one is the port's, and its
# commands need a rule
KLIPPER = set("""
ad5206 adc_scaled adc_temperature ads1220 ads131m0x ads1x1x adxl345 aht10
angle axis_twist_compensation bed_mesh bed_screws bed_tilt bltouch bme280
bmi160 board_pins bulk_sensor bus buttons canbus_ids canbus_stats
controller_fan dac084S085 delayed_gcode delta_calibrate display
display_status dotstar ds18b20 duplicate_pin_override endstop_phase
error_mcu exclude_object extruder_stepper fan fan_generic
filament_motion_sensor filament_switch_sensor firmware_retraction force_move
garbage_collection gcode_arcs gcode_button gcode_macro gcode_move
hall_filament_width_sensor heater_bed heater_fan heater_generic heaters
homing homing_heaters homing_override htu21d hx71x icm20948 idle_timeout
input_shaper ldc1612 led lis2dw lis3dh lm75 load_cell load_cell_probe
manual_probe manual_stepper mcp4018 mcp4451 mcp4728 motion_queuing
motion_report mpu9250 multi_pin neopixel output_pin palette2 pause_resume
pca9533 pca9632 pid_calibrate print_stats probe probe_eddy_current
pulse_counter pwm_cycle_time pwm_tool quad_gantry_level query_adc
query_endstops replicape resonance_tester respond safe_z_home samd_sercom
save_variables screws_tilt_adjust sdcard_loop servo shaper_calibrate
shaper_defs sht3x skew_correction smart_effector spi_temperature
static_digital_output static_pwm_clock statistics stepper_enable sx1509
temperature_combined temperature_fan temperature_host temperature_mcu
temperature_probe temperature_sensor thermistor tmc tmc2130 tmc2208 tmc2209
tmc2240 tmc2660 tmc5160 tmc_uart trigger_analog
tsl1401cl_filament_width_sensor tuning_tower verify_heater virtual_sdcard
z_thermal_adjust z_tilt
""".split())
# Found by the search below, and no commands: the names of functions that
# a mux command calls, and of examples
NO_COMMANDS = set("""
CALIBRATE SNAP_CALIBRATE CALIBRATE_SGT CAL CURRENT_INFO SEG_STATS SEG_TEST
SET_BLEND SET_COGGING SET_CORRECTION SET_IDLE SET_KEEPALIVE SET_LEAD
SHAPE_STATS START STATS STOP SWEEP TRAJECTORY TRAPQ_DISENGAGE TRAPQ_ENGAGE
XY_CHECK DISABLE ENABLE ROTATE VECTOR
""".split())

def module_commands():
    commands = {}
    for root, dirs, files in os.walk(EXTRAS):
        for name in files:
            module = os.path.relpath(os.path.join(root, name), EXTRAS)
            if (not name.endswith(".py")
                or re.split(r"[/.]", module)[0] in KLIPPER):
                continue
            with open(os.path.join(root, name), encoding="utf-8") as f:
                source = f.read()
            found = set(re.findall(
                r"register_(?:mux_)?command\(\s*[\"'](_?[A-Z][A-Z0-9_.]+)[\"']",
                source))
            # (those that are registered in a loop.  M862_3: M862.3)
            for cmd in re.findall(r"def cmd_(_?[A-Z][A-Z0-9_]*)\(", source):
                found.add(re.sub(r"^(M\d+)_(\d)$", r"\1.\2", cmd))
            for cmd in found:
                commands[cmd] = module
    return commands

# The macros that somebody may send: those without a "_" in front, the
# buttons of all prompts, what a message or a guide says to type, and what
# a timer runs.  (The others are steps that these run.)
def macro_commands():
    commands, macros = {}, set()
    for config in CONFIGS:
        name = os.path.basename(config)
        with open(config, encoding="utf-8") as f:
            text = f.read()
        for macro in re.findall(r"^\[gcode_macro ([^\]]+)\]", text, re.M):
            macros.add(macro)
            if not macro.startswith("_"):
                commands[macro] = name
        for command in re.findall(
                r'action:prompt_(?:footer_)?button [^|\n]*\|([^|"\s]+)',
                text):
            if not command.startswith("{"):
                commands[command] = "a button of " + name
        for line in re.findall(r'^.*(?:MSG="|raise_error).*$', text, re.M):
            if "action:prompt" not in line:
                line = re.sub(r"gcode_macro \w+", "", line)
                for command in re.findall(r"\b_[A-Z][A-Z_]+[A-Z]\b", line):
                    commands[command] = "a message of " + name
        for body in re.findall(
                r"^\[delayed_gcode [^\]]+\]\n(.*?)(?=^\[|\Z)", text,
                re.M | re.S):
            for command in re.findall(r"^\s+(_[A-Z][A-Z_]+)\b", body, re.M):
                commands[command] = "a timer of " + name
    for command in list(commands):
        if command.startswith("_") and command not in macros:
            del commands[command]
    for command in ("RESPOND", "_CLIENT_VARIABLE"):
        commands.pop(command, None)
    return commands, macros

def test_every_command_has_a_rule():
    rules = indx_gate.build_rules(8)
    modules = module_commands()
    macros, all_macros = macro_commands()
    check(len(modules) > 150 and len(macros) > 70
          and "INDX_PICK_TOOL" in modules and "M862.3" in modules
          and "_CAL_DOCK_MEASURE" in macros and "UNLOAD_ALL" in macros
          and "_PRINT_AFTER_START" in macros,
          "what was found: %s, %s" % (sorted(modules), sorted(macros)))
    # ("T%d" is a command for each tool)
    for command in NO_COMMANDS | {"T"}:
        modules.pop(command, None)
    missing = ["%s (%s)" % (command, where)
               for command, where in sorted(modules.items())
               + sorted(macros.items()) if command not in rules]
    check(not missing, "without a rule in klippy/extras/indx_gate.py: %s"
          % (", ".join(missing),))
    # ... and no rule for a macro that is gone or has another name
    gone = [command for command in rules
            if command.startswith("_") and command not in all_macros
            and command not in modules and command != "_CHAMBER_LIGHT_FOLLOW"]
    check(not gone, "rules for macros that there are not: %s" % (gone,))
    print("ok: %d commands of the modules and %d of the macros have a rule"
          % (len(modules), len(macros)))

######################################################################
# The printer: klippy's dispatch, the macros, the tool changer's look at
# what waits
######################################################################

class FakeReactor:
    def mutex(self):
        return contextlib.nullcontext()
    def monotonic(self):
        return 0.

class Changer:
    tool_count = 8
    def __init__(self, bench):
        self.bench = bench
    @property
    def tool(self):
        tool = self.bench.status['indx_toolchanger']['tool']
        return None if tool < 0 else tool
    def current_job(self, fresh=True):
        return self.bench.job
    is_same_job = indx_toolchanger.IndxToolchanger.is_same_job
    def print_or_pause(self, fresh=True, bare_pause=True):
        return (self.bench.job[2] != "none"
                or (bare_pause and self.bench.pause.is_paused))
    def pause_hint(self, fresh=True):
        bare = self.bench.job[2] == "none" and self.bench.pause.is_paused
        return ": run CLEAR_PAUSE to end it" if bare else ""
    # (what waits is as it is there, of the job and the macros here)
    def _real(self):
        real = self.bench.status['indx_toolchanger'].real
        real.calibrating = self.bench.status['indx_toolchanger'][
            'calibrating']
        return real
    def get_change_waits(self, fresh=True):
        return self._real().get_change_waits()
    def get_change_due(self):
        return self._real().get_change_due()
    def get_questions(self):
        return self._real().get_questions()
    # The way out of the waste bin, of the tool changer: noted with what
    # had run of the command by then
    def _clear_bin(self, target_x):
        self.bench.left.append((target_x, list(self.bench.ran)))

# (a spool was held to the NFC reader)
SCANNED = filament_stock_test.stock_status(match="spool", spool=(
    filament_stock_test.spool("s1", "Examplevendor PLA Red")))

class Bench:
    def __init__(self):
        maintenance.CONFIGS = CONFIGS
        self.macros = maintenance.make(tool=1)
        self.status = st = self.macros.status
        st['indx_selftest'] = runner.Status(running=False, failed=[],
                                            results={}, messages={})
        st['indx_heater_selftest'] = runner.Status(running=False,
                                                   results={})
        st.update(maintenance.unload_printer_status())
        st['indx_nozzle_cleaner'].update(sequence_counts={'purge_clean': 0})
        st['indx_auto_retract'].update(bin_rams=0)
        st['filament_stock'] = SCANNED
        st['gcode_macro RESUME'] = runner.Status(
            last_extruder_temp=runner.Status(restore=False, temp=0))
        self.pause = st['pause_resume']
        self.job, self.from_sd = (0, None, "none"), False
        self.pause.update(is_sd_print_gone=lambda: False, is_sd_paused=(
            lambda: self.job[1] == "file" and self.pause.is_paused),
            is_pause_held=lambda: self.pause.is_paused)
        # (what M24 would be refused for)
        self.pause_problem = None
        self.is_dispatching = False
        self.idle_timeout = type("IdleTimeout", (), {'timing_out': False})()
        self.changer, self.ready = Changer(self), []
        self.ran, self.left = [], []
        self.gcode = gcode.GCodeDispatch(self)
        rules = indx_gate.build_rules(8)
        for command in list(rules) + list(self.renamed):
            if command not in self.gcode.ready_gcode_handlers:
                self.gcode.register_command(command, self._take)
        indx_gate.load_config(self)
        for callback in self.ready:
            callback()
        self.gcode.gcode_handlers = self.gcode.ready_gcode_handlers
        self.gcode.is_printer_ready = True
    def _take(self, gcmd):
        self.ran.append(gcmd.get_command())
        if gcmd.get_command() in self.macros.macros:
            try:
                self.macros.run(gcmd.get_commandline())
            except runner.Refused as e:
                raise gcmd.error(str(e))
    # What the macros read of the print, as the tool changer says it
    def sync(self):
        number, source, state = self.job
        active = self.changer.print_or_pause()
        self.status['print_stats'].update(
            state=state if source == "file" else "standby", job_count=number)
        self.status['indx_toolchanger'].update(
            job=number, job_source=source, job_state=state,
            print_active=active, host_print=source == "host",
            pause_without_print=active and state == "none",
            pause_hint=self.changer.pause_hint(), stats={'print_picks': 0})
    # What klippy is asked by the two modules
    def get_printer(self):
        return self
    def get_start_args(self):
        return {}
    def get_reactor(self):
        return FakeReactor()
    def register_event_handler(self, event, callback):
        if event == "klippy:ready" and self.__dict__.get('gcode'):
            self.ready.append(callback)
    def send_event(self, event, *params):
        pass
    def invoke_shutdown(self, msg):
        check(False, msg)
    def is_cmd_from_sd(self):
        return self.from_sd
    def get_pause_problem(self):
        return self.pause_problem
    def lookup_object(self, name, default=None):
        if name == 'gcode':
            return self.gcode
        if name == 'indx_toolchanger':
            return self.changer
        if name in ('virtual_sdcard', 'gcode_io'):
            return self
        if name == 'pause_resume':
            return self.pause
        if name == 'idle_timeout':
            return self.idle_timeout
        if name in self.status:
            status = self.status[name]
            return type("Macro", (), {
                'get_status': lambda self, eventtime: status})()
        return default
    # (macros that took the name of a command: its other name, the macro)
    renamed = {}
    def lookup_objects(self, module):
        return [(module + " " + alias, type("Macro", (), {
            'alias': alias, 'rename_existing': other})())
                for other, alias in self.renamed.items()]
    # Sends a line as a console does.  Returns why it was refused
    def send(self, line):
        self.ran, self.left, self.macros.ran = [], [], []
        self.sync()
        try:
            self.gcode._process_commands([line], need_ack=False)
        except gcode.CommandError as e:
            return str(e)
        return None
    def macro(self, name, **values):
        self.status["gcode_macro " + name].update(values)

######################################################################
# 2. Every command in every state
######################################################################

def job(source, state, paused=False, from_sd=False):
    def change(bench):
        bench.job, bench.from_sd = (3, source, state), from_sd
        bench.pause.update(is_paused=paused, pause_count=int(paused))
    return change
def waits(name, **values):
    return lambda bench: bench.macro(name, **values)
def both(*changes):
    return lambda bench: [change(bench) for change in changes]
def streamed(bench):
    bench.is_dispatching = True
def by_hand(bench):
    bench.status['indx_toolchanger']['calibrating'] = 3
def misplaced(bench):
    bench.pause_problem = "The nozzle is in the waste bin"
# (a tool change of the print that failed, and waits to be done again)
def due(bench):
    bench.changer._real().change_due = {'to_tool': 3, 'dock': 3, 'job': 3}
def in_a_dock(bench):
    bench.changer._real().head_in_dock = 3
def timed_out(bench):
    bench.idle_timeout.timing_out = True

LOAD = waits("LOAD_FILAMENT", waiting=True, tool=2)
CALIBRATION = waits("CALIBRATE_PRINTER", step="docks")
CAL_FILAMENT = waits("CALIBRATE_PRINTER", step="offsets", takes_loads=True)
PULL = waits("COLD_PULL", step="filament", tool=2)
CHANGE_600 = waits("M600", step="unloaded", job=3, pause=1)

LOADS = "LOAD_FILAMENT LOAD_ALL"
LOAD_BUTTONS = "_LOAD_FILAMENT_RUN _LOAD_FILAMENT_AGAIN _LOAD_FILAMENT_DONE"
CHANGE_BUTTONS = "_CHANGE_FILAMENT_LOAD _CHANGE_ALL_LOAD"
PULL_BUTTONS = ("_COLD_PULL_PICK _COLD_PULL_FILAMENT _COLD_PULL_FLUSH"
                " _COLD_PULL_PURGE _COLD_PULL_PACK _COLD_PULL_PULL"
                " _COLD_PULL_DOCK")
CAL_BUTTONS = """
_CAL_LIST _CAL_GO _CAL_AGAIN _CAL_SKIP _CAL_SAVE _CAL_BED_DOWN
_CAL_HOME_FIND _CAL_HOME_MEASURE _CAL_DOCKS_START _CAL_DOCK_MEASURE
_CAL_DOCK_SKIP _CAL_DOCK_ASIDE _CAL_DOCKS_DONE _CAL_TOOLS_FIRST
_CAL_TOOLS_REST _CAL_HEIGHT_RUN _CAL_SENSORS_RUN _CAL_BIN_RUN _CAL_BED_RUN
_CAL_OFFSETS_RUN _CAL_SHAPER_RUN"""
# What moves the head and is a line of a print as well
HEAD = """
T0 T1 T2 T3 T4 T5 T6 T7 P0 G27 M1984 INDX_PICK_TOOL INDX_PARK_NOZZLE
INDX_FINISH_LOCK G12 G750 INDX_CLEAN_NOZZLE INDX_RETRACT_FOR_PROBING
INDX_AUTO_RETRACT M1705 G427 INDX_TOOL_OFFSET_CALIBRATE
INDX_TOOL_OFFSET_MEASURE INDX_PA_CALIBRATE M574 G28 COREXY_HOME
PRECISE_HOME MSCNT_HOME G29 BED_MESH_CALIBRATE LOAD_CELL_TOUCH
NOZZLE_CLEAN_GATE PROBE PROBE_ACCURACY PROBE_CALIBRATE SHAPER_CALIBRATE
TEST_RESONANCES INDX_SPOOL_JOIN M870 CHAMBER_VENT"""
# ... of these what goes down to the bed, where the part of a paused print
# is, and the rest
TO_THE_BED = """
G28 G29 BED_MESH_CALIBRATE LOAD_CELL_TOUCH NOZZLE_CLEAN_GATE PROBE
PROBE_ACCURACY PROBE_CALIBRATE SHAPER_CALIBRATE TEST_RESONANCES G427
INDX_TOOL_OFFSET_CALIBRATE INDX_TOOL_OFFSET_MEASURE""".split()
ABOVE = " ".join([c for c in HEAD.split() if c not in TO_THE_BED])
# What goes to a place of its own over the bed, from wherever the nozzle is
ACROSS_THE_BED = """
BED_MESH_CALIBRATE SHAPER_CALIBRATE TEST_RESONANCES BELT_TUNE
CALIBRATE_PHASE_COGGING""".split()
# What is the print's, if there is one
PAUSES = " PAUSE M601 RESUME"
ALL = "*"

# Of the commands that are checked at all: which are let in, and a word of
# what the others are told
RUNS, PAUSED = "print is running", "print is paused. Resume or cancel it"
ON_BED = ("not available while a print is paused, because the print is still"
          " on the bed. Resume or cancel it first.")
CHANGING = (PAUSED, RUNS, "filament change isn't finished")
DUE = (PAUSED, "the change to tool 3 isn't finished")
STATES = (
    ("idle", None, ALL, None),
    ("a file prints", job("file", "printing"), PAUSES, " print"),
    ("a line of the file that prints",
     job("file", "printing", from_sd=True), HEAD + PAUSES, RUNS),
    # (M24 goes on from where the head is, #438.  Once it would not, what
    # takes the head back there is let in.  And the head is not lifted off
    # the part)
    ("a file that M25 paused", job("file", "paused"), PAUSES,
     (PAUSED, "Run PAUSE first, and RESUME")),
    ("a file that M25 paused, with the head somewhere else",
     both(job("file", "paused"), misplaced),
     ABOVE.replace("COREXY_HOME ", "") + PAUSES, PAUSED),
    ("a file is paused", job("file", "paused", paused=True), ABOVE + PAUSES,
     PAUSED),
    ("a host prints", job("host", "printing"), HEAD + PAUSES, RUNS),
    ("a host is paused", job("host", "paused", paused=True), ABOVE + PAUSES,
     PAUSED),
    ("a pause without a print",
     job(None, "none", paused=True), HEAD + PAUSES, "CLEAR_PAUSE"),
    # ... but while something waits for a hand, whoever sends the command
    # and whatever else goes on: nobody has said that the hand is gone (a
    # print that is announced does not begin then, #396)
    ("a host prints and a load waits",
     both(LOAD, job("host", "printing")), PAUSES,
     (RUNS, "_LOAD_FILAMENT_ABORT to end it")),
    ("a line of a host that prints, and a load waits",
     both(LOAD, job("host", "printing"), streamed), PAUSES,
     (RUNS, "_LOAD_FILAMENT_ABORT to end it")),
    ("the filament change of a print",
     both(CHANGE_600, job("file", "paused", paused=True)), PAUSES, CHANGING),
    # (a file has no lines that a host sent too late, #401)
    ("a line of a host in the filament change of a file",
     both(CHANGE_600, job("file", "paused", paused=True), streamed), PAUSES,
     CHANGING),
    # (a macro may have cleared the pause, #402)
    ("the filament change of a print whose pause was cleared",
     both(CHANGE_600, job("file", "paused")), PAUSES, CHANGING),
    ("a line of a host whose pause was cleared in its filament change",
     both(CHANGE_600, job("host", "printing"), streamed), PAUSES, CHANGING),
    ("a filament change that stopped with an error",
     both(CHANGE_600, waits("M600", step="unloading"),
          job("file", "paused", paused=True)), PAUSES, CHANGING),
    ("a line of a host in the filament change of its print",
     both(CHANGE_600, job("host", "paused", paused=True), streamed),
     ABOVE + PAUSES, PAUSED),
    ("a console in the filament change of the print of a host",
     both(CHANGE_600, job("host", "paused", paused=True)), PAUSES, CHANGING),
    ("a filament change of an earlier pause",
     both(CHANGE_600, waits("M600", pause=0),
          job("file", "paused", paused=True)), PAUSES, CHANGING),
    # (its host ended the print: the prompt still waits)
    ("the filament change of a print that is over",
     both(CHANGE_600, job(None, "none", paused=True)), "", "CLEAR_PAUSE"),
    ("the filament change of a print that is over, and so is its pause",
     both(CHANGE_600, job(None, "none")), ALL, None),
    ("a filament change that takes its last steps",
     both(CHANGE_600, waits("M600", step="resuming"),
          job("file", "paused", paused=True)), ABOVE + PAUSES, PAUSED),
    # A tool change of the print that failed: a hand may be at a dock, and
    # the lock of the nozzle in the head may be half open.  No line that a
    # host sent too late is let in here, as it may be the next tool change
    ("a tool change of a file that failed",
     both(due, job("file", "paused", paused=True)), PAUSES, DUE),
    ("a tool change that failed, with the head in the dock",
     both(due, in_a_dock, job("file", "paused", paused=True)), PAUSES, DUE),
    ("a tool change that failed, whose pause was cleared",
     both(due, job("file", "paused")), PAUSES, DUE),
    ("a tool change of a host that failed",
     both(due, job("host", "paused", paused=True)), PAUSES, DUE),
    ("a line of a host after its tool change that failed",
     both(due, job("host", "paused", paused=True), streamed), PAUSES, DUE),
    # Somebody may have a hand at a tool: nothing of the kind that waits
    # is begun a second time either (#349), and no pause parks the head
    # (#352)
    ("a load waits", LOAD, LOAD_BUTTONS, "_LOAD_FILAMENT_ABORT to end it"),
    ("a load asks how it went", waits("LOAD_FILAMENT", check=True),
     LOAD_BUTTONS, "_LOAD_FILAMENT_ABORT to end it"),
    ("a change waits", waits("CHANGE_FILAMENT", waiting=True),
     " ".join((CHANGE_BUTTONS, LOAD_BUTTONS)),
     "_CHANGE_FILAMENT_ABORT to end it"),
    ("a change of several tools waits",
     waits("_FILAMENT_QUEUE", waiting=True),
     " ".join((CHANGE_BUTTONS, LOAD_BUTTONS)), "_CHANGE_ALL_ABORT to end it"),
    ("a cold pull waits", PULL, "COLD_PULL " + PULL_BUTTONS,
     "_COLD_PULL_ABORT to end it"),
    # ... also in a pause that is no print's, one that a host left, say
    ("a load waits in a pause without a print",
     both(LOAD, job(None, "none", paused=True)), "", " to end it"),
    # The calibration: a load only where it asks for filament (#350)
    ("the calibration asks", CALIBRATION, "CALIBRATE_PRINTER " + CAL_BUTTONS,
     "_CAL_STOP to end it"),
    ("the calibration asks for filament", CAL_FILAMENT,
     " ".join((LOADS, LOAD_BUTTONS, "CALIBRATE_PRINTER COLD_PULL",
               PULL_BUTTONS, CAL_BUTTONS)), "_CAL_STOP to end it"),
    ("a dock is calibrated by hand", by_hand,
     "CALIBRATE_PRINTER " + CAL_BUTTONS, "INDX_DOCK_ABORT to end that"),
    ("a dock of the calibration", both(CALIBRATION, by_hand),
     "CALIBRATE_PRINTER " + CAL_BUTTONS, " to end "),
    # (the load first)
    ("a load in the calibration", both(CAL_FILAMENT, LOAD),
     LOAD_BUTTONS, " to end it"),
    ("a cold pull in the calibration", both(CAL_FILAMENT, PULL),
     "COLD_PULL " + PULL_BUTTONS, " to end it"),
    # Nobody's hand is there: what is left of a row of loads, a load that
    # ended with an error
    ("a row of loads was left",
     waits("_FILAMENT_QUEUE", loads=["TOOL=1"]), ALL, None),
    ("a load ended with an error", waits("LOAD_FILAMENT", active=True),
     ALL, None),
)
# With parameters that make them what the state is about
LINES = {"M574": "M574 T215 F4 I", "M870": "M870 C",
         "CHAMBER_VENT": "CHAMBER_VENT PRINT_END=1", "M863": "M863 R",
         "INDX_TOOL_MAPPING": "INDX_TOOL_MAPPING RESTORE=1",
         "SET_STEPPER_ENABLE": "SET_STEPPER_ENABLE STEPPER=stepper_x"}
# The mapping of a print, its motors and its file are its own while it is
# there, and no SAVE_CONFIG restarts klippy: let in from anywhere else but in
# these states (Dockside #233).  A print of a host has no file
OWN = ["M863", "INDX_TOOL_MAPPING", "INDX_ALLOW_FILAMENT", "M84", "M18",
       "SET_STEPPER_ENABLE", "SDCARD_RESET_FILE", "SAVE_CONFIG"]
A_FILE_IS_THERE = (
    "a file prints", "a file that M25 paused", "a file is paused",
    "a file that M25 paused, with the head somewhere else",
    "the filament change of a print",
    "a line of a host in the filament change of a file",
    "the filament change of a print whose pause was cleared",
    "a filament change that stopped with an error",
    "a filament change of an earlier pause",
    "a filament change that takes its last steps",
    "a tool change of a file that failed",
    "a tool change that failed, with the head in the dock",
    "a tool change that failed, whose pause was cleared")
A_HOST_IS_THERE = (
    "a tool change of a host that failed",
    "a host prints", "a host is paused", "a host prints and a load waits",
    "a console in the filament change of the print of a host")
# CLEAR_PAUSE is let in but where the print of the pause is still there: a
# file's, or one of a host in its filament change (#373) or after a tool
# change that failed
KEEPS_ITS_PAUSE = (
    "a tool change of a file that failed",
    "a tool change that failed, with the head in the dock",
    "a tool change that failed, whose pause was cleared",
    "a tool change of a host that failed",
    "a line of a host after its tool change that failed",
    "a file is paused", "the filament change of a print",
    "a line of a host in the filament change of its print",
    "a console in the filament change of the print of a host",
    "a filament change of an earlier pause",
    "a filament change that takes its last steps",
    "a line of a host in the filament change of a file",
    "the filament change of a print whose pause was cleared",
    "a line of a host whose pause was cleared in its filament change",
    "a filament change that stopped with an error")

def test_every_command_in_every_state():
    rules = indx_gate.build_rules(8)
    checked = [c for c in rules if rules[c][0] != indx_gate.FREE]
    count = 0
    for what, change, let_in, told in STATES:
        let_in = checked if let_in == ALL else let_in.split()
        if what not in KEEPS_ITS_PAUSE:
            let_in = let_in + ["CLEAR_PAUSE"]
        if what in A_HOST_IS_THERE:
            let_in = let_in + ["SDCARD_RESET_FILE"]
        elif what not in A_FILE_IS_THERE:
            let_in = let_in + OWN
        check(set(let_in) <= set(checked), "%s: no such commands: %s"
              % (what, sorted(set(let_in) - set(checked))))
        bench = Bench()
        if change is not None:
            change(bench)
        # (the gate alone here: what the macros themselves say to it is
        # for the tests of each)
        bench.macros.macros = {}
        bench.sync()
        before = repr(bench.status)
        for command in rules:
            count += 1
            error = bench.send(LINES.get(command, command))
            if command in let_in or rules[command][0] == indx_gate.FREE:
                check(error is None and bench.ran == [command],
                      "%s, %s: refused: %s" % (what, command, error))
                # What goes across the bed by itself has the nozzle out of
                # the waste bin before it begins, and nothing else has
                check(bench.left == [(0., [])] * (command in ACROSS_THE_BED),
                      "%s, %s: out of the waste bin: %s"
                      % (what, command, bench.left))
                continue
            check(error is not None and not bench.ran and not bench.left,
                  "%s, %s: was taken" % (what, command))
            if command == "CLEAR_PAUSE":
                check("CANCEL_PRINT to end" in error, "%s: %s" % (what, error))
                continue
            words = told if isinstance(told, tuple) else (told,)
            if command in OWN:
                words = (RUNS, PAUSED)
            elif command in TO_THE_BED and "T1" in let_in:
                # (the others that move the head are taken here)
                words = (ON_BED,)
            elif command == "COREXY_HOME" and "T1" in let_in:
                words = ("paused with M25",)
            check(any(w in error for w in words) and error.startswith(
                "Nothing was done: " if command[0] == "_"
                else command + ": "), "%s, %s: said '%s'"
                % (what, command, error))
        check(before == repr(bench.status), "%s: something changed" % (what,))
    print("ok: %d commands in %d states, %d checks"
          % (len(rules), len(STATES), count))

# What is let in after all, each for one tool or one parameter
def test_exceptions():
    first = waits("COLD_PULL", step="pick", tool=2)
    lost = lambda bench: bench.status['indx_toolchanger'].update(tool=-1)
    paused = job("file", "paused", paused=True)
    for what, change, line, taken in (
            ("the first question of a cold pull", first,
             "UNLOAD_FILAMENT TOOL=2", True),
            ("the first question of a cold pull", first,
             "UNLOAD_FILAMENT TOOL=1", False),
            ("the first question of a cold pull", first,
             "UNLOAD_FILAMENT", False),
            ("the first question of a cold pull of the tool in the head",
             waits("COLD_PULL", step="pick", tool=1), "UNLOAD_FILAMENT",
             True),
            ("the first question of a cold pull in the calibration",
             both(CAL_FILAMENT, first), "UNLOAD_FILAMENT TOOL=2", True),
            ("the first question of a cold pull in the calibration",
             both(CAL_FILAMENT, first), "UNLOAD_FILAMENT TOOL=1", False),
            ("the first question of a cold pull, and the docks",
             both(CALIBRATION, first), "UNLOAD_FILAMENT TOOL=2", False),
            ("the first question of a cold pull, and a load",
             both(LOAD, first), "UNLOAD_FILAMENT TOOL=2", False),
            ("the first question of a cold pull, and a print",
             both(first, job("host", "printing")),
             "UNLOAD_FILAMENT TOOL=2", False),
            ("a later question of a cold pull", PULL,
             "UNLOAD_FILAMENT TOOL=2", False),
            ("a cold pull", PULL, "INDX_PICK_TOOL TOOL=2", True),
            ("a cold pull", PULL, "INDX_PICK_TOOL TOOL=1", False),
            ("a cold pull", PULL, "INDX_PICK_TOOL TOOL=x", False),
            ("a load", LOAD, "INDX_PICK_TOOL TOOL=2", False),
            ("the calibration, after a cold pull of long ago",
             both(CALIBRATION, waits("COLD_PULL", step="none", tool=2)),
             "INDX_PICK_TOOL TOOL=2", False),
            ("a cold pull in the calibration", both(CAL_FILAMENT, PULL),
             "INDX_PICK_TOOL TOOL=2", True),
            ("a cold pull, and the docks", both(CALIBRATION, PULL),
             "INDX_PICK_TOOL TOOL=2", False),
            ("a pause", paused, "SCREEN_PICK TOOL=2", False),
            ("a pause, the nozzle lost", both(paused, lost),
             "SCREEN_PICK TOOL=2", True),
            ("a pause, the nozzle lost", both(paused, lost),
             "SCREEN_PARK", False),
            ("a print, the nozzle lost",
             both(job("file", "printing"), lost), "SCREEN_PICK TOOL=2",
             False),
            ("a load, the nozzle lost", both(LOAD, lost),
             "SCREEN_PICK TOOL=2", False),
            # (the hand of who changes the filament may be there: neither
            # of the two, whoever sends it)
            ("a filament change, the nozzle lost",
             both(CHANGE_600, paused, lost), "SCREEN_PICK TOOL=2", False),
            ("a filament change, the nozzle lost",
             both(CHANGE_600, paused, lost), "INDX_PICK_TOOL TOOL=2", False),
            ("a filament change of a host's print, the nozzle lost",
             both(CHANGE_600, job("host", "paused", paused=True), lost),
             "SCREEN_PICK TOOL=2", False),
            ("a filament change that takes its last steps, the nozzle lost",
             both(CHANGE_600, waits("M600", step="resuming"), paused, lost),
             "SCREEN_PICK TOOL=2", True),
            ("a filament change of another print, the nozzle lost",
             both(CHANGE_600, waits("M600", job=2, pause=0), paused, lost),
             "SCREEN_PICK TOOL=2", True),
            ("a load", LOAD, "M574 T215 F4", True),
            ("a load", LOAD, "M574 T215 F4 I", False),
            ("a load", LOAD, "M870", True),
            ("a load", LOAD, "M870 O", False),
            ("a load", LOAD, "CHAMBER_VENT", True),
            ("a load", LOAD, "CHAMBER_VENT STATE=open", True),
            ("a load", LOAD, "CHAMBER_VENT CONTROL=manual", True),
            ("a load", LOAD, 'CHAMBER_VENT PRINT="PLA,PETG"', False),
            ("a load", LOAD, 'chamber_vent control=off print="PLA"', False),
            ("a print, from a console", job("file", "printing"),
             "CHAMBER_VENT", True),
            # What is a print's own: a report, the motor of the extruder,
            # what is put away for another print
            ("a print", job("file", "printing"), "M863", True),
            ("a print", job("file", "printing"), "M863 M P2 L0", False),
            ("a print", job("file", "printing"), "M863 E0", False),
            ("a print", job("file", "printing"), "M863 R", False),
            ("a line of a print", job("file", "printing", from_sd=True),
             "M863 R", True),
            ("a pause", paused, "M863 E1", False),
            ("a print", job("host", "printing"), "M863 E1", False),
            ("a line of a print of a host",
             both(job("host", "printing"), streamed), "M863 E1", True),
            ("a line of a host while a file prints",
             both(job("file", "printing"), streamed), "M863 E1", False),
            ("a print", job("file", "printing"),
             "INDX_TOOL_MAPPING DROP=1", True),
            ("a print", job("file", "printing"),
             "INDX_TOOL_MAPPING KEEP=1", False),
            # (what somebody allows is for the next print, not for this one)
            ("a print", job("file", "printing"),
             "INDX_ALLOW_FILAMENT TOOL=0 MATERIAL=PETG", False),
            ("a pause", paused,
             "INDX_ALLOW_FILAMENT TOOL=0 MATERIAL=PETG", False),
            ("a pause", paused, "M84 E", True),
            ("a pause", paused, "M18 E", True),
            ("a pause", paused, "M84 X E", False),
            ("a pause", paused, "M84 Z", False),
            ("a pause", paused, "M84", False),
            ("a pause", paused,
             "SET_STEPPER_ENABLE STEPPER=stepper_y ENABLE=0", False),
            ("a pause", paused,
             "SET_STEPPER_ENABLE STEPPER=stepper_z1 ENABLE=0", False),
            ("a pause", paused,
             "SET_STEPPER_ENABLE STEPPER=extruder ENABLE=0", True),
            ("a print of a host that has stalled", job("host", "printing"),
             "M84", False),
            ("the idle timeout in a print of a host that has stalled",
             both(job("host", "printing"), timed_out), "M84", True),
            ("the idle timeout in a pause", both(paused, timed_out), "M84",
             True),
            ("a pause", paused, "SDCARD_RESET_FILE", False),
            ("a pause without a print", job(None, "none", paused=True),
             "SDCARD_RESET_FILE", True),
            # The part of a paused print is on the bed.  X and Y are homed
            # above it, where RESUME goes back to the place it noted
            ("a pause", paused, "G28", False),
            ("a pause", paused, "G28 Z", False),
            ("a pause", paused, "G28 Z0", False),
            ("a pause", paused, "G28 X Z", False),
            ("a pause", paused, "G28 W", False),
            ("a pause", paused, "G28 X Y", True),
            ("a pause", paused, "g28 y0", True),
            ("a pause of a host", job("host", "paused", paused=True),
             "G28 X Y", True),
            ("a host's print that its host paused", job("host", "paused"),
             "G28 X", True),
            ("a host's print that its host paused", job("host", "paused"),
             "G28", False),
            ("a file that M25 paused", job("file", "paused"), "G28 X Y",
             False),
            ("a load", LOAD, "G28 X Y", False),
            ("a pause without a print", job(None, "none", paused=True),
             "G28", True),
            ("a pause without a print", job(None, "none", paused=True),
             "BED_MESH_CALIBRATE", True)):
        bench = Bench()
        change(bench)
        bench.macros.macros = {}
        error = bench.send(line)
        check((error is None) == taken and bool(bench.ran) == taken,
              "%s, %s: %s" % (what, line, error))
        # (and what to do: not to resume, which is refused as well)
        check(taken or "a filament change" not in what
              or "run M600 to continue it" in error,
              "%s, %s: said '%s'" % (what, line, error))
    print("ok: the exceptions, each for its own tool")

# What goes down to the bed is refused in the pause of a print from anywhere,
# and with the reason: also as the step of a macro, and by the name that a
# macro has given it.  A home of X and Y is a step of a tool change that
# failed, also in the pause of an M25.  And what goes across the bed by
# itself takes the nozzle out of the waste bin first, where it is let in
def test_part_on_the_bed():
    class Renamed(Bench):
        renamed = {"MESH_BASE": "BED_MESH_CALIBRATE", "G28.7": "G28"}
    steps = TO_THE_BED + ["G28 Z", "G28 X Y Z", "MESH_BASE", "G28.7"]
    for what, change, taken in (
            ("a file is paused", job("file", "paused", paused=True), False),
            ("a file that M25 paused", job("file", "paused"), False),
            ("a host is paused", job("host", "paused", paused=True), False),
            ("a file prints", job("file", "printing"), True),
            ("a host prints", job("host", "printing"), True),
            ("a pause without a print", job(None, "none", paused=True), True),
            ("idle", lambda bench: None, True)):
        for step in steps + ["G28 X Y", "G28.7 X", "T1", "P0"]:
            bench = Renamed()
            change(bench)
            bench.macros.macros = {}
            bench.gcode.register_command("OUTER", lambda gcmd: (
                bench.gcode.run_script_from_command(step)))
            error, name = bench.send("OUTER"), step.split()[0]
            if taken or step not in steps:
                check(error is None and bench.ran == [name], "%s, %s in a"
                      " macro: %s" % (what, step, error))
                # (out of the waste bin first, as a step and by that name too)
                across = bench.renamed.get(name, name) in ACROSS_THE_BED
                check(bench.left == [(0., [])] * across, "%s, %s in a macro:"
                      " out of the waste bin: %s" % (what, step, bench.left))
            else:
                check(error == "%s: %s" % (name, ON_BED) and not bench.ran
                      and not bench.left,
                      "%s, %s in a macro: %s" % (what, step, error))
    bench = Bench()
    job("file", "paused")(bench)
    error = bench.send("G28 X Y")
    check(error is not None and "paused with M25" in error,
          "a home of X and Y after M25: %s" % (error,))
    print("ok: nothing goes down to the bed in the pause of a print")

# A command that a macro has taken the name of has another one, and is
# looked at under that as well: with its rule, and what is let in (#395)
def test_renamed_commands():
    class Renamed(Bench):
        renamed = {"G28.7": "G28", "PROBE_BASE": "PROBE", "M870.1": "M870",
                   "_BASE_LOAD": "LOAD_FILAMENT", "M104.1": "M104"}
    checked = 0
    for what, change, let_in, told in STATES:
        for other, command in Renamed.renamed.items():
            if other == "M870.1":
                line = other + " C"
            else:
                line = other
            errors = []
            for sent in (LINES.get(command, command), line):
                bench = Renamed()
                if change is not None:
                    change(bench)
                bench.macros.macros = {}
                errors.append(bench.send(sent))
                check((errors[-1] is None) == bool(bench.ran),
                      "%s, %s: ran %s" % (what, sent, bench.ran))
            check((errors[0] is None) == (errors[1] is None),
                  "%s: %s said '%s', %s '%s'"
                  % (what, command, errors[0], other, errors[1]))
            checked += 1
    bench = Renamed()
    LOAD(bench)
    check(bench.send("M870.1") is None and bench.ran == ["M870.1"],
          "M870 by another name does not report while a load waits")
    print("ok: a renamed command keeps its rule, %d checks" % (checked,))

######################################################################
# 3. The buttons of the questions that the macros ask
######################################################################

def shown(bench):
    buttons = []
    for line in bench.macros.ran:
        if "action:prompt_begin" in line or "action:prompt_end" in line:
            buttons = []
        m = re.search(r"action:prompt_(?:footer_)?button [^|]*\|([^|\"]+)",
                      line)
        if m is not None:
            buttons.append(m.group(1).strip())
    return buttons

def test_buttons_of_each_question():
    rules = indx_gate.build_rules(8)
    order = Bench().status["gcode_macro CALIBRATE_PRINTER"].order
    questions = [
        ("LOAD_FILAMENT TOOL=2", None),
        ("CHANGE_FILAMENT TOOL=2", None),
        ("CHANGE_ALL TOOLS=1,2", None),
        ("COLD_PULL TOOL=2", None),
        ("SETUP_PRINTER", None),
        ("SELFTEST_PRINTER", None),
        ("CALIBRATE_PRINTER", None),
        ("_CAL_LIST", None),
        ("INDX_RELEASE_NOZZLE", lambda bench: bench.status[
            'indx_head'].update(nozzle_present="present"))]
    questions += [("_CAL_GO STEP=%s" % (step,), None) for step in order]
    count = 0
    for line, change in questions:
        bench = Bench()
        if change is not None:
            change(bench)
        error = bench.send(line)
        buttons = shown(bench)
        check(error is None and buttons, "%s: %s, %s"
              % (line, error, bench.macros.ran))
        bench.macros.macros = {}
        # A load or a cold pull behind it: where the calibration asks for
        # filament, and nowhere else
        if line.startswith("_CAL_GO"):
            asks = line.split("=")[1] in ("sensors", "offsets")
            for command in ("LOAD_FILAMENT TOOL=2", "LOAD_ALL TOOLS=2",
                            "COLD_PULL TOOL=2", "_COLD_PULL_PICK"):
                error = bench.send(command)
                check((error is None) == asks and bool(bench.ran) == asks,
                      "%s behind %s: %s" % (command, line, error))
        for button in buttons:
            count += 1
            error = bench.send(button)
            check(error is None and (bench.ran or button.startswith(
                "RESPOND ")), "%s: its button %s: %s" % (line, button, error))
        # (a print of a host begins: the question is still on a screen)
        job("host", "printing")(bench)
        for button in buttons:
            name = button.split()[0]
            error = bench.send(button)
            check((error is None) == (
                name not in rules or rules[name][0] == indx_gate.FREE),
                  "%s: its button %s in a print: %s" % (line, button, error))
    print("ok: %d buttons of %d questions" % (count, len(questions)))

# What is always let in ends something, answers for itself, or moves
# nothing.  Each such macro, in each state and behind each question that the
# real macros ask, also once a print began behind it: which of them moves the
# head or feeds, and where that is right, is written down here.
MAY_MOVE = {
    # The change of a print that is paused begins (whatever question was
    # left from before the print), or goes back to its place in the bin
    # with the prompt that it shows again
    "M600": lambda what, bench: bench.job[2] == "paused",
    # A second after a cancel, if nothing waits and nothing prints
    "_AFTER_CANCEL_CLEANUP": lambda what, bench: (
        bench.job[2] == "none" and not bench.pause.is_paused
        and not bench.changer.get_questions()),
    # Who has the hand at the tool ends the load, and the tool is docked
    "_LOAD_FILAMENT_ABORT": lambda what, bench: (
        bench.job[2] == "none"
        and what.startswith(("LOAD_FILAMENT ", "LOAD_ALL ")))}
NEEDS = {"_AUTOLOAD_OFFER": "_AUTOLOAD_OFFER TOOL=2",
         "_AUTOLOAD_ASK": "_AUTOLOAD_ASK TOOL=2 OFFER=1",
         "_AUTOLOAD_SCANNED": "_AUTOLOAD_SCANNED TOOL=2 OFFER=1"}

def test_what_is_always_let_in():
    rules = indx_gate.build_rules(8)
    moves = [c for c in rules if rules[c][0] == indx_gate.HEAD]
    moves += ["G0", "G1", "G2", "G3"]
    order = Bench().status["gcode_macro CALIBRATE_PRINTER"].order
    cases = [(what, None, change) for what, change, let_in, told in STATES]
    for question in ["LOAD_FILAMENT TOOL=2", "LOAD_ALL TOOLS=1,2",
                     "CHANGE_FILAMENT TOOL=2", "CHANGE_ALL TOOLS=1,2",
                     "COLD_PULL TOOL=2", "SETUP_PRINTER", "SELFTEST_PRINTER",
                     "CALIBRATE_PRINTER"] + [
                         "_CAL_GO STEP=%s" % (step,) for step in order]:
        cases += [
            (question, question, None),
            (question + ", a host prints", question, job("host", "printing")),
            (question + ", a file prints", question, job("file", "printing")),
            (question + ", a host is paused", question,
             job("host", "paused", paused=True))]
    always = [c for c in sorted(rules) if rules[c][0] == indx_gate.FREE
              and c in Bench().macros.macros]
    check("_CAL_STOP" in always and "M600" in always
          and "_WASTEBIN_LOOK" in always, "always let in: %s" % (always,))
    moved = set()
    for what, question, change in cases:
        bench, before = None, None
        for command in always:
            # (the same printer again, where the last one changed nothing)
            if bench is None or repr(bench.status) != before:
                bench = Bench()
                if question is not None:
                    check(bench.send(question) is None, question)
                if change is not None:
                    change(bench)
                bench.sync()
                before = repr(bench.status)
            may_move = command in MAY_MOVE and MAY_MOVE[command](what, bench)
            bench.send(NEEDS.get(command, command))
            ran = [line for line in bench.macros.ran
                   if line.split()[0].upper() in moves]
            check(not ran or may_move, "%s, %s: ran %s"
                  % (what, command, ran))
            if ran:
                moved.add(command)
    check(moved == set(MAY_MOVE), "moves nothing anywhere: %s"
          % (sorted(set(MAY_MOVE) - moved),))
    print("ok: %d macros that are always let in, in %d places"
          % (len(always), len(cases)))

######################################################################
# 4. What a command runs itself
######################################################################

def test_steps_are_not_checked():
    bench = Bench()
    LOAD(bench)
    ran = []
    def outer(gcmd):
        bench.gcode.run_script_from_command("G28\nT2\nUNLOAD_FILAMENT TOOL=2")
        ran.extend(bench.ran)
    def failing(gcmd):
        bench.gcode.run_script_from_command("G28\nFAILS_HERE")
    def fails(gcmd):
        raise gcmd.error("it failed")
    bench.macros.macros = {}
    bench.gcode.register_command("OUTER", outer)
    bench.gcode.register_command("FAILING", failing)
    bench.gcode.register_command("FAILS_HERE", fails)
    check(bench.send("OUTER") is None
          and ran == ["G28", "T2", "UNLOAD_FILAMENT"], "steps: %s" % (ran,))
    check(bench.send("G28") is not None, "after a macro: G28 was taken")
    check(bench.send("FAILING") == "it failed", "a step that fails")
    check(bench.gcode.script_depth == 0 and bench.send("G28") is not None,
          "after a step that failed: G28 was taken")
    print("ok: the steps of a command are not checked, the next one is")

# The modules that hold g-code (get_mutex) and also run steps of a
# command: what they do of their own accord is not checked, and why.  A
# module that sends what somebody else wrote or pressed has to take
# run_script_in_mutex, which is checked.
OWN_STEPS = {
    'filament_switch_sensor.py': "a runout is part of the print",
    'indx_filament_sensors.py': "a runout is part of the print",
    'indx_heatbreak_fan.py': "a fan that has stopped pauses the print, and"
                             " switches the nozzle off",
    'indx_stuck_filament.py': "a filament that is stuck pauses the print",
    'indx_toolchanger.py': "a nozzle that was lost pauses the print",
    'indx_waste_bin.py': "a waste bin that is full pauses the print",
    'chamber_protection.py': "a chamber that is too hot",
    'virtual_sdcard.py': "the tools that were kept for a delayed print go if"
                         " that can't start",
    'pause_resume.py': "what a screen sent is checked, and the steps are"
                       " those of PAUSE and RESUME (heat_cancel_test.py)",
    'indx_beeper.py': "it only looks whether g-code runs, and keeps its"
                      " switch"}

def test_timers_and_the_knob():
    found = set()
    for name in sorted(os.listdir(EXTRAS)):
        if name.endswith(".py"):
            with open(os.path.join(EXTRAS, name)) as f:
                text = f.read()
            if "get_mutex()" in text and "run_script_from_command(" in text:
                found.add(name)
    check(found == set(OWN_STEPS), "hold g-code and run steps: %s"
          % (sorted(found),))
    for what, state, taken in (("idle", None, True), ("a load", LOAD, False),
                               ("a file prints", job("file", "printing"),
                                False)):
        bench = Bench()
        bench.macros.macros = {}
        if state is not None:
            state(bench)
        timer = delayed_gcode.DelayedGcode.__new__(delayed_gcode.DelayedGcode)
        timer.reactor, timer.gcode = FakeReactor(), bench.gcode
        timer.reactor.NEVER, timer.repeat = 9e99, False
        timer.timer_gcode = type("Template", (), {
            'render': lambda self: "P0"})()
        bench.ran = []
        timer._gcode_timer_event(0.)
        check(bench.ran == (["P0"] if taken else []),
              "%s, a timer with P0: %s" % (what, bench.ran))
        # ... and a button that is pressed with the knob
        screen = ili9488_prompt.PromptManager(bench)
        screen.reactor = type("Reactor", (), {
            'monotonic': lambda self: 0.,
            'register_callback': lambda self, callback: callback(0.)})()
        for line in ("begin A question", "button Go|UNLOAD_FILAMENT TOOL=2",
                     "show"):
            screen._handle_output("// action:prompt_" + line)
        bench.ran = []
        check(screen.key_event('click', 5., False), "no prompt")
        check(bench.ran == (["UNLOAD_FILAMENT"] if taken else []),
              "%s, a button on the screen: %s" % (what, bench.ran))
        check(bench.gcode.script_depth == 0, "the depth after a button")
    print("ok: a timer and a button on the printer's screen are checked")

# A sensor of klippy's own (not one of [indx_filament_sensors]): what it
# does about a runout is a step of the print, and what it does otherwise
# is checked
def test_runout_of_a_plain_sensor():
    template = lambda script: type("Template", (), {
        'render': lambda self: script})()
    paused = job("file", "paused", paused=True)
    for what, state, event, script, ran in (
            ("a file prints", job("file", "printing"), "runout",
             "INDX_SPOOL_JOIN", ["INDX_SPOOL_JOIN"]),
            ("a file prints", job("file", "printing"), "runout", "T1",
             ["T1"]),
            ("a file is paused", paused, "runout", "INDX_SPOOL_JOIN",
             ["INDX_SPOOL_JOIN"]),
            ("a load", LOAD, "runout", "PAUSE", []),
            ("a load", LOAD, "runout", "INDX_SPOOL_JOIN", []),
            ("a load", LOAD, "insert", "LOAD_FILAMENT TOOL=1", []),
            ("idle", lambda bench: None, "insert", "LOAD_FILAMENT TOOL=1",
             ["LOAD_FILAMENT"]),
            ("the filament change of a print", both(CHANGE_600, paused),
             "insert", "P0", [])):
        bench = Bench()
        bench.macros.macros = {}
        state(bench)
        sensor = filament_switch_sensor.RunoutHelper.__new__(
            filament_switch_sensor.RunoutHelper)
        sensor.printer, sensor.gcode = bench, bench.gcode
        sensor.reactor, sensor.event_delay = FakeReactor(), 3.
        sensor.runout_pause = False
        sensor.runout_gcode = sensor.insert_gcode = template(script)
        bench.gcode.register_command("M400", lambda gcmd: None)
        bench.ran = []
        (sensor._runout_event_handler if event == "runout"
         else sensor._insert_event_handler)(0.)
        check(bench.ran == ran, "%s, %s with %s: ran %s"
              % (what, event, script, bench.ran))
        check(bench.gcode.script_depth == 0, "the depth after a runout")
    print("ok: the runout of a plain sensor is a step of the print")

def main():
    logging.disable(logging.CRITICAL)
    test_every_command_has_a_rule()
    test_every_command_in_every_state()
    test_exceptions()
    test_part_on_the_bed()
    test_renamed_commands()
    test_buttons_of_each_question()
    test_what_is_always_let_in()
    test_steps_are_not_checked()
    test_timers_and_the_knob()
    test_runout_of_a_plain_sensor()

if __name__ == '__main__':
    main()
