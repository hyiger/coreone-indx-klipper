#!/usr/bin/env python3
# The count of the waste bin (coreone/macros/wastebin.cfg): what the
# counters of klippy have at a look is added to the fill that is saved.
# The counters start at 0 with klippy, and so does the count of what was
# seen of them: a purge before the first look is a purge too (#228).
# And the pause of a print for a full bin: once, with buttons that go on
# with that print only.
#
# The macros are the real ones, and run by the small stand-in for klippy
# of calibration_buttons_test.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import re
import calibration_buttons_test as runner

CONFIG = runner.macros_test.os.path.join(runner.macros_test.MACRO_DIR,
                                         "wastebin.cfg")
WASTEBIN = "gcode_macro WASTEBIN"
PURGE = 8.6

check = runner.check

def make(fill=None, on={}):
    variables = {} if fill is None else {'wastebin_fill': fill}
    printer = runner.Printer(configs=(runner.CONFIG, CONFIG),
                             variables=variables, on=on)
    printer.status['toolhead']['extruder'] = "extruder"
    printer.status['extruder'] = runner.Status(target=215.)
    printer.status['indx_toolchanger']['stats'] = runner.Status(
        print_picks=0)
    printer.status['indx_nozzle_cleaner']['sequence_counts'] = (
        runner.Status(purge_clean=0))
    return printer

def counters(printer, picks=None, purges=None):
    if picks is not None:
        printer.status['indx_toolchanger'].stats['print_picks'] = picks
    if purges is not None:
        cleaner = printer.status['indx_nozzle_cleaner']
        cleaner.sequence_counts['purge_clean'] = purges

def look(printer):
    printer.ran = []
    printer.run("_WASTEBIN_LOOK")
    return printer.variables.get('wastebin_fill')

# A purge that was over before the first look
def test_first_look():
    printer = make()
    counters(printer, purges=1)
    fill = look(printer)
    check(fill is not None and abs(fill - PURGE) < 0.05,
          "a purge before the first look: %s" % (fill,))
    check(printer.status[WASTEBIN].last_purges == 1,
          "it is seen: %s" % (printer.status[WASTEBIN].last_purges,))
    counters(printer, purges=2)
    fill = look(printer)
    check(abs(fill - 2 * PURGE) < 0.05, "and the next one: %s" % (fill,))

# Nothing new: nothing is saved
def test_unchanged():
    printer = make(fill=100.0)
    counters(printer, purges=3)
    first = look(printer)
    check(abs(first - (100.0 + 3 * PURGE)) < 0.05,
          "three purges: %s" % (first,))
    look(printer)
    check(not [line for line in printer.ran
               if line.startswith("SAVE_VARIABLE")]
          and printer.variables['wastebin_fill'] == first,
          "a second look with nothing new: %s" % (printer.ran,))

# A start with nothing done: nothing is counted
def test_nothing():
    printer = make(fill=50.0)
    look(printer)
    check(printer.variables['wastebin_fill'] == 50.0
          and not [line for line in printer.ran
                   if line.startswith("SAVE_VARIABLE")],
          "nothing done: %s" % (printer.ran,))

# The count can't be saved, as the disk is full: the timer looks again, and
# what it saw is counted once that goes
def test_watch_goes_on():
    def full(printer):
        raise runner.Refused("Unable to save variable")
    printer = make(fill=100.0)
    counters(printer, purges=1)
    def timer():
        printer.ran = []
        try:
            printer.run(printer.env.from_string(
                printer.macros["DELAYED _WASTEBIN_WATCH"]).render(
                    printer=printer.status))
        except runner.Refused:
            return False
        return True
    again = "UPDATE_DELAYED_GCODE ID=_WASTEBIN_WATCH DURATION=30"
    for i in range(2):
        printer.on['SAVE_VARIABLE'] = full
        check(not timer() and again in printer.ran, "the timer has ended with"
              " the write that failed: %s" % (printer.ran,))
        del printer.on['SAVE_VARIABLE']
    check(timer() and again in printer.ran
          and abs(printer.variables['wastebin_fill'] - 100. - PURGE) < 0.05,
          "counted after it: %s" % (printer.variables,))

