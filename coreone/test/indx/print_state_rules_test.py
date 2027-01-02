#!/usr/bin/env python3
# Kinds of mistake that every review of the port found in one more place,
# looked for in the source of its modules (klippy/extras) and macros:
#
# - a command that changes something before a check that can still refuse
#   it (#378), or that moves the head or heats before it has read all of
#   its parameters.  A command that is refused changes nothing.
# - "is there a print?", asked of what knows of the prints of files only
#   (print_stats, the virtual SD card) or of any g-code that runs
#   (idle_timeout), where the tool changer knows of the print of a host as
#   well (#376); and the word of a host taken for a new print while a file
#   prints (#379).
# - a question of a macro that is on a screen before its number is saved: a
#   write that fails would give the number to the next one as well (#478)
# - a delayed g-code that decides something itself: it is evaluated before it
#   waits for its turn, and another print may have begun by then (#486)
# - a delayed g-code that starts itself again last: an error before that, as
#   of a full disk, ends it until klippy starts anew
#
# A place that looks like one is in a list here, with the reason why it is
# right (or that it is still to be changed).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, glob, os, re

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
EXTRAS = os.path.normpath(os.path.join(TEST_DIR, "..", "..", "..", "klippy",
                                       "extras"))

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# The modules of the INDX, and those whose state a print goes by
def modules():
    names = glob.glob(os.path.join(EXTRAS, "indx_*.py"))
    names += [os.path.join(EXTRAS, name) for name in
              ("filaments.py", "filament_switch_sensor.py")]
    for name in sorted(names):
        with open(name, encoding="utf-8") as f:
            yield os.path.basename(name), ast.parse(f.read())

######################################################################
# State that is changed before a check that can refuse the command
######################################################################

# (what is marked while a command runs, and unmarked however it ends, is
# not looked at: running, busy)
KNOWN_ORDER = {
    ('filaments.py', '_refuse'):
        "always an error: what it sets first takes back what the same file"
        " had told of its other tools, and the error says why",
    ('indx_head.py', 'cmd_INDX_HEAD_CLEAR_FAULTS'):
        "the head is asked to clear its faults, and its answer decides",
    ('indx_heater_selftest.py', 'cmd_INDX_HEATER_SELFTEST'):
        "the error at the end tells the results that were kept, and a test"
        " that is refused once it has begun is kept as not tested (#566)",
    ('indx_setup.py', 'cmd_INDX_SETUP_SENSOR_FIRMWARE'):
        "the reader of .bbf files, loaded when it is first needed",
    ('indx_toolchanger.py', 'cmd_INDX_DOCK_ACCEPT'):
        "the calibration by hand is over, also when nothing is stored",
    ('indx_toolchanger.py', 'cmd_INDX_DOCK_ASIDE'):
        "the motors go off, so that the head can be pushed, and it says so",
    ('indx_toolchanger.py', '_retry_change'):
        "all that refuses it comes before: what fails then is the change",
    ('indx_toolchanger.py', '_change_for'):
        "what the last change left over is over, whatever comes of this one",
    ('indx_toolchanger.py', '_park_unknown'):
        "it says which half of the tool change it was, if it fails",
    ('indx_tool_offset.py', '_set_dump'):
        "every measurement sets the folder for itself when it begins",
    ('indx_tool_offset.py', 'cmd_INDX_TOOL_OFFSET_CALIBRATE'):
        "(_set_dump)",
    ('indx_tool_offset.py', 'cmd_G427'): "(_set_dump)",
}

CHANGES = ('clear', 'reset', 'append', 'pop', 'update', 'add', 'discard',
           'remove', 'insert', 'extend')

# What moves the head or heats
ACTS = ('_approach', 'run_sequence', '_change_tool', '_move', 'manual_move',
        '_home_xy', 'set_temp', 'set_temperature', '_set_temp',
        'run_script_from_command', 'move_vent')

def called(node):
    f = node.func
    return (f.attr if isinstance(f, ast.Attribute)
            else f.id if isinstance(f, ast.Name) else None)

