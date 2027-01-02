#!/usr/bin/env python3
# The buttons of a load, a change and a cold pull (coreone/macros/
# filament.cfg, cold_pull.cfg), of an offer to load (autoload.cfg) and of
# a nozzle that is released (screen.cfg) that are pressed late, and the
# cleanup a second after a cancel (cancel.cfg).  A prompt stays on the
# screen when a print is started in the meantime - also one that a host
# streams, or has paused, which print_stats does not see (#224): no answer
# may home, change the tool, heat or cool then.  And the cleanup after a
# cancel moves nothing when a print or somebody's work at the head has
# come first (#238).
# A button of an earlier load, change, cold pull, offer or release does
# nothing in a later one (#279, #298).  While somebody may have a hand at
# the tools no other command picks or heats one (#326), a cold pull is not
# replaced by another one (#327), and an offer to load is looked at again
# when it is answered (#336).  A material that no tool can be loaded with
# (#357) and a TEMP that the nozzle can not have (#358) are refused before
# anything is picked, unloaded, noted or queued.  And a spool that is held to
# an NFC reader answers the offer that is up, and nothing else.
# A load that meets filament in the nozzle heats before it feeds (#561), an
# offer that was not answered comes back once the printer is free - behind
# the prompt of something else, not after a move alone - (#562), and what
# moves with only X and Y homed does so with the bed mesh of a print loaded
# (#549).
#
# The macros are the real ones, run by the stand-in for klippy of
# calibration_buttons_test.py; whether a hand may be at the tools is what
# klippy/extras/indx_toolchanger.py says of them.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import importlib, os, re, sys, tempfile
import macros_test
import calibration_buttons_test as runner
import filament_spool_test
import filament_stock_test
import selftest_macros_test

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "..", "..", "klippy"))
IndxToolchanger = importlib.import_module(
    "extras.indx_toolchanger").IndxToolchanger
ili9488_prompt = importlib.import_module("extras.ili9488_prompt")

CONFIGS = tuple(os.path.join(macros_test.MACRO_DIR, name) for name in (
    "filament.cfg", "cold_pull.cfg", "cancel.cfg", "calibration.cfg",
    "autoload.cfg", "screen.cfg", "tool_change.cfg", "idle_timeout.cfg"))
# What only talks to the screen and the console, or keeps an answer
TALK = ("RESPOND", "M117", "SET_GCODE_VARIABLE")
CLEANUP = "DELAYED _VENT_AFTER_CANCEL"

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# A place of X, Y, Z and E, as gcode_move has it
class Vec(list):
    x = property(lambda self: self[0])
    y = property(lambda self: self[1])
    z = property(lambda self: self[2])
    e = property(lambda self: self[3])

# The status of the tool changer, with the real look at what waits for a
# hand at the tools
class Changer(runner.Status):
    def __init__(self, printer, status):
        runner.Status.__init__(self, status)
        class Macro:
            def __init__(self, status):
                self.get_status = lambda eventtime: status
        class Objects:
            def lookup_object(self, name, default=None):
                if name not in printer.status:
                    return default
                return Macro(printer.status[name])
        class Reactor:
            def monotonic(self):
                return 0.
        self.__dict__['real'] = real = object.__new__(IndxToolchanger)
        real.printer, real.reactor = Objects(), Reactor()
        real.current_job = lambda fresh=True: (
            self.get('job'), self.get('job_source'),
            self.get('job_state', "none"))
        real._klippy_paused = lambda eventtime: (
            printer.status['pause_resume']['is_paused'])
    @property
    def hands_on(self):
        self.real.calibrating = self['calibrating']
        return self.real.get_unfinished()

# tool: the one in the head.  vent: whether the printer has one, which
# opened by itself and is open.  configs: the files whose macros there are,
# if not CONFIGS
def make(tool=0, vent=True, configs=None, **state):
    def pick(printer):
        m = re.search(r"TOOL=(\d+)", printer.ran[-1])
        printer.status['indx_toolchanger']['tool'] = int(m.group(1))
    def clean(printer):
        cleaner = printer.status['indx_nozzle_cleaner']
        if printer.ran[-1] == "G12 S90":
            cleaner['in_cleaner'] = True
        elif printer.ran[-1] == "G12 S91":
            cleaner['in_cleaner'] = False
        elif printer.ran[-1] == "G12 S20":
            # (the purge of the cleaner ends with the 8 mm that the printer
            # pulls back by itself)
            tool = printer.status['indx_toolchanger'].tool
            retract = printer.status['indx_auto_retract']
            retract.retracted[tool], retract.auto[tool] = 8., True
    # (how far the filament of a tool is back, as [indx_auto_retract] has
    # it)
    def retracted(printer):
        m = re.match(r"SET_INDX_RETRACTED TOOL=(\d+) (UNKNOWN=1|DISTANCE=\S+)",
                     printer.ran[-1])
        retract = printer.status['indx_auto_retract']
        retract.retracted[int(m.group(1))] = (
            None if m.group(2) == "UNKNOWN=1"
            else float(m.group(2).split("=")[1]))
    # (what klippy/extras/filaments.py says; a check is nothing that was
    # done)
    def material(printer):
        gcmd = filament_spool_test.Gcmd(printer.ran.pop())
        try:
            printer.materials.cmd__FILAMENT_MATERIAL_CHECK(gcmd)
        except filament_spool_test.CommandError as e:
            raise runner.Refused(str(e))
    printer = runner.Printer(configs=configs or CONFIGS, on={
        'INDX_PICK_TOOL': pick, 'G12': clean,
        'SET_INDX_RETRACTED': retracted,
        '_FILAMENT_MATERIAL_CHECK': material}, **state)
    printer.materials = object.__new__(filament_spool_test.fm.Filaments)
    printer.materials.overrides, printer.materials.old_names = {}, {}
    st = printer.status
    st['indx_toolchanger'] = Changer(printer, st['indx_toolchanger'])
    st['indx_toolchanger'].update(
        tool=tool, state="ready", notice="", host_print=False, job=0,
        host_prints=0, last_change=runner.Status(id=None, completed=True))
    st['idle_timeout'] = runner.Status(state="Ready")
    st['print_stats'].update(job_count=0)
    st['pause_resume'].update(pause_count=0)
    st['filaments'] = runner.Status(
        available=["PLA", "PETG"], known=True, load_temp=230, nozzle=215,
        loaded=["PLA"] * 8)
    st['configfile'].settings['extruder'] = {'min_extrude_temp': 170,
                                             'max_temp': 290}
    st['extruder'] = runner.Status(temperature=25., target=0.)
    st['indx_auto_retract'] = runner.Status(retracted=[None] * 8,
                                            auto=[False] * 8)
    st['toolhead'] = runner.Status(homed_axes="xyz",
                                   axis_maximum=runner.Status(z=220.))
    st['gcode_move'] = runner.Status(
        position=Vec([125., 105., 20., 0.]),
        gcode_position=Vec([125., 105., 20., 0.]),
        homing_origin=Vec([0., 0., 0., 0.]))
    st['indx_model'].update(end_park=[242., 205.])
    if vent:
        st['indx_chamber_vent'] = runner.Status(control="automatic",
                                                state="open")
    return printer

# The print of a host begins, or pauses
def host(printer, state):
    changer = printer.status['indx_toolchanger']
    changer.update(print_active=True, host_print=True,
                   host_prints=changer['host_prints'] + 1,
                   job=changer['job'] + 1)
    printer.status['pause_resume']['is_paused'] = state == "paused"
    if state == "paused":
        printer.status['pause_resume']['pause_count'] += 1
    printer.ran = []

def effects(printer):
    return [line for line in printer.ran if not line.startswith(TALK)]

def refused(printer, command, what):
    printer.ran = []
    try:
        printer.run(command)
    except runner.Refused as e:
        check("print" in str(e) and not effects(printer),
              "%s: %s, %s" % (what, e, printer.ran))
        return
    check(False, "%s was taken: %s" % (what, printer.ran))

def load(printer):
    printer.run("LOAD_FILAMENT TOOL=1")
    check(printer.status["gcode_macro LOAD_FILAMENT"].waiting,
          "LOAD_FILAMENT: %s" % (printer.ran,))

# A load: not begun in the print of a host, and its answers not taken
# then - they are, once that print is over
def test_load():
    for state in ("printing", "paused"):
        what = "a host's print is %s" % (state,)
        printer = make()
        host(printer, state)
        refused(printer, "LOAD_FILAMENT TOOL=1", "LOAD_FILAMENT, " + what)
        check(printer.status['indx_toolchanger'].tool == 0,
              "%s: the tool changed" % (what,))
        runner.idle(printer)
        load(printer)
        check("INDX_PICK_TOOL TOOL=1 S=1" in printer.ran
              and "G12 S90" in printer.ran, "LOAD_FILAMENT after it: %s"
              % (printer.ran,))
        # (asked before the host began)
        host(printer, state)
        refused(printer, "_LOAD_FILAMENT_RUN", "Continue, " + what)
        runner.idle(printer)
        printer.run("_LOAD_FILAMENT_RUN")
        check("G12 S20" in printer.ran
              and printer.status["gcode_macro LOAD_FILAMENT"].check,
              "Continue after it: %s" % (printer.ran,))
        for button in ("_LOAD_FILAMENT_AGAIN", "_LOAD_FILAMENT_DONE"):
            host(printer, state)
            refused(printer, button, "%s, %s" % (button, what))
        runner.idle(printer)
        printer.run("_LOAD_FILAMENT_DONE")
        check("G12 S91" in printer.ran and "M104 S0" in printer.ran,
              "Yes after it: %s" % (printer.ran,))

# An abort in the print of a host leaves its heaters alone
def test_load_abort():
    for state in ("printing", "paused"):
        printer = make()
        load(printer)
        host(printer, state)
        printer.run("_LOAD_FILAMENT_ABORT")
        lf = printer.status["gcode_macro LOAD_FILAMENT"]
        check(not effects(printer) and not (lf.waiting or lf.active)
              and "heaters were left alone" in " ".join(printer.ran),
              "Abort, a host's print is %s: %s" % (state, printer.ran))
        printer = make()
        load(printer)
        printer.ran = []
        printer.run("_LOAD_FILAMENT_ABORT")
        check("SET_INDX_TOOL_TEMPERATURE TOOL=1 TARGET=0" in printer.ran,
              "Abort without a print: %s" % (printer.ran,))

# An abort takes the nozzle out of the waste bin and into its dock, as a
# load that is done does: what is sent, in this order, and what is said.
# (Dockside goes by "Load aborted. Tool <n>".)
def test_load_abort_parks():
    def abort(printer, tool=1, fed=False):
        printer.ran = []
        printer.run("_LOAD_FILAMENT_ABORT")
        lf = printer.status["gcode_macro LOAD_FILAMENT"]
        said = [line for line in printer.ran if "Load aborted" in line]
        check(not (lf.waiting or lf.check or lf.active) and len(said) == 1
              and '"Load aborted. Tool %d ' % (tool,) in said[0]
              and ("CLEAR_FILAMENT TOOL=%d" % (tool,) in said[0]) == fed
              and ("No filament was fed" in said[0]) != fed,
              "Abort: %s" % (printer.ran,))
        return said[0]
    def order(printer, *commands):
        ran = [line for line in printer.ran if line in commands]
        check(ran == list(commands), "Abort: %s, expected %s"
              % (printer.ran, commands))
    MOVES = ("G12 S1", "G12 S91", "G1 Y2 F6000", "P0 S1 L0 D0", "G28 X Y")
    def no_moves(printer, what):
        check(not [line for line in printer.ran if line in MOVES],
              "%s, and it moved: %s" % (what, printer.ran))
    off = "SET_INDX_TOOL_TEMPERATURE TOOL=1 TARGET=0"
    # At the question for the filament: the nozzle is cold
    printer = make()
    load(printer)
    check("is going back to its dock" in abort(printer), "what it said")
    order(printer, off, "G12 S91", "G1 Y2 F6000", "P0 S1 L0 D0")
    check("G12 S1" not in printer.ran, "a cold nozzle was wiped")
    # At the question whether it came out: hot, and wiped on its way
    printer = make()
    load(printer)
    printer.run("_LOAD_FILAMENT_RUN")
    check(printer.status["gcode_macro LOAD_FILAMENT"].check, "no question")
    printer.status['extruder'].update(temperature=215., target=230.)
    abort(printer, fed=True)
    order(printer, off, "G12 S1", "G12 S91", "G1 Y2 F6000", "P0 S1 L0 D0")
    # DOCK=0: out of the bin, and the tool stays in the head
    printer = make()
    printer.run("LOAD_FILAMENT TOOL=1 DOCK=0")
    check("stays in the head" in abort(printer), "DOCK=0")
    order(printer, off, "G12 S91")
    check("P0 S1 L0 D0" not in printer.ran, "DOCK=0 was docked")
    # The idle timeout turned X and Y off: nobody knows where the head is
    printer = make()
    load(printer)
    printer.status['toolhead']['homed_axes'] = ""
    check("G28 X Y, then P0" in abort(printer), "X and Y are not homed")
    no_moves(printer, "X and Y are not homed")
    # A step ended with an error, and the nozzle is not in the bin
    printer = make()
    load(printer)
    printer.status["gcode_macro LOAD_FILAMENT"]['waiting'] = False
    printer.status['indx_nozzle_cleaner']['in_cleaner'] = False
    check("isn't in the waste bin" in abort(printer), "not in the bin")
    no_moves(printer, "the nozzle is not in the bin")
    # Another tool is in the head by now, or none
    for tool in (3, None):
        printer = make()
        load(printer)
        printer.status['indx_toolchanger']['tool'] = tool
        check("no longer in the head" in abort(printer), "tool %s" % tool)
        no_moves(printer, "tool %s is in the head" % (tool,))
    # A row of loads ends with it
    printer = make()
    printer.run("LOAD_ALL TOOLS=1,2")
    abort(printer)
    check(not printer.status["gcode_macro _FILAMENT_QUEUE"].loads
          and "INDX_PICK_TOOL TOOL=2 S=1" not in printer.ran,
          "the row went on: %s" % (printer.ran,))
    order(printer, off, "G12 S91", "G1 Y2 F6000", "P0 S1 L0 D0")

# A tool gets its material when its filament is fed, and not before: a load
# that is aborted at the first prompt leaves the tool as it was, whatever
# it had, and filament that is pushed into an empty one is offered again
# (2026-12-25: the tool was taken for loaded, and nothing was offered)
def test_load_notes_when_it_feeds():
    spool = {'vendor': "Maker", 'name': "Blue", 'color': "#0102ff"}
    def record(printer):
        fil = printer.materials
        return fil.loaded[1], fil.spool[1], fil.swapped[1]
    with tempfile.TemporaryDirectory() as folder:
        for had, named, swapped in (("---", None, False),
                                    ("---", None, True),
                                    ("PETG", spool, False)):
            def start():
                printer = material_printer(folder, {1: had})
                printer.materials._set(1, had, swapped=swapped)
                printer.materials._set_spool(1, named)
                before = record(printer)
                check(before == (had, named, swapped), "%s" % (before,))
                now = press(printer, "LOAD_FILAMENT TOOL=1 FILAMENT=PLA")
                check(record(printer) == before, "a load that waits, of a tool"
                      " with %s: %s" % (had, record(printer)))
                return printer, before, now
            # Abort at the first prompt
            printer, before, now = start()
            press(printer, now["Abort"])
            check(record(printer) == before
                  and "No filament was fed" in " ".join(printer.ran),
                  "Abort, a tool with %s: %s, %s" % (had, record(printer),
                                                     printer.ran))
            # Continue that feeds nothing: X and Y are not homed any more
            printer, before, now = start()
            printer.status['toolhead']['homed_axes'] = ""
            try:
                press(printer, now["Continue"])
            except runner.Refused as e:
                check("no longer homed" in str(e), str(e))
            else:
                check(False, "Continue, not homed: %s" % (printer.ran,))
            press(printer, now["Abort"])
            check(record(printer) == before
                  and "No filament was fed" in " ".join(printer.ran),
                  "Abort after it: %s, %s" % (record(printer), printer.ran))
            # Continue, and Abort at the question whether it came out: a
            # tool that had no filament has none, whatever the load noted
            # (2026-12-25: a print took it for loaded, and printed air)
            printer, before, now = start()
            now = press(printer, now["Continue"])
            want = ("PLA", None, False)
            check(record(printer) == want and printer.ran.index(
                      "SET_FILAMENT TYPE=PLA TOOL=1")
                  < printer.ran.index("M109 S215.0"),
                  "Continue: %s, %s" % (record(printer), printer.ran))
            check(sorted(now) == ["Abort", "Feed again", "Yes"]
                  and "LOAD=" in now["Abort"], "the question: %s" % (now,))
            press(printer, now["Abort"])
            if had == "---":
                want = (had, None, False)
                # (told once it is so: a screen goes by the message)
                said = [i for i, line in enumerate(printer.ran) if
                        '"Load aborted. Tool 1 ' in line
                        and "recorded as empty" in line]
                # (how far it is back stays known: #561)
                ok = (len(said) == 1 and "CLEAR_FILAMENT TOOL=1"
                      in printer.ran[:said[0]]
                      and "SET_INDX_RETRACTED TOOL=1 UNKNOWN=1"
                      not in printer.ran)
            else:
                ok = ("run CLEAR_FILAMENT TOOL=1" in " ".join(printer.ran)
                      and "CLEAR_FILAMENT TOOL=1" not in printer.ran)
            check(record(printer) == want and ok,
                  "Abort of what was fed: %s, %s" % (record(printer),
                                                     printer.ran))

