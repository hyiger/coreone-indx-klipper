#!/usr/bin/env python3
# The waits of the simulator suites (wait_for() of run_sim_test.py): one for
# something that a print leads to ends with that print, and says how it ended
#
# With a printer that is made up: the suites themselves need a simulated
# machine.  And every wait of theirs is found in the source here: one in a
# print has to look at the print, and one that comes after it must not.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, glob, os, sys, tempfile, threading, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, TEST_DIR)
import run_sim_test
from run_sim_test import TestFailure, wait_for

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))


######################################################################
# A printer that is made up
######################################################################

ERROR = "Error during homing probe: Lost communication with the INDX head"
GCODE = "G28 X Y\nT0 S1\nG28 Z\nG1 Z10 F600\n"

# The part of klippy's API that a wait looks at.  "ends" is what happens at
# the given look at the print: the next state of it, and more
class Printer(run_sim_test.ApiClient):
    def __init__(self, path, looks=0, ends=None):
        self.lock = threading.Lock()
        self.path = path
        self.looks, self.ends = looks, ends
        self.gcode_output = ["!! an error of the print before it",
                             "File opened:offset.gcode Size:%d" % (len(GCODE),),
                             "File selected"]
        self.stats = {"state": "printing", "message": "",
                      "filename": "offset.gcode"}
        self.sdcard = {"file_path": path, "file_position": 0,
                       "file_size": len(GCODE)}
        self.there = False
    def query(self, obj):
        if obj == "virtual_sdcard":
            return dict(self.sdcard)
        check(obj == "print_stats", "asked for %s" % (obj,))
        self.looks -= 1
        if not self.looks:
            self.ends(self)
        return dict(self.stats)
    # As virtual_sdcard.py leaves it
    def fail(self):
        self.gcode_output += ["!! " + ERROR, "the heaters are off"]
        self.stats.update(state="error", message=ERROR)
    def cancel(self):
        self.stats.update(state="cancelled")
        self.sdcard.update(file_path=None, file_position=0, file_size=0)
    def complete(self):
        self.gcode_output += ["Done printing file"]
        self.stats.update(state="complete")
        self.sdcard.update(file_path=None, file_position=len(GCODE))
    def unload(self):
        self.stats.update(state="standby", filename="")
        self.sdcard.update(file_path=None, file_position=0, file_size=0)

# What a wait ends with: (its result, what the failure says, how long)
def wait(func, timeout, printer):
    start = time.monotonic()
    res = said = None
    try:
        res = wait_for(func, timeout, "the print to get there", printer)
    except TestFailure as e:
        said = str(e)
    return res, said, time.monotonic() - start

def test_over(path):
    # The print of #403 (its error came during the first line), and every
    # other end, also one that is there before the wait begins
    for looks in (1, 3):
        for end, wanted in (
                (Printer.fail, ("'error' at byte 0 of", "line 1: 'G28 X Y'",
                                "last errors: !! " + ERROR)),
                (Printer.cancel, ("'cancelled' at byte 0 of 0;",)),
                (Printer.complete, ("'complete' at byte", "no errors",
                                    "Done printing file")),
                (Printer.unload, ("'standby'",))):
            res, said, took = wait(lambda: False, 60.,
                                   Printer(path, looks, end))
            check(said is not None and took < 5.
                  and "the print is over" in said
                  and "the print to get there" in said
                  and all([text in said for text in wanted])
                  and "the print before it" not in said
                  and said.count(ERROR) == (end is Printer.fail),
                  "%s: after %.1fs: %s" % (end.__name__, took, said))
    # An error that nothing was said of, further into the file
    def quiet(printer):
        printer.stats.update(state="error", message=ERROR)
        printer.sdcard["file_position"] = GCODE.index("G28 Z")
    said = wait(lambda: False, 60., Printer(path, 1, quiet))[1]
    check("line 3: 'G28 Z'; its last errors: " + ERROR in said, said)

def test_goes_on(path):
    # The end of a print, waited for: each is seen, whatever it is
    for end in (Printer.fail, Printer.cancel, Printer.complete):
        printer = Printer(path, 3, end)
        res, said, took = wait(
            lambda: printer.query("print_stats")["state"] != "printing", 60.,
            printer)
        check(res is True, "the end, %s: %s" % (end.__name__, said))
    # What comes with the end, right after the look at what is waited for
    def last(printer):
        printer.complete()
        printer.there = "with the end"
    printer = Printer(path, 2, last)
    res, said, took = wait(lambda: printer.there, 60., printer)
    check(res == "with the end", "what comes with the end: %s" % (said,))
    # ... or a moment after it: a print whose error cancels it
    def cancelled(printer):
        printer.fail()
        printer.looks, printer.ends = 40, Printer.unload
    printer = Printer(path, 2, cancelled)
    res, said, took = wait(
        lambda: printer.query("print_stats")["state"] == "standby", 60.,
        printer)
    check(res is True, "what comes after the end: %s" % (said,))
    # A pause is no end: what it leads to comes, and RESUME goes on
    printer = Printer(path, 2, lambda p: p.stats.update(state="paused"))
    count = []
    res, said, took = wait(lambda: count.append(0) or len(count) > 40, 60.,
                           printer)
    check(res is True and printer.looks < 0, "in a pause: %s" % (said,))

def test_timeout(path):
    # One that takes too long says where the print is
    printer = Printer(path)
    printer.sdcard["file_position"] = GCODE.index("T0")
    res, said, took = wait(lambda: False, 0.3, printer)
    check(said.startswith("timeout waiting for the print to get there: ")
          and "'printing' at byte 8 of" in said and "line 2: 'T0 S1'" in said,
          "a timeout in a print: %s" % (said,))
    # ... and without a print there is nothing to look at
    res, said, took = wait(lambda: False, 0.1, None)
    check(said == "timeout waiting for the print to get there", said)


