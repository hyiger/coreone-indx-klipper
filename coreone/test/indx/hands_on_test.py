#!/usr/bin/env python3
# "Somebody may have a hand at a tool": the one place that says so
# (get_hands_on() of klippy/extras/indx_toolchanger.py), in every state of
# the prints and of the pause, and that nothing else in the port answers
# the question for itself (#353, #375, #395, #396, #401, #402 were each a
# place that did, with exceptions of its own).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, glob, os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
EXTRAS = os.path.join(ROOT, "klippy", "extras")
sys.path[0:0] = [os.path.join(ROOT, "klippy"), EXTRAS]
from extras import indx_toolchanger

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class Status:
    def __init__(self, **status):
        self.status = status
    def get_status(self, eventtime):
        return dict(self.status)

class Reactor:
    def monotonic(self):
        return 100.

# A tool changer whose print job and pause are what a test says
def changer(job=(None, "none"), paused=False, pause_count=3, calibrating=None,
            **macros):
    objects = {"gcode_macro " + name: Status(**status)
               for name, status in macros.items()}
    objects['pause_resume'] = Status(is_paused=paused,
                                     pause_count=pause_count)
    class Printer:
        def lookup_object(self, name, default=None):
            return objects.get(name, default)
    c = object.__new__(indx_toolchanger.IndxToolchanger)
    c.printer, c.reactor = Printer(), Reactor()
    c.calibrating = calibrating
    c.unknown_nozzle, c.notice = False, None
    c.current_job = lambda fresh=True: (7,) + job
    c._klippy_paused = lambda eventtime: paused
    c._nozzle_cleaner = lambda: None
    return c

# What waits for a hand: the status of its macro, and what is said of it
QUESTIONS = [
    ("LOAD_FILAMENT", {'active': True, 'waiting': True}, "a filament load"),
    ("LOAD_FILAMENT", {'active': True, 'check': True}, "a filament load"),
    ("CHANGE_FILAMENT", {'waiting': True}, "a filament change"),
    ("COLD_PULL", {'step': "pick"}, "a cold pull"),
    ("COLD_PULL", {'step': "filament"}, "a cold pull"),
    ("_FILAMENT_QUEUE", {'waiting': True}, "several tools"),
    (None, None, "dock 2 is being calibrated by hand")]
PRINTS = [(None, "none"), ("file", "printing"), ("file", "paused"),
          ("host", "printing"), ("host", "paused")]

# A question waits until it is answered, whatever goes on beside it
def test_questions():
    for name, status, what in QUESTIONS:
        for job in PRINTS:
            for paused in (False, True):
                if name is None:
                    c = changer(job, paused, calibrating=2)
                else:
                    c = changer(job, paused, **{name: status})
                for ask in (c.get_hands_on, c.get_unfinished,
                            c.get_start_problem):
                    said = ask()
                    check(said is not None and what in said,
                          "%s %s at %s, paused %s: '%s'"
                          % (name, status, job, paused, said))
    for job in PRINTS:
        for paused in (False, True):
            c = changer(job, paused, LOAD_FILAMENT={'waiting': False},
                        COLD_PULL={'step': "none"}, M600={'step': ""})
            check(c.get_hands_on() is None and c.get_unfinished() is None,
                  "nothing waits at %s: '%s'" % (job, c.get_hands_on()))
    # What is left of a row of loads waits for nobody, but no print starts
    c = changer(_FILAMENT_QUEUE={'loads': ["TOOL=1"]})
    check(c.get_hands_on() is None and c.get_unfinished() is not None,
          "a row of loads: '%s', '%s'"
          % (c.get_hands_on(), c.get_unfinished()))

# A nozzle that the head has lost, or that nobody knows: no print starts, and
# the reason says what ends that.  What a hand has to do then is refused by
# nothing else, and a question that waits is said first
def test_nozzle():
    c = changer()
    check(c.get_start_problem() is None, "'%s'" % (c.get_start_problem(),))
    for unknown, notice, words in (
            (False, "The head lost the nozzle of T3",
             ("the head lost the nozzle of T3. Put it back", "INDX_PICK_TOOL",
              "INDX_SET_TOOL TOOL=-1")),
            (False, "The head lost its nozzle", ("the head lost its nozzle.",)),
            (True, None, ("doesn't know which nozzle", "INDX_PARK_NOZZLE",
                          "INDX_SET_TOOL"))):
        c = changer()
        c.unknown_nozzle, c.notice = unknown, notice
        said = c.get_start_problem()
        check(said is not None and said == said.rstrip(". ")
              and all(word in said for word in words), "'%s'" % (said,))
        check(c.get_hands_on() is None and c.get_unfinished() is None,
              "%s: '%s'" % (notice, c.get_hands_on()))
        c = changer(COLD_PULL={'step': "pick"})
        c.unknown_nozzle, c.notice = unknown, notice
        check("a cold pull" in c.get_start_problem(), c.get_start_problem())

