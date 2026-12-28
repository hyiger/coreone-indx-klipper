#!/usr/bin/env python3
# SCREEN_LIVE_Z (coreone/macros/screen.cfg): the nozzle height of the
# print that runs, set from a screen.  Which print it is for, how far it
# goes, and what klippy's own gcode_move makes of it: the nozzle moves by
# what is new and no more, and a command that comes twice does nothing.  One
# whose move is refused changes nothing (#484), also of any other
# SET_GCODE_OFFSET.  (That the next print starts at 0: new_print_test.py.)
# FROM: the height that the step was made from has to be the one there is.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import re

import calibration_buttons_test as runner
import exclude_object_test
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

def test_from():
    printer = make()
    origin = printer.status['gcode_move']['homing_origin']
    def at(z):
        printer.status['gcode_move']['homing_origin'] = type(origin)(
            list(origin)[:2] + [z] + list(origin)[3:])
    for height, good, bad in (
            (0., ("0", "0.001", "-0.001", "-0.0"), ("0.0015", "-0.0015")),
            (.4, ("0.4", ".4", "0.401", "0.399", "4e-1"),
             ("0.402", "0.398", "0", "-0.4")),
            (-.075, ("-0.075", "-0.0755"), ("-0.077", "0.075", "0"))):
        at(height)
        says = "It's %.3f mm now, so nothing was changed" % (height,)
        for value in good:
            got = send(printer, "SCREEN_LIVE_Z Z=0.1 JOB=3 FROM=" + value)
            check(got == ["SET_GCODE_OFFSET Z=0.1 MOVE=1 MOVE_SPEED=5"],
                  "FROM=%s at %s: %s" % (value, height, got))
        for value in bad + ("nan", "inf", "-inf", "", "up", "0,4"):
            refused(printer, 'SCREEN_LIVE_Z Z=0.1 JOB=3 FROM="%s"'
                    % (value,), says)
        # (as it was without it)
        check(send(printer, "SCREEN_LIVE_Z Z=0.1 JOB=3"), "without FROM")
    # (no "-0.000")
    at(-0.0002)
    refused(printer, "SCREEN_LIVE_Z Z=0.1 JOB=3 FROM=1", "It's 0.000 mm now")
    # After all else that it looks at
    refused(printer, "SCREEN_LIVE_Z Z=9 JOB=3 FROM=1", "from -0.50 to 1.00")
    refused(printer, "SCREEN_LIVE_Z Z=0.1 JOB=2 FROM=1", "That print is over")
    refused(make("paused"), "SCREEN_LIVE_Z Z=0.1 JOB=3 FROM=1",
            "while the print is paused")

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

# A printer whose axes have limits, with klippy's own g-code: the head at a
# height, with an offset
LIMITS = ((-1., 262.), (-34.5, 206.5), (-5., 270.))

def limited(z, offset):
    printer = exclude_object_test.start(None)
    accept = printer.gm.move_with_transform
    def move(newpos, speed):
        for value, (low, high) in zip(newpos, LIMITS):
            if not low <= value <= high:
                raise printer.command_error("Move out of range")
        accept(newpos, speed)
    printer.gm.move_with_transform = move
    printer.send("SET_GCODE_OFFSET Z=%s" % (offset,))
    printer.send("G1 X100 Y100 Z%.4f F6000" % (z - offset,))
    # (a macro, and one that goes on after an error in it)
    gcode = printer.gcode
    def carry_on(gcmd):
        try:
            gcode.run_script_from_command(gcmd.get('RUN'))
        except printer.command_error:
            pass
    gcode.register_command("MACRO", lambda gcmd: (
        gcode.run_script_from_command(gcmd.get('RUN'))))
    gcode.register_command("CARRY_ON", carry_on)
    printer.moves()
    return printer

# Where the head is, where the g-code has it, and the offsets
def places(printer):
    status = printer.gm.get_status()
    return [[round(v, 6) for v in list(pos)[:4]] for pos in (
        printer.toolhead.get_position(), status['position'],
        status['gcode_position'], status['homing_origin'])]