# The Abort of that question, on every way to it: a tool that was empty when
# the load began is empty again, and one that was not has what was loaded
def test_load_abort_at_the_question():
    lf = "gcode_macro LOAD_FILAMENT"
    def fail(printer, button):
        printer.status['indx_nozzle_cleaner']['in_cleaner'] = False
        try:
            press(printer, button)
        except runner.Refused as e:
            check("no longer in the waste bin" in str(e), str(e))
        else:
            check(False, "not in the bin: %s" % (printer.ran,))
    # Fed once more
    def again(printer, now):
        return press(printer, press(printer, now["Continue"])["Feed again"])
    # The feed ended with an error, and there is no question
    def failed(printer, now):
        fail(printer, press(printer, now["Continue"])["Feed again"])
        return {"Abort": "_LOAD_FILAMENT_ABORT"}
    # ... and the load is started once more
    def restart(printer, now):
        failed(printer, now)
        now = press(printer, "LOAD_FILAMENT TOOL=1 FILAMENT=PLA")
        return press(printer, now["Continue"])
    ways = (lambda printer, now: press(printer, now["Continue"]), again,
            failed, restart)
    with tempfile.TemporaryDirectory() as folder:
        for command, had, left in (
                ("LOAD_FILAMENT TOOL=1 FILAMENT=PLA", "---", "---"),
                ("LOAD_FILAMENT TOOL=1 FILAMENT=PLA", "PETG", "PLA"),
                ("LOAD_ALL TOOLS=1,2 FILAMENT=PLA", "---", "---"),
                ("CHANGE_FILAMENT TOOL=1 FILAMENT=PLA", "PETG", "---")):
            for i, way in enumerate(ways):
                what = "%s of a tool with %s, way %d" % (command, had, i)
                printer = material_printer(folder, {1: had, 2: "---"})
                now = press(printer, command)
                if "CHANGE" in command:
                    now = press(printer, now["Continue"])
                now = way(printer, now)
                check(printer.materials.loaded[1] == "PLA", "%s: %s"
                      % (what, printer.materials.loaded))
                press(printer, now["Abort"])
                check(printer.materials.loaded[1:3] == [left, "---"]
                      and not printer.status[lf].active,
                      "%s: %s, %s" % (what, printer.materials.loaded,
                                      printer.ran))
        # The next load is another one, of a tool that has filament: what
        # was noted for the first one is not for it
        printer = material_printer(folder, {1: "---", 2: "PETG"})
        failed(printer, press(printer, "LOAD_FILAMENT TOOL=1 FILAMENT=PLA"))
        now = press(printer, "LOAD_FILAMENT TOOL=2 FILAMENT=PLA")
        press(printer, press(printer, now["Continue"])["Abort"])
        check(printer.materials.loaded[2] == "PLA", "the load of another"
              " tool: %s" % (printer.materials.loaded,))
        # A load that was done leaves nothing behind for the next one either
        printer = material_printer(folder, {1: "---"})
        for button in ("Yes", "Abort"):
            now = press(printer, "LOAD_FILAMENT TOOL=1 FILAMENT=PLA")
            press(printer, press(printer, now["Continue"])[button])
        check(printer.materials.loaded[1] == "PLA", "loaded, and once more:"
              " %s" % (printer.materials.loaded,))
        # In the print of a host, that may use the tool: nothing is changed,
        # and the message says what to do
        printer = material_printer(folder, {1: "---"})
        now = press(printer, "LOAD_FILAMENT TOOL=1 FILAMENT=PLA")
        now = press(printer, now["Continue"])
        host(printer, "printing")
        press(printer, now["Abort"])
        check(printer.materials.loaded[1] == "PLA" and not effects(printer)
              and "run CLEAR_FILAMENT TOOL=1" in " ".join(printer.ran),
              "Abort in a print: %s" % (printer.ran,))

# A printer whose tool 1 has `has`, and that follows its heater and its
# motors: each push of the motor alone that is made with the nozzle off is
# in printer.cold.  With filament sensors that see what `sees` says.
def feed_printer(folder, has="---", sees=None):
    printer = material_printer(folder, {1: has})
    st = printer.status
    st['configfile'].settings['idle_timeout'] = runner.Status(timeout=600.)
    st['indx_toolchanger'].update(change_due=None, host_paused=False)
    st['toolhead']['extruder'] = "extruder"
    if sees is not None:
        st['indx_filament_sensors'] = runner.Status(
            state="ok", filament_detected=list(sees), enabled=[True] * 8,
            sensors=["filament" if there else "no_filament"
                     for there in sees])
    printer.cold = []
    def home(p):
        st['toolhead']['homed_axes'] = "xy"
    def motors_off(p):
        st['toolhead']['homed_axes'] = ""
        # (klippy: in the cleaner only with X and Y homed)
        st['indx_nozzle_cleaner']['in_cleaner'] = False
    def heat(p):
        m = re.search(r" S([\d.]+)", p.ran[-1])
        target = float(m.group(1)) if m else 0.
        st['extruder'].update(target=target, temperature=target or 25.)
    def off(p):
        st['extruder'].update(target=0., temperature=25.)
    def push(p):
        m = re.search(r"STEPPER=extruder DISTANCE=([-\d.]+)", p.ran[-1])
        if m and float(m.group(1)) > 0 and not st['extruder'].target:
            p.cold.append(p.ran[-1])
    printer.on.update({'G28': home, 'M84': motors_off, 'M109': heat,
                       'M104': heat, 'TURN_OFF_HEATERS': off,
                       'SET_INDX_TOOL_TEMPERATURE': off, 'FORCE_MOVE': push})
    return printer

# What a load has sent to the extruder and the heater
def feed_of(printer):
    return [line for line in printer.ran if line.startswith(
        ("FORCE_MOVE", "M109", "G1 E", "G750 E", "G12 S20"))]

# The feed of a load, at 215 C: into an empty nozzle - the first push cold,
# with the motor alone - and into one that has filament already, which is
# what "Feed again" sends
FEED_EMPTY = ["FORCE_MOVE STEPPER=extruder DISTANCE=15 VELOCITY=10 ACCEL=100",
              "M109 S215.0", "G1 E25 F900", "G12 S20"]
FEED_AGAIN = ["M109 S215.0", "G750 E40.0 F4 L", "G12 S20"]

# A load that meets filament that is in the nozzle already does not push it
# with a cold nozzle (#561).  The ways there: the load that the printer says
# to start again after the idle timeout at "Did filament come out?", a load
# of a tool that has filament, and a load after one that had fed and was
# aborted, which leaves the tool recorded as empty.
def test_load_meets_filament():
    lf = "gcode_macro LOAD_FILAMENT"
    load = "LOAD_FILAMENT TOOL=1 FILAMENT=PLA"
    def go(printer, command=load):
        now = press(printer, command)
        printer.cold = []
        return press(printer, now["Continue"])
    def fed(printer, want, what):
        check(feed_of(printer) == want
              and printer.cold == (want[:1] if want == FEED_EMPTY else []),
              "%s sent %s, with the nozzle off: %s"
              % (what, feed_of(printer), printer.cold))
    with tempfile.TemporaryDirectory() as folder:
        # An empty tool, and Feed again
        printer = feed_printer(folder)
        asked = go(printer)
        fed(printer, FEED_EMPTY, "the load of an empty tool")
        printer.cold = []
        press(printer, asked["Feed again"])
        fed(printer, FEED_AGAIN, "Feed again")
        # The question waits until the idle timeout: Feed again says to
        # start the load again, and that load heats first
        printer = feed_printer(folder)
        asked = go(printer)
        press(printer, printer.env.from_string(
            printer.macros["[IDLE_TIMEOUT]"]).render(printer=printer.status))
        check("M84" in printer.ran and printer.status['extruder'].target == 0
              and printer.status['toolhead'].homed_axes == "",
              "the idle timeout: %s" % (printer.ran,))
        try:
            press(printer, asked["Feed again"])
            check(False, "Feed again after the idle timeout: %s"
                  % (printer.ran,))
        except runner.Refused as e:
            check("Start LOAD_FILAMENT again" in str(e), str(e))
        check(printer.status[lf].active and printer.status[lf].fed
              and printer.materials.loaded[1] == "PLA",
              "the load after that: %s" % (dict(printer.status[lf]),))
        go(printer)
        fed(printer, FEED_AGAIN, "the load that was started again after the"
            " idle timeout, with its filament in the nozzle, 8 mm back,")
        # A tool that has filament in [filaments], whether the printer
        # knows how far it is back or not; alone and in a row
        for back in (8., None):
            for command in (load, "LOAD_ALL TOOLS=1 FILAMENT=PLA"):
                printer = feed_printer(folder, has="PETG")
                printer.status['indx_auto_retract'].retracted[1] = back
                go(printer, command)
                fed(printer, FEED_AGAIN, "%s of a tool that has PETG (%s mm"
                    " back)" % (command, back))
        # A load of an empty tool that fed, and its Abort: the tool is
        # recorded as empty, and its filament is in the nozzle
        printer = feed_printer(folder)
        press(printer, go(printer)["Abort"])
        check(printer.materials.loaded[1] == "---" and printer.status[
                  'indx_auto_retract'].retracted[1] == 8.,
              "after the Abort of a load that fed: %s, %s back"
              % (printer.materials.loaded[1],
                 printer.status['indx_auto_retract'].retracted[1]))
        go(printer)
        fed(printer, FEED_AGAIN, "the load after one that fed and was"
            " aborted")
        # ... also after a load in between that is aborted before it feeds
        printer = feed_printer(folder)
        press(printer, go(printer)["Abort"])
        press(printer, press(printer, load)["Abort"])
        go(printer)
        fed(printer, FEED_AGAIN, "the load after one that fed and was"
            " aborted, and one that was aborted before it fed")
        # ... and once it is unloaded it is an empty tool again
        printer = feed_printer(folder)
        press(printer, go(printer)["Abort"])
        press(printer, "UNLOAD_FILAMENT TOOL=1")
        go(printer)
        fed(printer, FEED_EMPTY, "the load of a tool that was unloaded")
        # CHANGE_ALL unloads a tool that has nothing noted if its sensor
        # sees filament, as CHANGE_FILAMENT does: its load would meet it
        for sees, state, unloaded in (
                ([False, True] + [False] * 6, "ok", [1, 2]),
                ([False] * 8, "ok", [2]),
                ([False, True] + [False] * 6, "disconnected", [2])):
            for command in ("CHANGE_ALL TOOLS=1,2",
                            "CHANGE_FILAMENT TOOL=1"):
                printer = feed_printer(folder, sees=sees)
                printer.status['indx_filament_sensors']['state'] = state
                press(printer, command)
                ran = [int(line[-1]) for line in printer.ran
                       if line.startswith("M117 Unloading T")]
                want = [t for t in unloaded if t == 1 or "ALL" in command]
                check(ran == want, "%s, tool 1 has nothing noted, its sensor"
                      " sees filament: %s (%s): it unloaded %s"
                      % (command, sees[1], state, ran))

# ... and so is a load that was typed while autoload asked about that tool:
# the offer is over with it, and the next filament is offered
def test_autoload_after_an_abort():
    al = "gcode_macro AUTOLOAD"
    for typed in (False, True):
        printer = autoload_printer()
        insert(printer)
        offer = watch(printer)
        now = press(printer, "LOAD_FILAMENT TOOL=1" if typed
                    else offer["PLA"])
        check(printer.status[al].asking == -1, "the offer, typed %s: %s"
              % (typed, printer.ran))
        press(printer, now["Abort"])
        for i in range(2):
            check(not watch(printer), "offered at once: %s" % (printer.ran,))
        insert(printer, False)
        watch(printer)
        insert(printer)
        check(sorted(watch(printer)) == ["Not now", "PETG", "PLA"],
              "no offer after an abort, typed %s: %s" % (typed, printer.ran))
    # (the offer for another tool stays)
    printer = autoload_printer()
    insert(printer)
    watch(printer)
    press(printer, "LOAD_FILAMENT TOOL=2")
    check(printer.status[al].asking == 1, "the offer for another tool")

# Which filament it is, asked after the material when there is an inventory
# (printer.filament_stock): the vendor, the color, and the load notes them
def stock_printer(folder, spools, reader=False, empty=(1,)):
    printer = material_printer(folder, {tool: "---" for tool in empty})
    printer.status['indx_filament_sensors'] = runner.Status(
        state="ok", filament_detected=[False] * 8, enabled=[True] * 8,
        sensors=["filament"] * 8)
    printer.stock = filament_stock_test.stock(spools)
    printer.stock.config.filaments = printer.materials
    printer.stock.ask("reader", {'ready': reader})
    printer.status['filament_stock'] = runner.Status(
        printer.stock.get_status(0.))
    watch(printer)
    insert(printer)
    return printer, watch(printer)

# A spool is held to the NFC reader, and the next look: the buttons of its
# prompt, if there is one
def scan(printer, **params):
    printer.status['filament_stock']['scan'] = filament_stock_test.scanned(
        printer.stock, **params)
    return watch(printer)

def test_offer_asks_which():
    al, load = "gcode_macro AUTOLOAD", "gcode_macro LOAD_FILAMENT"
    spool = filament_stock_test.spool
    spools = [spool("s1", "Examplevendor PLA Ocean Blue"),
              spool("s2", "Examplevendor PLA Ocean Blue", left_g=90),
              spool("s3", "Examplevendor PLA Red", color=None),
              spool("s4", "Othervendor PLA Black", "Othervendor"),
              spool("s5", "Othervendor PETG Black", "Othervendor", "PETG"),
              spool("s6", "Nothing said", "", "ASA")]
    foot = ["Back", "Not listed", "Not now"]
    def slot(printer):
        got = printer.materials.get_status(0.)['slots'][1]
        return tuple([got[k] for k in ("material", "vendor", "name",
                                       "color", "spool_id")])
    none = ("---", None, None, None, None)
    def asked(printer, command, labels, text):
        ran = press(printer, command)
        check(sorted(ran) == sorted(labels + foot)
              and text in " ".join(printer.ran) and not effects(printer)
              and printer.status[al].asking == 1 and slot(printer) == none,
              "%s: %s, %s" % (command, ran, printer.ran))
        return ran
    def loads(printer, command, want):
        now = press(printer, command)
        check("INDX_PICK_TOOL TOOL=1 S=1" in printer.ran
              and printer.status[load].waiting
              and printer.status[al].asking == -1 and slot(printer) == none,
              "%s: %s" % (command, printer.ran))
        press(printer, now["Continue"])
        check(slot(printer) == want, "%s: the tool has %s, not %s"
              % (command, slot(printer), want))
    with tempfile.TemporaryDirectory() as folder:
        # The vendor, then the color; two spools of one color by weight
        printer, offer = stock_printer(folder, spools)
        first = asked(printer, offer["PLA"], ["Examplevendor", "Othervendor"],
                      "What brand is the PLA?")
        second = asked(printer, first["Examplevendor"],
                       ["Ocean Blue 90 g", "Ocean Blue 740 g", "Red"],
                       "Which Examplevendor PLA is it?")
        # (Back is one question back, and from the first one to the offer)
        first = asked(printer, second["Back"],
                      ["Examplevendor", "Othervendor"], "What brand is")
        offer = press(printer, first["Back"])
        check("PLA" in offer and "PETG" in offer and "Not now" in offer
              and printer.status[al].asking == 1, "Back to the materials: %s"
              % (printer.ran,))
        untouched(printer, first["Not listed"], "a button of before Back",
                  "has expired")
        first = press(printer, offer["PLA"])
        second = press(printer, first["Examplevendor"])
        loads(printer, second["Ocean Blue 90 g"],
              ("PLA", "Examplevendor", "Examplevendor PLA Ocean Blue",
               "#1f5fa8", "s2"))
        untouched(printer, second["Red"], "the question of before the load",
                  "has expired")
        # One vendor: only the color.  A vendor that is not known
        printer, offer = stock_printer(folder, spools)
        now = asked(printer, offer["PETG"], ["Black"],
                    "Which Othervendor PETG is it?")
        check("PLA" in press(printer, now["Back"]), "Back, one vendor")
        printer, offer = stock_printer(folder, spools)
        now = asked(printer, offer["ASA"], ["Nothing said"],
                    "Which ASA is it?")
        loads(printer, now["Nothing said"],
              ("ASA", None, "Nothing said", "#1f5fa8", "s6"))
        # (one without a vendor beside others, and one in another alphabet)
        example = "\u041f\u0440\u0438\u043c\u0435\u0440"
        for label, vendor in (("No brand", ""), (example, example)):
            printer, offer = stock_printer(folder, spools + [
                spool("s7", "Plain", ""), spool("s8", "Green", example)])
            now = press(printer, offer["PLA"])
            now = press(printer, now[label])
            loads(printer, now["Plain" if not vendor else "Green"],
                  ("PLA", vendor or None, "Green" if vendor else "Plain",
                   "#1f5fa8", "s8" if vendor else "s7"))
        # Not listed, at either question
        for steps in (["PLA"], ["PLA", "Examplevendor"]):
            printer, now = stock_printer(folder, spools)
            for step in steps:
                now = press(printer, now[step])
            loads(printer, now["Not listed"], ("PLA", None, None, None, None))
        # Not now ends it; so does filament that is pulled out again
        for pulled in (False, True):
            printer, offer = stock_printer(folder, spools)
            now = press(printer, offer["PLA"])
            if pulled:
                insert(printer, False)
                watch(printer)
            else:
                press(printer, now["Not now"])
            check(printer.status[al].asking == -1
                  and "prompt_end" in " ".join(printer.ran),
                  "the end of the question: %s" % (printer.ran,))
            untouched(printer, now["Othervendor"], "after its end", "has"
                                                                    " expired")
        # Nothing of that material, no list, and the command that Dockside
        # sends (it has asked itself): the load at once
        for what, list_, command in (
                ("no TPU", spools, "TPU"), ("an empty list", [], "PLA"),
                ("Dockside", spools,
                 "_AUTOLOAD_LOAD TOOL=1 OFFER=1 FILAMENT=PLA"),
                ("no list", None, "PLA")):
            printer, offer = stock_printer(folder, list_ or [])
            if list_ is None:
                del printer.status['filament_stock']
            loads(printer, offer.get(command, command),
                  ("TPU" if command == "TPU" else "PLA",
                   None, None, None, None))
        # A spool that another tool has is not offered, nor taken from a
        # button of before; without another one the load begins at once
        printer, offer = stock_printer(folder, spools)
        first = press(printer, offer["PLA"])
        second = press(printer, first["Othervendor"])
        printer.materials._set_spool(3, {'spool_id': "s4"})
        printer.on['SET_FILAMENT']()
        untouched(printer, second["Black"], "a spool of T3", "another tool")
        now = press(printer, second["Back"])
        check(sorted(now) == sorted(["Ocean Blue 90 g", "Ocean Blue 740 g",
                                     "Red"] + foot),
              "without the spool of T3: %s" % (now,))
        printer.materials._set_spool(3, {'spool_id': "s5"})
        printer.on['SET_FILAMENT']()
        press(printer, now["Back"])
        loads(printer, buttons(printer)["PETG"],
              ("PETG", None, None, None, None))
        # The list changes while a question waits: what is noted is what
        # was chosen, and what is gone is not taken
        printer, offer = stock_printer(folder, spools)
        first = press(printer, offer["PLA"])
        second = press(printer, first["Othervendor"])
        printer.status['filament_stock']['spools'] = []
        untouched(printer, second["Black"], "a spool that is gone",
                  "no longer in the inventory")
        press(printer, first["Othervendor"])
        check(sorted(buttons(printer)) == foot and "The inventory has no PLA"
              in " ".join(printer.ran), "nothing left: %s" % (printer.ran,))
        printer, offer = stock_printer(folder, spools)
        first = press(printer, offer["PLA"])
        second = press(printer, first["Othervendor"])
        now = press(printer, second["Black"])
        printer.status['filament_stock']['spools'] = []
        press(printer, now["Continue"])
        check(slot(printer) == ("PLA", "Othervendor",
                                "Othervendor PLA Black", "#1f5fa8", "s4"),
              "the list went while the load waited: %s" % (slot(printer),))
        press(printer, buttons(printer)["Yes"])
        # (the next load has none of it)
        now = press(printer, "LOAD_FILAMENT TOOL=2 FILAMENT=PLA")
        check(not printer.status[load].spool, "the spool of the load before")