# A tool change of the print that failed: said before all others, as its
# answer is the one that lets the print go on
def test_change_due():
    for to_tool, dock, what in ((3, 3, "the change to tool 3 isn't finished"),
                                (3, 1, "the change to tool 3 isn't finished"),
                                (None, 1, "tool 1 isn't parked yet")):
        c = changer(("file", "paused"), True, COLD_PULL={'step': "pick"})
        check(c.get_change_due() is None, "a change is due at the start")
        c.change_due = {'to_tool': to_tool, 'dock': dock, 'job': 7}
        for said in (c.get_hands_on(), c.get_unfinished()):
            check(said is not None and said.startswith(what)
                  and "INDX_RETRY_CHANGE" in said, "to %s, dock %s: '%s'"
                  % (to_tool, dock, said))
        check([name for name, waits in c.get_questions()]
              == ["change", "COLD_PULL"], str(c.get_questions()))

# The filament change of a print: until its last question is answered, or
# its print and the pause are over
def test_change():
    for step in ("unloading", "unloaded", "loading", "loaded"):
        for job in PRINTS:
            for paused in (False, True):
                for own_job in (False, True):
                    for own_pause in (False, True):
                        c = changer(job, paused, M600={
                            'step': step, 'job': 7 if own_job else 6,
                            'pause': 3 if own_pause else 2})
                        said = c.get_hands_on()
                        if own_job and job[0] is not None:
                            want = "filament change isn't finished"
                        elif paused and own_pause:
                            want = "CLEAR_PAUSE"
                        else:
                            want = None
                        check(want is None and said is None
                              or want and said and want in said,
                              "'%s' of its job %s, its pause %s, at %s,"
                              " paused %s: '%s'" % (step, own_job, own_pause,
                                                    job, paused, said))
    c = changer(("file", "paused"), True,
                M600={'step': "resuming", 'job': 7, 'pause': 3})
    check(c.get_hands_on() is None, "the last moves of a change: '%s'"
          % (c.get_hands_on(),))

# Who may ask for a part of the answer, with the reason.  All others ask
# get_hands_on(), or get_start_problem() before a print starts.
PARTS = {
    # the gate: a question lets its own answers in, and CLEAR_PAUSE is
    # refused in the filament change of the print alone
    ("indx_gate.py", "get_questions"), ("indx_gate.py", "get_change_waits"),
    ("indx_gate.py", "get_change_due"),
    # RESUME: also the way out of the waste bin after the last question
    ("pause_resume.py", "get_pause_waits"),
    # M24 of a file whose change is not done, and what a start may not have
    ("virtual_sdcard.py", "get_change_waits"),
    ("virtual_sdcard.py", "get_change_due")}
def test_one_answer():
    found = set()
    asked = set()
    for path in glob.glob(os.path.join(EXTRAS, "*.py")):
        name = os.path.basename(path)
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and node.attr in (
                    "get_questions", "get_change_waits", "get_change_due",
                    "get_pause_waits")
                and name != "indx_toolchanger.py"):
                found.add((name, node.attr))
            if (isinstance(node, ast.Attribute)
                and node.attr in ("get_hands_on", "get_start_problem")):
                asked.add(name)
            # (the macros that ask, by their names)
            if (isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and name not in ("indx_toolchanger.py", "indx_gate.py")):
                check(node.value not in [
                    "gcode_macro " + m for m in
                    ("LOAD_FILAMENT", "CHANGE_FILAMENT", "COLD_PULL",
                     "_FILAMENT_QUEUE", "M600")],
                    "%s:%d looks at '%s' itself: ask get_hands_on()"
                    % (name, node.lineno, node.value))
    check(found == PARTS, "a part of the answer is asked by %s, and no more"
          " by %s" % (sorted(found - PARTS), sorted(PARTS - found)))
    for name in ("pause_resume.py", "indx_chamber_vent.py",
                 "indx_tool_mapping.py", "indx_nozzle_cleaner.py",
                 "indx_heater_selftest.py", "virtual_sdcard.py"):
        check(name in asked, "%s does not ask whether a hand may be at a tool"
              % (name,))

if __name__ == '__main__':
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")