# Whether an expression is self.<something>, or a part of that
def of_self(node):
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return isinstance(node, ast.Name) and node.id == 'self'

def assigned(stmt):
    targets = []
    if isinstance(stmt, ast.Assign):
        targets = stmt.targets
    elif isinstance(stmt, (ast.AugAssign, ast.AnnAssign)):
        targets = [stmt.target]
    elif isinstance(stmt, ast.Delete):
        targets = stmt.targets
    res = []
    for target in targets:
        parts = (target.elts if isinstance(target, (ast.Tuple, ast.List))
                 else [target])
        res += [ast.unparse(t) for t in parts
                if not isinstance(t, ast.Name) and of_self(t)]
    return res

def takes_gcmd(func):
    return 'gcmd' in [a.arg for a in func.args.args]

class Commands:
    def __init__(self, tree):
        self.methods = dict([(f.name, f) for f in ast.walk(tree)
                             if isinstance(f, ast.FunctionDef)])
        # The functions that may refuse the command that they are given
        self.refusing = set()
        while 1:
            found = set([name for name, f in self.methods.items()
                         if self._refusals(f)])
            if found == self.refusing:
                break
            self.refusing = found
    # Where an expression or a statement reads a parameter
    def _parameters(self, node):
        return [n.lineno for n in ast.walk(node)
                if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id == 'gcmd'
                and n.func.attr in ('get', 'get_int', 'get_float')]
    # ... or may refuse the command in any way
    def _refusals(self, node):
        res = self._parameters(node)
        for n in ast.walk(node):
            if isinstance(n, ast.Raise) and n.exc is not None:
                res.append(n.lineno)
            elif isinstance(n, ast.Call) and called(n) in self.refusing:
                if (isinstance(n.func, ast.Name)
                    or any([isinstance(a, ast.Name) and a.id == 'gcmd'
                            for a in n.args])):
                    res.append(n.lineno)
        return res
    # What a statement changes for good: [(what, whether it is a move)]
    def _changes(self, node):
        res = []
        for n in ast.walk(node):
            if isinstance(n, ast.stmt):
                res += [(t, False) for t in assigned(n)
                        if t not in self.marks]
            if (not isinstance(n, ast.Call)
                or not isinstance(n.func, ast.Attribute)):
                continue
            owner = n.func.value
            if called(n) in ACTS:
                res.append((ast.unparse(n.func), True))
            elif isinstance(owner, ast.Name):
                if owner.id == 'self' and called(n).startswith(
                        ('_set', 'set_', '_persist')):
                    res.append((ast.unparse(n.func), False))
            elif of_self(owner) and called(n) in CHANGES:
                res.append((ast.unparse(n.func), False))
        return res
    # [(line of the check, what was changed before it)] of a function
    def look(self, func):
        # (marked before the try, and unmarked in its finally)
        self.marks = set()
        for n in ast.walk(func):
            if isinstance(n, ast.Try):
                last = set(sum([assigned(s) for f in n.finalbody
                                for s in ast.walk(f)
                                if isinstance(s, ast.stmt)], []))
                before = set(sum([assigned(s) for s in ast.walk(func)
                                  if isinstance(s, ast.stmt)
                                  and s.lineno < n.lineno], []))
                self.marks |= last & before
        self.found = []
        self._walk(func.body, [])
        return self.found
    # (a move that fails is an error of its own: what counts after a move
    # is a parameter)
    def _note(self, node, changed):
        for what, moves in changed[:1] + [c for c in changed if c[1]][:1]:
            lines = (self._parameters(node) if moves
                     else self._refusals(node))
            self.found += [(line, what) for line in lines]
    # Go through statements with what was changed before them.  Returns
    # what was changed after them, None if none of the ways goes on.
    def _walk(self, stmts, changed):
        for s in stmts:
            if isinstance(s, ast.FunctionDef):
                continue
            if isinstance(s, (ast.Return, ast.Raise, ast.Continue,
                              ast.Break)):
                self._note(s, changed)
                return None
            if isinstance(s, (ast.If, ast.For, ast.While, ast.With)):
                for head in ([s.test] if hasattr(s, 'test') else
                             [s.iter] if hasattr(s, 'iter') else
                             [i.context_expr for i in s.items]):
                    self._note(head, changed)
                    changed = changed + self._changes(head)
                ways = [self._walk(s.body, changed)]
                if not isinstance(s, ast.With):
                    ways.append(self._walk(s.orelse, changed))
                if isinstance(s, (ast.For, ast.While)):
                    ways.append(changed)
                ways = [w for w in ways if w is not None]
                if not ways:
                    return None
                changed = max(ways, key=len)
            elif isinstance(s, ast.Try):
                after = self._walk(s.body, changed)
                refuses = [r for b in s.body for r in self._refusals(b)]
                handled = [self._walk(h.body, changed + [
                    c for b in s.body for c in self._changes(b)])
                           for h in s.handlers]
                # What is done in a finally is done for a command that was
                # refused, too
                for b in s.finalbody:
                    if refuses:
                        self.found += [(refuses[0], what + " (finally)")
                                       for what, moves in self._changes(b)
                                       if not moves]
                ways = [w for w in [after] + handled if w is not None]
                if not ways:
                    return None
                changed = max(ways, key=len) + [
                    c for b in s.finalbody for c in self._changes(b)]
            else:
                self._note(s, changed)
                changed = changed + self._changes(s)
        return changed

