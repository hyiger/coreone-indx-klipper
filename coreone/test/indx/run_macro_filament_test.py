#!/usr/bin/env python3
# Run the macros for filament (coreone/macros) in a simulated print
#
# The print of coreone/test/indx/run_print_test.py - two tools, three
# layers, filament that the simulated machine follows - with the macros
# of the printer's own config: in the second layer the filament of the
# tool that prints is changed with M600, the prompts are answered as a
# user would, and the print goes on.  What counts: no nozzle through a
# wall, no filament anywhere but on the print and in the waste bin, and
# each tool prints what the file has for it.
#
# PAUSE and RESUME are those of mainsail.cfg, which is here as it is in
# https://github.com/mainsail-crew/mainsail-config (commit ff3869a).
#
#   run_macro_filament_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, shutil, sys, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
MACRO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", "macros"))
MAINSAIL_CFG = os.path.join(TEST_DIR, "mainsail.cfg")
sys.path.insert(0, TEST_DIR)
import run_filament_test, run_print_test, run_toolchanger_test
from run_tool_offset_test import LATE_GAP
from run_sim_test import OWN_MACRO, Session, check, wait_for
from run_toolchanger_test import near
from run_filament_test import MELT_TEMP, PURGE, SOFT_TEMP
from run_print_test import PRINT_FILE, PRINT_TOOLS, BOX_SIZE, PRINT_CENTER

# The idle timeout of the test, and how far a new filament that was
# pushed in up to the drive gears is from the tip of the nozzle (what a
# load feeds before it purges)
IDLE_TIMEOUT = 20.
NEW_FILAMENT_BACK = 40.
# (what a cancelled print runs is run_macro_cancel_test.py's)
USER_CANCEL = 'variable_user_cancel_macro: "_AFTER_CANCEL"'
# How the Z home of a print ends when the load cell samples came late
# (see LATE_SAMPLES of run_tool_offset_test.py)
LATE_HOME = "Error during homing probe: Trigger analog error: MONITOR"
MAINSAIL = ("gcode_macro PAUSE", "gcode_macro RESUME",
            "gcode_macro _TOOLHEAD_PARK_PAUSE_CANCEL",
            "gcode_macro _CLIENT_EXTRUDE", "gcode_macro _CLIENT_RETRACT",
            "gcode_macro _CLIENT_LINEAR_MOVE")
# A mesh as a print leaves it: of the whole bed, which is 0.3 mm lower at the
# back than at the front here.  (The "slope" of sim_toolchanger.cfg is flat
# where the head passes the waste bin.)
MESH_PROFILE = """
[bed_mesh tilt]
version: 1
points:
    0.0, 0.0, 0.0
    -0.15, -0.15, -0.15
    -0.3, -0.3, -0.3
x_count: 3
y_count: 3
mesh_x_pps: 0
mesh_y_pps: 0
algo: direct
tension: 0.2
min_x: 10
max_x: 240
min_y: 10
max_y: 195
"""

def sections(path, names=None):
    with open(path) as f:
        text = f.read()
    res = []
    for part in re.split(r'(?m)^(?=\[)', text):
        m = re.match(r'\[([^\]]+)\]', part)
        if m and (names is None or m.group(1).strip() in names):
            res.append(part.rstrip() + "\n\n")
    return "".join(res)

def build_config(cfg):
    cfg = run_print_test.build_config(cfg)
    extra = sections(MAINSAIL_CFG, MAINSAIL)
    extra += sections(os.path.join(MACRO_DIR, "client.cfg")).replace(
        USER_CANCEL, 'variable_user_cancel_macro: ""')
    extra += sections(os.path.join(MACRO_DIR, "filament.cfg"))
    for name in ("autoload.cfg", "wastebin.cfg", "print_delay.cfg",
                 "cold_pull.cfg"):
        extra += sections(os.path.join(MACRO_DIR, name))
    idle = sections(os.path.join(MACRO_DIR, "idle_timeout.cfg"))
    check(idle.count("[idle_timeout]\n") == 1, "idle_timeout.cfg changed")
    extra += idle.replace("[idle_timeout]\n", "[idle_timeout]\ntimeout: %d\n"
                          % (IDLE_TIMEOUT,))
    if "[respond]" not in cfg:
        extra += "[respond]\n"
    check(all(["[%s]" % (n,) in extra for n in MAINSAIL])
          and "[gcode_macro M600]" in extra
          and "[gcode_macro _CLIENT_VARIABLE]" in extra,
          "a macro is missing")
    return cfg + "\n" + extra + "\n" + OWN_MACRO + MESH_PROFILE

# What a button of an M600 prompt sends: the command, and the pause, the
# print and the number of the change that showed it (#227, #274, #363)
def button(api, name):
    m = api.query("gcode_macro M600")
    return "%s PAUSE=%d JOB=%d CHANGE=%d" % (name, m['pause'], m['job'],
                                             m['change'])