# With an NFC reader the offer also takes the spool that is held to it: its
# prompt says which one it is, and the load begins with a button, as before
SCAN_BLUE = filament_stock_test.spool("s1", "Examplevendor PLA Ocean Blue")
def scan_printer(folder, spools=(), **more):
    printer, offer = stock_printer(folder, list(spools), reader=True, **more)
    check("Hold the spool to the reader" in " ".join(printer.ran)
          and "PLA" in offer and "PETG" in offer,
          "an offer with a reader: %s" % (printer.ran,))
    return printer, offer

def slot_of(printer, tool=1):
    got = printer.materials.get_status(0.)['slots'][tool]
    return tuple([got[k] for k in ("material", "vendor", "name", "color",
                                   "filament_id", "spool_id")])
NO_SLOT = ("---", None, None, None, None, None)

# A look after a scan that only asks: nothing moves or heats, no tool gets a
# filament, and the offer is the same one
def scan_asks(printer, what, labels, text, tool=1, **params):
    al = printer.status["gcode_macro AUTOLOAD"]
    offer = al.offer
    ran = scan(printer, **params)
    said = " ".join(printer.ran)
    check(sorted(ran) == sorted(labels) and text in said,
          "%s: %s, %s" % (what, sorted(ran), printer.ran))
    check(not [line for line in effects(printer) if not line.startswith(
        "UPDATE_DELAYED_GCODE ID=_AUTOLOAD_WATCH")]
          and al.asking == tool and al.offer == offer
          and slot_of(printer, tool) == NO_SLOT,
          "%s: more than a question: %s" % (what, printer.ran))
    check(all(" OFFER=%d" % (offer,) in c for c in ran.values()),
          "%s: another offer: %s" % (what, ran))
    check(not watch(printer) and "prompt_" not in " ".join(printer.ran),
          "%s: twice: %s" % (what, printer.ran))
    return ran

def scan_loads(printer, command, want, tool=1):
    now = press(printer, command)
    check("INDX_PICK_TOOL TOOL=%d S=1" % (tool,) in printer.ran
          and printer.status["gcode_macro LOAD_FILAMENT"].waiting
          and printer.status["gcode_macro AUTOLOAD"].asking == -1
          and slot_of(printer, tool) == NO_SLOT,
          "%s: %s" % (command, printer.ran))
    press(printer, now["Continue"])
    check(slot_of(printer, tool) == want, "%s: the tool has %s, not %s"
          % (command, slot_of(printer, tool), want))

SCAN_FOOT = ["Another spool", "Not now"]
def test_scan_chooses():
    spool = filament_stock_test.spool
    tag = {'type': "PETG", 'vendor': "Tagvendor", 'name': "Black",
           'color': "#101010"}
    with tempfile.TemporaryDirectory() as folder:
        # A spool of the inventory: all of it, with its number
        printer, offer = scan_printer(folder, [SCAN_BLUE])
        now = scan_asks(printer, "a spool", ["Load"] + SCAN_FOOT,
                        "prompt_text Examplevendor PLA Ocean Blue, 740 g left",
                        match="spool", spool=SCAN_BLUE)
        check("isn't in the inventory" not in " ".join(printer.ran), "known")
        scan_loads(printer, now["Load"],
                   ("PLA", "Examplevendor", "Examplevendor PLA Ocean Blue",
                    "#1f5fa8", "f1", "s1"))
        # One that is not in it: what its tag says, and no spool
        printer, offer = scan_printer(folder, [SCAN_BLUE])
        scan(printer, match=None, spool=tag)
        said = " ".join(printer.ran)
        check("prompt_text Tagvendor Black\"" in said
              and "This spool isn't in the inventory." in said
              and "PETG in tool 1" in said, "a tag alone: %s" % (said,))
        now = scan_asks(printer, "a tag alone", ["Load"] + SCAN_FOOT,
                        "Tagvendor Black", match=None, spool=tag)
        scan_loads(printer, now["Load"], ("PETG", "Tagvendor", "Black",
                                          "#101010", None, None))
        # ... or only its filament is: that one, and not a guessed spool
        printer, offer = scan_printer(folder, [SCAN_BLUE])
        now = scan_asks(printer, "the filament alone", ["Load"] + SCAN_FOOT,
                        "Ocean Blue", match="filament", spool=SCAN_BLUE)
        scan_loads(printer, now["Load"],
                   ("PLA", "Examplevendor", "Examplevendor PLA Ocean Blue",
                    "#1f5fa8", "f1", None))
        # Without an inventory (no Filament DB) it is the same
        printer, offer = scan_printer(folder)
        now = scan_asks(printer, "no inventory", ["Load"] + SCAN_FOOT,
                        "Tagvendor Black", match=None, spool=tag)
        scan_loads(printer, now["Load"], ("PETG", "Tagvendor", "Black",
                                          "#101010", None, None))
        # The other buttons: back to the materials, and no load
        printer, offer = scan_printer(folder, [SCAN_BLUE])
        now = scan(printer, match="spool", spool=SCAN_BLUE)
        offer = press(printer, now["Another spool"])
        check("PLA" in offer and "Hold the spool" in " ".join(printer.ran),
              "Another: %s" % (printer.ran,))
        check(not watch(printer), "the scan of before: %s" % (printer.ran,))
        untouched(printer, now["Load"], "Load of before Another",
                  "has expired")
        now = scan(printer, match="spool", spool=SCAN_BLUE)
        press(printer, now["Not now"])
        check(printer.status["gcode_macro AUTOLOAD"].asking == -1
              and "prompt_end" in " ".join(printer.ran),
              "Not now: %s" % (printer.ran,))
        untouched(printer, now["Load"], "Load after Not now", "has expired")

# A tag that says nothing: the question again, with why, and its buttons
# (also those that a screen still shows) work as before
def test_scan_of_nothing():
    with tempfile.TemporaryDirectory() as folder:
        for problem, text in (
                ("unreadable", "couldn't read the tag"),
                ("not_openprinttag", "isn't an OpenPrintTag"),
                ("not_filament", "isn't for a filament")):
            for before in (False, True):
                printer, offer = scan_printer(folder)
                now = scan_asks(printer, problem, sorted(offer), text,
                                problem=problem)
                scan_loads(printer, (offer if before else now)["PLA"],
                           ("PLA", None, None, None, None, None))
        # ... and the next try counts
        printer, offer = scan_printer(folder)
        scan(printer, problem="unreadable")
        scan_asks(printer, "the next try", ["Load"] + SCAN_FOOT,
                  "Ocean Blue", match="spool", spool=SCAN_BLUE)

# A scan is for the offer that is up.  Without one it does nothing, now or
# later, and what was chosen stays
def test_scan_at_another_time():
    al, lf = "gcode_macro AUTOLOAD", "gcode_macro LOAD_FILAMENT"
    red = filament_stock_test.spool("s2", "Examplevendor PLA Red")
    def nothing(printer, what, **params):
        before = state(printer), slot_of(printer)
        scan(printer, **(params or dict(match="spool", spool=red)))
        check("prompt_" not in " ".join(printer.ran)
              and [line for line in effects(printer) if not line.startswith(
                  "UPDATE_DELAYED_GCODE")] == []
              and (state(printer), slot_of(printer)) == before,
              "a scan %s: %s" % (what, printer.ran))
    with tempfile.TemporaryDirectory() as folder:
        # Before any filament
        printer, offer = scan_printer(folder, [SCAN_BLUE, red])
        insert(printer, False)
        watch(printer)
        nothing(printer, "with no offer")
        nothing(printer, "with no offer, of nothing", problem="unreadable")
        insert(printer)
        watch(printer)
        check(printer.status[al].asking == 1
              and "Choose the material" not in " ".join(printer.ran)
              and "choose the material" in " ".join(printer.ran)
              and "Red" not in " ".join(printer.ran),
              "the offer after a scan: %s" % (printer.ran,))
        check(not watch(printer), "the scan of before: %s" % (printer.ran,))
        # After the choice: by a scan, and by hand; while the load waits for
        # the filament, while it asks whether it is clean, and after it
        for by_hand in (False, True):
            printer, offer = scan_printer(folder, [SCAN_BLUE, red])
            if by_hand:
                now = press(printer, offer["PLA"])
                now = press(printer, now["Ocean Blue"])
            else:
                now = scan(printer, match="spool", spool=SCAN_BLUE)
                now = press(printer, now["Load"])
            nothing(printer, "while the load waits")
            now = press(printer, now["Continue"])
            check(slot_of(printer)[-1] == "s1", "the spool of the choice: %s"
                  % (slot_of(printer),))
            nothing(printer, "while it asks")
            press(printer, now["Yes"])
            nothing(printer, "after the load")
            check(slot_of(printer)[-1] == "s1", "after it: %s"
                  % (slot_of(printer),))
        # While the vendor is asked for: it is the answer
        printer, offer = scan_printer(folder, [SCAN_BLUE, red])
        press(printer, offer["PLA"])
        now = scan_asks(printer, "at the next question", ["Load"] + SCAN_FOOT,
                        "Red", match="spool", spool=red)
        # Another one after it: that one, and Load of the first is refused
        later = scan_asks(printer, "a second one", ["Load"] + SCAN_FOOT,
                          "Ocean Blue", match="spool", spool=SCAN_BLUE)
        untouched(printer, now["Load"], "Load of the first scan",
                  "another tag has been scanned")
        scan_loads(printer, later["Load"],
                   ("PLA", "Examplevendor", "Examplevendor PLA Ocean Blue",
                    "#1f5fa8", "f1", "s1"))
        # (also when the prompt does not say so yet, or that is no tag)
        printer, offer = scan_printer(folder)
        now = scan(printer, match="spool", spool=red)
        printer.status['filament_stock']['scan'] = (
            filament_stock_test.scanned(printer.stock, problem="unreadable"))
        untouched(printer, now["Load"], "Load, and a scan since",
                  "another tag has been scanned")
        # While autoload is off
        printer, offer = scan_printer(folder)
        press(printer, "AUTOLOAD ENABLE=0")
        nothing(printer, "while autoload is off")
        # The filament was pulled out again
        printer, offer = scan_printer(folder)
        now = scan(printer, match="spool", spool=red)
        insert(printer, False)
        untouched(printer, now["Load"], "Load, pulled out",
                  "no longer sees filament")
        watch(printer)
        check(printer.status[al].asking == -1, "the offer, pulled out")
        # While a print of a file or a host runs or is paused, or another
        # load waits: nothing, and it counts once that is over
        for what, begin, end in (
                ("a host prints", lambda p: host(p, "printing"), runner.idle),
                ("a host is paused", lambda p: host(p, "paused"),
                 runner.idle),
                ("a file is printed", lambda p: p.status[
                    'print_stats'].update(state="printing"),
                 lambda p: p.status['print_stats'].update(state="complete")),
                ("another load waits",
                 lambda p: press(p, "LOAD_FILAMENT TOOL=2"),
                 lambda p: press(p, "_LOAD_FILAMENT_ABORT"))):
            printer, offer = scan_printer(folder, [red])
            begin(printer)
            # (a look notes that the offer is behind something else now)
            watch(printer)
            nothing(printer, "while " + what)
            end(printer)
            now = watch(printer)
            check(sorted(now) == ["Another spool", "Load", "Not now"],
                  "after %s: %s" % (what, printer.ran))
            # (Load in a print: refused, as the materials are)
            if "load" not in what:
                begin(printer)
                untouched(printer, now["Load"], "Load while " + what, "print")

# Filament waits in two tools: the scan is for the one that is asked about,
# and the next one is asked for its own
def test_scan_with_two_tools():
    al = "gcode_macro AUTOLOAD"
    red = filament_stock_test.spool("s2", "Examplevendor PLA Red")
    with tempfile.TemporaryDirectory() as folder:
        printer, offer = scan_printer(folder, [SCAN_BLUE, red], empty=(1, 4))
        printer.status['indx_filament_sensors'].filament_detected[4] = True
        check(not watch(printer) and printer.status[al].asking == 1,
              "one at a time: %s" % (printer.ran,))
        now = scan_asks(printer, "the first of two", ["Load"] + SCAN_FOOT,
                        "in tool 1", match="spool", spool=SCAN_BLUE)
        now = press(printer, now["Load"])
        now = press(printer, now["Continue"])
        press(printer, now["Yes"])
        check(slot_of(printer)[-1] == "s1" and slot_of(printer, 4) == NO_SLOT,
              "the first of two has its spool")
        offer = watch(printer)
        check(printer.status[al].asking == 4 and "PLA" in offer
              and "Ocean" not in " ".join(printer.ran),
              "the offer for the second: %s" % (printer.ran,))
        check(not watch(printer), "the scan of the first: %s"
              % (printer.ran,))
        # (the spool of the first is not for the second)
        scan_asks(printer, "the spool of the other", sorted(offer),
                  "That spool is already in tool 1", tool=4, match="spool",
                  spool=SCAN_BLUE)
        now = scan_asks(printer, "the second of two", ["Load"] + SCAN_FOOT,
                        "in tool 4", tool=4, match="spool", spool=red)
        scan_loads(printer, now["Load"],
                   ("PLA", "Examplevendor", "Examplevendor PLA Red",
                    "#1f5fa8", "f1", "s2"), tool=4)

# A spool whose tag was read before the question that is up when the printer
# learns which one it is (#440): it is not for that one
def test_scan_that_comes_late():
    al = "gcode_macro AUTOLOAD"
    red = filament_stock_test.spool("s2", "Examplevendor PLA Red")
    late = {'match': "spool", 'spool': SCAN_BLUE}
    def read(printer):
        # (a tag is read; what it is comes later)
        number = printer.stock.ask("scanning", {})['number']
        printer.status['filament_stock']['scan'] = (
            printer.stock.get_status(0.)['scan'])
        return number
    def is_late(printer, number, tool, what):
        offer = printer.status[al].offer
        now = scan(printer, number=number, **late)
        check(not now and "Ocean" not in " ".join(printer.ran)
              and printer.status[al].asking == tool
              and printer.status[al].offer == offer,
              "%s: %s" % (what, printer.ran))
        # One that is made now is for it
        now = scan_asks(printer, what + ", the next scan",
                        ["Load"] + SCAN_FOOT, "in tool %d" % (tool,),
                        tool=tool, match="spool", spool=red,
                        number=read(printer))
        scan_loads(printer, now["Load"],
                   ("PLA", "Examplevendor", "Examplevendor PLA Red",
                    "#1f5fa8", "f1", "s2"), tool=tool)
    with tempfile.TemporaryDirectory() as folder:
        # The offer that was up is answered, and another tool is asked about
        printer, offer = scan_printer(folder, [SCAN_BLUE, red], empty=(1, 4))
        printer.status['indx_filament_sensors'].filament_detected[4] = True
        number = read(printer)
        check(not watch(printer), "a tag that was only read: %s"
              % (printer.ran,))
        press(printer, offer["Not now"])
        watch(printer)
        is_late(printer, number, 4, "another tool")
        # ... or the same tool again, whose filament was pulled out
        printer, offer = scan_printer(folder, [SCAN_BLUE, red])
        first = printer.status[al].offer
        number = read(printer)
        detected = printer.status['indx_filament_sensors'].filament_detected
        detected[1] = False
        watch(printer)
        detected[1] = True
        watch(printer)
        check(printer.status[al].offer != first, "the same offer")
        is_late(printer, number, 1, "the same tool, another offer")
        # No question at all when the tag was read
        printer, offer = scan_printer(folder, [SCAN_BLUE, red], empty=(1, 4))
        press(printer, offer["Not now"])
        watch(printer)
        number = read(printer)
        printer.status['indx_filament_sensors'].filament_detected[4] = True
        watch(printer)
        is_late(printer, number, 4, "no question")
        # The offer that was up is still the one: it is for that, however late
        printer, offer = scan_printer(folder, [SCAN_BLUE, red])
        number = read(printer)
        for i in range(5):
            check(not watch(printer), "nothing is known yet")
        now = scan_asks(printer, "late, for the same offer",
                        ["Load"] + SCAN_FOOT, "in tool 1", number=number,
                        **late)
        scan_loads(printer, now["Load"],
                   ("PLA", "Examplevendor", "Examplevendor PLA Ocean Blue",
                    "#1f5fa8", "f1", "s1"))
        # A Klipper that does not tell the last one that was read
        printer, offer = scan_printer(folder, [SCAN_BLUE])
        press(printer, offer["Not now"])
        del printer.status['filament_stock']['scan']['last']
        detected = printer.status['indx_filament_sensors'].filament_detected
        detected[1] = False
        watch(printer)
        detected[1] = True
        watch(printer)
        check(printer.status[al].asking == 1 and printer.status[al].scan == 0,
              "without the last one: %s" % (printer.status[al],))