# What an emptied bin set is not counted again (#125)
def test_emptied():
    printer = make(fill=500.0)
    counters(printer, picks=4, purges=2)
    printer.status['indx_nozzles'] = runner.Status(nozzles=[])
    printer.run("WASTEBIN EMPTIED=1")
    check(printer.variables['wastebin_fill'] == 0.0
          and printer.status[WASTEBIN].last_purges == 2
          and printer.status[WASTEBIN].last_picks == 4,
          "emptied: %s" % (printer.status[WASTEBIN],))
    look(printer)
    check(printer.variables['wastebin_fill'] == 0.0,
          "a look after it: %s" % (printer.variables,))
    counters(printer, purges=3)
    fill = look(printer)
    check(abs(fill - PURGE) < 0.05, "a purge after it: %s" % (fill,))

# The buttons of a warning that a screen still shows from before: they
# leave the count, the bin and the prompt of a later one alone (#298)
def test_stale_buttons():
    def warn(printer):
        printer.ran = []
        printer.run("_WASTEBIN_LOOK")
        shown = " ".join(printer.ran)
        check("The waste bin is full" in shown, "no warning: %s" % (shown,))
        return dict(re.findall(r"footer_button ([^|]+)\|(_[^|]+)\|", shown))
    def refused(printer, command):
        before = dict(printer.status[WASTEBIN]), dict(printer.variables)
        printer.ran = []
        try:
            printer.run(command)
        except runner.Refused as e:
            check("an earlier warning" in str(e) and not printer.ran
                  and before == (dict(printer.status[WASTEBIN]),
                                 dict(printer.variables)),
                  "%s: %s, %s" % (command, e, printer.ran))
            return
        check(False, "%s was taken: %s" % (command, printer.ran))
    printer = make(fill=3000.)
    stale = warn(printer)
    check(sorted(stale) == ["Emptied", "Extended bin"], "the buttons: %s"
          % (stale,))
    printer.run(stale["Emptied"])
    check(printer.variables['wastebin_fill'] == 0., "Emptied: %s"
          % (printer.variables,))
    # Pressed once more, and at the next warning
    for command in stale.values():
        refused(printer, command)
    printer.variables['wastebin_fill'] = 3000.
    now = warn(printer)
    for command in stale.values():
        refused(printer, command)
    printer.run(now["Extended bin"])
    check(printer.variables['wastebin_capacity'] == 150000.
          and printer.variables['wastebin_fill'] == 3000., "Extended bin: %s"
          % (printer.variables,))
    # (typed without the number)
    printer.run("_WASTEBIN_EMPTIED")
    check(printer.variables['wastebin_fill'] == 0., "Emptied, typed: %s"
          % (printer.variables,))
    # The first warning after a restart of Klipper, whose counts begin anew
    first = make(fill=3000.)
    stale = warn(first)
    printer = make(fill=3000.)
    printer.variables.update(first.variables)
    now = warn(printer)
    for command in stale.values():
        refused(printer, command)
    printer.run(now["Emptied"])
    check(printer.variables['wastebin_fill'] == 0., "after a restart: %s"
          % (printer.variables,))

######################################################################
# A print that is paused for it
######################################################################