def order_of(tree):
    commands = Commands(tree)
    return [(name, line, what) for name, func in commands.methods.items()
            if takes_gcmd(func) for line, what in commands.look(func)]

# (what the search has to find: the mistakes of #378 and its like)
SAMPLE = """
class Sample:
    def _report(self, gcmd, msg):
        raise gcmd.error(msg)
    def _say(self, gcmd, msg):
        gcmd.respond_info(msg)
    def cmd_AFTER(self, gcmd):
        tool = gcmd.get_int('T')
        self.required[tool] = 1
        if self.check:
            self._report(gcmd, "no")
    def cmd_FINALLY(self, gcmd):
        try:
            self._report(gcmd, "no")
        finally:
            self.speed[0] = 1
    def cmd_HALF(self, gcmd):
        if gcmd.get('MODE') is not None:
            self.mode = 1
        self.color = gcmd.get_float('RED')
    def cmd_SET(self, gcmd):
        self._set(1)
        raise gcmd.error("no")
    def cmd_MOVE(self, gcmd):
        self._approach()
        samples = gcmd.get_int('SAMPLES')
    def cmd_RIGHT(self, gcmd):
        if gcmd.get('R'):
            self.mode = 0
            return
        if self.running:
            raise gcmd.error("no")
        self.running = True
        try:
            self._report(gcmd, "no")
        finally:
            self.running = False
        self._approach()
        if self.lost:
            raise gcmd.error("lost on the way")
        self.mode = 1
        self._say(gcmd, "yes")
"""

def test_order():
    found = set([name for name, line, what in order_of(ast.parse(SAMPLE))])
    check(found == set(["cmd_AFTER", "cmd_FINALLY", "cmd_HALF", "cmd_MOVE",
                        "cmd_SET"]),
          "the search finds %s" % (sorted(found),))
    count = 0
    for filename, tree in modules():
        for name, line, what in order_of(tree):
            check((filename, name) in KNOWN_ORDER,
                  "%s: %s has done %s when line %d can still refuse the"
                  " command. Look first, then change (or tell here why it is"
                  " right)" % (filename, name, what, line))
        count += len([f for f in ast.walk(tree)
                      if isinstance(f, ast.FunctionDef) and takes_gcmd(f)])
    check(count > 80, "only %d commands were looked at" % (count,))

######################################################################
# Which print there is
######################################################################