# A spool that another tool got between the prompt and its button
def test_scan_of_a_taken_spool():
    with tempfile.TemporaryDirectory() as folder:
        printer, offer = scan_printer(folder, [SCAN_BLUE])
        now = scan(printer, match="spool", spool=SCAN_BLUE)
        printer.materials._set_spool(3, {'spool_id': "s1"})
        printer.on['SET_FILAMENT']()
        untouched(printer, now["Load"], "a spool of T3", "is now in tool 3")
        # (a tag without a spool is nobody's: two of a kind may be loaded)
        now = scan(printer, match="filament", spool=SCAN_BLUE)
        check("Load" in now, "the filament of T3: %s" % (printer.ran,))

# A material that the printer has no temperatures for, or that the tag
# leaves out: asked for, and the tool gets the spool all the same
def test_scan_of_another_material():
    spool = filament_stock_test.spool
    names = ["ASA", "PC", "PCTG", "PETG", "PLA", "TPU"] + SCAN_FOOT
    with tempfile.TemporaryDirectory() as folder:
        for material, text in (("PPS", "No settings for PPS"),
                               ("", "No material is listed on the tag")):
            printer, offer = scan_printer(folder)
            clear = spool("s7", "Examplevendor Clear", material=material)
            now = scan_asks(printer, "a spool of '%s'" % (material,), names,
                            text, match="spool", spool=clear)
            scan_loads(printer, now["PETG"],
                       ("PETG", "Examplevendor", "Examplevendor Clear",
                        "#1f5fa8", "f1", "s7"))
        # A material with a section of its own, and a variant: as they are
        for material in ("PPS", "PLA-CF", "PCTG"):
            printer, offer = scan_printer(folder)
            printer.materials.overrides['PPS'] = {}
            now = scan_asks(printer, material, ["Load"] + SCAN_FOOT,
                            material + " in tool 1", match="spool",
                            spool=spool("s7", "Clear", material=material))
            check("FILAMENT=%s " % (material,) in now["Load"], "%s" % (now,))
        # The materials of the offer are not those of the scan
        printer, offer = scan_printer(folder)
        now = scan(printer, match="spool",
                   spool=spool("s7", "Clear", material="PPS"))
        untouched(printer, now["PETG"].replace("PETG", "PPS"), "PPS",
                  "not a material")

# The reader is unplugged, or plugged in, while the offer is up; and how
# often the printer looks
def test_scan_and_the_reader():
    def interval(printer):
        return [line.split("DURATION=")[1] for line in printer.ran
                if line.startswith("UPDATE_DELAYED_GCODE ID=_AUTOLOAD_WATCH")]
    with tempfile.TemporaryDirectory() as folder:
        printer, offer = scan_printer(folder, [SCAN_BLUE])
        watch(printer)
        check(interval(printer) == ["0.5"], "with an offer and a reader: %s"
              % (printer.ran,))
        printer.status['filament_stock']['reader'] = False
        check(not watch(printer) and interval(printer) == ["2"],
              "unplugged: %s" % (printer.ran,))
        now = press(printer, offer["PLA"])
        now = press(printer, now["Back"])
        check("Hold the spool" not in " ".join(printer.ran) and "PLA" in now,
              "the offer without a reader: %s" % (printer.ran,))
        printer.status['filament_stock']['reader'] = True
        now = scan_asks(printer, "plugged in", ["Load"] + SCAN_FOOT, "Ocean",
                        match="spool", spool=SCAN_BLUE)
        # (Load works without it)
        printer.status['filament_stock']['reader'] = False
        scan_loads(printer, now["Load"],
                   ("PLA", "Examplevendor", "Examplevendor PLA Ocean Blue",
                    "#1f5fa8", "f1", "s1"))
        watch(printer)
        check(interval(printer) == ["2"], "with no offer: %s"
              % (printer.ran,))
        # A list of spools of before there were readers
        printer, offer = scan_printer(folder)
        del printer.status['filament_stock']['reader']
        del printer.status['filament_stock']['scan']
        check(not watch(printer) and interval(printer) == ["2"],
              "without a scan: %s" % (printer.ran,))

# LOAD_FILAMENT SCAN=, as the buttons have it, and typed
def test_load_scan():
    with tempfile.TemporaryDirectory() as folder:
        printer, offer = scan_printer(folder)
        want = "isn't the last spool that was scanned"
        untouched(printer, "LOAD_FILAMENT TOOL=1 SCAN=0", "before any", want)
        scan(printer, match="spool", spool=SCAN_BLUE)
        for number in ("0", "2", "", "x"):
            untouched(printer, "LOAD_FILAMENT TOOL=1 SCAN=" + number,
                      "SCAN=" + number, want)
        now = press(printer, "LOAD_FILAMENT TOOL=1 SCAN=1")
        check("Load PLA into tool 1" in " ".join(printer.ran),
              "SCAN=1: %s" % (printer.ran,))
        # (one that is held to it now does not change what was chosen)
        scan(printer, match="spool", spool=filament_stock_test.spool(
            "s2", "Red", material="PETG"))
        press(printer, now["Continue"])
        check(slot_of(printer) == (
            "PLA", "Examplevendor", "Examplevendor PLA Ocean Blue",
            "#1f5fa8", "f1", "s1"), "SCAN=1: %s" % (slot_of(printer),))
        printer, offer = scan_printer(folder)
        scan(printer, problem="unreadable")
        untouched(printer, "LOAD_FILAMENT TOOL=1 SCAN=1", "of nothing", want)

# ... and typed
def test_load_spool():
    with tempfile.TemporaryDirectory() as folder:
        spool = filament_stock_test.spool
        printer, offer = stock_printer(folder, [
            spool("s1", "Red"), spool("s2", "Black", material="PETG")])
        for command, want in (
                ("LOAD_FILAMENT TOOL=1 SPOOL=s9", "spool isn't in the"
                                                  " inventory"),
                ("LOAD_FILAMENT TOOL=1 SPOOL=",
                 "spool isn't in the inventory"),
                ("LOAD_FILAMENT TOOL=1 FILAMENT=PLA SPOOL=s2",
                 "that spool is PETG, not PLA")):
            untouched(printer, command, command, want)
        now = press(printer, "LOAD_FILAMENT TOOL=1 SPOOL=s2")
        check("Load PETG into tool 1" in " ".join(printer.ran),
              "the material of the spool: %s" % (printer.ran,))
        press(printer, now["Continue"])
        slot = printer.materials.get_status(0.)['slots'][1]
        check((slot['material'], slot['name']) == ("PETG", "Black"),
              "LOAD_FILAMENT SPOOL=s2: %s" % (slot,))

# A row of loads with a material and a spool for each tool
def test_rows_of_loads():
    spool = filament_stock_test.spool
    spools = [spool("s1", "Red"), spool("s2", "Black", material="PETG"),
              spool("s3", "Blue"), spool("s4", "Gray", material="PPS")]
    def slots(printer, *tools):
        found = printer.materials.get_status(0.)['slots']
        return [(found[t]['material'], found[t]['name'],
                 found[t]['spool_id']) for t in tools]
    # All of the row, answered as it comes: what the tools have then
    def row(printer, command, *tools):
        now = press(printer, command)
        if command.startswith("CHANGE"):
            now = press(printer, now["Continue"])
        for i in range(len(tools)):
            now = press(printer, now["Continue"])
            now = press(printer, now["Yes"])
        check(not printer.status["gcode_macro _FILAMENT_QUEUE"].loads,
              "%s: what is left" % (command,))
        return slots(printer, *tools)
    # (what tells a screen that it may send the lists)
    check(make().status["gcode_macro _FILAMENT_QUEUE"].per_tool is True,
          "_FILAMENT_QUEUE does not say that it takes FILAMENTS")
    red, black = ("PLA", "Red", "s1"), ("PETG", "Black", "s2")
    plain = lambda material: (material, None, None)
    cases = (
        ("FILAMENTS=PLA,PETG,TPU", [plain("PLA"), plain("PETG"),
                                    plain("TPU")]),
        ("FILAMENTS=pla,petg-cf,Tpu", [plain("PLA"), plain("PETG-CF"),
                                       plain("TPU")]),
        ('FILAMENTS="PLA, PETG, ASA"', [plain("PLA"), plain("PETG"),
                                        plain("ASA")]),
        # (an empty place: FILAMENT, or what there is without the lists)
        ("FILAMENTS=,PETG,", [plain("PLA"), plain("PETG"), plain("PLA")]),
        ("FILAMENTS=,PETG, FILAMENT=ASA", [plain("ASA"), plain("PETG"),
                                           plain("ASA")]),
        ("SPOOLS=s1,s2,s3", [red, black, ("PLA", "Blue", "s3")]),
        ("SPOOLS=,s2,", [plain("PLA"), black, plain("PLA")]),
        ("SPOOLS=s1,s2, FILAMENTS=PLA,PETG,TPU", [red, black,
                                                  plain("TPU")]),
        ("SPOOLS=s1,, FILAMENTS=,,PETG", [red, plain("PLA"),
                                          plain("PETG")]),
        # (the order is that of TOOLS)
        ("TOOLS=3,1,2 SPOOLS=s1,s2,", [black, plain("PLA"), red]))
    with tempfile.TemporaryDirectory() as folder:
        for name in ("LOAD_ALL", "CHANGE_ALL"):
            for given, want in cases:
                printer, _ = stock_printer(
                    folder, spools, empty=(1, 2, 3) if name == "LOAD_ALL"
                    else (4,))
                command = "%s %s%s" % (
                    name, "" if "TOOLS" in given else "TOOLS=1,2,3 ", given)
                got = row(printer, command, 1, 2, 3)
                check(got == want, "%s: %s, not %s" % (command, got, want))
            # What is refused, before anything is picked, noted or queued
            printer, _ = stock_printer(folder, spools, empty=(4,))
            entry = "one entry for each tool in TOOLS"
            for given, want in (
                    ("TOOLS=1,2 FILAMENTS=PLA", "FILAMENTS needs " + entry),
                    ("TOOLS=1,2 FILAMENTS=PLA,PLA,PLA", entry),
                    ("TOOLS=1,2 FILAMENTS=", entry),
                    ("TOOLS=1,2 SPOOLS=s1", "SPOOLS needs " + entry),
                    ("TOOLS=1 SPOOLS=s1,s2", entry),
                    ("FILAMENTS=PLA,PETG", entry),
                    ("SPOOLS=s1", entry),
                    ("TOOLS=1,1 FILAMENTS=PLA,PLA", "each only once"),
                    ("TOOLS=1,2 FILAMENTS=PLA,EXAMPLE", "not a material"),
                    ("TOOLS=1,2 FILAMENTS=EXAMPLE,PLA", "not a material"),
                    ("TOOLS=1,2 FILAMENTS=PLA,PLA FILAMENT=EXAMPLE",
                     "not a material"),
                    ("TOOLS=1,2 SPOOLS=s1,s9", "spool s9 (tool 2) isn't in"
                                               " the inventory"),
                    ("TOOLS=1,2 SPOOLS=s1,s4", "not a material"),
                    ("TOOLS=1,2 SPOOLS=s1,s2 FILAMENTS=PLA,PLA",
                     "spool s2 (tool 2) is PETG, not PLA"),
                    ("TOOLS=1,2 SPOOLS=s1,s2 FILAMENT=PLA",
                     "spool s2 (tool 2) is PETG, not PLA"),
                    ("TOOLS=1,2 SPOOLS=s1,s1", "is listed for two tools")):
                untouched(printer, "%s %s" % (name, given), given, want)
            # One that leaves the inventory while the row waits, or is
            # something else now: that tool is loaded without it
            for left in ([spools[0]],
                         [spools[0], spool("s2", "Black", material="ASA")]):
                printer, _ = stock_printer(folder, spools, empty=(4,))
                now = press(printer, name + " TOOLS=1,2 SPOOLS=s1,s2")
                if name == "CHANGE_ALL":
                    now = press(printer, now["Continue"])
                now = press(printer, now["Continue"])
                printer.stock.spools = printer.stock.clean(left)
                printer.status['filament_stock']['spools'] = \
                    printer.stock.spools
                now = press(printer, now["Yes"])
                check("Spool s2 is no longer" in " ".join(printer.ran),
                      "a spool that is gone: %s" % (printer.ran,))
                press(printer, now["Continue"])
                check(slots(printer, 1, 2) == [red, plain("PETG")],
                      "%s, a spool that is gone: %s"
                      % (name, slots(printer, 1, 2)))
        # No inventory at all
        printer = material_printer(folder, {})
        untouched(printer, "CHANGE_ALL TOOLS=1 SPOOLS=s1", "no inventory",
                  "isn't in the inventory")

# A printer whose tools can be unloaded too
def unload_printer():
    printer = make()
    printer.status.update(unload_printer_status())
    return printer

def unload_printer_status():
    return {'indx_auto_retract': runner.Status(retracted=[1.] * 8,
                                               auto=[False] * 8),
            'indx_model': runner.Status(bed_center=[125., 105.],
                                        end_park=[242., 205.],
                                        pause_park=[125., 190.])}

# The buttons of the last prompt: {label: command}
def buttons(printer):
    found = {}
    for line in printer.ran:
        m = re.search(r'prompt_(?:footer_)?button ([^|]+)\|([^|]+)\|', line)
        if m:
            found[m.group(1)] = m.group(2)
    return found

# What a button may not change when it is refused
def state(printer):
    return [dict(printer.status["gcode_macro " + name]) for name in (
        "LOAD_FILAMENT", "CHANGE_FILAMENT", "_FILAMENT_QUEUE",
        "COLD_PULL", "AUTOLOAD", "INDX_RELEASE_NOZZLE")] + [
        printer.status['indx_toolchanger'].tool,
        dict(printer.status['indx_nozzle_cleaner'])]

# A button that is refused before anything is done: not even its prompt
# is closed
def untouched(printer, command, what, want):
    before = state(printer)
    printer.ran = []
    try:
        printer.run(command)
    except runner.Refused as e:
        check(want in str(e) and not printer.ran
              and state(printer) == before,
              "%s: %s, %s" % (what, e, printer.ran))
        return
    check(False, "%s was taken: %s" % (what, printer.ran))

# The buttons of an earlier load that a second screen still shows, for
# another tool or for the same one: nothing is done, and the prompt of
# the current load stays (#279).  Typed without LOAD they answer the
# current load.
def test_stale_load_buttons():
    old = "an earlier load"
    # Another tool
    printer = make()
    printer.run("LOAD_FILAMENT TOOL=1")
    first = buttons(printer)
    check(first["Continue"].startswith("_LOAD_FILAMENT_RUN LOAD=")
          and first["Abort"].startswith("_LOAD_FILAMENT_ABORT LOAD="),
          "the buttons of a load: %s" % (first,))
    printer.run("_LOAD_FILAMENT_ABORT")
    printer.run("LOAD_FILAMENT TOOL=2")
    second = buttons(printer)
    check(second["Continue"] != first["Continue"], "the same buttons: %s"
          % (second,))
    for label in ("Continue", "Abort"):
        untouched(printer, first[label], "%s of T1 at the load of T2"
                  % (label,), old)
    printer.ran = []
    printer.run(second["Continue"])
    check("G12 S20" in printer.ran
          and printer.status['indx_toolchanger'].tool == 2,
          "Continue of T2: %s" % (printer.ran,))
    for label in ("Continue", "Abort"):
        untouched(printer, first[label], "%s of T1 at the question of T2"
                  % (label,), old)
    # The same tool, loaded twice: the question of the first load
    printer = make()
    printer.run("LOAD_FILAMENT TOOL=1")
    first = buttons(printer)
    printer.run(first["Continue"])
    asked = buttons(printer)
    check(asked["Yes"].startswith("_LOAD_FILAMENT_DONE LOAD=")
          and asked["Feed again"].startswith("_LOAD_FILAMENT_AGAIN LOAD="),
          "the buttons of the question: %s" % (asked,))
    printer.run("_LOAD_FILAMENT_ABORT")
    printer.run("LOAD_FILAMENT TOOL=1")
    second = buttons(printer)
    for command in list(first.values()) + list(asked.values()):
        untouched(printer, command, "%s at the next load of T1"
                  % (command,), old)
    printer.run(second["Continue"])
    again = buttons(printer)
    for command in list(first.values()) + list(asked.values()):
        untouched(printer, command, "%s at the next question of T1"
                  % (command,), old)
    printer.ran = []
    printer.run(again["Yes"])
    check("G12 S91" in printer.ran
          and not printer.status["gcode_macro LOAD_FILAMENT"].active,
          "Yes of the next load: %s" % (printer.ran,))
    # A load of a row has a number of its own
    printer = make()
    printer.run("LOAD_ALL TOOLS=1,2")
    first = buttons(printer)
    printer.run(first["Continue"])
    printer.run(buttons(printer)["Yes"])
    check(printer.status['indx_toolchanger'].tool == 2,
          "the next load of the row: %s" % (printer.ran,))
    for command in first.values():
        untouched(printer, command, "%s of T1 in the row" % (command,), old)