def test_refused_move():
    # (at the upper and at the lower limit: a step that is too far, a place
    # that the next layer of the file can go to, and a step that is not)
    for z, offset, step, layer, good in (
            (269.8, 0., .5, 269.9, .1), (269.8, .1, .5, 269.85, .1),
            (-4.8, 0., -.5, -4.9, -.1), (-4.8, -.1, -.4, -4.85, -.1)):
        live, = send(make(), "SCREEN_LIVE_Z Z=%.3f JOB=3" % (offset + step,))
        check(live.endswith("MOVE=1 MOVE_SPEED=5"), "the line: %s" % (live,))
        for line in (live, "SET_GCODE_OFFSET Z_ADJUST=%s MOVE=1" % (step,),
                     "SET_GCODE_OFFSET X=2 Y=-1 Z=%s MOVE=1"
                     % (offset + step,),
                     "SET_GCODE_OFFSET X_ADJUST=500 Z_ADJUST=%s E=1 MOVE=1"
                     % (good,),
                     "SET_GCODE_OFFSET Z=%s MOVE=1 MOVE_SPEED=0" % (good,),
                     "SET_GCODE_OFFSET Z=%s MOVE=1 MOVE_SPEED=fast"
                     % (good,),
                     "SET_GCODE_OFFSET Z=%s MOVE=yes" % (good,),
                     "SET_GCODE_OFFSET X=1 Z=up"):
            for sent in ("%s", "MACRO RUN='%s'", "CARRY_ON RUN='%s'"):
                printer = limited(z, offset)
                before = places(printer)
                what = "%s at Z%s with an offset of %s" % (
                    sent % (line,), z, offset)
                for again in range(2):
                    try:
                        printer.send(sent % (line,))
                    except printer.command_error:
                        pass
                    else:
                        check(sent.startswith("CARRY_ON"),
                              "%s was taken" % (what,))
                    check(places(printer) == before
                          and not printer.moves(), "%s (%d): %s, not %s"
                          % (what, again, places(printer), before))
                # The file goes on, and a step that is not too far works
                printer.file(["G1 Z%s F720" % (layer,)])
                check(places(printer)[0][2] == round(layer + offset, 6),
                      "%s: the next layer at %s" % (what, places(printer)))
                printer.file(["G1 Z%s F720" % (z - offset,)])
                printer.send("SET_GCODE_OFFSET Z_ADJUST=%s MOVE=1" % (good,))
                now = places(printer)
                check(now[0][2] == round(z + good, 6)
                      and now[3][2] == round(offset + good, 6)
                      and now[2] == before[2], "%s: a good one after it: %s"
                      % (what, now))
        # Without MOVE nothing can be refused: the lines that come do it
        printer = limited(z, offset)
        before = places(printer)
        printer.send("SET_GCODE_OFFSET Z_ADJUST=%s" % (step,))
        now = places(printer)
        check(now[:2] == before[:2] and not printer.moves()
              and now[3][2] == round(offset + step, 6), "no move: %s" % (now,))
    # A line that is refused is not where the g-code goes on from
    for sent in ("%s", "MACRO RUN='%s'", "CARRY_ON RUN='%s'"):
        printer = limited(100., .1)
        before = places(printer)
        for line in ("G1 X50 Z999", "G1 X50 Z1..5", "G1 X50 Z99 F0"):
            try:
                printer.send(sent % (line,))
            except printer.command_error:
                pass
            check(places(printer) == before, "%s: %s, not %s"
                  % (sent % (line,), places(printer), before))
    # A state that is brought back is there, also if the head can't go back:
    # the G91 of a macro is not for the lines that come
    printer = limited(100., .1)
    printer.send("SAVE_GCODE_STATE NAME=a\nG91\nG1 Z5\nG92 Z0")
    def not_homed(newpos, speed):
        raise printer.command_error("Must home axis first")
    printer.gm.move_with_transform = not_homed
    for again in range(2):
        try:
            printer.send("RESTORE_GCODE_STATE NAME=a MOVE=1")
        except printer.command_error:
            pass
        else:
            check(False, "it went back")
        status = printer.gm.get_status()
        check(status['absolute_coordinates'] and places(printer)[:3] == [
            [100., 100., 105.] + places(printer)[0][3:]] * 2 + [
            [100., 100., 104.9] + places(printer)[2][3:]],
              "a state that was brought back: %s, %s"
              % (status, places(printer)))

if __name__ == "__main__":
    for test in (test_which_print, test_limits, test_from, test_moves,
                 test_refused_move):
        test()
        print("ok   %s" % (test.__name__,))
    print("PASSED")