# A print of this printer, and what the commands of the pause do to it
class Print:
    def __init__(self, fill=3000., target=215., **variables):
        self.printer = printer = make(fill, on={
            'PAUSE': self.pause, 'RESUME': self.resume})
        printer.variables.update(variables)
        printer.status['extruder']['target'] = target
        printer.status["gcode_macro RESUME"] = runner.Status(
            idle_state=False)
        self.start()
    def start(self):
        changer = self.printer.status['indx_toolchanger']
        changer.update(job=changer.job + 1, job_state="printing")
        self.printer.status['pause_resume'].update(is_paused=False,
                                                   print_gone=False)
    def pause(self, printer=None):
        pr = self.printer.status['pause_resume']
        pr.update(is_paused=True, pause_count=pr.pause_count + 1)
        self.printer.status['indx_toolchanger']['job_state'] = "paused"
    def resume(self, printer=None):
        self.printer.status['pause_resume']['is_paused'] = False
        self.printer.status['indx_toolchanger']['job_state'] = "printing"
    def end(self):
        self.printer.status['pause_resume']['is_paused'] = False
        self.printer.status['indx_toolchanger']['job_state'] = "none"
    # A purge of a tool change is over.  Returns what was run for it, and
    # the buttons of the question
    def purged(self, more=1.):
        self.printer.variables['wastebin_fill'] += more
        return self.run("_WASTEBIN_PURGED")
    def run(self, command):
        self.printer.ran = []
        self.printer.run(command)
        shown = " ".join(self.printer.ran)
        return (self.steps(), dict(re.findall(
            r"footer_button ([^|]+)\|(_[^|]+)\|", shown)))
    # What was run, without what is only noted or shown
    def steps(self):
        return [line for line in self.printer.ran if line.split()[0]
                not in ("RESPOND", "SAVE_VARIABLE", "SET_GCODE_VARIABLE")]
    def refused(self, command, why="an earlier warning"):
        before = dict(self.printer.status[WASTEBIN]), dict(
            self.printer.variables)
        self.printer.ran = []
        try:
            self.printer.run(command)
        except runner.Refused as e:
            check(why in str(e) and not self.printer.ran and before
                  == (dict(self.printer.status[WASTEBIN]),
                      dict(self.printer.variables)),
                  "%s: %s, %s" % (command, e, self.printer.ran))
            return
        check(False, "%s was taken: %s" % (command, self.printer.ran))

PAUSED = ["PAUSE", "M104 S0", "M400"]
ENDED = "RESPOND TYPE=command MSG=\"action:prompt_end\""

def test_pause():
    p = Print(fill=2000.)
    check(p.purged() == ([], {}), "room in the bin: %s" % (p.printer.ran,))
    p = Print(fill=2999.)
    steps, buttons = p.purged()
    check(steps == PAUSED and sorted(buttons) == [
        "Emptied", "Extended bin", "Go on anyway"]
          and p.printer.status["gcode_macro RESUME"].idle_state is True,
          "a full bin: %s, %s" % (steps, buttons))
    check(len(p.printer.ran) and "(3000 of 3000 pellets)" in " ".join(
        p.printer.ran), "the numbers: %s" % (p.printer.ran,))
    # A nozzle that is off stays off, and RESUME does not heat it
    p = Print(target=0.)
    steps, buttons = p.purged()
    check(steps == ["PAUSE", "M400"]
          and p.printer.status["gcode_macro RESUME"].idle_state is False,
          "a cold nozzle: %s" % (steps,))
    # (as it is when the print is paused: the lines that a host had sent by
    # then come before that, and one of them may switch it on or off)
    for target in (0., 215.):
        p = Print(target=215. - target)
        def pause(printer):
            p.pause()
            printer.status['extruder']['target'] = target
        p.printer.on['PAUSE'] = pause
        steps, buttons = p.purged()
        check(steps == (PAUSED if target else ["PAUSE", "M400"])
              and p.printer.status["gcode_macro RESUME"].idle_state
              is bool(target), "%.0f C at the pause: %s" % (target, steps))
    # Who has said which bin it is isn't asked
    p = Print(wastebin_capacity=3000.)
    check(sorted(p.purged()[1]) == ["Emptied", "Go on anyway"],
          "a bin that is known")
    # Switched off: the print goes on, and the ordinary warning is all
    p = Print(wastebin_pause=0)
    steps, buttons = p.purged()
    check(not steps and sorted(buttons) == ["Emptied", "Extended bin"]
          and "A running print will continue" in " ".join(p.printer.ran),
          "PAUSE=0: %s, %s" % (steps, p.printer.ran))

# Once in a print, until there is room again
def test_pause_once():
    p = Print()
    check(p.purged()[0] == PAUSED, "the first print")
    p.resume()
    check(p.purged() == ([], {}), "the same print: %s" % (p.printer.ran,))
    check(p.run("_WASTEBIN_LOOK") == ([], {}), "the timer in that print")
    p.end()
    check("Emptied" in p.run("_WASTEBIN_LOOK")[1]
          and "Otherwise the next print pauses" in " ".join(p.printer.ran),
          "after it: %s" % (p.printer.ran,))
    p.start()
    check(p.purged()[0] == PAUSED, "the next print")
    p.resume()
    for command in ("WASTEBIN EMPTIED=1", "WASTEBIN BIN=EXTENDED",
                    "WASTEBIN CAPACITY=9000"):
        p.printer.variables.update(wastebin_fill=4000.)
        p.run(command)
        check(p.purged() == ([], {}), "%s: room" % (command,))
        p.printer.variables.update(wastebin_fill=150000.)
        check(p.purged()[0] == PAUSED, "%s: full again" % (command,))
        p.resume()

