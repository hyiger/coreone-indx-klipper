#!/usr/bin/env python3
# SCREEN_FEED (coreone/macros/screen.cfg): how far filament may be pushed
# and pulled by hand, how fast, and what is known of a tool afterwards.
# Filament that was pulled back as far as by an unload is unloaded: taken
# for loaded, the next print would push it forth by all that, out of the
# drive gears or not.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import re

import auto_retract_gcode_test as follow
import calibration_buttons_test as runner
import number_params_test as params
from number_params_test import check

TOOL = 1

# A printer with tool 1 in the head, whose filament is followed by
# [indx_auto_retract] (None: not known how far it is back)
def make(back=0., loaded=True):
    printer = params.make()
    retract = follow.make()
    retract.changer.tool = TOOL
    retract._set(TOOL, back, False)
    status = printer.status['indx_auto_retract']
    def update():
        status.update(retract.get_status(0.))
    update()
    filaments = printer.status['filaments']
    filaments['material_unknown'] = not loaded
    def move(p):
        length = float(re.search(r" E(\S+)", p.ran[-1]).group(1))
        retract.prepare_move(length)
        retract.note_move(length)
        update()
    def clear(p):
        filaments['material_unknown'] = True
    def forget(p):
        check(p.ran[-1].endswith("TOOL=%d UNKNOWN=1" % (TOOL,)), p.ran[-1])
        retract._set(TOOL, None, False)
        update()
    printer.on.update({'G1': move, 'CLEAR_FILAMENT': clear,
                       'SET_INDX_RETRACTED': forget})
    return printer

def feed(printer, length):
    printer.ran = []
    printer.run("SCREEN_FEED TOOL=%d LENGTH=%s" % (TOOL, length))
    return printer.ran

def is_empty(printer):
    return printer.status['filaments']['material_unknown']
def get_back(printer):
    return printer.status['indx_auto_retract']['retracted'][TOOL]

def test_lengths():
    printer = make()
    most = printer.status["gcode_macro SCREEN_FEED"]
    # (what a screen reads)
    check((most['max_push'], most['max_pull']) == (10, 60),
          "the lengths that a screen may ask for: %s" % (most,))
    for length in ("10.01", "60", "-60.01", "-100"):
        try:
            feed(printer, length)
        except runner.Refused as e:
            check("at most 10 mm to push" in str(e)
                  and "at most 60 mm" in str(e) and not printer.ran,
                  "a length of %s: %s, %s" % (length, e, printer.ran))
        else:
            raise SystemExit("FAIL a length of %s" % (length,))
    print("ok   10 mm forth and 60 mm back at the most, and it says so")

def test_speed():
    for length, speed in (("10", 180), ("-10", 300), ("-10.5", 600),
                          ("-60", 600)):
        ran = feed(make(), length)
        moves = [line for line in ran if line.startswith("G1")]
        check(len(moves) == 1 and moves[0].endswith("F%d" % (speed,)),
              "the speed of %s mm: %s" % (length, moves))
    print("ok   a long way back at 10 mm/s")

def test_unloaded():
    # (length of each pull, how far it was back, is it unloaded then)
    for pulls, back, unloaded in (
            ((-60,), 0., True), ((-60,), 8.8, True), ((-60,), None, True),
            ((-46.2,), 8.8, True), ((-46.1,), 8.8, False),
            ((-10,), 0., False), ((-10,), None, False),
            ((-30,), None, False), ((-30, -30), None, True),
            ((-30, 10, -30), None, False), ((-30, 10, -35), None, True),
            ((10, -50), None, False), ((-10,) * 5, 0., False),
            ((-10,) * 6, 0., True), ((-30, -30), 0., True)):
        printer = make(back)
        said = []
        for length in pulls:
            said += feed(printer, length)
        texts = [line for line in said if line.startswith("RESPOND")]
        what = "%s mm from %s" % (pulls, back)
        check(is_empty(printer) == unloaded, "%s: loaded %s"
              % (what, not is_empty(printer)))
        check(len(texts) == unloaded, "%s: %s" % (what, texts))
        if unloaded:
            check(get_back(printer) is None and "as empty" in texts[0],
                  "%s: %s, %s" % (what, get_back(printer), texts))
        elif back is not None:
            check(abs(get_back(printer) - back + sum(pulls)) < 0.001,
                  "%s: %s back" % (what, get_back(printer)))
    print("ok   as far back as after an unload is unloaded, in one pull or"
          " in several")

def test_empty():
    # The piece that a cold pull leaves in a tool that is recorded as
    # empty: nothing to forget, and no message at each pull
    printer = make(None, loaded=False)
    for i in range(3):
        ran = feed(printer, -60)
        check(not [line for line in ran if line.startswith(
            ("RESPOND", "CLEAR_FILAMENT"))], "an empty tool: %s" % (ran,))
    check(is_empty(printer) and get_back(printer) is None, "an empty tool")
    # ... nor is what is known of its filament left at 60 mm
    printer = make(5., loaded=False)
    feed(printer, -60)
    check(get_back(printer) is None, "an empty tool, 65 mm back")
    print("ok   an empty tool stays empty")

def test_forth():
    # What goes forth again was not unloaded, and a push is no pull
    printer = make()
    feed(printer, -40)
    for i in range(4):
        feed(printer, 10)
    check(not is_empty(printer) and get_back(printer) == 0.,
          "40 mm back and forth: %s" % (get_back(printer),))
    printer = make(58.)
    ran = feed(printer, 2)
    check(not is_empty(printer) and "CLEAR_FILAMENT TOOL=1" not in ran,
          "a push: %s" % (ran,))
    print("ok   back and forth again leaves the tool loaded")

def main():
    test_lengths()
    test_speed()
    test_unloaded()
    test_empty()
    test_forth()
    print("PASSED")

if __name__ == '__main__':
    main()
