#!/usr/bin/env python3
# M600, the filament change of a print (coreone/macros/filament.cfg), run
# by the stand-in for klippy of calibration_buttons_test.py:
#
# - a host that sends its g-code line by line prints as much as a file of
#   the printer does: the runout of the stock configuration (the real
#   script, from the real handler of indx_filament_sensors.py) starts the
#   change, and M600 at the same pause shows its prompt again (#225).  A
#   printer that prints nothing refuses M600.
# - a button of the prompt of an earlier change does nothing in a later
#   one, also when that one waits at the same step (#227), and when klippy
#   was restarted in between and counts pauses and prints anew (#363).
# - a button of a change whose print is over, or that is of an earlier
#   print, does nothing: a host that ended or cancelled its print, or
#   started the next one, while klippy held the pause (#274); also once
#   M600 has started a change of that next one in the same pause.
# - so is a change in a file that a host handed its print to, from when
#   the file is gone, and not only once the host says that its print
#   ended (#300).
# - what the tool has on record (the real filaments.py): it is empty after
#   a cancel or a restart at the prompt, or in the ram of the unload, and
#   has its material again once the new filament is fed.
# - the change is made at a temperature that the filament melts at, also
#   right after a pick, and the print gets back the one that it had.
# - a cancel ends the prompt of the change, and no other one.
#
# Whether a print runs is what IndxToolchanger.print_or_pause() of
# indx_toolchanger.py, and its print job, make of the objects here.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, shutil, sys, tempfile
import macros_test
import calibration_buttons_test as runner
import filament_spool_test