class M600Session(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

class Tests(run_print_test.Tests):
    def __init__(self, args, workdir):
        run_filament_test.Tests.__init__(self, args, workdir,
                                         session_class=M600Session)
        import run_bed_test, threading
        self.machine.bed_shape = run_bed_test.bed_shape
        self.bed_stop = threading.Event()
        self.bed_thread = None
        self.print_time = 0.
    # The load cell sees the filament being pushed, as in test_print: a
    # tool whose purge pulls at nothing pauses the print (#421)
    def feel_filament(self, feel=True):
        if feel:
            self.machine.set_nozzle_pressure(run_print_test.PRESSURE_TAU,
                                             run_print_test.PULL_COUNTS)
        else:
            self.machine.set_nozzle_pressure(None)
    def m600(self):
        return self.session.api.query("gcode_macro M600")
    def retracted(self, tool):
        return self.session.api.query("indx_auto_retract")['retracted'][tool]
    # What each tool has ('' for none: "---" in [filaments])
    def loaded(self):
        return [("" if name == "---" else name) for name
                in self.session.api.query("filaments")['loaded']]
    def queue(self):
        return self.session.api.query("gcode_macro _FILAMENT_QUEUE")
    def waiting(self):
        return self.session.api.query("gcode_macro LOAD_FILAMENT")
    # A new filament, pushed in up to the drive gears
    def push_filament(self, tool):
        machine = self.machine
        machine.set_filament(tool, MELT_TEMP, SOFT_TEMP)
        with machine.lock:
            machine.get_filament(tool).retracted = NEW_FILAMENT_BACK
    # The prompts of a row of loads, answered one after another
    def answer_loads(self, tools):
        api, machine = self.session.api, self.machine
        for i, tool in enumerate(tools):
            w = self.waiting()
            check(w['waiting'] and w['tool'] == tool
                  and self.changer()['tool'] == tool
                  and len(self.queue()['loads']) == len(tools) - i - 1,
                  "the load of tool %d does not wait: %s, queue %s, tool %s"
                  % (tool, w, self.queue(), self.changer()['tool']))
            self.check_clean()
            # (the first one: not pushed in as far as the drive gears,
            # nothing comes out - and once more)
            self.push_filament(tool)
            if not i:
                with machine.lock:
                    machine.get_filament(tool).retracted = 120.
            fill = machine.bin_fill
            api.gcode_ok("_LOAD_FILAMENT_RUN", 500.)
            w = self.waiting()
            check(w['check'] and not w['waiting']
                  and self.changer()['tool'] == tool
                  and self.sim.target > MELT_TEMP
                  and (machine.bin_fill == fill) == (not i),
                  "after the feed of tool %d: %s, tool %s, nozzle target %s,"
                  " %.1fmm came out" % (tool, w, self.changer()['tool'],
                                        self.sim.target,
                                        machine.bin_fill - fill))
            self.check_clean()
            if not i:
                self.push_filament(tool)
                api.gcode_ok("_LOAD_FILAMENT_AGAIN", 500.)
                check(self.waiting()['check'] and machine.bin_fill - fill > 20.,
                      "after feeding again: %s, %.1fmm came out"
                      % (self.waiting(), machine.bin_fill - fill))
                self.check_clean()
            api.gcode_ok("_LOAD_FILAMENT_DONE", 300.)
            check(self.loaded()[tool] == "PLA"
                  and machine.get_filament(tool).retracted > 7.9,
                  "after the load of tool %d: %s, filament %.2fmm back"
                  % (tool, self.loaded(), machine.get_filament(tool).retracted))
            self.check_clean()
        check(not self.waiting()['waiting'] and not self.waiting()['check']
              and not self.queue()['loads']
              and self.changer()['tool'] == -1,
              "after the loads: %s, queue %s, tool %s"
              % (self.waiting(), self.queue(), self.changer()['tool']))
    def test_filament_macros(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        tools = list(PRINT_TOOLS)
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=WASTEBIN VARIABLE=interval"
                     " VALUE=2")
        pos = api.output_pos()
        # What is refused
        for script, want in (("PURGE_FILAMENT TOOL=9", "0 to 7"),
                             ("PURGE_FILAMENT TOOL=0 LENGTH=500", "1 to 100"),
                             ("PURGE_FILAMENT TOOL=5", "has no filament"),
                             ("UNLOAD_ALL TOOLS=0,x", "each only once"),
                             ("LOAD_ALL TOOLS=0,0", "each only once"),
                             ("LOAD_ALL TOOLS=0 FILAMENT=WOOD", "not a material"),
                             ("_LOAD_FILAMENT_DONE", "No load is waiting"),
                             ("_LOAD_FILAMENT_AGAIN", "No load is waiting"),
                             ("_CHANGE_ALL_LOAD", "No filament change of"
                                                  " several")):
            err = api.gcode(script, 60.)
            check(err is not None and want in err,
                  "'%s': %s" % (script, err))
        self.check_clean()
        # Which filament a tool has: named with G-code's quoting, in the
        # status and kept in save_variables (filament_spool_test.py has
        # the rest)
        t = tools[0]
        api.gcode_ok('SET_FILAMENT TOOL=%d TYPE=%s VENDOR="Examplevendor"'
                     ' NAME="Examplevendor PLA Ocean Blue" COLOR=1F5FA8'
                     ' FILAMENT_ID=f-1 SPOOL_ID=s-1' % (t, run_filament_test.FILAMENT))
        spool = {'vendor': 'Examplevendor', 'name': 'Examplevendor PLA Ocean Blue',
                 'color': '#1f5fa8', 'filament_id': 'f-1', 'spool_id': 's-1'}
        # (without the count of its changes)
        slot = lambda: dict([(k, v) for k, v in api.query("filaments")[
            'slots'][t].items() if k != 'changes'])
        kept = lambda: api.query("save_variables")['variables'].get(
            'fil_spool%d' % (t,))
        check(slot() == dict(spool, material=run_filament_test.FILAMENT)
              and kept() == spool,
              "the spool of tool %d: %s, kept %s" % (t, slot(), kept()))
        # A purge: what it takes into the bin, and the tool back in its dock
        pos = api.output_pos()
        fill = machine.bin_fill
        api.gcode_ok("PURGE_FILAMENT TOOL=0 LENGTH=30", 500.)
        purged = machine.bin_fill - fill
        back = machine.get_filament(0).retracted
        check(29.5 < purged < 40. and 7.9 < back < 8.1
              and self.changer()['tool'] == -1 and sim.target == 0
              and machine.spilled == 0.,
              "PURGE_FILAMENT: %.1fmm in the bin, the filament %.2fmm back,"
              " tool %s, nozzle target %s, %.2fmm spilled"
              % (purged, back, self.changer()['tool'], sim.target,
                 machine.spilled))
        self.check_clean()
        # (25mm are 8.6 of what the count of the waste bin goes by, and
        # the ram of the printer's retraction after the purge is 2.8)
        count = lambda: api.query("save_variables")['variables'].get(
            'wastebin_fill', 0.)
        purge = 30. / 25. * 8.6 + 2.8
        wait_for(lambda: abs(count() - purge) < 0.11, 10.,
                 "the purge and its ram to be counted (%s)" % (count(),))
        # All tools that have filament are unloaded
        api.gcode_ok("UNLOAD_ALL", 900.)
        # (the ram of an unload pushes 19mm into the bin)
        rams = len(tools) * 19. / 25. * 8.6
        wait_for(lambda: abs(count() - purge - rams) < 0.11 * len(tools),
                 10., "the rams of %d unloads to be counted (%s, %s before)"
                 % (len(tools), count(), purge))
        head = api.query("gcode_move")['gcode_position'][:2]
        check(not any(self.loaded()) and self.changer()['tool'] == -1
              and all([machine.get_filament(t).retracted > 50. for t in tools])
              and abs(head[0] - 125.) < 0.1 and abs(head[1] - 190.) < 0.1,
              "after UNLOAD_ALL: %s, tool %s, filaments %s back, head at %s"
              % (self.loaded(), self.changer()['tool'],
                 [machine.get_filament(t).retracted for t in tools], head))
        self.check_clean()
        # A soft filament: fed slowly, never pulled back by the printer,
        # and out of the nozzle again in one slow pull of 50 mm (the
        # speeds: soft_filament_test.py)
        fill = machine.bin_fill
        api.gcode_ok("LOAD_FILAMENT TOOL=%d FILAMENT=TPU" % (t,), 500.)
        self.push_filament(t)
        api.gcode_ok("_LOAD_FILAMENT_RUN", 500.)
        api.gcode_ok("_LOAD_FILAMENT_DONE", 300.)
        fed = machine.bin_fill - fill
        back = machine.get_filament(t).retracted
        check(api.query("filaments")['loaded'][t] in ("TPU", "FLEX")
              and abs(fed - PURGE) < 3. and back < 1.
              and self.changer()['tool'] == -1,
              "after the load of TPU: %s, %.1fmm in the bin, the filament"
              " %.2fmm back" % (self.loaded(), fed, back))
        self.check_clean()
        fill = machine.bin_fill
        api.gcode_ok("UNLOAD_FILAMENT TOOL=%d" % (t,), 500.)
        out = machine.bin_fill - fill
        soft = machine.get_filament(t).retracted
        check(not any(self.loaded()) and abs(soft - 55.) < 1.
              and 1. < out < 4. and self.changer()['tool'] == -1,
              "after the unload of TPU: %s, %.1fmm in the bin, the filament"
              " %.2fmm back" % (self.loaded(), out, soft))
        self.check_clean()
        # ... and loaded again, one after another
        api.gcode_ok("LOAD_ALL TOOLS=%s" % (",".join(map(str, tools)),), 500.)
        self.answer_loads(tools)
        # (a tool that was loaded again has a spool that nobody named)
        check(slot()['spool_id'] is None and kept() is None,
              "the spool of tool %d after its load: %s, kept %s" % (t, slot(), kept()))
        # The two in one
        api.gcode_ok("CHANGE_ALL", 900.)
        q = self.queue()
        check(q['waiting'] and len(q['loads']) == len(tools)
              and not any(self.loaded()) and self.changer()['tool'] == -1,
              "after CHANGE_ALL: queue %s, %s" % (q, self.loaded()))
        self.check_clean()
        api.gcode_ok("_CHANGE_ALL_LOAD", 500.)
        self.answer_loads(tools)
        out = api.output_since(pos)
        check("!!" not in out and "Unknown command" not in out,
              "errors:\n%s" % ("\n".join([l for l in out.split("\n")
                                           if "!!" in l or "Unknown" in l]),))
        print("     PURGE_FILAMENT LENGTH=30: %.1fmm in the bin; UNLOAD_ALL,"
              " LOAD_ALL and CHANGE_ALL of tools %s" % (purged, tools))
    def test_m600(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        path = os.path.join(TEST_DIR, PRINT_FILE)
        shutil.copy(path, os.path.join(self.gcode_dir, PRINT_FILE))
        want_printed, want_purged, want_changes = run_print_test.read_print(
            path)
        stats = self.changer()['stats']
        # Without a print it is refused
        err = api.gcode("M600")
        check(err is not None and "CHANGE_FILAMENT" in err,
              "M600 without a print: %s" % (err,))
        pos = api.output_pos()
        self.feel_filament()
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=%s" % (PRINT_FILE,), 30.)
        # The second layer, a tool over its box
        x0 = PRINT_CENTER[0] - BOX_SIZE[0]
        y0 = PRINT_CENTER[1] - .5 * BOX_SIZE[1]
        def in_layer():
            # (a print that paused by itself gets there no more)
            check(self.print_state() != "paused", "the print paused before"
                  " the second layer: %s" % (api.print_report(),))
            if self.print_state() != "printing":
                return False
            x, y, z = api.query("gcode_move")['gcode_position'][:3]
            return (0.35 < z < 0.45 and self.changer()['tool'] in PRINT_TOOLS
                    and x0 < x < x0 + 2. * BOX_SIZE[0]
                    and y0 < y < y0 + BOX_SIZE[1])
        # Another tool than the one in the head, and what is no tool: the
        # print goes on as if nothing had been sent
        for script, want in (("M600 TOOL=5", "tool 5 is not in the head"),
                             ("M600 TOOL=", "0 to 7"),
                             ("M600 TOOL=A", "0 to 7"),
                             ("M600 TOOL=-1", "0 to 7")):
            for i in range(5):
                wait_for(in_layer, 1200., "the second layer", api)
                err = api.gcode(script, 60.)
                check(err is not None, "'%s' was not refused" % (script,))
                if "no tool in the head" not in err:
                    break
                time.sleep(1.)
            check(want in err, "'%s': %s" % (script, err))
            check(self.print_state() == "printing"
                  and self.m600()['step'] == ""
                  and not api.query("pause_resume")['is_paused'],
                  "after '%s': print '%s', %s"
                  % (script, self.print_state(), self.m600()))
        self.check_clean()
        tool = None
        # (as the touchscreen sends it: for the tool that is in the head
        # when somebody asks)
        for i in range(5):
            wait_for(in_layer, 1200., "the second layer", api)
            before = api.query("gcode_move")['gcode_position'][:3]
            asked = self.changer()['tool']
            # (from here: the errors before it were wanted)
            pos = api.output_pos()
            err = api.gcode("M600 TOOL=%d" % (asked,), 400.)
            if err is None:
                check(self.m600()['tool'] == asked,
                      "M600 TOOL=%d changed tool %s"
                      % (asked, self.m600()['tool']))
                break
            check("no tool in the head" in err or "not in the head" in err,
                  "M600 failed: %s" % (err,))
            time.sleep(3.)
        check(err is None, "M600 failed five times: %s" % (err,))
        m = self.m600()
        tool = m['tool']
        temp = m['temp']
        check(self.print_state() == "paused" and m['step'] == "unloaded"
              and tool in PRINT_TOOLS and self.changer()['tool'] == tool,
              "after M600: print '%s', %s" % (self.print_state(), m))
        self.check_clean()
        out = api.output_since(pos)
        check("action:prompt_show" in out
              and "|%s|" % (button(api, "_PRINT_CHANGE_LOAD"),) in out
              and "!!" not in out and "Unknown command" not in out, "the prompt of the unload:\n%s"
              % (out[-1500:],))
        filament = machine.get_filament(tool)
        unloaded_back = filament.retracted
        bin_after_unload = machine.bin_fill
        check(unloaded_back > 50. and self.retracted(tool) is None
              and sim.target == round(temp) and temp > MELT_TEMP,
              "after the unload: filament %.1fmm back (klippy: %s), nozzle"
              " target %s, the print had %s"
              % (unloaded_back, self.retracted(tool), sim.target, temp))
        # A step that is not due is refused, and M600 shows the prompt
        # again
        err = api.gcode("_PRINT_CHANGE_RESUME")
        check(err is not None and "No filament change is waiting" in err,
              "_PRINT_CHANGE_RESUME before the load: %s" % (err,))
        # ... and not for another tool
        other = [t for t in PRINT_TOOLS if t != tool][0]
        err = api.gcode("M600 TOOL=%d" % (other,), 30.)
        check(err is not None and "tool %d is not in the head" % (other,) in err
              and self.m600()['step'] == "unloaded",
              "M600 TOOL=%d while tool %d waits: %s, %s"
              % (other, tool, err, self.m600()))
        # (what follows is looked at from here: those errors were wanted)
        for script in ("M600", "M600 TOOL=%d" % (tool,)):
            pos = api.output_pos()
            api.gcode_ok(script, 30.)
            check(api.output_since(pos).count("action:prompt_show") == 1
                  and self.m600()['step'] == "unloaded",
                  "%s again: %s" % (script, self.m600(),))
        # The user takes long: the nozzle is switched off, the bed and
        # the motors are not
        bed_target = api.query("heater_bed")['target']
        wait_for(lambda: sim.target == 0, IDLE_TIMEOUT + 15.,
                 "the nozzle to be switched off", api)
        check(api.query("heater_bed")['target'] == bed_target > 0.
              and machine.motors_enabled()
              and self.print_state() == "paused"
              and api.query("toolhead")['homed_axes'] == "xyz",
              "after the idle timeout: bed %s (was %s), motors %s"
              % (api.query("heater_bed")['target'], bed_target,
                 machine.motors_enabled()))
        # The new filament, up to the drive gears
        machine.set_filament(tool, MELT_TEMP, SOFT_TEMP)
        with machine.lock:
            machine.get_filament(tool).retracted = NEW_FILAMENT_BACK
        # (the spool that the tool had: another one goes in, #197)
        api.gcode_ok("SET_FILAMENT_SPOOL TOOL=%d SPOOL_ID=old-spool" % (tool,))
        material = api.query("filaments")['slots'][tool]['material']
        changes = api.query("filaments")['slots'][tool]['changes']
        api.gcode_ok(button(api, "_PRINT_CHANGE_LOAD"), 400.)
        m = self.m600()
        filament = machine.get_filament(tool)
        now = api.query("filaments")['slots'][tool]
        check(now['spool_id'] is None and now['material'] == material
              and now['changes'] > changes,
              "the spool after the change: %s" % (now,))
        check(m['step'] == "loaded" and sim.target == round(temp)
              and filament.retracted < 0.01,
              "after the load: %s, nozzle target %s, filament %.2fmm back"
              % (m, sim.target, filament.retracted))
        self.check_clean()
        loaded_bin = machine.bin_fill
        check(abs(loaded_bin - bin_after_unload - 25.) < 0.5,
              "the load purged %.1fmm" % (loaded_bin - bin_after_unload,))
        api.gcode_ok(button(api, "_PRINT_CHANGE_PURGE"), 120.)
        check(self.m600()['step'] == "loaded"
              and abs(machine.bin_fill - loaded_bin - 25.) < 0.5,
              "a purge more: %s, %.1fmm"
              % (self.m600(), machine.bin_fill - loaded_bin))
        self.check_clean()
        back = m['back']
        api.gcode_ok(button(api, "_PRINT_CHANGE_RESUME"), 120.)
        check(self.m600()['step'] == "", "after the resume: %s"
              % (self.m600(),))
        wait_for(lambda: self.print_state() != "paused", 30.,
                 "the print to go on", api)
        self.check_clean()
        wait_for(lambda: self.print_state() != "printing", 1200.,
                 "the print to end", api)
        out = api.output_since(pos)
        check(self.print_state() == "complete" and "!!" not in out
              and "Unknown command" not in out,
              "the print ended as '%s':\n%s"
              % (self.print_state(), out[-2000:]))
        api.gcode_ok("M400")
        self.feel_filament(False)
        self.check_clean()
        for tool_ in PRINT_TOOLS:
            printed = machine.printed.get(tool_, 0.)
            want = want_printed[tool_]
            check(abs(printed - want) <= max(0.5, 0.01 * want),
                  "tool %d printed %.2fmm of filament, the file has %.2fmm"
                  % (tool_, printed, want))
        top = max(machine.print_top.values())
        check(abs(top - BOX_SIZE[2]) < 0.1,
              "the print is %.3fmm high and not %.2f" % (top, BOX_SIZE[2]))
        check(machine.spilled == 0.,
              "%.2fmm of filament are somewhere else than on the print or"
              " in the waste bin" % (machine.spilled,))
        status = self.changer()
        check(status['stats']['failed_changes'] == stats['failed_changes'],
              "tool changes failed: %s" % (status['stats'],))
        # What the print took into the bin was counted
        time.sleep(4.)
        counted = api.query("save_variables")['variables'].get(
            'wastebin_fill', 0.)
        check(counted >= want_changes, "the waste bin's count is %s after %d"
              " tool changes" % (counted, want_changes))
        self.bin_count = counted
        print("     M600 of tool %d from %s: unloaded %.1fmm back, %.1fmm"
              " pulled back before the print went on; printed %s (the file:"
              " %s), %.1fmm in the waste bin (the file purges %.1fmm)"
              % (tool, tuple(round(v, 2) for v in before), unloaded_back,
                 back,
                 ", ".join(["%.2f" % (machine.printed[t],)
                            for t in PRINT_TOOLS]),
                 ", ".join(["%.2f" % (want_printed[t],)
                            for t in PRINT_TOOLS]),
                 machine.bin_fill, sum(want_purged.values())))
    # What the machine complains of, without filament that came out of a
    # nozzle over the bed (a cold pull flushes there)
    def check_no_contact(self, what):
        violations = self.machine.take_violations()
        bad = [v for v in violations
               if not v.startswith("filament was extruded")]
        check(not bad, "%s: %s" % (what, "; ".join(bad)))
        return violations
    # A print that ended in its Z home because the simulation was too
    # slow: the probe gave up on load cell samples that came late while
    # the simulated head was kept waiting, and the head has no fault.
    # (As run_probing() of run_tool_offset_test.py takes it: a probe
    # that gives up while the head was asked in time is a failure.)
    def late_home(self, out):
        return (self.print_state() == "error" and LATE_HOME in out
                and self.sim.faults == 0
                and self.sim.max_fifo_gap >= LATE_GAP)
    # A colour change that the slicer wrote: M600 in the file, at the
    # change to the third layer - where the filament is pulled back
    def test_colour_change(self):
        api, machine = self.session.api, self.machine
        src = os.path.join(TEST_DIR, PRINT_FILE)
        with open(src) as f:
            text = f.read()
        mark = ";AFTER_LAYER_CHANGE\n;0.6\n"
        check(text.count(mark) == 1, "the print file changed")
        name = "colour_change.gcode"
        with open(os.path.join(self.gcode_dir, name), "w") as f:
            f.write(text.replace(mark, mark + "M600\n"))
        want_printed, want_purged, want_changes = run_print_test.read_print(
            src)
        for attempt in range(2):
            # (the sheet is cleared)
            with machine.lock:
                machine.print_top = {}
                machine.printed = {}
            pos = api.output_pos()
            self.sim.max_fifo_gap = 0.
            self.feel_filament()
            api.gcode_ok("SDCARD_PRINT_FILE FILENAME=%s" % (name,), 30.)
            wait_for(lambda: self.print_state() != "printing", 1200.,
                     "the colour change of the file", api)
            if attempt or not self.late_home(api.output_since(pos)):
                break
            # The simulation was too slow for the probe, once: the print
            # is started again (klippy's check of the samples stays)
            self.check_clean()
            self.late_probes += 1
            self.late_gap = max(self.late_gap, self.sim.max_fifo_gap)
            print("     the Z home of the print ended with '%s' while the"
                  " simulated head was kept waiting for %.3fs (faults 0):"
                  " a runner too slow for the simulation, the print is"
                  " started again" % (LATE_HOME, self.sim.max_fifo_gap))
            api.gcode_ok("SDCARD_RESET_FILE", 30.)
        m = self.m600()
        tool = m['tool']
        check(self.print_state() == "paused" and m['step'] == "unloaded"
              and tool in PRINT_TOOLS and m['back'] > 1.05,
              "at the M600 of the file: print '%s', %s\n%s"
              % (self.print_state(), m, api.output_since(pos)[-1500:]))
        self.check_clean()
        # M600 again (the line of the file has ended meanwhile): the prompt,
        # and nothing moves.  The nozzle is in the bin, and the way of a
        # change that begins is through its wall.
        out = api.output_since(pos)
        check("!!" not in out, "the M600 of the file:\n%s" % (out[-1500:],))
        place = self.settled(machine.position)
        back = machine.get_filament(tool).retracted
        for i in range(2):
            again = api.output_pos()
            api.gcode_ok("M600", 400.)
            check(api.output_since(again).count("action:prompt_show") == 1
                  and self.m600() == m,
                  "M600 again: %s, before %s" % (self.m600(), m))
            self.check_head_at(place, "M600 again", 0.1)
            time.sleep(0.5)
        check(self.m600()['step'] == "unloaded"
              and self.m600()['back'] == m['back']
              and abs(machine.get_filament(tool).retracted - back) < 0.01
              and self.m600()['pause'] == api.query("pause_resume")[
                  'pause_count'], "M600 again: %s" % (self.m600(),))
        self.check_clean()
        # The buttons of the web interface: neither a pause nor a resume
        # takes the nozzle out of the bin
        for script, why in (("RESUME", "filament change isn't finished"),
                            ("PAUSE", "waste bin")):
            self.gcode_error(script, why, 400.)
            self.check_head_at(place, script, 0.1)
            check(self.print_state() == "paused"
                  and self.m600()['step'] == "unloaded",
                  "%s: print '%s', %s" % (script, self.print_state(),
                                          self.m600()))
        self.check_clean()
        # Taken out by hand: no filament over the bed, no print that goes on
        # without its filament (#328), and M600 brings it back
        self.gcode_error("G12 S91", "filament change isn't finished")
        api.gcode_ok("BY_MACRO RUN='G12 S91'\nG1 X125 Y105 F6000\nM400", 60.)
        # (the head is off that place by the offsets of the tool)
        outside = self.settled(machine.position)
        check(near(outside, (125., 105.), 1.), "out of the bin: the head is"
              " at %s" % (outside,))
        self.gcode_error("RESUME", "filament change isn't finished", 400.)
        self.check_head_at(outside, "RESUME out of the bin", 0.1)
        check(self.print_state() == "paused", "RESUME went on with the print")
        self.push_filament(tool)
        self.gcode_error(button(api, "_PRINT_CHANGE_LOAD"),
                         "no longer in the waste bin")
        api.gcode_ok("M600", 400.)
        self.check_head_at(place, "M600 after the nozzle was taken out", 0.1)
        self.check_clean()
        # (what follows is looked at from here: those errors were wanted)
        pos = api.output_pos()
        self.push_filament(tool)
        api.gcode_ok(button(api, "_PRINT_CHANGE_LOAD"), 400.)
        check(self.m600()['step'] == "loaded", "after the load: %s"
              % (self.m600(),))
        self.check_clean()
        api.gcode_ok(button(api, "_PRINT_CHANGE_RESUME"), 120.)
        wait_for(lambda: self.print_state() not in ("printing", "paused"),
                 1200., "the print to end", api)
        out = api.output_since(pos)
        check(self.print_state() == "complete" and "!!" not in out
              and "Unknown command" not in out,
              "the print ended as '%s':\n%s"
              % (self.print_state(), out[-2000:]))
        api.gcode_ok("M400")
        self.feel_filament(False)
        self.check_clean()
        for tool_ in PRINT_TOOLS:
            printed = machine.printed.get(tool_, 0.)
            want = want_printed[tool_]
            check(abs(printed - want) <= max(0.5, 0.01 * want),
                  "tool %d printed %.2fmm of filament, the file has %.2fmm"
                  % (tool_, printed, want))
        check(machine.spilled == 0., "%.2fmm of filament spilled"
              % (machine.spilled,))
        print("     M600 in the file, tool %d at the third layer: %.2fmm"
              " pulled back before the print went on; printed %s (the file:"
              " %s)" % (tool, m['back'],
                        ", ".join(["%.2f" % (machine.printed[t],)
                                   for t in PRINT_TOOLS]),
                        ", ".join(["%.2f" % (want_printed[t],)
                                   for t in PRINT_TOOLS])))
    # A print that is paused before it has measured the bed goes on with its
    # nozzle as cold as it was, and clean.  It is paused in the heat-up of
    # the bed (a line of the file, RESUME), then because its tool feeds
    # nothing in the purge of INDX_CLEAN_NOZZLE FOR_PROBING=1 ("Load again"
    # of _FILAMENT_EMPTY, M600).  That one feeds nothing after it either:
    # the first purge after the mesh stops the print again, at the
    # temperature of the print this time.
    def test_m600_before_mesh(self):
        for attempt in range(2):
            pos = self.session.api.output_pos()
            self.sim.max_fifo_gap = 0.
            try:
                return self._m600_before_mesh()
            except Exception:
                # The simulation was too slow for the probe, once (as in
                # test_colour_change): the print is started again
                if attempt or not self.late_home(
                        self.session.api.output_since(pos)):
                    raise
            self.check_clean()
            self.late_probes += 1
            self.late_gap = max(self.late_gap, self.sim.max_fifo_gap)
            print("     a probe of the print ended with '%s' while the"
                  " simulated head was kept waiting for %.3fs (faults 0):"
                  " a runner too slow for the simulation, the print is"
                  " started again" % (LATE_HOME, self.sim.max_fifo_gap))
            self.session.api.gcode_ok("SDCARD_RESET_FILE", 30.)
    def _m600_before_mesh(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        tool = PRINT_TOOLS[0]
        feed = lambda: api.query("indx_stuck_filament")
        nozzle = lambda: api.query("indx_head")['nozzle_temp']
        meshed = lambda: bool(api.query("bed_mesh")['probed_matrix'][0])
        def layer():
            return api.query("print_stats")['info']['current_layer']
        # (a pause, and which one: PAUSE has parked the head, and its command
        # is over)
        def paused(what, count):
            wait_for(lambda: self.print_state() == "paused"
                     and api.query("pause_resume")['pause_count'] == count,
                     600., what, api)
            api.gcode_ok("M400", 60.)
            self.check_clean()
            return api.query("gcode_macro _PAUSE_AT_BIN")
        def load_again():
            api.gcode_ok("M600 TOOL=%d" % (tool,), 400.)
            m = self.m600()
            check(m['step'] == "unloaded" and m['temp'] > MELT_TEMP
                  and sim.target == round(m['temp']), "M600: %s, nozzle"
                  " target %s" % (m, sim.target))
            self.push_filament(tool)
            api.gcode_ok(button(api, "_PRINT_CHANGE_LOAD"), 400.)
            check(self.m600()['step'] == "loaded", "after the load: %s"
                  % (self.m600(),))
            self.check_clean()
        with open(os.path.join(TEST_DIR, PRINT_FILE)) as f:
            text = f.read()
        heat = "M104 S100\nM190 S60"
        purge = run_print_test.FIRST_PURGE
        check(text.count(heat) == 1 and purge in text,
              "the print file changed")
        text = text.replace(heat, heat.replace("\n", "\nPAUSE\n"))
        with open(os.path.join(self.gcode_dir, "start.gcode"), "w") as f:
            f.write(text.replace(purge, purge + "G1 E12 F1200\n", 1))
        with machine.lock:
            machine.print_top = {}
            machine.printed = {}
        self.feel_filament(False)
        api.gcode_ok("BED_MESH_CLEAR")
        api.gcode_ok("SET_INDX_RETRACTED TOOL=%d DISTANCE=0" % (tool,))
        pos = api.output_pos()
        first = api.query("pause_resume")['pause_count'] + 1
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=start.gcode", 30.)
        at = paused("the PAUSE of the file", first)
        check(at['low'] and sim.target == 100 and layer() == 0,
              "in the heat-up of the bed: %s, nozzle target %s, layer %s"
              % (at, sim.target, layer()))
        api.gcode_ok("RESUME", 120.)
        at = paused("the purge before the mesh", first + 1)
        check(feed()['cause'] == "empty" and at['low'] and not meshed()
              and sim.target == 150
              and api.query("indx_nozzle_cleaner")['probing_temp'] == 150.,
              "a tool that feeds nothing: %s, %s, nozzle target %s\n%s"
              % (feed(), at, sim.target, api.output_since(pos)[-1500:]))
        load_again()
        self.take_cleaner()
        mark = self.config_mark()
        api.gcode_ok(button(api, "_PRINT_CHANGE_RESUME"), 400.)
        # (as it is measured, the nozzle was purged, wiped and is cold)
        temp = nozzle()
        targets = self.config_history(mark, lambda c: c['target'])
        purged, strokes = self.take_cleaner()
        check(self.print_state() == "printing" and not meshed()
              and targets[-1] == 150 and abs(temp - 150.) < 5.
              and abs(purged - 25.) < 0.5 and strokes >= 24,
              "the print went on '%s' (measured: %s) with the nozzle at %.1f C,"
              " targets %s, after %.1fmm of purge and %d strokes"
              % (self.print_state(), meshed(), temp, targets, purged,
                 strokes))
        def measured():
            temps.append(nozzle())
            return meshed()
        temps = []
        wait_for(measured, 300., "the mesh", api)
        check(max(temps[:-1]) < 156., "the nozzle was at up to %.1f C while"
              " the bed was measured" % (max(temps[:-1]),))
        self.check_clean()
        at = paused("the first purge after the mesh", first + 2)
        check(feed()['cause'] == "empty" and not at['low'] and layer() == 0
              and sim.target >= 170 and not machine.printed,
              "it feeds nothing after the mesh: %s, %s, nozzle target %s"
              % (feed(), at, sim.target))
        load_again()
        self.feel_filament()
        self.take_cleaner()
        api.gcode_ok(button(api, "_PRINT_CHANGE_RESUME"), 120.)
        purged, strokes = self.take_cleaner()
        check(purged < 10. and sim.target >= 170, "after a change that is"
              " like any other: %.1fmm purged, nozzle target %s"
              % (purged, sim.target))
        wait_for(lambda: machine.printed.get(tool, 0.) > 1., 300.,
                 "the first layer", api)
        out = api.output_since(pos)
        check("!!" not in out and "Unknown command" not in out
              and self.print_state() == "printing",
              "the print is '%s':\n%s" % (self.print_state(), out[-2000:]))
        api.gcode_ok("CANCEL_PRINT", 60.)
        api.gcode_ok("M400\nG91\nG1 Z10 F600\nG90\nP0\nM104 S0\nM140 S0",
                     300.)
        self.feel_filament(False)
        self.check_clean()
        check(machine.spilled == 0., "%.2fmm of filament spilled"
              % (machine.spilled,))
        print("     loaded again before the mesh: the nozzle was at %.0f to"
              " %.0f C while the bed was measured"
              % (min(temps[:-1]), max(temps[:-1])))
    # One tool gets a nozzle of 0.25mm: what the purges are then
    def test_small_nozzle(self):
        api, machine = self.session.api, self.machine
        import threading
        pos = api.output_pos()
        api.gcode_ok("CHANGE_FILAMENT TOOL=0 FILAMENT=PLA NOZZLE=0.25", 600.)
        cf = api.query("gcode_macro CHANGE_FILAMENT")
        head = api.query("gcode_move")['gcode_position'][:2]
        check(cf['waiting'] and self.changer()['tool'] == -1
              and not self.loaded()[0] and abs(head[0] - 125.) < 0.1
              and abs(head[1] - 190.) < 0.1
              and api.query("indx_nozzles")['nozzles'][0]['diameter'] == 0.4,
              "after the unload of CHANGE_FILAMENT: %s, tool %s, %s, head %s"
              % (cf, self.changer()['tool'], self.loaded(), head))
        self.check_clean()
        api.gcode_ok("_CHANGE_FILAMENT_LOAD", 400.)
        nozzles = api.query("indx_nozzles")
        check(self.waiting()['waiting'] and self.changer()['tool'] == 0
              and nozzles['nozzles'][0]['diameter'] == 0.25
              and nozzles['stale_offsets'][0],
              "at the prompt of the load: %s, %s"
              % (self.waiting(), nozzles))
        self.check_clean()
        self.push_filament(0)
        api.gcode_ok("_LOAD_FILAMENT_RUN", 600.)
        api.gcode_ok("_LOAD_FILAMENT_DONE", 300.)
        check(self.loaded()[0] == "PLA" and self.changer()['tool'] == -1,
              "after the load: %s" % (self.loaded(),))
        self.check_clean()
        # How fast a purge goes into the bin: 4mm/s through 0.4mm,
        # 1.6mm/s through 0.25mm.  (Over 20 of its 25mm: what the printer
        # pushes forth before it pulls the filament back comes after
        # them, at a speed of its own.)
        def rate(tool):
            samples, stop = [], threading.Event()
            def sample():
                while not stop.wait(0.05):
                    samples.append((time.monotonic(), machine.bin_fill))
            start = machine.bin_fill
            thread = threading.Thread(target=sample)
            thread.start()
            try:
                api.gcode_ok("PURGE_FILAMENT TOOL=%d LENGTH=25" % (tool,), 600.)
            finally:
                stop.set()
                thread.join()
            t0 = [t for t, f in samples if f >= start + 2.]
            t1 = [t for t, f in samples if f >= start + 22.]
            check(t0 and t1 and t1[0] > t0[0], "no purge was seen: %.1fmm"
                  % (machine.bin_fill - start,))
            return 20. / (t1[0] - t0[0])
        small, normal = rate(0), rate(1)
        check(1.3 < small < 1.9 and 3.4 < normal < 4.6,
              "a purge went at %.2fmm/s through 0.25mm and at %.2fmm/s"
              " through 0.4mm" % (small, normal))
        self.check_clean()
        out = api.output_since(pos)
        check("!!" not in out and "Unknown command" not in out,
              "errors:\n%s" % (out[-1500:],))
        print("     CHANGE_FILAMENT NOZZLE=0.25: a purge at %.2fmm/s through"
              " it, at %.2fmm/s through 0.4mm" % (small, normal))
    # What is no tool is not taken for another one, and moves nothing
    def test_no_tool(self):
        before = self.settled(self.machine.position)
        had = self.loaded()
        for command in ("UNLOAD_FILAMENT", "LOAD_FILAMENT", "CHANGE_FILAMENT",
                        "PURGE_FILAMENT", "COLD_PULL"):
            for tool in ("T1", "1.5", "8", "-1", "x", "1e0"):
                self.gcode_error("%s TOOL=%s" % (command, tool), "0 to 7")
        self.check_head_at(before, "commands for no tool", 0.05)
        check(self.loaded() == had and not self.waiting()['waiting'],
              "something was done: %s" % (self.loaded(),))
        self.check_clean()
    # Prompts that are answered with Abort
    def test_aborts(self):
        self.test_no_tool()
        api, machine = self.session.api, self.machine
        pos = api.output_pos()
        api.gcode_ok("UNLOAD_FILAMENT TOOL=1", 600.)
        api.gcode_ok("LOAD_ALL TOOLS=1", 400.)
        check(self.waiting()['waiting'] and self.changer()['tool'] == 1,
              "the load does not wait: %s" % (self.waiting(),))
        # (the tool leaves the waste bin by the way out, and is docked)
        api.gcode_ok("_LOAD_FILAMENT_ABORT", 120.)
        check(not self.waiting()['waiting'] and not self.queue()['loads']
              and self.changer()['tool'] == -1 and self.sim.target == 0,
              "after the abort of a load: %s, queue %s, tool %s"
              % (self.waiting(), self.queue(), self.changer()['tool']))
        self.check_clean()
        # (and at the question whether it came out)
        api.gcode_ok("LOAD_FILAMENT TOOL=1", 400.)
        self.push_filament(1)
        api.gcode_ok("_LOAD_FILAMENT_RUN", 500.)
        check(self.waiting()['check'], "the load does not ask: %s"
              % (self.waiting(),))
        # (after a step that failed there is no question, and the nozzle is
        # hot: the abort is for that as well.  It is not in the bin, and
        # stays where it is.)
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=_FILAMENT_QUEUE VARIABLE=loads"
                     " VALUE=\"['TOOL=3 FILAMENT=PLA']\"")
        self.gcode_error("G12 S91", "is waiting for an answer")
        api.gcode_ok("BY_MACRO RUN='G12 S91'", 60.)
        self.gcode_error("_LOAD_FILAMENT_AGAIN", "no longer in the waste bin")
        pos = api.output_pos()
        check(self.waiting()['active'] and not self.waiting()['check']
              and self.sim.target > 0 and self.loaded()[1],
              "after a step that failed: %s, %s"
              % (self.waiting(), self.loaded()))
        api.gcode_ok("_LOAD_FILAMENT_ABORT", 60.)
        # (it was empty, and is again: the next print loads it or stops.
        # How far its filament is back stays known: the next load of the
        # tool heats before it feeds, #561)
        check(not self.loaded()[1] and self.retracted(1) == 8.,
              "a tool that was empty, after the abort: %s, %s back"
              % (self.loaded(), self.retracted(1)))
        check(not self.waiting()['active'] and not self.queue()['loads']
              and self.changer()['tool'] == 1,
              "after the abort: %s, queue %s, tool %s"
              % (self.waiting(), self.queue(), self.changer()['tool']))
        api.gcode_ok("G12 S90", 60.)
        check(not self.waiting()['waiting'] and not self.waiting()['check']
              and self.sim.target == 0,
              "after the abort of a load that asks: %s" % (self.waiting(),))
        # The nozzle is in the bin again: a cold pull of that tool, and a
        # change of another one that has nothing to unload, go out of it
        api.gcode_ok("COLD_PULL TOOL=1", 60.)
        api.gcode_ok("_COLD_PULL_PICK", 400.)
        self.check_head_at((125., 105.), "a cold pull after a load", 0.3)
        self.check_clean()
        api.gcode_ok("_COLD_PULL_ABORT", 60.)
        api.gcode_ok("G12 S90", 60.)
        loaded = self.loaded()
        check(not loaded[5], "tool 5 has filament: %s" % (loaded,))
        api.gcode_ok("CHANGE_FILAMENT TOOL=5 FILAMENT=PLA", 400.)
        self.check_head_at((125., 190.), "a change after a load", 0.3)
        self.check_clean()
        api.gcode_ok("_CHANGE_FILAMENT_ABORT", 60.)
        # The button once more, with another tool hot in the head: it is not
        # about that one
        api.gcode_ok("M104 S180")
        wait_for(lambda: self.sim.target == 180, 5., "the target of the head")
        for script in ("_CHANGE_FILAMENT_ABORT", "_LOAD_FILAMENT_ABORT",
                       "_COLD_PULL_ABORT"):
            api.gcode_ok(script, 60.)
            # (a target takes a moment to the head)
            time.sleep(1.)
            check(self.sim.target == 180, "%s turned off a nozzle that is not"
                  " its own" % (script,))
        api.gcode_ok("M104 S0")
        api.gcode_ok("P0", 120.)
        self.check_clean()
        api.gcode_ok("CLEAR_FILAMENT TOOL=1")
        api.gcode_ok("CHANGE_ALL TOOLS=0", 600.)
        check(self.queue()['waiting'] and not self.loaded()[0],
              "CHANGE_ALL of one tool: %s, %s" % (self.queue(), self.loaded()))
        api.gcode_ok("_CHANGE_ALL_ABORT", 60.)
        check(not self.queue()['waiting'] and not self.queue()['loads']
              and self.changer()['tool'] == -1,
              "after the abort of CHANGE_ALL: %s" % (self.queue(),))
        self.check_clean()
        out = api.output_since(pos)
        check("!!" not in out and "Unknown command" not in out,
              "errors:\n%s" % (out[-1500:],))
    # The cold pull goes to the middle of the bed by the machine after a
    # G92 that calls the place of the head X0 Y105 (a straight way to
    # "X125 Y105" from there would cross the wall of the waste bin, #194),
    # after a SET_GCODE_OFFSET that does the same, and after both (#226),
    # and leaves the names and the flow as they were
    def test_cold_pull_renamed(self):
        api = self.session.api
        api.gcode_ok("G28", 300.)
        # (what goes wrong is told by the step: #275)
        self.check_clean()
        # (what is run, the place of the head in its names after the park,
        # and the SET_GCODE_OFFSET of X and Y)
        for shift, names, offset in (
                ("G92 X0 Y105", (125. - 135., 105. - 35.5), (0., 0.)),
                ("SET_GCODE_OFFSET X=135 Y=35.5", (125. - 135., 105. - 35.5),
                 (135., 35.5)),
                ("G92 X0 Y105\nSET_GCODE_OFFSET X=135 Y=35.5",
                 (125. - 270., 105. - 71.), (135., 35.5))):
            what = "a cold pull after %s" % (shift.replace("\n", ", "),)
            api.gcode_ok("G90\nG1 Z10 F600\nG1 X135 Y140.5 F6000\nM400", 60.)
            api.gcode_ok(shift + "\nM221 S150\nM220 S150")
            self.check_clean()
            api.gcode_ok("COLD_PULL TOOL=1", 60.)
            api.gcode_ok("_COLD_PULL_PICK", 400.)
            self.check_head_at((125., 105.), what, 0.3)
            self.check_clean()
            move = api.query("gcode_move")
            check(near(move['gcode_position'][:2], names, 0.1)
                  and near(move['homing_origin'][:2], offset, 0.001)
                  and abs(move['extrude_factor'] - 1.5) < 0.001
                  and abs(move['speed_factor'] - 1.5) < 0.001,
                  "%s, after the park: %s" % (what, move))
            api.gcode_ok("_COLD_PULL_ABORT", 60.)
            api.gcode_ok("M221 S100\nM220 S100\nP0", 120.)
            api.gcode_ok("SET_GCODE_OFFSET X=0 Y=0\nG28 X Y", 120.)
            move = api.query("gcode_move")
            check(near(move['gcode_position'][:2], move['position'][:2], 0.01),
                  "a G92 or an offset is left: %s" % (move,))
            self.check_clean()
    # Unload and load leave the bin down the lane of the cleaner to Y2 of
    # the machine before the tool goes to its dock, whatever a G92 or a
    # SET_GCODE_OFFSET calls that place (Y2 of those names was past the
    # front of the docks, between their lanes, #232), and leave the names
    # and the mode of the coordinates as they were
    def test_filament_renamed(self):
        api, machine = self.session.api, self.machine
        tool = 0
        # (what is run; X and Y of the machine less those of the names, the
        # SET_GCODE_OFFSET of X and Y, and whether the coordinates are
        # absolute)
        for shift, base, offset, absolute in (
                ("G92 Y120", (0., -20.), (0., 0.), True),
                ("SET_GCODE_OFFSET Y=-20", (0., -20.), (0., -20.), True),
                ("G92 X0 Y110\nSET_GCODE_OFFSET X=10 Y=-10\nG91",
                 (130., -20.), (10., -10.), False)):
            for step in ("unload", "load"):
                what = "the %s of tool %d after %s" % (
                    step, tool, shift.replace("\n", ", "))
                if step == "unload":
                    api.gcode_ok("SET_GCODE_OFFSET X=0 Y=0\nG28 X Y", 120.)
                    api.gcode_ok("INDX_PICK_TOOL TOOL=%d" % (tool,), 120.)
                    api.gcode_ok("G90\nG1 X120 Y100 F6000\nM400", 60.)
                    self.check_head_at((120., 100.), what, 0.3)
                    api.gcode_ok(shift)
                self.check_clean()
                with machine.lock:
                    machine.path = []
                if step == "unload":
                    api.gcode_ok("UNLOAD_FILAMENT TOOL=%d" % (tool,), 600.)
                else:
                    api.gcode_ok("LOAD_FILAMENT TOOL=%d" % (tool,), 400.)
                    self.push_filament(tool)
                    api.gcode_ok("_LOAD_FILAMENT_RUN", 500.)
                    check(self.waiting()['check'], "%s does not ask: %s"
                          % (what, self.waiting()))
                    api.gcode_ok("_LOAD_FILAMENT_DONE", 300.)
                with machine.lock:
                    path, machine.path = machine.path, None
                self.check_clean()
                check(self.changer()['tool'] == -1, "%s: tool %s is in the"
                      " head" % (what, self.changer()['tool']))
                self.check_dock_approach(path, tool, what)
                move = api.query("gcode_move")
                got = [p - n for p, n in zip(move['position'][:2],
                                             move['gcode_position'][:2])]
                check(near(got, base, 0.01)
                      and near(move['homing_origin'][:2], offset, 0.001)
                      and move['absolute_coordinates'] == absolute,
                      "%s: the names are not as they were: %s" % (what, move))
        api.gcode_ok("SET_GCODE_OFFSET X=0 Y=0\nG90\nG28 X Y", 120.)
        self.check_clean()
    # From the cleaner's exit, at the back of the bin, the head went down
    # the lane beside the bin to Y2 of the machine, the line in front of
    # the docks, and no further (path: of MachineSim, where the head is;
    # the nozzle of the tool is that much off it)
    def check_dock_approach(self, path, tool, what):
        api = self.session.api
        off = api.query("indx_toolchanger")['offsets'][tool]
        lane = api.query("indx_nozzle_cleaner")['origin'][0] - 12. - off[0]
        line = 2. - off[1]
        out = [i for i, p in enumerate(path) if p[1] > 150.]
        check(out, "%s: the head was not at the back of the bin" % (what,))
        down = [p[1] for p in path[out[-1]:] if abs(p[0] - lane) < 0.5]
        check(down and abs(min(down) - line) < 0.2,
              "%s: from the cleaner's exit the head went down X%.2f to %s,"
              " and not to Y%.2f" % (what, lane, "Y%.2f" % (min(down),)
                                     if down else "nowhere", line))
    # The cold pull, from its first prompt to the tool in its dock
    def test_cold_pull(self):
        api, machine, sim = self.session.api, self.machine, self.sim
        tool = 1
        cp = lambda: api.query("gcode_macro COLD_PULL")
        pos = api.output_pos()
        api.gcode_ok("COLD_PULL TOOL=%d" % (tool,), 60.)
        check(cp().get('step') == "pick", "COLD_PULL: %s" % (cp(),))
        api.gcode_ok("_COLD_PULL_PICK", 400.)
        head = api.query("gcode_move")['gcode_position'][:2]
        check(self.changer()['tool'] == tool and cp()['step'] == "filament"
              and abs(head[0] - 125.) < 0.1 and abs(head[1] - 105.) < 0.1,
              "after the pick: %s, tool %s, head %s"
              % (cp(), self.changer()['tool'], head))
        self.check_clean()
        # Another tool in the head meanwhile: nothing is done with it
        self.gcode_error("INDX_PICK_TOOL TOOL=0", "is waiting for an answer")
        api.gcode_ok("BY_MACRO RUN='INDX_PICK_TOOL TOOL=0'", 120.)
        self.gcode_error("_COLD_PULL_FILAMENT",
                         "tool 1 is no longer in the head")
        check(cp()['step'] == "filament", "the step after it: %s" % (cp(),))
        api.gcode_ok("INDX_PICK_TOOL TOOL=1", 120.)
        self.check_clean()
        # (what follows is looked at from here: that error was wanted)
        pos = api.output_pos()
        api.gcode_ok("_COLD_PULL_FILAMENT", 60.)
        self.push_filament(tool)
        api.gcode_ok("_COLD_PULL_FLUSH", 900.)
        flush = sim.target
        api.gcode_ok("_COLD_PULL_PURGE", 400.)
        flushed = machine.spilled
        api.gcode_ok("_COLD_PULL_PACK", 1500.)
        check(cp()['step'] == "pull", "after the pack: %s" % (cp(),))
        pull = sim.target
        api.gcode_ok("_COLD_PULL_PULL", 400.)
        back = machine.get_filament(tool).retracted
        self.check_no_contact("the cold pull up to the pull")
        api.gcode_ok("_COLD_PULL_DOCK", 900.)
        violations = self.check_no_contact("the wipe and the park of the"
                                           " cold pull")
        check(self.changer()['tool'] == -1 and sim.target == 0,
              "after the dock step: tool %s, nozzle target %s, %s"
              % (self.changer()['tool'], sim.target, cp()))
        api.gcode_ok("_COLD_PULL_FINISH", 60.)
        out = api.output_since(pos)
        check(cp()['step'] == "none" and "!!" not in out
              and "Unknown command" not in out,
              "the end of the cold pull: %s\n%s" % (cp(), out[-1500:]))
        print("     COLD_PULL of tool %d: flushed at %sC (%.1fmm came out over"
              " the bed), pulled at %sC, the filament %.1fmm back; the wipe"
              " and the park without a contact%s"
              % (tool, flush, flushed, pull, back,
                 (" (%d notes of the machine)" % (len(violations),)
                  if violations else "")))
    # The last step of a cold pull whose prompt waited until the idle
    # timeout turned the motors off, with the mesh of a print still loaded:
    # the way from the cleaner's exit to the docks is a move of g-code, with
    # a move of Z in it, and Z is not homed any more (#549: "Must home axis
    # first", and the tool stayed in the head).  The steps between the pick
    # and the pull move neither X, Y nor Z: test_cold_pull has them.
    def test_cold_pull_idle(self):
        api = self.session.api
        tool = 1
        cp = lambda: api.query("gcode_macro COLD_PULL")
        homed = lambda: api.query("toolhead")['homed_axes']
        mesh = lambda: api.query("bed_mesh")['profile_name']
        api.gcode_ok("COLD_PULL TOOL=%d" % (tool,), 60.)
        api.gcode_ok("_COLD_PULL_PICK", 400.)
        api.gcode_ok("BED_MESH_PROFILE LOAD=tilt")
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=COLD_PULL VARIABLE=step"
                     " VALUE='\"dock\"'")
        check(self.changer()['tool'] == tool and homed() == "xyz"
              and mesh() == "tilt", "before the idle timeout: tool %s, homed"
              " '%s', mesh '%s'" % (self.changer()['tool'], homed(), mesh()))
        self.check_clean()
        wait_for(lambda: homed() == "", IDLE_TIMEOUT + 15.,
                 "the idle timeout to turn the motors off")
        pos = api.output_pos()
        err = api.gcode("_COLD_PULL_DOCK", 900.)
        check(err is None, "the last step of a cold pull after the idle"
              " timeout, with a mesh loaded: %s" % (err,))
        self.check_no_contact("the wipe and the park of a cold pull after"
                              " the idle timeout")
        out = api.output_since(pos)
        check(self.changer()['tool'] == -1 and cp()['step'] == "none"
              and homed() == "xy" and mesh() == "" and "!!" not in out,
              "after it: tool %s, %s, homed '%s', mesh '%s'\n%s"
              % (self.changer()['tool'], cp(), homed(), mesh(), out[-1500:]))
        api.gcode_ok("_COLD_PULL_FINISH", 60.)
        print("     the last step of a cold pull after the idle timeout, with"
              " the mesh of a print loaded: the tool is in its dock")
    def get_setup_tests(self):
        return [self.test_startup]
    def get_tests(self):
        return [self.test_startup, self.test_filament_macros, self.test_m600,
                self.test_colour_change, self.test_m600_before_mesh,
                self.test_small_nozzle, self.test_aborts,
                self.test_cold_pull_renamed, self.test_filament_renamed,
                self.test_cold_pull, self.test_cold_pull_idle]

if __name__ == "__main__":
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_macro_filament_")