# A button that is taken with nothing left to do for it: a word, and
# neither the prompt that is there nor anything else changes
def idles(printer, command, what):
    before = state(printer)
    printer.ran = []
    printer.run(command)
    check(not effects(printer) and state(printer) == before
          and "to abort" in " ".join(printer.ran)
          and "prompt_end" not in " ".join(printer.ran),
          "%s: %s" % (what, printer.ran))

def press(printer, command):
    printer.ran = []
    printer.run(command)
    return buttons(printer)

# The buttons of an earlier change, of one tool or of several, for
# another tool or for the same one, whether it was aborted or went on to
# its load (#298)
def test_stale_change_buttons():
    old = "an earlier filament change"
    one, several = "CHANGE_FILAMENT TOOL=%d", "CHANGE_ALL TOOLS=%d,3"
    for first in (one % 1, several % 1):
        for second, tool in ((one % 2, 2), (one % 1, 1),
                             (several % 2, 2), (several % 1, 1)):
            for abort in (True, False):
                what = "%s, %s then %s" % (
                    first, "aborted," if abort else "loaded,", second)
                printer = unload_printer()
                stale = press(printer, first)
                check(sorted(stale) == ["Abort", "Continue"]
                      and all(["CHANGE=" in c for c in stale.values()]),
                      "the buttons of %s: %s" % (first, stale))
                if abort:
                    printer.run(stale["Abort"])
                else:
                    printer.run(press(printer, stale["Continue"])["Abort"])
                now = press(printer, second)
                for label in ("Continue", "Abort"):
                    untouched(printer, stale[label], "%s of %s"
                              % (label, what), old)
                # The current ones are taken, and so are the commands
                # that are typed without the number
                for typed in (False, True):
                    commands = dict([(k, c.split()[0] if typed else c)
                                     for k, c in now.items()])
                    asked = press(printer, commands["Continue"])
                    check("INDX_PICK_TOOL TOOL=%d S=1" % (tool,)
                          in printer.ran and asked["Continue"].startswith(
                              "_LOAD_FILAMENT_RUN LOAD="),
                          "%s, %s: %s" % (what, commands, printer.ran))
                    # ... with their load at its prompt
                    for command in stale.values():
                        untouched(printer, command, "%s at the load of %s"
                                  % (command, what), old)
                    untouched(printer, now["Continue"],
                              "Continue twice, " + what, "hange")
                    idles(printer, now["Abort"], "Abort late, " + what)
                    press(printer, asked["Abort"])
                    now = press(printer, second)
                    press(printer, now["Abort"].split()[0] if typed
                          else now["Abort"])
                    check("prompt_end" in " ".join(printer.ran)
                          and not effects(printer)
                          and not printer.status[
                              "gcode_macro CHANGE_FILAMENT"].waiting
                          and not printer.status[
                              "gcode_macro _FILAMENT_QUEUE"].waiting
                          and "Change aborted" in " ".join(printer.ran),
                          "Abort of %s: %s" % (what, printer.ran))
                    now = press(printer, second)
    # Abort of a CHANGE_ALL that is over leaves the row of a LOAD_ALL
    printer = unload_printer()
    stale = press(printer, several % 1)
    press(printer, stale["Abort"])
    press(printer, "LOAD_ALL TOOLS=4,5")
    idles(printer, stale["Abort"], "Abort of a CHANGE_ALL in a LOAD_ALL")
    check(printer.status["gcode_macro _FILAMENT_QUEUE"].loads
          == ["TOOL=5 FILAMENT=PLA"], "the row lost a load")
    # A prompt whose change is over closes, if there is no other one
    printer = unload_printer()
    stale = press(printer, several % 1)
    press(printer, stale["Abort"])
    press(printer, stale["Abort"])
    check("prompt_end" in " ".join(printer.ran) and not effects(printer),
          "Abort of a change that is over: %s" % (printer.ran,))

PULL_STEPS = ("pick", "filament", "flush", "purge", "pack", "pull", "dock",
              "none")

# A cold pull up to one of its prompts: the buttons of each.  typed: the
# commands without their number
def pull(printer, tool, prompts, typed=False):
    shown = [press(printer, "COLD_PULL TOOL=%d" % (tool,))]
    for i in range(prompts):
        command = shown[-1]["Continue"]
        shown.append(press(printer, command.split()[0] if typed
                           else command))
        check(printer.status["gcode_macro COLD_PULL"].step
              == PULL_STEPS[i + 1] and printer.status[
                  'indx_toolchanger'].tool == tool,
              "%s of T%d: %s" % (command, tool, printer.ran))
    return shown

# The buttons of an earlier cold pull, up to each of its prompts, in a
# later one of another tool or of the same one at the same prompt (#298)
def test_stale_cold_pull_buttons():
    old = "an earlier cold pull"
    for prompts, step in enumerate(PULL_STEPS):
        for tool in (2, 1):
            for typed in (False, True):
                what = "in a cold pull of T%d at '%s'" % (tool, step)
                printer = make()
                stale = pull(printer, 1, prompts)
                check(all(["PULL=" in command for shown in stale
                           for command in shown.values()]),
                      "the buttons: %s" % (stale,))
                printer.run("_COLD_PULL_ABORT")
                now = pull(printer, tool, prompts, typed)[-1]
                for shown in stale:
                    for command in shown.values():
                        untouched(printer, command, "%s %s"
                                  % (command, what), old)
                # The current one goes on
                label = "Finish" if step == "none" else "Continue"
                command = now[label].split()[0] if typed else now[label]
                press(printer, command)
                check("prompt_end" in " ".join(printer.ran)
                      and (step == "none" or printer.status[
                          "gcode_macro COLD_PULL"].step
                          == PULL_STEPS[prompts + 1]),
                      "%s %s: %s" % (command, what, printer.ran))
                # ... or is aborted
                stop = [c for c in now.values() if "_ABORT" in c]
                check(bool(stop) == (step not in ("dock", "none")),
                      "the buttons %s: %s" % (what, now))
                if not stop:
                    continue
                printer.run("_COLD_PULL_ABORT")
                now = pull(printer, tool, prompts)[-1]
                stop = [c for c in now.values() if "_ABORT" in c][0]
                press(printer, stop.split()[0] if typed else stop)
                check("prompt_end" in " ".join(printer.ran)
                      and printer.status["gcode_macro COLD_PULL"].step
                      == "none" and (step == "pick" or (
                          "SET_INDX_TOOL_TEMPERATURE TOOL=%d TARGET=0"
                          % (tool,)) in printer.ran),
                      "%s %s: %s" % (stop, what, printer.ran))
    # One that is over leaves the prompt of what came after it
    printer = make()
    stale = pull(printer, 1, 7)
    press(printer, "LOAD_FILAMENT TOOL=2")
    idles(printer, stale[1]["Abort"], "Abort of a cold pull in a load")
    before = state(printer)
    press(printer, stale[-1]["Finish"])
    check("prompt_end" not in " ".join(printer.ran)
          and not effects(printer) and state(printer) == before,
          "Finish in a load: %s" % (printer.ran,))
    # ... and so does a load
    printer = make()
    stale = press(printer, "LOAD_FILAMENT TOOL=2")
    press(printer, stale["Abort"])
    pull(printer, 1, 2)
    idles(printer, stale["Abort"], "Abort of a load in a cold pull")

# While a load, a change or a cold pull waits for an answer none of them
# begins, of another kind (the buttons of the first would still move the
# head and heat in the second, #298) or of the same (whoever has a hand at
# the first tool does not know of the second, #349).  (A second cold pull:
# test_cold_pull_is_not_replaced)
def test_one_waits():
    starts = {'load': ("LOAD_FILAMENT TOOL=2", "LOAD_ALL TOOLS=2,3"),
              'change': ("CHANGE_FILAMENT TOOL=2", "CHANGE_ALL TOOLS=2,3"),
              'pull': ("COLD_PULL TOOL=2",)}
    for kind, first in (('load', "LOAD_FILAMENT TOOL=1"),
                        ('change', "CHANGE_FILAMENT TOOL=1"),
                        ('change', "CHANGE_ALL TOOLS=1,2"),
                        ('pull', "COLD_PULL TOOL=1")):
        printer = unload_printer()
        now = press(printer, first)
        for other, commands in starts.items():
            for command in (() if other == kind == 'pull' else commands):
                untouched(printer, command, "%s after %s" % (command, first),
                          "is waiting for")
        # (nor the same command once more)
        if kind != 'pull':
            untouched(printer, first, "%s twice" % (first,), "is waiting for")
        press(printer, now["Continue"])
        check(effects(printer), "Continue of %s: %s" % (first, printer.ran))
    # The question whether filament came out, and the next one of a row:
    # what is left of the row stays
    printer = unload_printer()
    now = press(printer, "LOAD_ALL TOOLS=1,2,3")
    now = press(printer, now["Continue"])
    for command in starts['load'] + starts['change'] + starts['pull']:
        untouched(printer, command, "%s while a load asks" % (command,),
                  "is waiting for")
    now = press(printer, now["Yes"])
    lf = printer.status["gcode_macro LOAD_FILAMENT"]
    left = printer.status["gcode_macro _FILAMENT_QUEUE"]
    check(lf.waiting and lf.tool == 2 and left.loads == [
              "TOOL=3 FILAMENT=PLA"], "the next of a row: %s, %s"
          % (lf, left))
    for command in starts['load'] + starts['change']:
        untouched(printer, command, "%s in a row of loads" % (command,),
                  "is waiting for")
    # After its Abort the same and another one begin, also once the idle
    # timeout turned the motors and the heaters off
    for first, end in (("LOAD_FILAMENT TOOL=1", "_LOAD_FILAMENT_ABORT"),
                       ("CHANGE_FILAMENT TOOL=1", "_CHANGE_FILAMENT_ABORT"),
                       ("CHANGE_ALL TOOLS=1,2", "_CHANGE_ALL_ABORT")):
        for timeout in (False, True):
            for again in (first, "LOAD_FILAMENT TOOL=2",
                          "CHANGE_FILAMENT TOOL=2"):
                printer = unload_printer()
                now = press(printer, first)
                if timeout:
                    printer.status['toolhead']['homed_axes'] = ""
                    printer.status['idle_timeout']['state'] = "Idle"
                    untouched(printer, again, "%s after the timeout of %s"
                              % (again, first), "is waiting for")
                press(printer, now["Abort"])
                press(printer, again)
                check(effects(printer), "%s after %s of %s: %s"
                      % (again, end, first, printer.ran))

# A load and a cold pull in the calibration: at the questions that ask for
# filament, and not while there may be a hand at the screws of the docks
# or at the head (#350)
def test_loads_in_the_calibration():
    commands = ("LOAD_FILAMENT TOOL=2", "LOAD_ALL TOOLS=2,3",
                "COLD_PULL TOOL=2")
    order = unload_printer().status["gcode_macro CALIBRATE_PRINTER"].order
    for step in order:
        for command in commands:
            printer = unload_printer()
            press(printer, "CALIBRATE_PRINTER STEP=%s" % (step,))
            what = "%s at '%s' of the calibration" % (command, step)
            if step not in ("sensors", "offsets"):
                untouched(printer, command, what, "the calibration is waiting")
                printer.run("_CAL_STOP")
            press(printer, command)
            check(printer.status["gcode_macro LOAD_FILAMENT"].waiting
                  or printer.status["gcode_macro COLD_PULL"].step == "pick",
                  "%s: %s" % (what, printer.ran))
    # The screws of the docks are to be loosened: asked before any step
    printer = unload_printer()
    printer.status['save_variables'].variables['calibrate_screws'] = 1
    press(printer, "CALIBRATE_PRINTER STEP=offsets")
    check("Loosen" in " ".join(printer.ran), "the screws: %s"
          % (printer.ran,))
    for command in commands:
        untouched(printer, command, command + " at the screws of the docks",
                  "the calibration is waiting")
    # A dock that is calibrated by hand, and a cold pull that asked before
    for command in commands:
        printer = unload_printer()
        printer.status['indx_toolchanger']['calibrating'] = 2
        untouched(printer, command, command + " with a hand at dock 2",
                  "calibrat")
    printer = unload_printer()
    now = press(printer, "COLD_PULL TOOL=2")
    printer.status['indx_toolchanger']['calibrating'] = 3
    untouched(printer, now["Continue"], "Continue of a cold pull with a hand"
              " at dock 3", "calibration is waiting")
    # What failed for want of filament
    for step, asks in (("offsets", True), ("sensors", True),
                       ("height", False)):
        printer = unload_printer()
        press(printer, "CALIBRATE_PRINTER STEP=%s" % (step,))
        printer.status["gcode_macro CALIBRATE_PRINTER"]['running'] = True
        printer.run("_CAL_WATCHED")
        check(printer.status["gcode_macro CALIBRATE_PRINTER"].takes_loads
              == asks, "after '%s' failed" % (step,))

# The commands that pick a tool and heat it by themselves, while something
# else waits for a hand at the tools or at the head, at each of its
# prompts: refused with how to end it, and it waits on as it did.  They
# run once it was ended (#326).
def test_hands_on():
    commands = ("UNLOAD_FILAMENT TOOL=2", "UNLOAD_FILAMENT",
                "UNLOAD_ALL TOOLS=2", "UNLOAD_ALL", "PURGE_FILAMENT TOOL=2",
                "PURGE_FILAMENT")
    changes = ("CHANGE_FILAMENT TOOL=2", "CHANGE_ALL TOOLS=2,3")
    waits = [("COLD_PULL TOOL=1", prompts, "_COLD_PULL_ABORT")
             for prompts in range(1, 7)]
    waits += [("LOAD_FILAMENT TOOL=1", 0, "_LOAD_FILAMENT_ABORT"),
              ("LOAD_FILAMENT TOOL=1", 1, "_LOAD_FILAMENT_ABORT"),
              ("CHANGE_FILAMENT TOOL=1", 0, "_CHANGE_FILAMENT_ABORT"),
              ("CHANGE_ALL TOOLS=1,3", 0, "_CHANGE_ALL_ABORT"),
              ("CALIBRATE_PRINTER STEP=docks", 0, "_CAL_STOP")]
    for first, prompts, end in waits:
        for command in commands + changes:
            printer = unload_printer()
            now = press(printer, first)
            for i in range(prompts):
                now = press(printer, now["Continue"])
            what = "%s at prompt %d of %s" % (command, prompts + 1, first)
            untouched(printer, command, what, "is waiting for an answer")
            if command in commands:
                untouched(printer, command, what, end)
            printer.run(end)
            press(printer, command)
            check([line for line in printer.ran if line.startswith(
                      "INDX_PICK_TOOL")] and "M109 S215.0" in printer.ran,
                  "%s, after its end: %s" % (what, printer.ran))
    # A dock that is calibrated by hand
    for command in commands + changes:
        printer = unload_printer()
        printer.status['indx_toolchanger']['calibrating'] = 2
        untouched(printer, command, command + " with a hand at dock 2",
                  "calibrat")
    # What a row of loads left when one of them failed waits for nobody
    for command in commands:
        printer = unload_printer()
        printer.status["gcode_macro _FILAMENT_QUEUE"]['loads'] = [
            "TOOL=3 FILAMENT=PLA"]
        printer.run(command)
        check("M109 S215.0" in printer.ran, "%s after a load that failed: %s"
              % (command, printer.ran))
    # The first prompt of a cold pull asks for the unload of its tool: that
    # one is taken, of that tool only, and the cold pull goes on
    for command in ("UNLOAD_FILAMENT TOOL=1", "UNLOAD_FILAMENT"):
        printer = unload_printer()
        printer.status['indx_toolchanger']['tool'] = 1
        now = press(printer, "COLD_PULL TOOL=1")
        for other in commands[0], "PURGE_FILAMENT TOOL=1":
            untouched(printer, other, other + " before a cold pull of T1",
                      "_COLD_PULL_ABORT")
        press(printer, command)
        check("CLEAR_FILAMENT TOOL=1" in printer.ran
              and "prompt" not in " ".join(printer.ran),
              "%s before its cold pull: %s" % (command, printer.ran))
        press(printer, now["Continue"])
        check(printer.status["gcode_macro COLD_PULL"].step == "filament",
              "the cold pull after it: %s" % (printer.ran,))

# A cold pull that is not finished is not replaced, by one of its own tool
# or of another: its buttons go on or turn its heater off (#327)
def test_cold_pull_is_not_replaced():
    cp = "gcode_macro COLD_PULL"
    off = "SET_INDX_TOOL_TEMPERATURE TOOL=1 TARGET=0"
    for prompts, step in enumerate(PULL_STEPS[:-1]):
        for tool in (1, 2):
            for end in ("Continue", "Abort"):
                what = "COLD_PULL TOOL=%d at '%s' of T1" % (tool, step)
                printer = make()
                now = pull(printer, 1, prompts)[-1]
                for text in ("the cold pull of tool 1 is waiting for an answer",
                             "_COLD_PULL_ABORT to end it"):
                    untouched(printer, "COLD_PULL TOOL=%d" % (tool,), what,
                              text)
                if end == "Continue":
                    press(printer, now["Continue"])
                    check(printer.status[cp].step == PULL_STEPS[prompts + 1],
                          "%s, Continue: %s" % (what, printer.ran))
                    continue
                press(printer, now.get("Abort", now.get(
                    "Stop", "_COLD_PULL_ABORT")))
                check(printer.status[cp].step == "none"
                      and (off in printer.ran) == (step != "pick"),
                      "%s, Abort: %s" % (what, printer.ran))
                check(pull(printer, tool, 1), "a cold pull after it")
    # An Abort that ends with an error (the heater is off after all of it
    # only) leaves the cold pull as it was: the button works again
    for command in ("SET_INDX_TOOL_TEMPERATURE", "M906"):
        printer = make()
        now = pull(printer, 1, 3)[-1]
        def fail(p):
            raise runner.Refused("the board does not answer")
        printer.on[command] = fail
        try:
            press(printer, now["Abort"])
            check(False, "no error of %s" % (command,))
        except runner.Refused:
            pass
        check(printer.status[cp].step == "purge"
              and "prompt_end" not in " ".join(printer.ran),
              "an Abort that failed: %s" % (printer.ran,))
        untouched(printer, "COLD_PULL TOOL=2", "after it", "is waiting for")
        del printer.on[command]
        press(printer, now["Abort"])
        check(off in printer.ran and "M906 P0" in printer.ran
              and printer.status[cp].step == "none",
              "the Abort once more: %s" % (printer.ran,))