# What knows of the prints of files only, or of all g-code
PARTLY = ('print_stats', 'virtual_sdcard', 'idle_timeout')
# What the tool changer is asked: a print of a file or of a host
ASKS = ('current_job', 'print_or_pause', 'is_printing', 'host_job')
KNOWN_QUESTIONS = {
    ('indx_toolchanger.py', '_find_job'): "this is the print job",
    ('indx_toolchanger.py', '_count_pauses'):
        "print_stats counts the pauses of files, the print job those of hosts",
    ('indx_toolchanger.py', '_note_host_print'):
        "how the print of a host is found: is the printer busy?",
    ('indx_toolchanger.py', '_is_printing'):
        "a file, then the print of a host (from_host)",
    ('indx_toolchanger.py', '_note_print_change'):
        "whose line this is, of a file or of a host",
    ('indx_gate.py', '_from_sd'):
        "whose line this is, and not whether there is a print",
    ('indx_gate.py', '_m24_goes_on'):
        "what M24 says of a file that is paused, as current_job told",
    ('indx_tool_mapping.py', 'do_join'):
        "the tool that a file goes on with that M25 paused",
    ('indx_gate.py', '_not_the_axes'):
        "whether the g-code of the idle timeout sends this",
    ('filament_switch_sensor.py', 'note_filament_present'):
        "Klipper's own: whether anything moves, also a host's print",
}

def asked_objects(func):
    return set([n.value for call in ast.walk(func)
                if isinstance(call, ast.Call)
                and called(call) in ('lookup_object', 'load_object')
                for n in call.args
                if isinstance(n, ast.Constant) and n.value in PARTLY])

def attributes(func):
    return set([n.attr for n in ast.walk(func)
                if isinstance(n, ast.Attribute)])

# {event: the names of the functions that a module has for it}
def handlers(tree):
    res = {}
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == 'register_event_handler'
            and isinstance(n.args[0], ast.Constant)
            and isinstance(n.args[1], ast.Attribute)):
            res.setdefault(n.args[0].value, []).append(n.args[1].attr)
    return res

def test_questions():
    asked = 0
    for filename, tree in modules():
        for func in ast.walk(tree):
            if not isinstance(func, ast.FunctionDef):
                continue
            objects = asked_objects(func)
            if not objects or (filename, func.name) in KNOWN_QUESTIONS:
                continue
            asked += 1
            check(attributes(func) & set(ASKS),
                  "%s: %s asks %s, which does not know of the print of a"
                  " host: ask the tool changer (%s)"
                  % (filename, func.name, ", ".join(sorted(objects)),
                     ", ".join(ASKS)))
    check(asked >= 5, "only %d questions were looked at" % (asked,))

# A new file on the virtual SD card is a new print, and so is one of a
# host.  Neither says so of a print of the other that runs.
FILE_EVENT = "virtual_sdcard:reset_file"
HOST_EVENT = "indx_toolchanger:host_print"
def test_new_prints():
    seen = []
    for filename, tree in modules():
        events = handlers(tree)
        if FILE_EVENT not in events and HOST_EVENT not in events:
            continue
        seen.append(filename)
        check(FILE_EVENT in events and HOST_EVENT in events,
              "%s: a new print is one of a file and one of a host, and it"
              " takes only %s" % (filename, sorted(events)))
        funcs = dict([(f.name, f) for f in ast.walk(tree)
                      if isinstance(f, ast.FunctionDef)])
        for name in events[HOST_EVENT]:
            check('current_job' in attributes(funcs[name]),
                  "%s: %s takes the word of a host without a look at the"
                  " file that may print" % (filename, name))
        for name in events[FILE_EVENT]:
            check(attributes(funcs[name]) & set(['current_job',
                                                 'host_printing']),
                  "%s: %s takes a file that is loaded without a look at the"
                  " print of a host" % (filename, name))
    check('indx_nozzles.py' in seen and len(seen) >= 3,
          "looked at %s" % (seen,))

######################################################################
# The numbers of the questions
######################################################################

MACROS = os.path.join(EXTRAS, "..", "..", "coreone", "macros")
NEXT_NUMBER = re.compile(
    r"set n = .*\b(\w+_asked)\|default\(0\)(\|int)? \+ 1 %}")
# (what saves the number, in the macro itself or in one that it runs)
SAVES = r"\s*(SAVE_VARIABLE VARIABLE=%s VALUE={n}|_CAL_OVER|_ST_OVER|" \
    r"_CAL_BEGIN .*ASK={n})"
