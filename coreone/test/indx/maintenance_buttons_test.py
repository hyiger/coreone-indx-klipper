#!/usr/bin/env python3
# The buttons of a load and of a cold pull (coreone/macros/filament.cfg,
# cold_pull.cfg) that are pressed late, and the cleanup a second after a
# cancel (cancel.cfg).  A prompt stays on the screen when a print is
# started in the meantime - also one that a host streams, or has paused,
# which print_stats does not see (#224): no answer may home, change the
# tool, heat or cool then.  And the cleanup after a cancel moves nothing
# when a print or somebody's work at the head has come first (#238).
#
# The macros are the real ones, run by the stand-in for klippy of
# calibration_buttons_test.py.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re
import macros_test
import calibration_buttons_test as runner

CONFIGS = tuple(os.path.join(macros_test.MACRO_DIR, name) for name in (
    "filament.cfg", "cold_pull.cfg", "cancel.cfg", "calibration.cfg"))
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

# tool: the one in the head.  vent: whether the printer has one, which
# opened by itself and is open
def make(tool=0, vent=True, **state):
    def pick(printer):
        m = re.search(r"TOOL=(\d+)", printer.ran[-1])
        printer.status['indx_toolchanger']['tool'] = int(m.group(1))
    def clean(printer):
        cleaner = printer.status['indx_nozzle_cleaner']
        if printer.ran[-1] == "G12 S90":
            cleaner['in_cleaner'] = True
        elif printer.ran[-1] == "G12 S91":
            cleaner['in_cleaner'] = False
    printer = runner.Printer(configs=CONFIGS, on={
        'INDX_PICK_TOOL': pick, 'G12': clean}, **state)
    st = printer.status
    st['indx_toolchanger'].update(
        tool=tool, state="ready", notice="", host_print=False,
        host_prints=0, last_change=runner.Status(id=None, completed=True))
    st['print_stats'].update(job_count=0)
    st['pause_resume'].update(pause_count=0)
    st['filaments'] = runner.Status(
        available=["PLA", "PETG"], known=True, load_temp=230, nozzle=215,
        loaded=["PLA"] * 8)
    st['configfile'].settings['extruder'] = {'min_extrude_temp': 170}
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
                   host_prints=changer['host_prints'] + 1)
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
              and "heaters are left alone" in " ".join(printer.ran),
              "Abort, a host's print is %s: %s" % (state, printer.ran))
        printer = make()
        load(printer)
        printer.ran = []
        printer.run("_LOAD_FILAMENT_ABORT")
        check("SET_INDX_TOOL_TEMPERATURE TOOL=1 TARGET=0" in printer.ran,
              "Abort without a print: %s" % (printer.ran,))

# The other filament commands: not in the print of a host either, before
# they pick, heat or move anything (#256); idle, they run
def test_other_filament_commands():
    def unload_printer():
        printer = make()
        printer.status['indx_auto_retract'] = runner.Status(
            retracted=[1.] * 8, auto=[False] * 8)
        printer.status['indx_model'].update(pause_park=[125., 190.])
        return printer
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

# A pause of klippy with no print (PAUSE at idle, #262): the head is not
# taken, and the refusal says how to end that pause
def test_bare_pause():
    hint = " (a pause with no print: CANCEL_PRINT or CLEAR_PAUSE ends it)"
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

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