######################################################################
# The waits of the suites
######################################################################

# What a function that a test calls does to the print: {name: does it run
# after that}.  And the functions that wait: {name: the place of "printer" in
# their arguments}
class Scan:
    def __init__(self):
        self.leaves, self.waits = {}, {"wait_for": 3}
        self.missing, self.wrong, self.looked = [], [], 0
    # The calls in a function in the order of the source, without those of
    # the functions in it
    def calls(self, node):
        found, todo = [], list(ast.iter_child_nodes(node))
        while todo:
            n = todo.pop()
            if isinstance(n, ast.FunctionDef):
                continue
            if isinstance(n, ast.Call):
                found.append(n)
            todo.extend(ast.iter_child_nodes(n))
        return sorted(found, key=lambda n: (n.lineno, n.col_offset))
    def function(self, path, text, node):
        runs = None
        # (one that gets the printer hands it on)
        hands_on = "printer" in [a.arg for a in node.args.args]
        for call in self.calls(node):
            of_self = isinstance(call.func, ast.Attribute)
            name = call.func.attr if of_self else getattr(call.func, "id", "")
            of_self = (not of_self
                       or getattr(call.func.value, "id", None) == "self")
            strings = " ".join([n.value for a in call.args
                                for n in ast.walk(a)
                                if isinstance(n, ast.Constant)
                                and isinstance(n.value, str)])
            if name in self.waits and of_self:
                looks = (len(call.args) > self.waits[name]
                         or any([k.arg == "printer" for k in call.keywords]))
                cond = ast.get_source_segment(text, call.args[0])
                of_state = "print_state()" in cond
                starts = of_state and '== "printing"' in cond
                where = "%s:%d %s()" % (path, call.lineno, node.name)
                self.looked += looks
                if not looks and (runs or hands_on
                                  or (of_state and not starts)):
                    self.missing.append(where)
                if looks and not (runs or hands_on or of_state):
                    self.wrong.append(where)
                if starts:
                    runs = True
                elif of_state and '"paused"' not in cond:
                    runs = False
            elif name in ("gcode_ok", "gcode", "ok"):
                if "SDCARD_PRINT_FILE FILENAME" in strings:
                    runs = True
                elif ("CANCEL_PRINT" in strings
                      or "SDCARD_RESET_FILE" in strings):
                    runs = False
            elif name == "stop_klippy":
                runs = False
            elif of_self and name in self.leaves:
                runs = self.leaves[name]
        if runs is not None:
            self.leaves[node.name] = runs
    def files(self, texts):
        # (twice: a function can be used before the place where it is)
        for i in range(2):
            self.missing, self.wrong, self.looked = [], [], 0
            for path, text in texts:
                for node in ast.walk(ast.parse(text)):
                    if not isinstance(node, ast.FunctionDef):
                        continue
                    args = [a.arg for a in node.args.args]
                    if "printer" in args and node.name != "wait_for":
                        self.waits[node.name] = args.index("printer")
                    self.function(path, text, node)

def test_suites():
    texts = []
    for path in sorted(glob.glob(os.path.join(TEST_DIR, "run_*.py"))):
        with open(path) as f:
            texts.append((os.path.basename(path), f.read()))
    scan = Scan()
    scan.files(texts)
    check(not scan.missing, "a wait in a print, or for its end, that does not"
          " look at the print (the \"printer\" of wait_for()): %s"
          % (", ".join(scan.missing),))
    check(not scan.wrong, "a wait looks at a print where none runs: %s"
          % (", ".join(scan.wrong),))
    check(scan.looked > 60, "the waits that look: %d" % (scan.looked,))
    # (the scan finds each of them: without its "printer" it is missing)
    test = """
def start(self):
    self.api.gcode_ok("SDCARD_PRINT_FILE FILENAME=a.gcode")
def test(self):
    wait_for(lambda: self.there(), 1., "before")
    self.start()
    wait_for(lambda: self.there(), 1., "in"%s)
    wait_for(lambda: self.print_state() == "paused", 1., "a pause"%s)
    wait_for(lambda: self.there(), 1., "in the pause"%s)
    wait_for(lambda: self.print_state() == "complete", 1., "the end"%s)
    wait_for(lambda: self.there(), 1., "after")
    wait_for(lambda: self.print_state() == "printing", 1., "a delayed one")
    wait_for(lambda: self.there(), 1., "in it"%s)
    self.api.gcode_ok("CANCEL_PRINT")
    wait_for(lambda: self.there(), 1., "after it")
"""
    for i in range(6):
        api = [", self.api"] * 5
        api[i:i + 1] = [""] * (i < 5)
        scan = Scan()
        scan.files([("made_up.py", test % tuple(api))])
        check(len(scan.missing) == (i < 5) and not scan.wrong,
              "the scan, %d: %s, %s" % (i, scan.missing, scan.wrong))
    scan = Scan()
    scan.files([("made_up.py", test.replace('"after"', '"after", self.api')
                 % ((", self.api",) * 5))])
    check(len(scan.wrong) == 1, "the scan of one after a print: %s"
          % (scan.wrong,))

def main():
    with tempfile.TemporaryDirectory() as workdir:
        path = os.path.join(workdir, "offset.gcode")
        with open(path, "w") as f:
            f.write(GCODE)
        test_over(path)
        test_goes_on(path)
        test_timeout(path)
    test_suites()
    print("PASSED")

if __name__ == "__main__":
    main()