def test_pause_buttons():
    for name, does in (("Emptied", "wastebin_fill"),
                       ("Extended bin", "wastebin_capacity"),
                       ("Go on anyway", None)):
        p = Print()
        command = p.purged()[1][name]
        before = dict(p.printer.variables)
        steps, buttons = p.run(command)
        ran = p.printer.ran
        changed = [k for k in p.printer.variables
                   if p.printer.variables[k] != before.get(k)]
        check(steps == ["RESUME"] and ran[0] == ENDED and ran[-1] == "RESUME"
              and changed == ([does] if does else []),
              "%s: %s, changed %s" % (name, ran, changed))
        # Pressed once more, in the print that goes on and in its next pause
        p.refused(command)
        p.pause()
        p.refused(command)
    for name in ("Emptied", "Extended bin", "Go on anyway"):
        # The print is over, or gone from its pause
        p = Print()
        command = p.purged()[1][name]
        p.end()
        p.refused(command)
        p = Print()
        command = p.purged()[1][name]
        p.printer.status['pause_resume']['print_gone'] = True
        p.refused(command)
        # A filament change that was begun in this pause waits for hands
        p = Print()
        command = p.purged()[1][name]
        p.printer.status['indx_toolchanger']['hands_on'] = "M600"
        p.refused(command, "Another prompt is waiting")
    # WASTEBIN EMPTIED=1 typed in the pause doesn't go on by itself: the
    # question is still there for that
    p = Print()
    buttons = p.purged()[1]
    check(p.run("WASTEBIN EMPTIED=1")[0] == [], "typed: %s" % (p.steps(),))
    check(p.run(buttons["Emptied"])[0] == ["RESUME"], "and then the button")

# The ordinary warning never goes on with a print
def test_warning_never_resumes():
    p = Print(wastebin_pause=0)
    buttons = p.purged()[1]
    number = buttons["Emptied"].split("WARNING=")[1]
    p.pause()
    p.refused("_WASTEBIN_GO_ON WARNING=" + number)
    p.refused("_WASTEBIN_GO_ON")
    check(p.run(buttons["Emptied"])[0] == [], "Emptied in another's pause: %s"
          % (p.steps(),))
    # The pause is switched off while its question is up: no other one
    # takes its place
    p = Print()
    buttons = p.purged()[1]
    p.printer.status['indx_waste_bin']['asking'] = True
    p.run("WASTEBIN PAUSE=0")
    check(p.run("_WASTEBIN_LOOK") == ([], {}), "a second question: %s"
          % (p.printer.ran,))
    check(p.run(buttons["Go on anyway"])[0] == ["RESUME"], "its button")
    p.end()
    p.printer.status['indx_waste_bin']['asking'] = False
    check("Emptied" in p.run("_WASTEBIN_LOOK")[1], "the warning after it")

def test_pause_switch():
    printer = make(fill=10.)
    for value in ("0", "1"):
        printer.ran = []
        printer.run("WASTEBIN PAUSE=" + value)
        check(printer.variables['wastebin_pause'] == int(value)
              and "WASTEBIN PAUSE=%d turns that" % (1 - int(value),)
              in printer.ran[-1], "PAUSE=%s: %s" % (value, printer.ran))
        printer.ran = []
        printer.run("WASTEBIN")
        check("PAUSE=%d turns" % (1 - int(value),) in printer.ran[-1],
              "WASTEBIN after it: %s" % (printer.ran,))
    for value in ("2", "", "x", "-1"):
        before = dict(printer.variables)
        try:
            printer.run("WASTEBIN EMPTIED=1 PAUSE=" + value)
        except runner.Refused as e:
            check("Use 0 or 1" in str(e) and printer.variables == before,
                  "PAUSE=%s: %s" % (value, e))
            continue
        check(False, "PAUSE=%s was taken" % (value,))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