REPO_DIR = os.path.normpath(os.path.join(macros_test.TEST_DIR, "..", "..",
                                         ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_filament_sensors, indx_toolchanger

CONFIG = os.path.join(macros_test.MACRO_DIR, "filament.cfg")
CANCEL = os.path.join(macros_test.MACRO_DIR, "cancel.cfg")
MACHINE = os.path.join(REPO_DIR, "coreone", "config", "machine-common.cfg")
M600 = "gcode_macro M600"
BUTTON = re.compile(r'action:prompt_(?:footer_)?button [^|]*\|([^|"]+)\|')
check = runner.check

class Status:
    def __init__(self, get):
        self.get = get
    def get_status(self, eventtime):
        return self.get()

# What klippy has of a print: print_stats (a file of the virtual SD card),
# pause_resume, idle_timeout, and what the tool changer saw of a host
class Machine:
    def __init__(self, state="standby", streamed=False, idle="Idle"):
        self.state, self.streamed, self.idle = state, streamed, idle
        # (a print of a host that the tool changer saw stays one until it
        # is over: through a pause, in which the host sends nothing)
        self.host_printing, self.host_paused = streamed, False
        self.paused, self.count, self.tool = False, 3, 0
        # How many prints began: of files (print_stats), of hosts
        self.jobs, self.host_prints = 2, 1 if streamed else 0
        self.busy = False
        self.objects = {
            'print_stats': Status(lambda: {'state': self.state,
                                           'job_count': self.jobs}),
            'idle_timeout': Status(lambda: {'state': self.idle}),
            'pause_resume': Status(lambda: {'is_paused': self.paused,
                                            'pause_count': self.count})}
        self.objects['pause_resume'].send_pause_command = lambda: None
        self.reactor = self
        self.printer = self
        self.print_job = indx_toolchanger.PrintJob(self.send_event)
    def send_event(self, event, *params):
        pass
    # (what the tool changer has of that print of a host)
    @property
    def from_host(self):
        if not self.host_printing:
            return None
        host = indx_toolchanger.HostPrint(self.host_prints, False, True)
        host.paused = self.host_paused
        return host
    # The next print of a file begins (print_stats.note_start)
    def start_file(self):
        self.state, self.idle = "printing", "Printing"
        self.jobs += 1
    def monotonic(self):
        return 0.
    def is_shutdown(self):
        return False
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    # The tool changer's own
    change_due = None
    is_printing = indx_toolchanger.IndxToolchanger.is_printing
    _is_printing = indx_toolchanger.IndxToolchanger._is_printing
    print_or_pause = indx_toolchanger.IndxToolchanger.print_or_pause
    _print_or_pause = indx_toolchanger.IndxToolchanger._print_or_pause
    _look = indx_toolchanger.IndxToolchanger._look
    _update_job = indx_toolchanger.IndxToolchanger._update_job
    _find_job = indx_toolchanger.IndxToolchanger._find_job
    _klippy_paused = indx_toolchanger.IndxToolchanger._klippy_paused
    current_job = indx_toolchanger.IndxToolchanger.current_job
    is_print_tool = indx_toolchanger.IndxToolchanger.is_print_tool
    get_fed_tool = indx_toolchanger.IndxToolchanger.get_fed_tool

class Printer(runner.Printer):
    def __init__(self, machine):
        self.machine = machine
        # (calibration.cfg: the stand-in wants it)
        runner.Printer.__init__(self, configs=(CONFIG, CANCEL,
                                               runner.CONFIG), on={
            'PAUSE': self._pause, 'RESUME': self._resume,
            'G12': self._cleaner, 'INDX_PICK_TOOL': self._pick})
        self.status.update({
            'extruder': runner.Status(target=215.),
            'configfile': runner.Status(settings={
                'extruder': {'min_extrude_temp': 170.}}),
            'filaments': runner.Status(known=True, nozzle=215,
                                       loaded=["PLA"] * 8),
            'indx_model': runner.Status(bed_center=[125., 105.],
                                        pause_park=[125., 190.]),
            'indx_tool_mapping': runner.Status(joins=[]),
            'indx_auto_retract': runner.Status(retracted=[1.] * 8,
                                               auto=[False] * 8)})
    def _pause(self, printer):
        if not self.machine.paused:
            self.machine.paused = True
            self.machine.count += 1
    def _resume(self, printer):
        self.machine.paused = False
    def _pick(self, printer):
        self.machine.tool = int(self.ran[-1].split("TOOL=")[1].split()[0])
        self.status['indx_nozzle_cleaner']['in_cleaner'] = False
    def _cleaner(self, printer):
        self.status['indx_nozzle_cleaner']['in_cleaner'] = (
            self.ran[-1].split()[1] != "S91")
    def _command(self, line):
        m = self.machine
        self.status['print_stats'].update(state=m.state, job_count=m.jobs)
        self.status['pause_resume'] = runner.Status(
            is_paused=m.paused, pause_count=m.count)
        active = m.print_or_pause(fresh=False)
        bare = active and not m.print_or_pause(fresh=False,
                                               bare_pause=False)
        self.status['indx_toolchanger'].update(
            tool=m.tool, state="ready",
            print_active=active, pause_without_print=bare,
            pause_hint=indx_toolchanger.PAUSE_HINT if bare else "",
            job=m.print_job.number, job_source=m.print_job.source,
            job_state=m.print_job.state,
            host_print=m.host_printing, host_prints=m.host_prints)
        runner.Printer._command(self, line)
    def m600(self):
        return self.status[M600]
    # What the buttons of the prompt that shows now send
    def buttons(self):
        begin = max([i for i, line in enumerate(self.ran)
                     if "action:prompt_begin" in line] or [0])
        found = {}
        for line in self.ran[begin:]:
            m = BUTTON.search(line)
            if m:
                found[m.group(1).split()[0]] = m.group(1)
        return found
    # Run it: None, or the error that refused it
    def press(self, script):
        self.ran = []
        try:
            self.run(script)
        except runner.Refused as e:
            return str(e)
        return None

# The runout of the stock configuration, as indx_filament_sensors.py runs
# it for the tool in the head
def runout(printer, tool):
    parser = macros_test.read(MACHINE)
    script = parser.get("indx_filament_sensors", "runout_gcode").strip()
    env = macros_test.gcode_macro.create_environment()
    machine, ran = printer.machine, []
    class Template:
        def create_template_context(self):
            return {'printer': printer.status}
        def render(self, context):
            return env.from_string(script).render(context)
    class Gcode:
        def respond_info(self, msg):
            pass
        def run_script_from_command(self, text):
            ran.append(text)
            printer.ran = []
            printer.run(text)
    sensors = indx_filament_sensors.IndxFilamentSensors.__new__(
        indx_filament_sensors.IndxFilamentSensors)
    sensors.name = "indx_filament_sensors"
    sensors.printer, sensors.reactor, sensors.gcode = machine, machine, Gcode()
    sensors.sensors = [type("Sensor", (), {'state': "no_filament",
                                           'enabled': True, 'tool': t})()
                       for t in range(8)]
    sensors.runout_gcode, sensors.runout_pause = Template(), True
    sensors.handled = set()
    machine.objects['indx_toolchanger'] = machine
    machine.tool = tool
    job = machine.current_job(False)[0]
    machine.print_tool = (job, tool)
    sensors._handle_runout(tool, job)
    return ran

def unloaded(printer, what):
    m = printer.m600()
    check(m['step'] == "unloaded" and m['pause'] == printer.machine.count
          and m['tool'] == printer.machine.tool
          and printer.machine.paused,
          "%s: %s, paused %s" % (what, m, printer.machine.paused))
    load = printer.buttons().get("_PRINT_CHANGE_LOAD")
    check(load == "_PRINT_CHANGE_LOAD PAUSE=%d JOB=%d CHANGE=%d"
          % (m['pause'], m['job'], m['change']) and m['change'] > 0
          and m['change'] == printer.variables['question_asked'],
          "%s: the prompt has %s" % (what, printer.buttons()))
    return load

def test_host_runout():
    machine = Machine(streamed=True, idle="Printing")
    printer = Printer(machine)
    ran = runout(printer, 0)
    check([text.split() for text in ran] == [["M600", "M400"]],
          "the runout ran %s" % (ran,))
    check("PAUSE" in printer.ran and "G12 S90" in printer.ran,
          "the runout of a host's print: %s" % (printer.ran,))
    unloaded(printer, "the runout of a host's print")
    # The host stops sending, and M600 again shows the prompt again
    machine.streamed, machine.idle = False, "Ready"
    for script in ("M600", "M600 TOOL=0"):
        error = printer.press(script)
        check(error is None and "PAUSE" not in printer.ran
              and "G1 E-20 F2100" not in printer.ran,
              "%s at the pause: %s, %s" % (script, error, printer.ran))
        unloaded(printer, "%s at the pause" % (script,))
    print("ok   a runout in a host's print, and M600 again")

def test_host_colour_change():
    machine = Machine(streamed=True, idle="Printing")
    printer = Printer(machine)
    check(printer.press("M600") is None, "M600 of a host: %s"
          % (printer.ran,))
    load = unloaded(printer, "M600 in the g-code of a host")
    machine.streamed, machine.idle = False, "Ready"
    check(printer.press(load) is None
          and printer.m600()['step'] == "loaded",
          "Continue: %s" % (printer.ran,))
    resume = printer.buttons()["_PRINT_CHANGE_RESUME"]
    check(printer.press(resume) is None and "RESUME" in printer.ran
          and not machine.paused and printer.m600()['step'] == "",
          "Resume print: %s" % (printer.ran,))
    print("ok   a colour change in a host's print")

def test_idle_refused():
    # Nothing prints; g-code typed into a console is no print
    for streamed, idle in ((False, "Idle"), (False, "Ready"),
                           (True, "Ready")):
        machine = Machine(streamed=streamed, idle=idle)
        # (a line typed in the terminal of a host: no print was seen)
        machine.host_printing = False
        printer = Printer(machine)
        error = printer.press("M600")
        check("When there's no print" in (error or "") and not printer.ran
              and not machine.paused and printer.m600()['step'] == "",
              "M600 when idle (%s, %s): %s, %s"
              % (streamed, idle, error, printer.ran))
    print("ok   M600 without a print is refused")

# A pause of klippy with no print (PAUSE typed at idle, or one that is
# left of a print that its host cancelled) is no print for M600 (#262):
# its RESUME would drive back to the place of that pause
def test_bare_pause_refused():
    machine = Machine(idle="Ready")
    machine.paused = True
    printer = Printer(machine)
    error = printer.press("M600")
    check("When there's no print" in (error or "") and not printer.ran
          and printer.m600()['step'] == "",
          "M600 in a pause with no print: %s, %s" % (error, printer.ran))
    # ... but one of a host's print that klippy paused is (#225)
    machine.host_printing = True
    check(printer.press("M600") is None and printer.m600()['step'],
          "M600 in the pause of a host's print: %s" % (printer.ran,))
    print("ok   M600 in a pause with no print is refused")

# After a tool change that failed the lock of the nozzle in the head may be
# half open: no filament is changed before that change is done
def test_failed_tool_change():
    machine = Machine(state="printing", idle="Printing")
    machine.paused = True
    printer = Printer(machine)
    changer = printer.status['indx_toolchanger']
    changer.update(hands_on="the change to tool 3 isn't finished",
                   change_due=runner.Status(tool=3, number=7))
    error = printer.press("M600")
    check(error == "M600: the change to tool 3 isn't finished."
          and not printer.ran and printer.m600()['step'] == "",
          "M600 after a tool change that failed: %s, %s"
          % (error, printer.ran))
    changer.update(hands_on=None, change_due=None)
    check(printer.press("M600") is None and printer.m600()['step'],
          "M600 once it is done: %s" % (printer.ran,))
    print("ok   M600 after a tool change that failed is refused")

def test_sd_print():
    machine = Machine(state="printing", idle="Printing")
    printer = Printer(machine)
    check(printer.press("M600") is None, "M600 of a file: %s"
          % (printer.ran,))
    unloaded(printer, "M600 in a file")
    machine.state, machine.idle = "paused", "Ready"
    check(printer.press("M600") is None and "PAUSE" not in printer.ran,
          "M600 again in a file: %s" % (printer.ran,))
    unloaded(printer, "M600 again in a file")
    check(printer.press(printer.buttons()["_PRINT_CHANGE_LOAD"]) is None
          and printer.m600()['step'] == "loaded",
          "Continue in a file: %s" % (printer.ran,))
    check(printer.press(printer.buttons()["_PRINT_CHANGE_RESUME"]) is None
          and "RESUME" in printer.ran and not machine.paused,
          "Resume print in a file: %s" % (printer.ran,))
    print("ok   M600 in a file of the printer")

# The nozzle is lost while the change waits, and its dock has it back: no
# button and no other command takes it, as a hand may be there
# (indx_gate.py), but M600, which goes on with the change
def test_lost_nozzle():
    for loaded in (False, True):
        machine = Machine(state="printing", idle="Printing")
        machine.tool = 3
        printer = Printer(machine)
        check(printer.press("M600") is None, "M600: %s" % (printer.ran,))
        button = unloaded(printer, "M600")
        machine.state, machine.idle = "paused", "Ready"
        if loaded:
            check(printer.press(button) is None, "Continue: %s"
                  % (printer.ran,))
            button = printer.buttons()["_PRINT_CHANGE_RESUME"]
        machine.tool = -1
        before = dict(printer.m600())
        check("no longer in the head" in str(printer.press(button))
              and not printer.ran, "%s: %s" % (button, printer.ran))
        error = printer.press("M600 TOOL=2")
        check("tool 2 is not in the head" in str(error) and not printer.ran,
              "M600 for another tool: %s, %s" % (error, printer.ran))
        error = printer.press("M600 TOOL=3" if loaded else "M600")
        moves = [line for line in printer.ran
                 if line.split()[0] in ("INDX_PICK_TOOL", "G12", "PAUSE")]
        check(error is None and machine.tool == 3
              and moves == ["INDX_PICK_TOOL TOOL=3 S=1", "G12 S90"]
              and dict(printer.m600()) == before,
              "M600 after the nozzle was lost: %s, %s" % (error, printer.ran))
        check(button in printer.buttons().values(), "the prompt has %s"
              % (printer.buttons(),))
    # A pause with an empty head and no change under way is as it was
    machine = Machine(state="paused", idle="Ready")
    machine.paused, machine.tool = True, -1
    printer = Printer(machine)
    error = printer.press("M600")
    check("no tool in the head" in str(error) and not printer.ran,
          "M600 with an empty head: %s, %s" % (error, printer.ran))
    print("ok   a nozzle that is lost while the change waits")

# What a screen sends for a change or a print that is over by its turn: it
# begins no change, and touches nothing.  (klippy leaves the "=" at a value.)
def test_sent_late():
    def change(streamed=False):
        machine = Machine(state="printing", streamed=streamed, idle="Printing")
        printer = Printer(machine)
        check(printer.press("M600") is None, "M600: %s" % (printer.ran,))
        button = unloaded(printer, "M600")
        machine.state, machine.idle = "paused", "Ready"
        number = printer.m600()['change']
        return machine, printer, button, number
    def refused(printer, script, text, what):
        before = dict(printer.m600())
        error = printer.press(script)
        check(text in str(error) and "No filament was changed" in str(error)
              and not printer.ran and dict(printer.m600()) == before,
              "%s, %s: %s, %s" % (script, what, error, printer.ran))
    machine, printer, button, number = change()
    job = printer.status['indx_toolchanger']['job']
    for equals in ("", "="):
        for script in ("M600 CHANGE=%s%d", "M600 TOOL=0 CHANGE=%s%d"):
            error = printer.press(script % (equals, number))
            check(error is None and "PAUSE" not in printer.ran
                  and button in printer.buttons().values()
                  and printer.m600()['change'] == number,
                  "%s: %s, %s" % (script, error, printer.ran))
        check(printer.press("M600 JOB=%s%d" % (equals, job)) is None,
              "the print's own number: %s" % (printer.ran,))
    for late in (number - 1, number + 1, 0):
        refused(printer, "M600 TOOL=0 CHANGE=%d" % (late,),
                "filament change that this was for is over", "another one")
    refused(printer, "M600 JOB=%d" % (job + 1,), "is over", "another print")
    for bad in ("", "-1", "x", "1.5", "nan"):
        for name in ("JOB", "CHANGE"):
            refused(printer, "M600 %s=%s" % (name, bad), "whole number", "bad")
    # That change is done, and the print goes on
    check(printer.press(button) is None, "%s: %s" % (button, printer.ran))
    check(printer.press(printer.buttons()["_PRINT_CHANGE_RESUME"]) is None
          and not machine.paused, "Resume print: %s" % (printer.ran,))
    machine.state = "printing"
    refused(printer, "M600 TOOL=0 CHANGE=%d" % (number,),
            "filament change that this was for is over", "after its end")
    # ... and a first M600 of the print with its number begins one
    check(printer.press("M600 JOB=%d" % (job,)) is None
          and "PAUSE" in printer.ran, "M600 JOB: %s" % (printer.ran,))
    print("ok   M600 of a screen that comes too late")

# The lines that a host had sent by then run before the pause of an M600 that a
# screen sends (klippy/extras/pause_resume.py): after a tool change, or a P0,
# among them no filament of the new tool comes out, and M600 can be sent again
def test_tool_changed_before_pause():
    for asked in ("M600", "M600 TOOL=3", "M600 TOOL=0"):
        for new in (5, 0, -1, None):
            machine = Machine(streamed=True, idle="Printing")
            machine.tool = old = 0 if asked.endswith("0") else 3
            printer = Printer(machine)
            def pause(p):
                printer._pause(p)
                machine.tool = new
            printer.on['PAUSE'] = pause
            error, what = printer.press(asked), "%s, then tool %s" % (asked,
                                                                      new)
            if new == old:
                check(error is None, "%s: %s" % (what, error))
                unloaded(printer, what)
                continue
            check("changed to another tool" in str(error)
                  and printer.ran[-1] == "PAUSE" and machine.paused
                  and not printer.m600()['step'],
                  "%s: %s, %s" % (what, error, printer.ran))
            printer.on['PAUSE'] = printer._pause
            error = printer.press("M600")
            if new == 5:
                check(error is None and unloaded(printer, what)
                      and "PAUSE" not in printer.ran,
                      "%s, again: %s, %s" % (what, error, printer.ran))
            elif new != 0:
                check("no tool in the head" in str(error),
                      "%s, again: %s" % (what, error))
    print("ok   M600 of a screen when the tool changes before the pause")

# The buttons of a change in a host's print, at both of its prompts, after
# the host ended the print, cancelled it (its script turns the heaters
# off, not the motors), or started the next one, with klippy still paused
# and homed: none heats or moves anything (#274)
def test_job_over():
    def end(machine, printer):
        machine.host_printing, machine.streamed = False, False
        machine.idle = "Ready"
    def cancel(machine, printer):
        end(machine, printer)
        printer.status['extruder']['target'] = 0.
    def start(machine, printer):
        machine.host_prints += 1
        machine.host_printing, machine.streamed = True, True
        machine.idle = "Printing"
    for how, func, want in (("end", end, "is over"),
                            ("cancel", cancel, "is over"),
                            ("a new start", start, "earlier print")):
        for loaded in (False, True):
            machine = Machine(streamed=True, idle="Printing")
            printer = Printer(machine)
            check(printer.press("M600") is None, "M600: %s" % (printer.ran,))
            saved = {"_PRINT_CHANGE_LOAD": unloaded(printer, "M600")}
            if loaded:
                printer.press(saved["_PRINT_CHANGE_LOAD"])
                saved = printer.buttons()
                check(sorted(saved) == ["_PRINT_CHANGE_PURGE",
                                        "_PRINT_CHANGE_RESUME"],
                      "the loaded prompt: %s" % (saved,))
            func(machine, printer)
            before = dict(printer.m600())
            for command in saved.values():
                error = printer.press(command)
                check(error is not None and want in error
                      and not printer.ran and machine.paused
                      and dict(printer.m600()) == before,
                      "%s after %s: %s, %s"
                      % (command, how, error, printer.ran))
            # M600 itself: no print, or a change of the new one
            error = printer.press("M600")
            if func is start:
                check(error is None and "G1 E-20 F2100" in printer.ran
                      and printer.m600()['job'] == before['job'] + 1,
                      "M600 in the new print: %s, %s"
                      % (error, printer.m600()))
            else:
                check(error is not None and "When there's no print" in error
                      and not printer.ran,
                      "M600 after %s: %s, %s" % (how, error, printer.ran))
    print("ok   the buttons of a change whose print is over")

# A host starts another print in the pause of a change, and M600 starts
# a change of that one in the same pause: the buttons of the first
# change, at both of its prompts, are no buttons of the second (#274)
def test_new_print_in_pause():
    machine = Machine(streamed=True, idle="Printing")
    printer = Printer(machine)
    printer.press("M600")
    old = {"load": unloaded(printer, "the first change")}
    printer.press(old["load"])
    buttons = printer.buttons()
    old["resume"] = buttons["_PRINT_CHANGE_RESUME"]
    old["purge"] = buttons["_PRINT_CHANGE_PURGE"]
    job = printer.m600()['job']
    machine.host_prints += 1
    check(printer.press("M600") is None
          and printer.m600()['job'] == job + 1,
          "M600 in the new print: %s" % (printer.m600(),))
    load = unloaded(printer, "the change of the new print")
    check(load != old["load"], "the same button twice: %s" % (load,))
    def refused(command, step):
        before = dict(printer.m600())
        error = printer.press(command)
        check(error is not None and "a different filament change" in error
              and not printer.ran and machine.paused
              and dict(printer.m600()) == before,
              "%s at '%s': %s, %s" % (command, step, error, printer.ran))
    refused(old["load"], "unloaded")
    check(printer.press(load) is None
          and printer.m600()['step'] == "loaded",
          "Continue of the new change: %s" % (printer.ran,))
    fresh = printer.buttons()
    for name in ("resume", "purge"):
        refused(old[name], "loaded")
    # (typed without JOB: the print of the change now)
    check(printer.press("_PRINT_CHANGE_PURGE PAUSE=%d"
                        % (printer.m600()['pause'],)) is None
          and "G750 E25.0 F4 L" in printer.ran,
          "Purge more typed without JOB: %s" % (printer.ran,))
    check(printer.press(fresh["_PRINT_CHANGE_RESUME"]) is None
          and "RESUME" in printer.ran and not machine.paused,
          "Resume print of the new change: %s" % (printer.ran,))
    print("ok   old buttons in a change of a print begun in the pause")

# A pause that the host announced (HOST_PRINT STATE=pause) is still its
# print: the buttons work
def test_host_pause():
    machine = Machine(streamed=True, idle="Printing")
    printer = Printer(machine)
    printer.press("M600")
    load = unloaded(printer, "M600 of a host")
    machine.host_paused, machine.streamed, machine.idle = True, False, "Ready"
    check(printer.press(load) is None
          and printer.m600()['step'] == "loaded",
          "Continue in a host's pause: %s" % (printer.ran,))
    check(printer.press(printer.buttons()["_PRINT_CHANGE_RESUME"]) is None
          and "RESUME" in printer.ran and not machine.paused,
          "Resume print in a host's pause: %s" % (printer.ran,))
    print("ok   a change in a pause that the host announced")

# A host that announced its print hands it to a file of the printer
# (OctoPrint's Print from SD), and that file has the M600
def handed_off():
    machine = Machine(streamed=True, idle="Printing")
    printer = Printer(machine)
    printer.press("M117")
    check(machine.print_job.source == "host", "the host's print: %s"
          % (machine.print_job.source,))
    machine.streamed = False
    machine.start_file()
    check(printer.press("M600") is None, "M600 of the file: %s"
          % (printer.ran,))
    unloaded(printer, "M600 of the file")
    st = printer.status['indx_toolchanger']
    check(st['job_source'] == "file" and st['host_print']
          and printer.m600()['job'] == st['job'] == 2,
          "the print of the change: %s, %s" % (printer.m600(), st))
    machine.state, machine.idle = "paused", "Ready"
    return machine, printer

# ... the change works to its end, also when the host said that it paused
def test_handoff():
    for host_paused in (False, True):
        machine, printer = handed_off()
        machine.host_paused = host_paused
        check(printer.press("M600") is None and "PAUSE" not in printer.ran
              and "G1 E-20 F2100" not in printer.ran,
              "M600 again in a hand-off: %s" % (printer.ran,))
        load = unloaded(printer, "M600 again in a hand-off")
        check(printer.press(load) is None
              and printer.m600()['step'] == "loaded",
              "Continue in a hand-off: %s" % (printer.ran,))
        check(printer.press(printer.buttons()["_PRINT_CHANGE_RESUME"])
              is None and "RESUME" in printer.ran and not machine.paused
              and printer.m600()['step'] == "",
              "Resume print in a hand-off: %s" % (printer.ran,))
    print("ok   M600 in a file that a host handed its print to")

# ... and is over once the file is (SDCARD_RESET_FILE: klippy stays
# paused): before its host says that the print ended, which is still a
# print for print_active then, after that, and in the next print, none of
# its buttons heats or moves anything (#300)
def test_handoff_over():
    for loaded in (False, True):
        machine, printer = handed_off()
        saved = printer.buttons()
        if loaded:
            printer.press(saved["_PRINT_CHANGE_LOAD"])
            saved = printer.buttons()
        check(sorted(saved) == (
            ["_PRINT_CHANGE_PURGE", "_PRINT_CHANGE_RESUME"] if loaded
            else ["_PRINT_CHANGE_LOAD"]), "the prompt: %s" % (saved,))
        commands = list(saved.values())
        # (and typed without JOB)
        commands += [c[:c.index(" JOB=")] for c in commands]
        before = dict(printer.m600())
        def refused(command, what, want):
            error = printer.press(command)
            check(error is not None and want in error and not printer.ran
                  and machine.paused and dict(printer.m600()) == before,
                  "%s %s: %s, %s" % (command, what, error, printer.ran))
            return error
        machine.state = "standby"
        for command in commands:
            refused(command, "after the reset", "is over")
        for command in ("M600", "M600 TOOL=0"):
            refused(command, "after the reset", "When there's no print")
        st = printer.status['indx_toolchanger']
        check(st['job_state'] == "none" and st['print_active']
              and not st['pause_without_print'] and st['host_print'],
              "the host's print after the file: %s" % (st,))
        # The host says that its print ended
        machine.host_printing = False
        for command, want in ([(c, "is over") for c in commands]
                              + [("M600", "When there's no print")]):
            error = refused(command, "after the host's end", want)
            check(indx_toolchanger.PAUSE_HINT in error,
                  "%s in a pause with no print: %s" % (command, error))
        # The next file, in the same pause
        machine.start_file()
        for command in commands:
            refused(command, "in the next file", "earlier print")
        check(printer.press("M600") is None
              and "G1 E-20 F2100" in printer.ran
              and printer.m600()['job'] == before['job'] + 1,
              "M600 in the next file: %s, %s"
              % (printer.ran, printer.m600()))
        for command in saved.values():
            check(printer.press(command) is not None and not printer.ran,
                  "%s in the change of the next file: %s"
                  % (command, printer.ran))
    print("ok   the buttons of a change whose file a host handed over")

# Prompts of a change at pause 4, of tool 0, and of one at pause 5, of
# tool 1, at the same step: only the buttons of the second work then
def test_old_buttons():
    machine = Machine(streamed=True, idle="Printing")
    printer = Printer(machine)
    printer.press("M600")
    old_load = unloaded(printer, "the first change")
    printer.press(old_load)
    old = printer.buttons()
    check(sorted(old) == ["_PRINT_CHANGE_PURGE", "_PRINT_CHANGE_RESUME"]
          and printer.m600()['step'] == "loaded",
          "the first change: %s" % (old,))
    check(printer.press(old["_PRINT_CHANGE_RESUME"]) is None
          and not machine.paused, "the first change: %s" % (printer.ran,))
    # A tool change of the print, then the next change
    machine.tool = 1
    printer.press("M600")
    load = unloaded(printer, "the second change")
    check(load != old_load, "the same button twice: %s" % (load,))
    def refused(command, step):
        before = dict(printer.m600())
        error = printer.press(command)
        check(error is not None and not printer.effects()
              and dict(printer.m600()) == before and machine.paused
              and printer.m600()['step'] == step,
              "%s at '%s': %s, %s" % (command, step, error, printer.ran))
        return error
    bare = ["_PRINT_CHANGE_LOAD", "_PRINT_CHANGE_PURGE",
            "_PRINT_CHANGE_RESUME"]
    for command in [old_load, "_PRINT_CHANGE_LOAD PAUSE=99"] + bare:
        refused(command, "unloaded")
    check("a different filament change" in refused(old_load, "unloaded"),
          "the old Continue")
    check(printer.press(load) is None
          and printer.m600()['step'] == "loaded",
          "Continue of the second change: %s" % (printer.ran,))
    fresh = printer.buttons()
    # The step is the same as that of the old buttons now
    for command in list(old.values()) + bare + [old_load, load]:
        refused(command, "loaded")
    check(printer.press(fresh["_PRINT_CHANGE_PURGE"]) is None
          and "G750 E25.0 F4 L" in printer.ran
          and printer.m600()['step'] == "loaded",
          "Purge more: %s" % (printer.ran,))
    for command in old.values():
        refused(command, "loaded")
    check(printer.press(fresh["_PRINT_CHANGE_RESUME"]) is None
          and "RESUME" in printer.ran and not machine.paused,
          "Resume print of the second change: %s" % (printer.ran,))
    print("ok   old buttons in a later change at the same step")

# The first change of a print, and after a restart of klippy the first one
# of the next print: the same pause and the same job by their counts, and the
# same step.  With the same tool and with another one
def test_buttons_after_a_restart():
    def start(tool, variables):
        machine = Machine()
        machine.count = machine.jobs = 0
        machine.tool = tool
        machine.start_file()
        printer = Printer(machine)
        printer.variables.update(variables)
        check(printer.press("M600") is None, "M600: %s" % (printer.ran,))
        return machine, printer
    for tool in (1, 2):
        machine, printer = start(1, {})
        first = printer.buttons()
        printer.press(first["_PRINT_CHANGE_LOAD"])
        old = dict(first, **printer.buttons())
        check(len(old) == 3, "the buttons: %s" % (old,))
        machine, printer = start(tool, printer.variables)
        for step in ("unloaded", "loaded"):
            now = printer.buttons()
            for name, command in old.items():
                numbers = command.split()[1:3]
                check(all([c.split()[1:3] == numbers for c in now.values()]),
                      "the counts of klippy: %s, %s" % (command, now))
                before = dict(printer.m600())
                error = printer.press(command)
                check(error is not None and not printer.ran
                      and (name not in now
                           or "a different filament change" in error)
                      and before == dict(printer.m600())
                      and before['step'] == step and machine.paused,
                      "%s before a restart, T%d '%s' after it: %s, %s"
                      % (command, tool, step, error, printer.ran))
            press = now["_PRINT_CHANGE_LOAD" if step == "unloaded"
                        else "_PRINT_CHANGE_RESUME"]
            check(printer.press(press) is None, "%s: %s"
                  % (press, printer.ran))
        check("RESUME" in printer.ran and not machine.paused,
              "the change after a restart: %s" % (printer.ran,))
    print("ok   buttons from before a restart of klippy")

# A number of a button that is not the one of this change, however near it
# is (#385: "1.5" is no 1): nothing is done
def test_numbers_of_the_buttons():
    machine = Machine()
    machine.tool = 1
    machine.start_file()
    printer = Printer(machine)
    check(printer.press("M600") is None, "M600: %s" % (printer.ran,))
    for step in ("unloaded", "loaded"):
        buttons = printer.buttons()
        for name, command in buttons.items():
            words = command.split()
            check([w.split("=")[0] for w in words[1:]] == [
                "PAUSE", "JOB", "CHANGE"], "the button %s" % (command,))
            for i in (1, 2, 3):
                key, number = words[i].split("=")
                for wrong in (number + ".5", number + ".0", number + "e0",
                              "x" + number, "nan", "", "-" + number):
                    before = dict(printer.m600())
                    error = printer.press(" ".join(
                        words[:i] + ['%s="%s"' % (key, wrong)]
                        + words[i + 1:]))
                    check("a different filament change" in (error or "")
                          and not printer.ran
                          and before == dict(printer.m600()),
                          "%s with %s='%s': %s, %s" % (
                              name, key, wrong, error, printer.ran))
        press = buttons["_PRINT_CHANGE_LOAD" if step == "unloaded"
                        else "_PRINT_CHANGE_RESUME"]
        check(printer.press(press) is None, "%s: %s" % (press, printer.ran))
    check("RESUME" in printer.ran and not machine.paused, "the change")
    print("ok   numbers of the buttons that are none of this change")

# The temperature of a change: that of the print, but for the places of the
# g-code where the nozzle is not as hot as to print.  (After a pick the
# slicer heats to 175 C for PLA first, and to 185 C for one of 230 C.)
def test_temperature():
    for target, nozzle, known, want in (
            (215., 215, True, 215.), (230., 215, True, 230.),
            # (a print that is a little cooler than its filament has it)
            (205., 215, True, 205.), (200., 215, True, 200.),
            # after a pick: PLA, PLA that prints at 230 C, PETG, ASA
            (175., 215, True, 215.), (185., 215, True, 215.),
            (195., 230, True, 230.), (215., 260, True, 260.),
            # as hot as to probe, and off: 150 C and 0 C melt nothing
            (150., 215, True, 215.), (150., 215, False, 215.),
            (0., 215, True, 215.),
            # (nobody knows better)
            (175., 215, False, 175.)):
        machine = Machine(state="printing", idle="Printing")
        printer = Printer(machine)
        printer.status['extruder']['target'] = target
        printer.status['gcode_macro RESUME'] = runner.Status(
            last_extruder_temp=runner.Status(restore=True, temp=target))
        printer.status['filaments'].update(nozzle=nozzle, known=known)
        what = "%.0f C, %d C%s" % (target, nozzle, "" if known else "?")
        ran = []
        for press in ("M600", "_PRINT_CHANGE_LOAD", "_PRINT_CHANGE_PURGE",
                      "_PRINT_CHANGE_RESUME"):
            error = printer.press(printer.buttons().get(press, press))
            heats = [(l[:4], float(l[6:])) for l in printer.ran
                     if l.startswith(("M109 S", "M104 S"))]
            check(error is None and heats[:1] == [("M109", want)],
                  "%s: %s: %s, %s" % (what, press, error, printer.ran))
            ran = heats[1:]
        # (150 C is not given back: RESUME refuses a nozzle that is too cold
        # to extrude.  The pause before a first layer is another matter, see
        # sd_error_cancel_test.py)
        check(ran == ([] if target < 170. or target == want
                      else [("M104", target)])
              and printer.ran[-1] == "RESUME",
              "%s: the print goes on with: %s" % (what, ran))
    print("ok   the temperature of a change")

# What a print has fed is charged to the spool that a tool had, by how often
# that changed (usage_of of filament_db_bridge.py): so also for a print that
# ends at the prompt of M600, and never what the next spool may have fed.
# Whether or not a screen is open, which asks for the new spool at the prompt.
# A spool that ran out fed all of it too, whether a joined tool went on with
# the print (INDX_SPOOL_JOIN leaves [filaments] alone) or the print was
# canceled at the prompt of its M600: the sensor that sees the filament
# leave counts nothing, and filament that comes back in the print is a
# change (#555)
def test_charged():
    sys.path.insert(0, os.path.join(REPO_DIR, "coreone", "host"))
    import filament_db_bridge
    items = [{"id": "f", "name": "PETG", "density": 1.27, "spools": [
        {"id": "spool-a"}, {"id": "spool-b"}]}]
    tmp = tempfile.mkdtemp()
    def cancel(printer, machine, gcode):
        check(printer.press("_AFTER_CANCEL") is None, "the cancel")
        machine.state = "cancelled"
    def is_over(printer, machine, gcode):
        machine.state = "complete"
    def clear(printer, machine, gcode):
        gcode.run("CLEAR_FILAMENT TOOL=0")
    def same_again(printer, machine, gcode):
        gcode.run("SET_FILAMENT TOOL=0 TYPE=PETG")
    def unload(printer, machine, gcode):
        check(printer.press("M600") is None, "the unload")
    def asked(printer, machine, gcode):
        gcode.run("SET_FILAMENT_SPOOL TOOL=0")
    def load(printer, machine, gcode):
        check(printer.press(printer.buttons()["_PRINT_CHANGE_LOAD"]) is None,
              "the load")
    def named(printer, machine, gcode):
        gcode.run("SET_FILAMENT_SPOOL TOOL=0 SPOOL_ID=spool-b")
    def go_on(printer, machine, gcode):
        check(printer.press(printer.buttons()["_PRINT_CHANGE_RESUME"])
              is None, "the resume")
    # (the sensor of the tool: its filament runs out or is pulled out, or
    # filament is pushed in, and the timer of [filaments] looks)
    def leaves(printer, machine, gcode):
        sensor.present = False
        fil._poll(0.)
    def comes(printer, machine, gcode):
        sensor.present = True
        fil._poll(0.)
    def timer(printer, machine, gcode):
        fil._poll(0.)
    # (the unload of M600 pulls the end of a filament that ran out back to
    # the sensor, with the last pull of its ram, and the timer looks then)
    def unload_end_back(printer, machine, gcode):
        def pulled(printer):
            if printer.ran[-1] == "G1 E-21 F900":
                comes(printer, machine, gcode)
        printer.on["G1"] = pulled
        unload(printer, machine, gcode)
        del printer.on["G1"]
        check(sensor.present, "the ram of the unload: %s" % (printer.ran,))
    for steps, is_charged in (
            ((is_over,), True), ((is_over, clear), True),
            ((unload, cancel), True), ((unload, asked, cancel), True),
            ((unload, asked, asked, cancel), True),
            ((unload, cancel, same_again), False),
            ((unload, asked, cancel, same_again), False),
            ((unload, asked, named, cancel), False),
            ((unload, load, go_on, is_over), False),
            ((unload, asked, load, go_on, is_over), False),
            ((unload, load, named, go_on, is_over), False),
            ((unload, load, cancel), False),
            ((unload, asked, load, cancel), False),
            ((unload, load, go_on, is_over, clear), False),
            ((unload, asked, load, go_on, is_over, clear), False),
            ((unload, load, named, go_on, is_over, clear), False),
            ((unload, load, go_on, unload, cancel), False),
            ((unload, load, go_on, unload, asked, cancel), False),
            ((same_again, is_over), False),
            ((same_again, is_over, clear), False),
            # It ran out and a joined tool went on: read before the tool
            # is forgotten, and after
            ((leaves, is_over), True), ((leaves, is_over, timer), True),
            # It ran out, and the print was canceled at the prompt
            ((leaves, unload, cancel), True),
            ((leaves, unload, asked, cancel), True),
            ((leaves, unload, cancel, timer), True),
            ((leaves, unload, comes, cancel), True),
            ((leaves, unload, comes, load, go_on, is_over), False),
            ((leaves, unload, comes, load, cancel), False),
            # ... and its own unload had pulled the end of the old filament
            # back to the sensor: that is no filament that somebody pushed in
            ((leaves, unload_end_back, cancel), True),
            ((leaves, unload_end_back, cancel, timer), True),
            ((leaves, unload_end_back, leaves, cancel, timer), True),
            ((leaves, unload_end_back, load, go_on, is_over), False),
            # An M600 of the file: the owner pulls the filament out
            ((unload, leaves, cancel), True),
            ((unload, leaves, comes, cancel), True),
            ((unload, leaves, comes, load, go_on, is_over), False),
            # Pulled out and pushed in by hand, with no M600
            ((leaves, comes, is_over), False),
            ((leaves, comes, leaves, is_over, timer), False)):
        machine = Machine(state="printing", idle="Printing")
        printer, fil, gcode = with_record(
            machine, os.path.join(tmp, "variables.cfg"))
        gcode.run("SET_FILAMENT TOOL=0 TYPE=PETG SPOOL_ID=spool-a")
        sensor = filament_spool_test.PresenceSensor()
        fil.clear_on_removal = True
        fil._sensor_objs, fil._present = [sensor] + [None] * 7, [None] * 8
        fil._poll(0.)
        def reading(fed):
            return {"id": 1, "extruded": [fed],
                    "slots": fil.get_status(0.)['slots']}
        before = reading(0.)
        for step in steps:
            step(printer, machine, gcode)
            machine.current_job(False)
        usage, skipped = filament_db_bridge.usage_of(
            before, reading(5000.), items)
        what = ", ".join([step.__name__ for step in steps])
        check([(u["tool"], u["spoolId"]) for u in usage]
              == [(0, "spool-a")] * is_charged and bool(skipped)
              != is_charged, "%s: charged %s, %s, %s" % (
                  what, usage, skipped, fil.get_status(0.)['slots'][0]))
    shutil.rmtree(tmp)
    print("ok   what a print has fed is charged to its spool")

# The printer with the real [filaments], whose variables are kept in a file
def with_record(machine, varfile):
    printer = Printer(machine)
    machine.objects['indx_toolchanger'] = machine
    machine.get_held_tool = lambda: (True, machine.tool)
    fil, gcode = filament_spool_test.start(varfile)
    fil.printer.objects['indx_toolchanger'] = machine
    machine.print_job.send_event = (
        lambda event, *params: fil._handle_job(*params))
    fil.said = said = []
    gcode.respond_info = said.append
    def record(printer):
        gcode.run(printer.ran[-1])
    for name in ("_NOTE_FILAMENT_OUT", "SET_FILAMENT_SPOOL"):
        printer.on[name] = record
    class Record(dict):
        def __getattr__(self, name):
            return fil.get_status(0.)[name]
        __getitem__ = __getattr__
    printer.status['filaments'] = Record()
    return printer, fil, gcode

def test_record():
    tmp = tempfile.mkdtemp()
    varfile = os.path.join(tmp, "variables.cfg")
    # What the tool has on record: its material, its spool, whether that is
    # out.  And its material after a restart of klippy.
    def has(fil):
        slot = fil.get_status(0.)['slots'][0]
        restarted = filament_spool_test.start(varfile)[0].get_status(0.)
        spool = restarted['slots'][0]['spool_id']
        return (slot['material'], slot['spool_id'],
                fil.get_status(0.)['out'][0],
                restarted['slots'][0]['material'], spool)
    KEPT = ("PETG", "spool-a", False, "PETG", "spool-a")
    # (a screen asks which spool of the same material goes in meanwhile)
    OUT = ("PETG", "spool-a", True, "---", None)
    EMPTY = ("---", None, False, "---", None)
    LOADED = ("PETG", None, False, "PETG", None)
    def start(streamed=False, to_prompt=True):
        machine = Machine(state="standby" if streamed else "printing",
                          streamed=streamed, idle="Printing")
        printer, fil, gcode = with_record(machine, varfile)
        gcode.run("SET_FILAMENT TOOL=0 TYPE=PETG SPOOL_ID=spool-a")
        check(has(fil) == KEPT, "before the change: %s" % (has(fil),))
        # An unload that stops with an error, and once more: on its way to
        # the bin the tool is as it was
        def fails(printer):
            raise runner.Refused("the unload stopped")
        printer.on["M400"] = fails
        check("the unload stopped" in printer.press("M600")
              and has(fil) == KEPT, "an unload that stopped: %s" % (has(fil),))
        del printer.on["M400"]
        # ... and in its ram the filament is out already, wherever up to
        # 55 mm back it is: noted before the ram (#555)
        def breaks(printer):
            if printer.ran[-1] == "G1 E-20 F2100":
                raise runner.Refused("the ram stopped")
        printer.on["G1"] = breaks
        check("the ram stopped" in printer.press("M600")
              and printer.m600()['step'] == "unloading"
              and has(fil) == OUT, "a ram that stopped: %s" % (has(fil),))
        del printer.on["G1"]
        if not to_prompt:
            return machine, printer, fil
        check(printer.press("M600") is None
              and printer.m600()['step'] == "unloaded"
              and has(fil) == OUT, "unloaded: %s" % (has(fil),))
        return machine, printer, fil
    # The load: from when the filament is fed on
    machine, printer, fil = start()
    def fails(printer):
        raise runner.Refused("not heated")
    printer.on["M109"] = fails
    check("not heated" in printer.press(printer.buttons()[
        "_PRINT_CHANGE_LOAD"]) and has(fil)[2:] == OUT[2:],
          "a load that did not heat: %s" % (has(fil),))
    del printer.on["M109"]
    check(printer.press("M600") is None
          and printer.press(printer.buttons()["_PRINT_CHANGE_LOAD"]) is None
          and has(fil) == LOADED, "loaded: %s" % (has(fil),))
    ran = printer.ran
    check(ran.index("_NOTE_FILAMENT_OUT TOOL=0 OUT=0")
          < ran.index("G1 E15 F600"), "noted before it is fed: %s" % (ran,))
    # (nothing is out any more: the end of the print forgets nothing)
    printer.press(printer.buttons()["_PRINT_CHANGE_RESUME"])
    machine.state = "complete"
    machine.current_job(False)
    check(has(fil) == LOADED and not fil.said, "after the print: %s"
          % (has(fil),))
    # A cancel, the end of a host's print, the next one, and a file that is
    # taken away: with nothing that a macro does
    def cancel(machine, printer):
        check(printer.press("_AFTER_CANCEL") is None
              and printer.m600()['step'] == "", "the cancel")
        machine.state = "cancelled"
    def host_ends(machine, printer):
        machine.host_printing = False
    def host_starts(machine, printer):
        machine.host_prints += 1
    def reset(machine, printer):
        machine.state = "standby"
    # At the prompt, and after a ram that stopped
    for end, streamed, to_prompt in (
            (cancel, False, True), (reset, False, True),
            (host_ends, True, True), (host_starts, True, True),
            (cancel, False, False), (host_ends, True, False)):
        machine, printer, fil = start(streamed, to_prompt)
        changes = fil.changes[0]
        end(machine, printer)
        machine.current_job(False)
        check(has(fil) == EMPTY and fil.changes[0] == changes + 1
              and len(fil.said) == 1 and "recorded as empty" in fil.said[0],
              "%s%s: %s, %s" % (end.__name__, "" if to_prompt else
                                " after a ram that stopped", has(fil),
                                fil.said))
    # Without a material on record there is nothing to put back
    machine = Machine(state="printing", idle="Printing")
    printer, fil, gcode = with_record(machine, varfile)
    check(printer.press("M600") is None and has(fil) == EMPTY
          and printer.press(printer.buttons()["_PRINT_CHANGE_LOAD"]) is None
          and has(fil) == EMPTY, "no material: %s" % (has(fil),))
    shutil.rmtree(tmp)
    print("ok   what the tool has on record in a change")

# The prompt of the change goes with its print, and no other one does
# The last step fails, on its way from the purge to the place of the pause:
# M600 asks its last question again, with the nozzle in the bin, and
# "Resume print" goes on from there.  Filament that the step had pulled back
# is pushed forth before it purges once more.
def test_last_step_again():
    for where in ("in the bin", "over the bed"):
        for back in (0., 4., None):
            machine = Machine(state="printing", idle="Printing")
            printer = Printer(machine)
            printer.press("M600")
            printer.press(unloaded(printer, "M600"))
            printer.m600()['step'] = "resuming"
            printer.status['indx_nozzle_cleaner']['in_cleaner'] = (
                where == "in the bin")
            printer.status['indx_auto_retract']['retracted'] = [back] * 8
            what = "a last step that failed %s, %s mm back" % (where, back)
            error = printer.press("M600")
            ways = [line for line in printer.ran if line.startswith("G12")]
            check(error is None and printer.m600()['step'] == "loaded"
                  and ways == (["G12 S91"] if where == "in the bin" else [])
                  + ["G12 S90"], "%s: %s, %s" % (what, error, printer.ran))
            error = printer.press(printer.buttons()["_PRINT_CHANGE_RESUME"])
            check(error is None and not machine.paused
                  and "RESUME" in printer.ran, "%s, Resume print: %s, %s"
                  % (what, error, printer.ran))
            forth = [i for i, line in enumerate(printer.ran)
                     if line.startswith("G1 E4")]
            purge = min([i for i, line in enumerate(printer.ran)
                         if line.startswith("G12")])
            check(len(forth) == (1 if back else 0)
                  and (not forth or forth[0] < purge),
                  "%s, pushed forth: %s" % (what, printer.ran))
    # (what the printer pulled back by itself it pushes forth by itself)
    printer = Printer(Machine(state="printing", idle="Printing"))
    printer.press("M600")
    printer.press(unloaded(printer, "M600"))
    printer.status['indx_auto_retract'].update(retracted=[4.] * 8,
                                               auto=[True] * 8)
    printer.press(printer.buttons()["_PRINT_CHANGE_RESUME"])
    check(not [line for line in printer.ran if line.startswith("G1 E4")],
          "a retraction of the printer: %s" % (printer.ran,))
    print("ok   a last step that failed is done again")

def test_cancel_ends_the_prompt():
    END = 'RESPOND TYPE=command MSG="action:prompt_end"'
    def ended(printer):
        error = printer.press("_AFTER_CANCEL")
        check(error is None and printer.m600()['step'] == "",
              "the cancel: %s, %s" % (error, printer.ran))
        return END in printer.ran
    for streamed in (False, True):
        for loaded in (False, True):
            machine = Machine(state="standby" if streamed else "printing",
                              streamed=streamed, idle="Printing")
            printer = Printer(machine)
            check(not ended(printer), "a cancel without a change")
            printer.press("M600")
            load = unloaded(printer, "M600")
            if loaded:
                printer.press(load)
            check(ended(printer), "at the prompt (loaded: %s)" % (loaded,))
            check(not ended(printer), "once more")
    # While a step runs, or once it has stopped, there is no prompt of it
    for step in ("unloading", "loading", "resuming"):
        printer = Printer(Machine(state="printing", idle="Printing"))
        printer.press("M600")
        printer.m600()['step'] = step
        check(not ended(printer), "a change that is '%s'" % (step,))
    # The change of an earlier pause, and of an earlier print
    for later in ("count", "jobs"):
        machine = Machine(state="printing", idle="Printing")
        printer = Printer(machine)
        printer.press("M600")
        setattr(machine, later, getattr(machine, later) + 1)
        check(not ended(printer), "a change of before (%s)" % (later,))
    print("ok   a cancel ends the prompt of a change")

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
    print("PASSED")

if __name__ == "__main__":
    main()