# A cold pull that takes no answer any more does not stop the next one,
# which turns its heater off first (#327): its step ended with an error
# (its prompt closed when it began), the idle timeout turned the printer
# off, or the print of a host came between and is over, or was cancelled
def test_cold_pull_that_was_left():
    cp = "gcode_macro COLD_PULL"
    def failed(printer, now):
        def fail(p):
            raise runner.Refused("an error of the step")
        printer.on['M109'] = fail
        try:
            press(printer, now["Continue"])
            check(False, "no error of %s" % (now,))
        except runner.Refused:
            pass
        del printer.on['M109']
    def timed_out(printer, now):
        printer.status['idle_timeout']['state'] = "Idle"
        printer.status['toolhead']['homed_axes'] = ""
    def printed(printer, now):
        host(printer, "printing")
        runner.idle(printer)
    for what, left, first in (("a step that failed", failed, 2),
                              ("the idle timeout", timed_out, 0),
                              ("a host's print", printed, 0)):
        for prompts in range(first, 7):
            for tool in (1, 2):
                printer = make()
                now = pull(printer, 1, prompts)[-1]
                step = printer.status[cp].step
                left(printer, now)
                check(printer.status[cp].step == step, "%s at '%s'"
                      % (what, step))
                shown = press(printer, "COLD_PULL TOOL=%d" % (tool,))
                said = " ".join(printer.ran)
                off = "SET_INDX_TOOL_TEMPERATURE TOOL=1 TARGET=0"
                check(printer.status[cp].step == "pick"
                      and printer.status[cp].tool == tool
                      and (off in printer.ran) == (step != "pick")
                      and said.rfind("prompt_end") < said.find(
                          "prompt_begin INDX cold pull - tool %d" % (tool,)),
                      "a cold pull after %s at '%s': %s"
                      % (what, step, printer.ran))
                # (it is an open one like any other, also after a step of
                # the same name failed in the one before)
                printer.status['idle_timeout']['state'] = "Ready"
                untouched(printer, "COLD_PULL TOOL=3", "one more",
                          "is waiting for")
                press(printer, shown["Continue"])
                check(printer.status[cp].step == "filament",
                      "Continue of it: %s" % (printer.ran,))
    # One that the idle timeout turned off goes on all the same, if its
    # prompt is answered
    printer = make()
    now = pull(printer, 1, 2)[-1]
    timed_out(printer, now)
    press(printer, now["Continue"])
    check("M109 S285" in printer.ran and printer.status[cp].step == "purge",
          "Continue after the idle timeout: %s" % (printer.ran,))

# A nozzle that the head does not let go of: the button of an earlier
# question would take the one that is there now to the dock of another
# (#298)
def test_stale_release_buttons():
    old = "an earlier prompt"
    printer = make(tool=1)
    printer.status['indx_head']['nozzle_present'] = "present"
    changer = printer.status['indx_toolchanger']
    stale = press(printer, "INDX_RELEASE_NOZZLE")["Release"]
    changer['tool'] = 2
    untouched(printer, stale, "Release of T1 with T2 in the head", old)
    now = press(printer, "INDX_RELEASE_NOZZLE")["Release"]
    untouched(printer, stale, "Release of T1 at the question of T2", old)
    press(printer, now)
    check("INDX_PARK_NOZZLE DOCK=2" in printer.ran, "Release of T2: %s"
          % (printer.ran,))
    press(printer, "_RELEASE_NOZZLE_RUN DOCK=2")
    check("INDX_PARK_NOZZLE DOCK=2" in printer.ran, "Release, typed: %s"
          % (printer.ran,))
    # A nozzle that is not known: the dock is asked
    changer['tool'] = None
    stale = press(printer, "INDX_RELEASE_NOZZLE")
    now = press(printer, "INDX_RELEASE_NOZZLE")
    check(sorted(now) == ["Cancel"] + ["Dock %d" % (i,) for i in range(4)],
          "the docks: %s" % (now,))
    for label in ("Dock 0", "Dock 3"):
        untouched(printer, stale[label], label, old)
    press(printer, now["Dock 3"])
    check("INDX_PARK_NOZZLE DOCK=3" in printer.ran, "Dock 3: %s"
          % (printer.ran,))

# A printer whose tool 1 is empty, with a look at the sensors behind it
def autoload_printer(**state):
    printer = make(**state)
    st = printer.status
    st['filaments'].loaded[1] = "---"
    st['indx_filament_sensors'] = runner.Status(
        state="ok", filament_detected=[False] * 8, enabled=[True] * 8,
        sensors=["no_filament"] * 8)
    watch(printer)
    return printer

# Filament that is pushed into tool 1, or pulled out of it
def insert(printer, there=True):
    printer.status['indx_filament_sensors'].filament_detected[1] = there

# A look at the sensors: the buttons of an offer, if it makes one
def watch(printer):
    printer.ran = []
    printer.run(printer.env.from_string(
        printer.macros["DELAYED _AUTOLOAD_WATCH"]).render(
            printer=printer.status))
    return buttons(printer)

# Filament that is pushed in while a print of a file or of a host runs or
# is paused: offered after it, once (#307)
def test_autoload_in_a_print():
    al = "gcode_macro AUTOLOAD"
    for what, begin, end in (
            ("a host's print runs", lambda p: host(p, "printing"),
             runner.idle),
            ("a host's print is paused", lambda p: host(p, "paused"),
             runner.idle),
            ("a file is printed", lambda p: p.status['print_stats'].update(
                state="printing"), lambda p: p.status['print_stats'].update(
                    state="complete")),
            ("a file is paused", lambda p: p.status['print_stats'].update(
                state="paused"), lambda p: p.status['print_stats'].update(
                    state="cancelled"))):
        printer = autoload_printer()
        begin(printer)
        insert(printer)
        for i in range(3):
            check(not watch(printer) and "prompt_" not in " ".join(
                      printer.ran) and printer.status[al].asking == -1
                  and not printer.status[al].offered[1],
                  "an offer while %s: %s" % (what, printer.ran))
        end(printer)
        offer = watch(printer)
        check(sorted(offer) == ["Not now", "PETG", "PLA"]
              and printer.status[al].asking == 1,
              "the offer after %s: %s" % (what, printer.ran))
        check(not watch(printer), "a second offer: %s" % (printer.ran,))
        # A print that begins before the answer: the offer is kept, and
        # taken after it
        begin(printer)
        untouched(printer, offer["PLA"], "PLA while %s" % (what,), "print")
        watch(printer)
        untouched(printer, offer["PLA"], "PLA while %s" % (what,), "print")
        end(printer)
        # (asked again once the print is over, once: test_offer_comes_back)
        check(watch(printer) == offer and printer.status[al].asking == 1
              and not watch(printer),
              "the offer is lost after %s: %s" % (what, printer.ran))
        press(printer, offer["PLA"])
        check("INDX_PICK_TOOL TOOL=1 S=1" in printer.ran
              and printer.status["gcode_macro LOAD_FILAMENT"].waiting
              and printer.status[al].asking == -1,
              "PLA after %s: %s" % (what, printer.ran))

# The look has its turn after the command that runs, and that may have begun a
# print (#486): the offer is made after it
def test_autoload_that_waited():
    al = "gcode_macro AUTOLOAD"
    printer = autoload_printer()
    insert(printer)
    look = printer.env.from_string(printer.macros[
        "DELAYED _AUTOLOAD_WATCH"]).render(printer=printer.status)
    host(printer, "printing")
    printer.ran = []
    printer.run(look)
    check("prompt_" not in " ".join(printer.ran)
          and printer.status[al].asking == -1, "an offer in the print that"
          " began since: %s" % (printer.ran,))
    runner.idle(printer)
    check(sorted(watch(printer)) == ["Not now", "PETG", "PLA"],
          "the offer after that print: %s" % (printer.ran,))

# The number of an offer can't be saved, as the disk is full: that offer is not
# made, and the look goes on for the next one
def test_autoload_with_a_full_disk():
    def full(printer):
        raise runner.Refused("Unable to save variable")
    printer = autoload_printer()
    again = "UPDATE_DELAYED_GCODE ID=_AUTOLOAD_WATCH DURATION=2"
    insert(printer)
    printer.on['SAVE_VARIABLE'] = full
    try:
        watch(printer)
        check(False, "an offer without a number: %s" % (printer.ran,))
    except runner.Refused:
        pass
    check(again in printer.ran and "prompt_" not in " ".join(printer.ran)
          and printer.status["gcode_macro AUTOLOAD"].asking == -1,
          "the look has ended with the write that failed: %s"
          % (printer.ran,))
    check(not watch(printer) and again in printer.ran, "the same filament"
          " once more: %s" % (printer.ran,))
    del printer.on['SAVE_VARIABLE']
    for there in (False, True):
        insert(printer, there)
        offer = watch(printer)
    check(sorted(offer) == ["Not now", "PETG", "PLA"],
          "the next offer: %s" % (printer.ran,))

# The new filament of an M600 is offered by nobody while its prompt waits,
# nor once it is loaded.  It is when the print is cancelled at that prompt:
# the tool is empty then ([filaments], and what M600 has on record)
def test_autoload_after_a_change():
    for cancelled in (False, True):
        printer = autoload_printer()
        fil, stats = printer.status['filaments'], printer.status['print_stats']
        fil.loaded[1], fil['out'] = "PLA", [False] * 8
        insert(printer)
        watch(printer)
        stats.update(state="paused")
        fil.out[1] = True
        for there in (True, False, True):
            insert(printer, there)
            for i in range(2):
                check(not watch(printer), "an offer in a filament change: %s"
                      % (printer.ran,))
        fil.out[1] = False
        if cancelled:
            fil.loaded[1] = "---"
        watch(printer)
        stats.update(state="cancelled" if cancelled else "complete")
        check(bool(watch(printer)) == cancelled, "after the change, cancelled"
              " %s: %s" % (cancelled, printer.ran))

# An offer that is answered when something else has begun: it and the
# prompt of the other one stay
def test_autoload_behind_others():
    for command, end in (
            ("LOAD_FILAMENT TOOL=2", "_LOAD_FILAMENT_ABORT"),
            ("CHANGE_FILAMENT TOOL=2", "_CHANGE_FILAMENT_ABORT"),
            ("CHANGE_ALL TOOLS=2,3", "_CHANGE_ALL_ABORT"),
            ("COLD_PULL TOOL=2", "_COLD_PULL_ABORT"),
            ("CALIBRATE_PRINTER STEP=bed", "_CAL_STOP")):
        printer = autoload_printer()
        printer.status.update(unload_printer_status())
        insert(printer)
        offer = watch(printer)
        press(printer, command)
        untouched(printer, offer["PLA"], "PLA after " + command,
                  "is waiting for an answer")
        press(printer, end)
        press(printer, offer["PLA"])
        check("INDX_PICK_TOOL TOOL=1 S=1" in printer.ran,
              "PLA after %s, %s: %s" % (command, end, printer.ran))
        # Not now: the offer is over, the prompt of the other one stays
        printer = autoload_printer()
        printer.status.update(unload_printer_status())
        insert(printer)
        offer = watch(printer)
        press(printer, command)
        press(printer, offer["Not now"])
        check(printer.status["gcode_macro AUTOLOAD"].asking == -1
              and "prompt_end" not in " ".join(printer.ran)
              and not effects(printer), "Not now after %s: %s"
              % (command, printer.ran))

# What a screen shows of the prompts that the macros have sent: one prompt,
# which the next one replaces and an end takes away - as the printer's own
# screen has it (klippy/extras/ili9488_prompt.py), and Mainsail and Dockside
class Screen:
    def __init__(self):
        class Reactor:
            def monotonic(self):
                return 0.
        class Gcode:
            def register_output_handler(self, handler):
                pass
        class Printer:
            def get_reactor(self):
                return Reactor()
            def lookup_object(self, name):
                return Gcode()
            def register_event_handler(self, name, handler):
                pass
        self.manager = ili9488_prompt.PromptManager(Printer())
    # The title of the prompt that is up after these lines, None for none
    def shows(self, lines):
        for line in lines:
            m = re.match(r'RESPOND TYPE=command MSG="?(action:prompt_[^"]*)',
                         line)
            if m:
                self.manager._handle_output("// " + m.group(1))
        prompt = self.manager.get_visible()
        return None if prompt is None else prompt.title

# An offer that is not answered when something else begins - a load of
# another tool, a change, a cold pull, the calibration, a print - is on no
# screen once that is over: the prompt of the other one took its place, and
# was ended.  It is asked again at the first look that finds the printer
# free, once, with the buttons that it had (#562: it still counted as asked,
# so that no other tool was offered and a full waste bin was not told).
def test_offer_comes_back():
    al, lf = "gcode_macro AUTOLOAD", "gcode_macro LOAD_FILAMENT"
    def start(answer=None):
        printer, screen = autoload_printer(), Screen()
        printer.status.update(unload_printer_status())
        for tool in (2, 3):
            printer.status['filaments'].loaded[tool] = "---"
        # (what a load tells [filaments])
        def note(p):
            m = re.search(r"TYPE=(\S+) TOOL=(\d+)", p.ran[-1])
            p.status['filaments'].loaded[int(m.group(2))] = m.group(1)
        printer.on['SET_FILAMENT'] = note
        insert(printer)
        offer = watch(printer)
        check(screen.shows(printer.ran) == "Filament in tool 1"
              and printer.status[al].asking == 1, "the offer: %s"
              % (printer.ran,))
        if answer:
            press(printer, offer[answer])
            screen.shows(printer.ran)
        return printer, screen, offer
    # Tool 2 is loaded from a menu, from its first prompt to its last
    def load_other(printer, screen):
        fs = printer.status['indx_filament_sensors']
        fs.filament_detected[2], fs.sensors[2] = True, "filament"
        now = press(printer, "LOAD_FILAMENT TOOL=2 FILAMENT=PLA")
        check(screen.shows(printer.ran) == "Load PLA into tool 2",
              "the prompt of the load: %s" % (printer.ran,))
        for button in ("Continue", "Yes"):
            for i in range(2):
                check(not watch(printer) and screen.shows(printer.ran)
                      is not None, "a look in the load: %s" % (printer.ran,))
            now = press(printer, now[button])
            shown = screen.shows(printer.ran)
        check(shown is None and not printer.status[lf].active
              and printer.status['filaments'].loaded[2] == "PLA",
              "the load of tool 2: '%s', %s" % (shown, printer.ran))
    printer, screen, offer = start()
    load_other(printer, screen)
    # (the look that has waited behind the last step of the load finds the
    # printer still moving)
    printer.status['idle_timeout']['state'] = "Printing"
    check(not watch(printer), "asked while the printer still moves: %s"
          % (printer.ran,))
    printer.status['idle_timeout']['state'] = "Ready"
    again = watch(printer)
    shown = screen.shows(printer.ran)
    check(again == offer and shown == "Filament in tool 1"
          and printer.status[al].asking == 1,
          "an offer that was not answered, after a load of another tool: the"
          " screen shows '%s', AUTOLOAD.asking is %s, the look sent %s"
          % (shown, printer.status[al].asking, printer.ran))
    check(not watch(printer), "asked twice: %s" % (printer.ran,))
    press(printer, again["PLA"])
    check("INDX_PICK_TOOL TOOL=1 S=1" in printer.ran
          and printer.status[lf].waiting and printer.status[al].asking == -1,
          "PLA of the offer that came back: %s" % (printer.ran,))
    # After Not now nothing comes back, and the next tool is offered
    printer, screen, offer = start("Not now")
    load_other(printer, screen)
    check(not watch(printer) and printer.status[al].asking == -1,
          "an offer after Not now: %s" % (printer.ran,))
    printer.status['indx_filament_sensors'].filament_detected[3] = True
    watch(printer)
    check(screen.shows(printer.ran) == "Filament in tool 3",
          "the offer for the next tool: %s" % (printer.ran,))
    # Whatever else the printer was busy with
    def printed(printer):
        host(printer, "printing")
        watch(printer)
        runner.idle(printer)
    for what, busy in (
            ("a change", lambda p: (press(p, "CHANGE_FILAMENT TOOL=2"),
                                    watch(p),
                                    press(p, "_CHANGE_FILAMENT_ABORT"))),
            ("a cold pull", lambda p: (press(p, "COLD_PULL TOOL=2"),
                                       watch(p),
                                       press(p, "_COLD_PULL_ABORT"))),
            ("the calibration", lambda p: (
                press(p, "CALIBRATE_PRINTER STEP=bed"), watch(p),
                press(p, "_CAL_STOP"))),
            ("a print", printed)):
        printer, screen, offer = start()
        busy(printer)
        check(watch(printer) == offer and printer.status[al].asking == 1
              and not watch(printer), "the offer after %s: %s"
              % (what, printer.ran))
    # Filament that is pulled out meanwhile: the offer is over, and stays so
    printer, screen, offer = start()
    press(printer, "CHANGE_FILAMENT TOOL=2")
    watch(printer)
    insert(printer, False)
    watch(printer)
    press(printer, "_CHANGE_FILAMENT_ABORT")
    check(not watch(printer) and printer.status[al].asking == -1,
          "an offer whose filament was pulled out: %s" % (printer.ran,))
    # ... and the next one begins as any other: nothing of the one before
    insert(printer)
    check(sorted(watch(printer)) == ["Not now", "PETG", "PLA"]
          and not watch(printer), "the next offer: %s" % (printer.ran,))