USES = re.compile(r".*({n}|action:prompt_(?!end))")

# [(section, whether the number is saved before it is used)]
def questions(text):
    for part in re.split(r"^(?=\[)", text, flags=re.M):
        found = NEXT_NUMBER.search(part)
        if found is None:
            continue
        lines = part[found.end():].split("\n")
        first = [line for line in lines if USES.match(line)
                 or re.match(SAVES % (found.group(1),), line)][0]
        yield (part.split("\n")[0],
               re.match(SAVES % (found.group(1),), first) is not None)

def test_question_numbers():
    line = "{% set n = printer.save_variables.variables.a_asked|default(0)" \
        "|int + 1 %}\n"
    save, show = "SAVE_VARIABLE VARIABLE=a_asked VALUE={n}\n", "X={n}\n"
    check([right for name, right in questions(
        "[a]\n" + line + save + show + "[b]\n" + line + show + save)]
          == [True, False], "the search")
    count = 0
    for name in sorted(glob.glob(os.path.join(MACROS, "*.cfg"))):
        with open(name) as f:
            for section, right in questions(f.read()):
                count += 1
                check(right, "%s %s: save the number of the question before"
                      " it is shown or kept" % (os.path.basename(name),
                                                section))
    check(count >= 30, "only %d questions were looked at" % (count,))

######################################################################
# Delayed g-code
######################################################################

# What one may read: which print it is for, and when it comes again
KNOWN_READ = ("_PRINT_AFTER_START ID=", "UPDATE_DELAYED_GCODE ID=")

def test_delayed_gcode():
    count = 0
    names = glob.glob(os.path.join(MACROS, "*.cfg"))
    names += glob.glob(os.path.join(MACROS, "..", "config", "*.cfg"))
    for name in sorted(names):
        with open(name) as f:
            parts = re.split(r"^(?=\[)", f.read(), flags=re.M)
        for part in parts:
            if not part.startswith("[delayed_gcode "):
                continue
            count += 1
            for line in part.split("gcode:\n", 1)[1].split("\n"):
                line = line.strip()
                check("{" not in line or line.startswith(("#",) + KNOWN_READ),
                      "%s %s: what it looks at may be over when it has its"
                      " turn. Look in a macro that it runs: %s"
                      % (os.path.basename(name), part.split("\n")[0], line))
    check(count >= 10, "only %d were looked at" % (count,))

# One that starts itself again, or whose macro does: before anything that can
# fail, as a write to a full disk.  After it, that error ends it until klippy
# starts anew.
def test_watches():
    scripts = {}
    names = glob.glob(os.path.join(MACROS, "*.cfg"))
    names += glob.glob(os.path.join(MACROS, "..", "config", "*.cfg"))
    for name in names:
        with open(name) as f:
            for part in re.split(r"^(?=\[)", f.read(), flags=re.M):
                m = re.match(r"\[(delayed_gcode|gcode_macro) (\S+)\]", part)
                if m is not None and "gcode:\n" in part:
                    text = re.sub(r"^ *#.*$", "", part, flags=re.M)
                    text = re.sub(r"\{%.*?%\}", "", text, flags=re.S)
                    scripts[m.groups()] = [
                        line.strip() for line in text.split(
                            "gcode:\n", 1)[1].split("\n") if line.strip()]
    found = []
    for (kind, name), lines in sorted(scripts.items()):
        if kind != "delayed_gcode":
            continue
        again = "UPDATE_DELAYED_GCODE ID=%s " % (name,)
        for script in [lines] + [scripts.get(("gcode_macro", line.split()[0]),
                                             []) for line in lines]:
            if [line for line in script if line.startswith(again)]:
                found.append(name)
                check(script[0].startswith(again), "%s: set its next time"
                      " before this: %s" % (name, script[0]))
    check(len(found) >= 4, "only these were looked at: %s" % (found,))

if __name__ == "__main__":
    for test in (test_order, test_questions, test_new_prints,
                 test_question_numbers, test_delayed_gcode, test_watches):
        test()
        print("ok   %s" % (test.__name__,))
    print("PASSED")
