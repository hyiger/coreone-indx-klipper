#!/usr/bin/env python3
# SCREEN_LIVE_Z (coreone/macros/screen.cfg): the nozzle height of the
# print that runs, set from a screen.  Which print it is for, how far it
# goes, and what klippy's own gcode_move makes of it: the nozzle moves by
# what is new and no more, and a command that comes twice does nothing.
# (That the next print starts at 0: new_print_test.py.)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import re

import calibration_buttons_test as runner
import new_print_test
import number_params_test as params
from number_params_test import check

def make(state="printing", source="file", job=3, homed="xyz"):
    printer = params.make()
    printer.status['indx_toolchanger'].update(
        job=job, job_state=state, job_source=source if job else None)
    if source == "file" and state in ("printing", "paused"):
        printer.status['print_stats']['state'] = state
    printer.status['toolhead']['homed_axes'] = homed
    return printer

def send(printer, line):
    printer.ran = []
    printer.run(line)
    return printer.ran

def refused(printer, line, want):
    try:
        send(printer, line)
    except runner.Refused as e:
        check(want in str(e) and not printer.ran, "%s: %s, %s"
              % (line, e, printer.ran))
        return
    check(False, "%s was taken: %s" % (line, printer.ran))

def test_which_print():
    for source in ("file", "host"):
        for line in ("SCREEN_LIVE_Z Z=-0.05 JOB=3", "SCREEN_LIVE_Z Z=-0.05"):
            got = send(make(source=source), line)
            check(got == ["SET_GCODE_OFFSET Z=-0.05 MOVE=1 MOVE_SPEED=5"],
                  "%s in the print of a %s: %s" % (line, source, got))
        for job in ("2", "4", "-1", "", "3.0", "yes"):
            refused(make(source=source), 'SCREEN_LIVE_Z Z=0.1 JOB="%s"'
                    % (job,), "That print is over")
        refused(make("paused", source), "SCREEN_LIVE_Z Z=0.1 JOB=3",
                "while the print is paused")
    refused(make("none"), "SCREEN_LIVE_Z Z=0.1", "only be changed during")
    refused(make("none"), "SCREEN_LIVE_Z Z=0.1 JOB=3", "only be changed")
    # The start of a print, before it has homed: the offset, and no move
    for homed in ("", "xy"):
        got = send(make(homed=homed), "SCREEN_LIVE_Z Z=0.1 JOB=3")
        check(got == ["SET_GCODE_OFFSET Z=0.1"], "homed '%s': %s"
              % (homed, got))

def test_limits():
    printer = make()
    most = printer.status["gcode_macro SCREEN_LIVE_Z"]
    # (what a screen reads)
    check((most['max_down'], most['max_up']) == (.5, 1.), "the limits: %s"
          % (most,))
    want = "from -0.50 to 1.00"
    for z in ("-0.51", "1.01", "-5", "nan", "inf", "-inf", "", "up", "1,5"):
        refused(printer, 'SCREEN_LIVE_Z Z="%s"' % (z,), want)
    refused(printer, "SCREEN_LIVE_Z", want)
    refused(printer, "SCREEN_LIVE_Z JOB=3", want)
    # An owner who has set others
    most.update(max_down=0.2, max_up=0.3)
    refused(printer, "SCREEN_LIVE_Z Z=-0.25", "from -0.20 to 0.30")
    refused(printer, "SCREEN_LIVE_Z Z=0.35", "from -0.20 to 0.30")
    check(send(printer, "SCREEN_LIVE_Z Z=0.3"), "at the limit")

# With klippy's own gcode_move: where the nozzle goes
def test_moves():
    move = new_print_test.Machine().move
    moves = []
    move.is_printer_ready, move.absolute_move_callback = True, None
    move.move_with_transform = lambda pos, speed: moves.append(
        (round(pos[2], 6), speed))
    move.last_position = [100., 100., .4, 0.]
    move.axis_map = {'X': 0, 'Y': 1, 'Z': 2, 'E': 3}
    gcmd = move.printer.lookup_object('gcode').create_gcode_command
    printer = make()
    def live(z):
        del moves[:]
        line, = send(printer, "SCREEN_LIVE_Z Z=%s JOB=3" % (z,))
        move.cmd_SET_GCODE_OFFSET(gcmd("SET_GCODE_OFFSET", line, dict(
            re.findall(r"(\w+)=(\S+)", line))))
        return moves[:]
    check(live("-0.025") == [(.375, 5.)], "down: %s" % (moves,))
    check(live("-0.025") == [(.375, 5.)], "the same again: %s" % (moves,))
    check(live("-0.05") == [(.35, 5.)], "further: %s" % (moves,))
    # The next layer of the file is that much lower too
    move.cmd_G1(gcmd("G1", "G1 Z0.6", {'Z': "0.6"}))
    check(moves[-1][0] == .55, "the next layer: %s" % (moves,))
    check(live("0") == [(.6, 5.)], "back: %s" % (moves,))
    check(move.get_status()['homing_origin'][2] == 0., "what a screen reads")

if __name__ == "__main__":
    for test in (test_which_print, test_limits, test_moves):
        test()
        print("ok   %s" % (test.__name__,))
    print("PASSED")