# A printer that only moved has put up no prompt: after a jog, a home, a
# light or a heater that is set, the next look finds it "Printing" for the
# idle timeout, and nothing else.  The offer is not asked again after that:
# its first question would take the place of what the screens show - the
# brands or spools of its material, the page of a spool that was scanned,
# or the result of a self-test that was started while the offer was up.
def test_offer_stays_away_after_a_move():
    al = "gcode_macro AUTOLOAD"
    # A look that finds the printer moving, and the one after it
    def moved(printer, screen, what):
        shown, sent = screen.shows(printer.ran), []
        for state in ("Printing", "Ready"):
            printer.status['idle_timeout']['state'] = state
            watch(printer)
            sent += [line for line in printer.ran if "prompt_" in line]
        now = screen.shows(sent)
        check(now == shown and not sent,
              "%s, after a look that found the printer moving: the screen"
              " shows '%s', not '%s' (the looks sent %d lines of a prompt)"
              % (what, now, shown, len(sent)))
    spool = filament_stock_test.spool
    spools = [spool("s1", "Examplevendor PLA Ocean Blue"),
              spool("s4", "Othervendor PLA Black", "Othervendor")]
    with tempfile.TemporaryDirectory() as folder:
        printer, offer = stock_printer(folder, spools)
        screen = Screen()
        screen.shows(printer.ran)
        brands = press(printer, offer["PLA"])
        check("What brand is the PLA?" in " ".join(printer.ran)
              and "Othervendor" in brands, "the brands: %s" % (printer.ran,))
        moved(printer, screen, "the brands of an offer's material")
        press(printer, brands["Othervendor"])
        check("Which Othervendor PLA is it?" in " ".join(printer.ran)
              and printer.status[al].asking == 1,
              "a brand of that list: %s" % (printer.ran,))
        printer, offer = scan_printer(folder, [SCAN_BLUE])
        screen = Screen()
        screen.shows(printer.ran)
        page = scan(printer, match="spool", spool=SCAN_BLUE)
        check(sorted(page) == sorted(["Load"] + SCAN_FOOT),
              "the page of a scanned spool: %s" % (printer.ran,))
        moved(printer, screen, "the page of a scanned spool")
        scan_loads(printer, page["Load"],
                   ("PLA", "Examplevendor", "Examplevendor PLA Ocean Blue",
                    "#1f5fa8", "f1", "s1"))
    # (the self-test asks while nothing waits, and its fans run)
    def run_test(printer):
        printer.status['idle_timeout']['state'] = "Printing"
    printer = autoload_printer(configs=CONFIGS + (os.path.join(
        macros_test.MACRO_DIR, "selftest.cfg"),))
    printer.status.update(
        indx_selftest=selftest_macros_test.selftest(),
        indx_heater_selftest=selftest_macros_test.heaters())
    printer.on['INDX_SELFTEST'] = run_test
    screen = Screen()
    insert(printer)
    watch(printer)
    check(screen.shows(printer.ran) == "Filament in tool 1",
          "the offer: %s" % (printer.ran,))
    now = press(printer, "SELFTEST_PRINTER")
    screen.shows(printer.ran)
    watch(printer)
    result = press(printer, now["Start"])
    check("INDX_SELFTEST" in printer.ran and screen.shows(printer.ran)
          == "Self-test: no problems found" and "Run again" in result,
          "the self-test: %s" % (printer.ran,))
    moved(printer, screen, "the result of a self-test")

# The buttons of an earlier offer for the same tool (#298)
def test_stale_offer():
    printer = autoload_printer()
    insert(printer)
    stale = watch(printer)
    insert(printer, False)
    watch(printer)
    insert(printer)
    now = watch(printer)
    check(stale["PLA"] != now["PLA"], "the same buttons: %s" % (now,))
    untouched(printer, stale["PLA"], "PLA of an earlier offer", "has expired")
    before = state(printer)
    press(printer, stale["Not now"])
    check(not printer.ran and state(printer) == before,
          "Not now of an earlier offer: %s" % (printer.ran,))
    # The current ones, and typed without the number
    press(printer, now["Not now"])
    check("prompt_end" in " ".join(printer.ran) and printer.status[
        "gcode_macro AUTOLOAD"].asking == -1, "Not now: %s" % (printer.ran,))
    for typed in (False, True):
        printer = autoload_printer()
        insert(printer)
        command = watch(printer)["PETG"]
        press(printer, command.split(" OFFER=")[0] if typed else command)
        check("INDX_PICK_TOOL TOOL=1 S=1" in printer.ran
              and "prompt_begin Load PETG into tool 1"
              in " ".join(printer.ran),
              "%s, typed %s: %s" % (command, typed, printer.ran))

# What changed since the last look at the sensors: the button of the
# offer that is up looks itself, before it closes a prompt, picks, or
# tells what the tool has (#336)
def test_offer_that_changed():
    al = "gcode_macro AUTOLOAD"
    def pulled_out(printer):
        insert(printer, False)
        printer.status['indx_filament_sensors'].sensors[1] = "no_filament"
    def no_answer(printer):
        printer.status['indx_filament_sensors']['state'] = "no_answer"
    def loaded(printer):
        printer.status['filaments'].loaded[1] = "PETG"
    for what, change, want in (
            ("pulled out", pulled_out, "no longer sees filament"),
            ("no answer", no_answer, "aren't responding"),
            ("loaded otherwise", loaded, "now has PETG")):
        for typed in (False, True):
            printer = autoload_printer()
            insert(printer)
            offer = watch(printer)
            command = offer["PLA"].split(" OFFER=")[0 if typed else -1]
            command = command if typed else offer["PLA"]
            change(printer)
            untouched(printer, command, "PLA, " + what, want)
            check(printer.status[al].asking == 1, "%s: the offer" % (what,))
            # The next look ends an offer that is over, with its prompt;
            # one that no sensor answers for works once they do
            watch(printer)
            if change is no_answer:
                check("prompt" not in " ".join(printer.ran)
                      and printer.status[al].asking == 1,
                      "a look, %s: %s" % (what, printer.ran))
                printer.status['indx_filament_sensors']['state'] = "ok"
                press(printer, command)
                check("INDX_PICK_TOOL TOOL=1 S=1" in printer.ran
                      and "prompt_begin Load PLA into tool 1"
                      in " ".join(printer.ran),
                      "PLA, with an answer: %s" % (printer.ran,))
                continue
            check(printer.status[al].asking == -1 and "prompt_end"
                  in " ".join(printer.ran), "a look, %s: %s"
                  % (what, printer.ran))
            untouched(printer, command, "PLA later, " + what, "has expired")

# A filament change that is refused in the print of a host keeps its
# prompt, its step and its row; the same button works once the print is
# over (#280)
def test_refused_change_keeps_its_step():
    t1, t2 = "TOOL=1 FILAMENT=PLA", "TOOL=2 FILAMENT=PLA"
    for print_state in ("printing", "paused"):
        what = "a host's print is %s" % (print_state,)
        # One tool
        printer = unload_printer()
        printer.run("CHANGE_FILAMENT TOOL=1")
        host(printer, print_state)
        untouched(printer, "_CHANGE_FILAMENT_LOAD", "a change, " + what,
                  "print")
        check(printer.status["gcode_macro CHANGE_FILAMENT"].waiting,
              "the change waits no more")
        runner.idle(printer)
        printer.run("_CHANGE_FILAMENT_LOAD")
        check("INDX_PICK_TOOL TOOL=1 S=1" in printer.ran
              and printer.status["gcode_macro LOAD_FILAMENT"].waiting,
              "Continue of a change after it: %s" % (printer.ran,))
        # Several tools
        printer = unload_printer()
        printer.run("CHANGE_ALL TOOLS=1,2")
        host(printer, print_state)
        untouched(printer, "_CHANGE_ALL_LOAD", "a change of tools, " + what,
                  "print")
        q = printer.status["gcode_macro _FILAMENT_QUEUE"]
        check(q.waiting and q.loads == [t1, t2], "the row: %s" % (q,))
        runner.idle(printer)
        printer.run("_CHANGE_ALL_LOAD")
        check("INDX_PICK_TOOL TOOL=1 S=1" in printer.ran
              and not q.waiting and q.loads == [t2]
              and printer.status["gcode_macro LOAD_FILAMENT"].waiting,
              "Continue of a change of tools after it: %s, %s"
              % (q, printer.ran))
        # A row of loads: none is queued
        printer = make()
        host(printer, print_state)
        untouched(printer, "LOAD_ALL TOOLS=1,2", "LOAD_ALL, " + what,
                  "print")
        q = printer.status["gcode_macro _FILAMENT_QUEUE"]
        check(not q.waiting and q.loads == [], "the row: %s" % (q,))
        runner.idle(printer)
        printer.run("LOAD_ALL TOOLS=1,2")
        check("INDX_PICK_TOOL TOOL=1 S=1" in printer.ran
              and q.loads == [t2], "LOAD_ALL after it: %s, %s"
              % (q, printer.ran))
    # The next load of a row that is refused stays in the row
    printer = make()
    printer.status["gcode_macro _FILAMENT_QUEUE"]['loads'] = [t1, t2]
    printer.status["gcode_macro COLD_PULL"].update(step="flush", tool=0)
    try:
        printer.run("_FILAMENT_QUEUE_NEXT")
    except runner.Refused:
        pass
    q = printer.status["gcode_macro _FILAMENT_QUEUE"]
    check(q.loads == [t1, t2], "a refused load left the row: %s" % (q,))

# A printer whose tools have these filaments {tool: name} (PLA for the
# others), with the real [filaments]
def material_printer(folder, names):
    printer = unload_printer()
    st = printer.status
    fil, gcode = filament_spool_test.start(os.path.join(folder, "vars.cfg"))
    class Changer:
        def get_held_tool(self):
            tool = st['indx_toolchanger'].tool
            return None, None if tool is None or tool < 0 else tool
    fil.printer.objects['indx_toolchanger'] = Changer()
    def update(printer=None):
        if printer is not None:
            gcode.run(printer.ran[-1])
        st['filaments'] = runner.Status(fil.get_status(0.))
    pick = printer.on['INDX_PICK_TOOL']
    def picked(printer):
        pick(printer)
        update()
    printer.on.update({'SET_FILAMENT': update, 'CLEAR_FILAMENT': update,
                       'INDX_PICK_TOOL': picked})
    printer.materials = fil
    for tool in range(8):
        fil._set(tool, names.get(tool, "PLA"))
        # (of a tool without filament nobody knows how far it is back)
        if names.get(tool) == "---":
            st['indx_auto_retract'].retracted[tool] = None
    update()
    return printer

# A variant of a material of the list is loaded under its own name and as
# what it is, and a change with no FILAMENT= gives a tool what it had (#357)
def test_material_variants():
    soft_feed = ["FORCE_MOVE STEPPER=extruder DISTANCE=15 VELOCITY=5"
                 " ACCEL=100", "G1 E25 F450"]
    with tempfile.TemporaryDirectory() as folder:
        for name, temp, soft in (("PETG-CF", 230, False),
                                 ("PCTG", 260, False),
                                 ("FLEX-85A", 240, True),
                                 ("TPU-95A", 240, True), ("TPU", 240, True),
                                 ("PLA+", 215, False)):
            for command in ("LOAD_FILAMENT TOOL=1 FILAMENT=" + name,
                            "LOAD_ALL TOOLS=1,2 FILAMENT=" + name,
                            "CHANGE_FILAMENT TOOL=1 FILAMENT=" + name,
                            "CHANGE_FILAMENT TOOL=1",
                            "CHANGE_ALL TOOLS=1,2 FILAMENT=" + name,
                            "CHANGE_ALL TOOLS=1,2"):
                noted = "FILAMENT=" not in command
                # (a load is one of empty tools here: a tool that has
                # filament is fed otherwise, test_load_meets_filament)
                empty = {1: "---", 2: "---"} if "LOAD" in command else {}
                printer = material_printer(folder,
                                           {1: name} if noted else empty)
                now = press(printer, command)
                if command.startswith("CHANGE"):
                    check("CLEAR_FILAMENT TOOL=1" in printer.ran
                          and ("G1 E-50 F600" in printer.ran)
                          == (noted and soft), "the unload of %s: %s"
                          % (command, printer.ran))
                    now = press(printer, now["Continue"])
                now = press(printer, now["Continue"])
                check("SET_FILAMENT TYPE=%s TOOL=1" % (name,) in printer.ran
                      and printer.materials.loaded[1] == name,
                      "%s of %s: %s" % (command, name, printer.ran))
                check("M109 S%.1f" % (temp,) in printer.ran
                      and all([line in printer.ran for line in soft_feed])
                      == soft, "the feed of %s, %s: %s"
                      % (name, command, printer.ran))
                if "ALL" not in command:
                    continue
                # (the other tool of the row)
                now = press(printer, now["Yes"])
                press(printer, now["Continue"])
                check(printer.materials.loaded[2] == ("PLA" if noted
                                                      else name),
                      "the next tool of %s: %s" % (command, printer.ran))
        # A tool with nothing noted
        printer = material_printer(folder, {1: "---"})
        now = press(printer, "CHANGE_FILAMENT TOOL=1")
        now = press(printer, now["Continue"])
        press(printer, now["Continue"])
        check("SET_FILAMENT TYPE=PLA TOOL=1" in printer.ran,
              "a change of an empty tool: %s" % (printer.ran,))

# ... and what is none is refused before anything, also when it is what a
# tool of the row has
def test_unknown_materials():
    with tempfile.TemporaryDirectory() as folder:
        for name in ("PPS", "EXAMPLE", "PA HT"):
            printer = material_printer(folder, {})
            for command in ("LOAD_FILAMENT TOOL=1", "LOAD_ALL TOOLS=1,2",
                            "CHANGE_FILAMENT TOOL=1", "CHANGE_ALL TOOLS=1,2",
                            "CHANGE_ALL"):
                untouched(printer, '%s FILAMENT="%s"' % (command, name),
                          "%s with %s" % (command, name),
                          "%s FILAMENT=%s: not " % (command.split()[0], name))
            untouched(printer, 'LOAD_FILAMENT TOOL=1 TYPE="%s"' % (name,),
                      "TYPE=" + name, "FILAMENT=%s: not " % (name,))
            check(set(printer.materials.loaded) == {"PLA"}, "what is noted")
        printer = material_printer(folder, {3: "PPS"})
        told = "tool 3 has 'PPS', which is not a material in [filaments]." \
            " Choose one from LIST_FILAMENTS"
        for command in ("CHANGE_FILAMENT TOOL=3", "CHANGE_ALL TOOLS=1,3",
                        "CHANGE_ALL TOOLS=1,2,3", "CHANGE_ALL"):
            untouched(printer, command, command + " with PPS in T3",
                      "%s: %s" % (command.split()[0], told))
        press(printer, "CHANGE_ALL TOOLS=1,3 FILAMENT=PETG")
        check("CLEAR_FILAMENT TOOL=3" in printer.ran, "CHANGE_ALL FILAMENT="
              ": %s" % (printer.ran,))
        # (a list of tools that is none is told as such)
        press(printer, "_CHANGE_ALL_ABORT")
        untouched(printer, "CHANGE_ALL TOOLS=1,9", "a tool 9",
              "each only once")
    # The buttons of an offer to load: one that is typed for a material that
    # is none leaves the offer, another one is taken
    printer = autoload_printer()
    insert(printer)
    offer = watch(printer)["PLA"]
    untouched(printer, offer.replace("=PLA", "=PPS"), "an offer, PPS",
              "FILAMENT=PPS: not a material")
    check(printer.status["gcode_macro AUTOLOAD"].asking == 1, "the offer")
    press(printer, offer.replace("=PLA", "=PETG-CF"))
    check("prompt_begin Load PETG-CF into tool 1" in " ".join(printer.ran),
          "an offer, PETG-CF: %s" % (printer.ran,))

# TEMP= is a temperature that the nozzle can be set to and that is hot
# enough to extrude, or nothing is done at all (#358)
def test_temperatures():
    commands = ("UNLOAD_FILAMENT", "PURGE_FILAMENT", "LOAD_FILAMENT",
                "CHANGE_FILAMENT")
    for command in commands:
        for temp in ("100", "169.9", "290.1", "400", "0", "-200", "nan",
                     "inf", "-inf", "hot", "", "2e9"):
            printer = unload_printer()
            untouched(printer, "%s TOOL=1 NOZZLE=0.25 TEMP=%s"
                      % (command, temp), "%s TEMP=%s" % (command, temp),
                      "%s TEMP=%s isn't valid. TEMP is the nozzle temperature"
                      " for the filament, from 170 to 290" % (command, temp))
        for temp in ("170", "215.5", "290"):
            printer = unload_printer()
            now = press(printer, "%s TOOL=1 TEMP=%s" % (command, temp))
            if command == "CHANGE_FILAMENT":
                now = press(printer, now["Continue"])
            if command in commands[2:]:
                press(printer, now["Continue"])
            check("M109 S%s" % (float(temp),) in printer.ran,
                  "%s TEMP=%s: %s" % (command, temp, printer.ran))
    # A load of a row: it is refused, and stays in the row
    for temp in ("100", "nan", "400"):
        loads = ["TOOL=1 FILAMENT=PLA TEMP=" + temp, "TOOL=2 FILAMENT=PLA"]
        printer = unload_printer()
        q = printer.status["gcode_macro _FILAMENT_QUEUE"]
        q['loads'] = list(loads)
        try:
            printer.run("_FILAMENT_QUEUE_NEXT")
            check(False, "a load of a row with TEMP=%s" % (temp,))
        except runner.Refused as e:
            check("170 to 290" in str(e) and not effects(printer)
                  and q.loads == loads and not printer.status[
                      "gcode_macro LOAD_FILAMENT"].active,
                  "a load of a row with TEMP=%s: %s, %s"
                  % (temp, e, printer.ran))

# The other filament commands: not in the print of a host either, before
# they pick, heat or move anything (#256); idle, they run
def test_other_filament_commands():
    for command in ("UNLOAD_FILAMENT TOOL=0", "CHANGE_FILAMENT TOOL=0",
                    "PURGE_FILAMENT TOOL=0", "UNLOAD_ALL TOOLS=0",
                    "CHANGE_ALL TOOLS=0"):
        for state in ("printing", "paused"):
            printer = unload_printer()
            host(printer, state)
            refused(printer, command, "%s, a host's print is %s"
                    % (command, state))
            check(printer.status['indx_toolchanger'].tool == 0,
                  "%s: the tool changed" % (command,))
        printer = unload_printer()
        printer.ran = []
        printer.run(command)
        check("G12 S90" in printer.ran, "%s without a print: %s"
              % (command, printer.ran))

def test_cold_pull():
    for state in ("printing", "paused"):
        what = "a host's print is %s" % (state,)
        printer = make()
        host(printer, state)
        refused(printer, "COLD_PULL TOOL=1", "COLD_PULL, " + what)
        runner.idle(printer)
        printer.run("COLD_PULL TOOL=1")
        cp = printer.status["gcode_macro COLD_PULL"]
        check(cp.step == "pick", "COLD_PULL after it: %s" % (printer.ran,))
        host(printer, state)
        refused(printer, "_COLD_PULL_PICK", "Continue, " + what)
        check(printer.status['indx_toolchanger'].tool == 0,
              "%s: the tool changed" % (what,))
        runner.idle(printer)
        printer.run("_COLD_PULL_PICK")
        check("INDX_PICK_TOOL TOOL=1 S=1" in printer.ran
              and cp.step == "filament", "Continue after it: %s"
              % (printer.ran,))
        host(printer, state)
        refused(printer, "_COLD_PULL_FILAMENT", "the next step, " + what)
        # Abort: heater, fan and motor current as they are
        host(printer, state)
        printer.run("_COLD_PULL_ABORT")
        check(not effects(printer) and cp.step == "none"
              and "left alone" in " ".join(printer.ran),
              "Abort, %s: %s" % (what, printer.ran))
    printer = make()
    printer.status["gcode_macro COLD_PULL"].update(step="flush", tool=0)
    printer.run("_COLD_PULL_ABORT")
    check("SET_INDX_TOOL_TEMPERATURE TOOL=0 TARGET=0" in printer.ran
          and "M107" in printer.ran, "Abort without a print: %s"
          % (printer.ran,))

# A print leaves its bed mesh loaded.  With a mesh a move of X or Y that
# g-code makes has a move of Z in it, and klippy refuses it while Z is not
# homed: this printer does as well.  A home of X and Y leaves the mesh.
def with_mesh(printer):
    st = printer.status
    st['bed_mesh'] = runner.Status(profile_name="default")
    def move(p):
        if (st['bed_mesh'].profile_name
                and 'z' not in st['toolhead'].homed_axes
                and re.search(r" [XY]", p.ran[-1])):
            raise runner.Refused("Must home axis first")
    def clear(p):
        st['bed_mesh']['profile_name'] = ""
    def home(p):
        axes = "xy" if " X" in p.ran[-1] else "xyz"
        st['toolhead']['homed_axes'] = "".join(sorted(
            set(st['toolhead'].homed_axes) | set(axes)))
    printer.on.update({'G1': move, 'BED_MESH_CLEAR': clear, 'G28': home})
    return printer

# The last step of a cold pull whose prompt waited until the idle timeout
# turned the motors off, with the mesh of a print still loaded: the way from
# the cleaner's exit to the line in front of the docks is a move of g-code,
# and Z is not homed any more (#549: "Must home axis first", and the tool
# stayed in the head)
def test_cold_pull_docks_with_a_mesh():
    cp = "gcode_macro COLD_PULL"
    for timeout in (False, True):
        printer = with_mesh(make())
        now = pull(printer, 1, 6)[-1]
        check(printer.status[cp].step == "dock"
              and printer.status['bed_mesh'].profile_name,
              "a cold pull up to its last step: %s" % (printer.ran,))
        if timeout:
            printer.status['toolhead']['homed_axes'] = ""
        try:
            press(printer, now["Continue"])
        except runner.Refused as e:
            check(False, "the last step of a cold pull, the mesh of a print"
                  " loaded, after the idle timeout: %s. It had sent %s"
                  % (e, effects(printer)))
        ran = effects(printer)
        check(printer.status[cp].step == "none" and ran[-2:] == [
                  "P0 S1 L0 D0", "M107"]
              and ("G28 X Y" in ran) == timeout
              and ("BED_MESH_CLEAR" in ran) == timeout
              and (not timeout or ran.index("G28 X Y")
                   < ran.index("BED_MESH_CLEAR") < ran.index("G1 Y2 F6000")),
              "the last step of a cold pull, idle timeout %s: %s"
              % (timeout, ran))

# What the cleanup after a cancel does when nothing came first
def cleaned(printer, vent=True):
    moves = effects(printer)
    check(any(line.startswith("G1 Z") for line in moves)
          and (("CHAMBER_VENT PRINT_END=1" in moves
                and "G1 X242.0 Y205.0 F10200" in moves) == vent),
          "the cleanup after a cancel: %s" % (printer.ran,))

def cancel(printer):
    printer.run("_AFTER_CANCEL")
    check("UPDATE_DELAYED_GCODE ID=_VENT_AFTER_CANCEL DURATION=1"
          in printer.ran, "_AFTER_CANCEL: %s" % (printer.ran,))
    printer.ran = []

def skipped(printer, why, what):
    printer.ran = []
    printer.run(printer.macros[CLEANUP])
    said = " ".join(printer.ran)
    check(not effects(printer) and "stay where they are" in said
          and why in said, "%s: %s" % (what, printer.ran))

def test_cancel():
    # An ordinary cancel, with a vent and without one
    for vent in (True, False):
        printer = make(vent=vent)
        cancel(printer)
        printer.run(printer.macros[CLEANUP])
        cleaned(printer, vent)
    # The timer waited behind a load, which now waits for the filament:
    # the head stays in the bin, with and without a vent.  Once the load
    # is over the next cancel cleans up again.
    for vent in (True, False):
        printer = make(vent=vent)
        cancel(printer)
        load(printer)
        skipped(printer, "a load", "behind a load, vent %s" % (vent,))
        check(("M870 C" in " ".join(printer.ran)) == vent,
              "the vent: %s" % (printer.ran,))
        printer.run("_LOAD_FILAMENT_ABORT")
        cancel(printer)
        printer.run(printer.macros[CLEANUP])
        cleaned(printer, vent)
    # ... or behind a print of a host, or of a file
    for state in ("printing", "paused"):
        printer = make()
        cancel(printer)
        host(printer, state)
        skipped(printer, "another print", "a host's print is " + state)
        printer = make(print_state=state)
        cancel(printer)
        skipped(printer, "another print", "a print is " + state)
    # ... or somebody's work at the head that waits for an answer
    for what, change in (
            ("a cold pull", lambda p: p.status[
                "gcode_macro COLD_PULL"].update(step="flush")),
            ("a filament change", lambda p: p.status[
                "gcode_macro CHANGE_FILAMENT"].update(waiting=True)),
            ("a calibration", lambda p: p.status[runner.CAL].update(
                step="docks")),
            ("a dock", lambda p: p.status['indx_toolchanger'].update(
                calibrating=2))):
        printer = make()
        cancel(printer)
        change(printer)
        skipped(printer, "waiting", what)
    # ... or the head is still in the dock that was calibrated by hand
    printer = make()
    cancel(printer)
    printer.status['indx_toolchanger'].real.head_in_dock = 2
    skipped(printer, "because the head may still be in dock 2.", "in a dock")
    # The print that was cancelled is no other print (#260): one of a
    # host still runs out its last moves (print_active), or an idle host
    # polls beside a print of a file that was cancelled.  A print that
    # begins within that second is another.
    for what, state in (("a host's print", "standby"),
                        ("a file, a host polls", "cancelled")):
        printer = make()
        host(printer, "printing")
        printer.status['print_stats']['state'] = (
            "printing" if state == "cancelled" else "standby")
        cancel(printer)
        printer.status['print_stats']['state'] = state
        printer.run(printer.macros[CLEANUP])
        check("another print" not in " ".join(printer.ran),
              "%s, cancelled: %s" % (what, printer.ran))
        cleaned(printer)
    printer = make()
    host(printer, "printing")
    printer.run("_AFTER_CANCEL")
    check("HOST_PRINT STATE=end" in printer.ran,
          "the host's print is not ended: %s" % (printer.ran,))
    for what, start in (
            ("of a host", lambda p: host(p, "printing")),
            ("of a file", lambda p: p.status['print_stats'].update(
                state="printing", job_count=1))):
        printer = make()
        host(printer, "printing")
        cancel(printer)
        start(printer)
        skipped(printer, "another print", "a new print " + what)
    # (a print that stopped with an error: not kept for the next cancel)
    printer = make()
    printer.status["gcode_macro _AFTER_CANCEL"]['failed'] = True
    cancel(printer)
    load(printer)
    skipped(printer, "a load", "an error, behind a load")
    check(not printer.status["gcode_macro _AFTER_CANCEL"].failed,
          "the error is kept: %s" % (printer.ran,))

# A print that is cancelled before it has homed Z, with the mesh of the
# print before it still loaded (the start of a print homes X and Y, opens
# the vent, picks its tool and only then homes Z): the head goes to the back
# after the vent is closed, by a move of g-code (#549).  And so do the other
# macros that move with X and Y homed only.
def test_moves_with_a_mesh():
    printer = with_mesh(make())
    printer.status['toolhead']['homed_axes'] = "xy"
    cancel(printer)
    try:
        printer.run(printer.macros[CLEANUP])
    except runner.Refused as e:
        check(False, "the cleanup after a cancel, Z not homed and a mesh"
              " loaded: %s. It had sent %s" % (e, effects(printer)))
    ran = effects(printer)
    check(ran[-2:] == ["G1 X242.0 Y205.0 F10200",
                       "RESTORE_GCODE_STATE NAME=_CLOSE_VENT_AFTER_CANCEL"]
          and "CHAMBER_VENT PRINT_END=1" in ran
          and ran.index("BED_MESH_CLEAR") < ran.index(
              "G1 X242.0 Y205.0 F10200")
          and not [line for line in ran if line.startswith("G1 Z")],
          "the cleanup after a cancel, Z not homed and a mesh loaded: %s"
          % (ran,))
    # (with Z homed the mesh stays: the bed goes down by it)
    printer = with_mesh(make())
    cancel(printer)
    printer.run(printer.macros[CLEANUP])
    cleaned(printer)
    check("BED_MESH_CLEAR" not in printer.ran, "the mesh of a print that is"
          " cancelled with Z homed: %s" % (printer.ran,))
    for command in ("UNLOAD_FILAMENT TOOL=1", "LOAD_FILAMENT TOOL=1",
                    "CHANGE_FILAMENT TOOL=1", "PURGE_FILAMENT TOOL=1",
                    "UNLOAD_ALL TOOLS=1,2", "CHANGE_ALL TOOLS=1,2"):
        printer = with_mesh(unload_printer())
        printer.status['toolhead']['homed_axes'] = ""
        try:
            press(printer, command)
        except runner.Refused as e:
            check(False, "%s, Z not homed and a mesh loaded: %s. It had"
                  " sent %s" % (command, e, effects(printer)))
        check("G28 X Y" in printer.ran and "BED_MESH_CLEAR" in printer.ran,
              "%s, Z not homed and a mesh loaded: %s"
              % (command, printer.ran))

# The Close of a message about a print that was paused (filament that is
# stuck, a tool that feeds nothing, the fan of the heat break) closes that
# message, and no question that came after it
def test_close_of_a_message():
    for command, close in (
            ("_FILAMENT_STUCK TOOL=0", "_FILAMENT_STUCK_CLOSE"),
            ("_FILAMENT_EMPTY TOOL=0", "_FILAMENT_STUCK_CLOSE"),
            ("_HEATBREAK_FAN_STALLED", "_HEATBREAK_FAN_CLOSE")):
        def message():
            printer = make()
            printer.status['toolhead']['extruder'] = "extruder"
            printer.run(command)
            button = buttons(printer)["Close"]
            check(re.match(close + r" WARNING=\d+$", button), "%s: %s"
                  % (command, button))
            printer.ran = []
            return printer, button
        def stays(printer, line, what):
            printer.ran = []
            try:
                printer.run(line)
            except runner.Refused as e:
                check("earlier message" in str(e) and not printer.ran,
                      "%s: %s, %s" % (what, e, printer.ran))
                return
            check(False, "%s was taken: %s" % (what, printer.ran))
        ends = ['RESPOND TYPE=command MSG="action:prompt_end"']
        for typed in (False, True):
            printer, button = message()
            printer.run(close if typed else button)
            check([line for line in printer.ran if "prompt" in line] == ends,
                  "%s: %s" % (button, printer.ran))
        # What the lines of a host change that run before the pause: whether
        # the nozzle is on, and the number of the last question
        for target in (0., 215.):
            printer = make()
            printer.status['toolhead']['extruder'] = "extruder"
            printer.status['extruder']['target'] = 215. - target
            printer.status["gcode_macro RESUME"] = runner.Status()
            def pause(p):
                printer.status['extruder']['target'] = target
                printer.variables['question_asked'] = 41
            printer.on['PAUSE'] = pause
            printer.run(command)
            check(buttons(printer)["Close"] == close + " WARNING=42"
                  and printer.variables['question_asked'] == 42,
                  "%s, after a question: %s" % (command, printer.ran))
            if "FAN" in command:
                check(("M104 S0" in printer.ran) == (target > 0.),
                      "%s, %.0f C at the pause: %s"
                      % (command, target, printer.ran))
        # A later message, or a question
        printer, button = message()
        printer.run(command)
        stays(printer, button, "%s of an earlier message" % (button,))
        for typed in (False, True):
            printer, button = message()
            printer.status["gcode_macro COLD_PULL"].update(step="flush")
            stays(printer, close if typed else button, "%s at a question"
                  % (button,))

# A pause of klippy with no print (PAUSE at idle, #262): the head is not
# taken, and the refusal says how to end that pause
def test_bare_pause():
    hint = (" (there's no print, but the printer is still paused: run"
            " CANCEL_PRINT or CLEAR_PAUSE to end that)")
    for command in ("LOAD_FILAMENT TOOL=1", "COLD_PULL TOOL=1"):
        printer = make()
        printer.status['indx_toolchanger'].update(
            print_active=True, pause_without_print=True, pause_hint=hint)
        printer.status['pause_resume']['is_paused'] = True
        try:
            printer.run(command)
        except runner.Refused as e:
            check(str(e).endswith(hint) and not effects(printer),
                  "%s: %s" % (command, e))
        else:
            check(False, "%s was taken: %s" % (command, printer.ran))
    # (and in a print, nothing more is said)
    printer = make()
    host(printer, "paused")
    try:
        printer.run("LOAD_FILAMENT TOOL=1")
    except runner.Refused as e:
        check("CLEAR_PAUSE" not in str(e), "a print's pause: %s" % (e,))

# Klipper was restarted: the macros count from the start again, and only the
# saved variables are as they were
def restarted(printer, make=unload_printer):
    new = make()
    new.variables.update(printer.variables)
    return new

# The buttons of each kind of question, on a screen that kept them over a
# restart of Klipper: of the first question before it, at the first one after
# it, for the same tool and for another one (#351)
def test_buttons_after_a_restart():
    def steps(command, prompts):
        def ask(printer, tool):
            now = press(printer, command % (tool,))
            for i in range(prompts):
                now = press(printer, now["Continue"])
            return now
        return ask
    def release(printer, tool):
        printer.status['indx_head']['nozzle_present'] = "present"
        printer.status['indx_toolchanger']['tool'] = tool
        return press(printer, "INDX_RELEASE_NOZZLE")
    kinds = [("LOAD_FILAMENT TOOL=%d", 2), ("LOAD_ALL TOOLS=%d,3", 2),
             ("CHANGE_FILAMENT TOOL=%d", 2), ("CHANGE_ALL TOOLS=%d,3", 2),
             ("COLD_PULL TOOL=%d", len(PULL_STEPS) - 1)]
    asks = [(command % (1,), i, steps(command, i))
            for command, prompts in kinds for i in range(prompts)]
    asks.append(("INDX_RELEASE_NOZZLE", 0, release))
    count = 0
    for command, prompts, ask in asks:
        for tool in (2, 1):
            what = "prompt %d of %s before a restart, with T%d after it" % (
                prompts + 1, command, tool)
            before = unload_printer()
            stale = dict((label, c) for label, c in ask(before, 1).items()
                         if c.startswith("_"))
            printer = restarted(before)
            # (nothing is asked yet)
            for label, c in stale.items():
                untouched(printer, c, "%s, %s, nothing asked"
                          % (label, what), "an earlier")
            now = ask(printer, tool)
            check(set(stale) <= set(now), "%s: %s, %s" % (what, stale, now))
            for label, c in stale.items():
                check(c != now[label], "the same button, " + what)
                untouched(printer, c, "%s, %s" % (label, what), "an earlier")
                count += 1
            # The current ones do what they say
            for label in stale:
                printer = restarted(before)
                press(printer, ask(printer, tool)[label])
                check("prompt_end" in " ".join(printer.ran),
                      "%s now, %s: %s" % (label, what, printer.ran))
    # An offer to load
    before = autoload_printer()
    insert(before)
    stale = watch(before)
    printer = restarted(before, autoload_printer)
    insert(printer)
    now = watch(printer)
    check(sorted(now) == ["Not now", "PETG", "PLA"] == sorted(stale)
          and not set(now.values()) & set(stale.values()),
          "the offers: %s, %s" % (stale, now))
    untouched(printer, stale["PLA"], "PLA before a restart", "has expired")
    before = state(printer)
    press(printer, stale["Not now"])
    check(not printer.ran and state(printer) == before,
          "Not now before a restart: %s" % (printer.ran,))
    press(printer, now["PETG"])
    check("prompt_begin Load PETG into tool 1" in " ".join(printer.ran),
          "PETG after a restart: %s" % (printer.ran,))
    check(count >= 40, "%d buttons only" % (count,))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
