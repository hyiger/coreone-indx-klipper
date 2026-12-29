#!/usr/bin/env python3
# A file that is printed as somebody has seen it (SIZE=, MODIFIED= and SEEN=
# of SDCARD_PRINT_FILE and PRINT_AFTER): another version under that name does
# not print, however it differs and whenever it came, also behind a macro that
# somebody has in place of SDCARD_PRINT_FILE.  What was asked is for that one
# start: the next one prints what is there.
# With the real virtual SD card, macros, tool mapping and g-code of klippy, on
# the machine of waiting_states_test.py (and of heat_cancel_test.py for what
# comes at a certain moment).
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import itertools, logging, os, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import heat_cancel_test as timing
import waiting_states_test as waiting
from extras import indx_tool_mapping, virtual_sdcard

check = waiting.check
OLD, NEW = "G1 X20\n", "G1 X30\n"
CHANGED = ("The file %s has changed since it was checked, so it wasn't"
           " printed. Check it again.")
NOT_SET = ("PRINT_AFTER: the file %s has changed since it was checked, so"
           " nothing was changed. Check it again.")
NOT_STARTED = ("The delayed print of %s wasn't started: the file has changed"
               " since it was scheduled. Check it, then start or schedule it"
               " again.")
# What somebody may have in place of SDCARD_PRINT_FILE (None: nothing): it
# waits for the bed first, and passes on all, the name alone, or not even the
# command.  The last one has selected the file before it waits
WAIT = "M190 S60\n"
MACROS = {
    "no macro": None,
    "all": WAIT + "BASE_PRINT_FILE {rawparams}",
    "the name": WAIT + 'BASE_PRINT_FILE FILENAME="{params.FILENAME}"',
    "M23": WAIT + "M23 {params.FILENAME}\nM24",
    "M23 first": "M23 {params.FILENAME}\n" + WAIT + "M24"}

class World(waiting.World):
    def __init__(self, sd_dir, macro=None, mapping=True):
        self.script, self.mapping = MACROS[macro or "no macro"], None
        self.meanwhile = lambda: None
        waiting.World.__init__(self, sd_dir)
        self.path = os.path.join(sd_dir, "")
        self.noted.discard("M190")
        self._replace("M190", self._heat_bed)
        if mapping:
            self._add_mapping()
        else:
            self.status.pop('indx_tool_mapping', None)
            self.objects.pop('indx_tool_mapping', None)
    def _replace(self, name, func):
        self.gcode.register_command(name, None)
        self.gcode.register_command(name, func)
    # (something else happens while the bed heats)
    def _heat_bed(self, gcmd):
        self.meanwhile()
    def _add_macros(self):
        name = "gcode_macro SDCARD_PRINT_FILE"
        if self.script is not None:
            waiting.SECTIONS[name] = {'rename_existing': "BASE_PRINT_FILE",
                                      'gcode': self.script}
        try:
            waiting.World._add_macros(self)
        finally:
            waiting.SECTIONS.pop(name, None)
    def _add_mapping(self):
        mapping = object.__new__(indx_tool_mapping.IndxToolMapping)
        mapping.printer, mapping.changer = self, self.changer
        mapping.gcode = self.gcode
        mapping.mapper = indx_tool_mapping.ToolMapper(8)
        mapping.joins = indx_tool_mapping.SpoolJoin(8)
        mapping.join_count = 0
        mapping.kept = mapping.kept_id = mapping.job = None
        self.status.pop('indx_tool_mapping', None)
        self.mapping = self.objects['indx_tool_mapping'] = mapping
        self._replace("INDX_TOOL_MAPPING", mapping.cmd_INDX_TOOL_MAPPING)
    def write(self, name, text=OLD, time=1.7e9):
        path = self.path + name
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # (as an upload does)
        with open(path + ".part", "w") as f:
            f.write(text)
        os.utime(path + ".part", (time, time))
        os.replace(path + ".part", path)
        return os.stat(path)
    # Sends a line: its error, and which lines of files ran
    def ask(self, line):
        error, sent = self.send(line)
        m = self.machine
        return error, [s.line for s in self.sent if s.from_file], m
    def is_idle(self):
        m = self.machine
        return (m.sd.current_file is None and not m.sd.is_active()
                and m.stats.state == "standby" and not m.stats.filename)

def params(st, at):
    return " SIZE=%d MODIFIED=%r SEEN=%r" % (st.st_size, st.st_mtime, at)

# How another version differs from the one that was seen
def longer(w, name):
    w.write(name, NEW + "G1 X40\n", 1.7e9)
def later(w, name):
    w.write(name, NEW, 1.7e9 + .01)
def earlier(w, name):
    w.write(name, NEW, 1.6e9)
def alike(w, name):
    w.write(name, NEW)
def in_place(w, name):
    with open(w.path + name, "r+") as f:
        f.write(NEW)
    os.utime(w.path + name, (1.7e9, 1.7e9))
WAYS = (longer, later, earlier, alike, in_place)
# ... and what may come of it: nothing is printed, or the version that was seen
# if that is open already, and another file has taken its name since (it is
# refused then if the system notes that as a change of the old one as well)
def is_right(change, macro, late, error, ran, refused):
    printed = error is None and ran == ["G1 X20"]
    if change is None:
        return printed
    if late and macro == "M23 first" and change is not in_place and printed:
        return True
    return error == refused and not ran
NAMES = ("a file.gcode", "/a file.gcode", "sub/part (1).gcode")

# (a file system has its times by a clock that may be some milliseconds
# behind: what was seen after it was written was seen a moment later)
def seen_after(st):
    return st.st_ctime + .001
def write_later(w, change, name, at):
    # (... and what is written later has a later one)
    while True:
        change(w, name)
        if os.stat(w.path + name).st_ctime > at:
            return

def test_start(sd_dir):
    for macro, name in itertools.product(MACROS, NAMES):
        if macro in ("M23", "M23 first") and "/" in name[1:]:
            # (M23 has no files of folders)
            continue
        path = name.lstrip("/")
        start = 'SDCARD_PRINT_FILE FILENAME="%s"' % (name,)
        for change in (None,) + WAYS:
            for late in (False, True) if macro != "no macro" else (False,):
                what = "%s, %s, %s, late %s" % (
                    macro, name, change and change.__name__, late)
                w = World(sd_dir, macro)
                st = w.write(path)
                at = seen_after(st)
                if change is not None and late:
                    w.meanwhile = lambda: write_later(w, change, path, at)
                elif change is not None:
                    write_later(w, change, path, at)
                error, ran, m = w.ask(start + params(st, at))
                check(is_right(change, macro, late, error, ran,
                               CHANGED % (path,))
                      and (m.stats.state == "complete" if error is None
                           else w.is_idle()), "%s: '%s', ran %s, %s"
                      % (what, error, ran, m.stats.state))
                # The next start is for what is there, of whatever name
                w.meanwhile = lambda: None
                error, ran, m = w.ask(start)
                check(error is None and ran[0] == (
                    "G1 X30" if change else "G1 X20"),
                      "%s, the next start: '%s', ran %s" % (what, error, ran))
    print("ok   a start")

# Each of the three alone, and what is no reason
def test_values(sd_dir):
    w = World(sd_dir)
    st = w.write("a.gcode")
    ctime, size, mtime = st.st_ctime, st.st_size, st.st_mtime
    for values, starts in (
            ("", True), ("SIZE=%d" % (size,), True),
            ("SIZE=%d" % (size + 1,), False), ("SIZE=0", False),
            ("MODIFIED=%r" % (mtime,), True),
            # (as somebody writes it who rounds it to microseconds)
            ("MODIFIED=%r" % (mtime + .0005,), True),
            ("MODIFIED=%r" % (mtime - .0005,), True),
            ("MODIFIED=%r" % (mtime + .002,), False),
            ("MODIFIED=%r" % (mtime - 1.,), False), ("MODIFIED=0", False),
            ("SEEN=%r" % (ctime,), True), ("SEEN=%r" % (ctime + 60.,), True),
            ("SEEN=%r" % (ctime - .01,), False), ("SEEN=0", False),
            ("SIZE=%d MODIFIED=%r SEEN=%r" % (size, mtime, ctime - 1.),
             False)):
        w = World(sd_dir)
        error, ran, m = w.ask("SDCARD_PRINT_FILE FILENAME=a.gcode " + values)
        check((error, ran) == ((None, ["G1 X20"]) if starts else
                               (CHANGED % ("a.gcode",), [])),
              "'%s': '%s', ran %s" % (values, error, ran))
    # No numbers: nothing is started, nor closed
    for name, value in itertools.product(
            ("SIZE", "MODIFIED", "SEEN"), ("x", "''", "nan", "inf", "1:2")):
        w = World(sd_dir)
        w.ask("M23 a.gcode")
        error, ran, m = w.ask("SDCARD_PRINT_FILE FILENAME=a.gcode %s=%s"
                              % (name, value))
        check(error is not None and not ran and m.stats.filename == "a.gcode",
              "%s=%s: '%s', ran %s" % (name, value, error, ran))
    # The clock was set back since the file was written: its time is still to
    # come, and tells nothing (else it could never be printed)
    clock, real = [ctime - 100.], virtual_sdcard.time
    virtual_sdcard.time = type("Time", (), {'time': lambda: clock[0]})
    try:
        for now, starts in ((ctime - 100., True), (ctime + 1., False)):
            clock[0] = now
            error, ran, m = World(sd_dir).ask(
                "SDCARD_PRINT_FILE FILENAME=a.gcode SEEN=%r" % (ctime - 200.,))
            check((error is None) == starts, "a clock at %+.0f: '%s'"
                  % (now - ctime, error))
    finally:
        virtual_sdcard.time = real
    # ... also when it has come: a delayed print that was set before the clock
    # was right.  Another version is still found
    clock[0] = ctime - 100.
    virtual_sdcard.time = type("Time", (), {'time': lambda: clock[0]})
    try:
        for change, mapping in itertools.product((None, alike), (False, True)):
            clock[0] = ctime - 100.
            w = World(sd_dir, None, mapping)
            error, ran, m = w.ask("PRINT_AFTER FILE=a.gcode HOURS=2"
                                  + params(st, ctime - 101.))
            check(error is None, "set by a clock that is behind: %s" % (error,))
            if change is not None:
                write_later(w, change, "a.gcode", ctime)
            clock[0] = ctime + 7100.
            error, ran, m = w.ask("TIMER _PRINT_AFTER")
            check((error is None, ran) == ((True, ["G1 X20"]) if change is None
                                           else (False, [])),
                  "a clock that was behind, %s: '%s', ran %s"
                  % (change and change.__name__, error, ran))
    finally:
        virtual_sdcard.time = real
    st = w.write("a.gcode")
    ctime = st.st_ctime
    # A name in other capitals: the file that is taken for it is looked at
    for values, starts in ((params(st, ctime + 1.), True), (" SIZE=1", False)):
        error, ran, m = World(sd_dir).ask(
            "SDCARD_PRINT_FILE FILENAME=A.GCODE" + values)
        check((error is None) == starts, "in capitals,%s: '%s'"
              % (values, error))
    print("ok   the values")

# A world with one more macro
def with_macro(sd_dir, script, *args):
    MACROS["another"] = script
    try:
        return World(sd_dir, "another", *args)
    finally:
        del MACROS["another"]

# A macro that prints another file first, or in its place: that one is not
# looked at, and the one that was meant still is, in whatever capitals
def test_other_file(sd_dir):
    for script, want in (
            ('BASE_PRINT_FILE FILENAME="warm.gcode"', ["G1 X5"]),
            ("M23 warm.gcode\nM23 {params.FILENAME}\nM24", None),
            ("M23 {params.FILENAME|upper}\nM24", None),
            ("BASE_PRINT_FILE FILENAME={params.FILENAME|upper}", None)):
        w = with_macro(sd_dir, script)
        st = w.write("a.gcode")
        w.write("warm.gcode", "G1 X5\n")
        write_later(w, alike, "a.gcode", seen_after(st))
        error, ran, m = w.ask("SDCARD_PRINT_FILE FILENAME=a.gcode"
                              + params(st, seen_after(st)))
        check(ran == want if want else error == CHANGED % ("a.gcode",),
              "%s: '%s', ran %s" % (script, error, ran))
    print("ok   a macro with another file")

# A delayed print, whose macro prints or loads another file first: it is still
# the file of that very name, and none that has it in other capitals (#515)
def test_other_file_in_a_delayed_print(sd_dir):
    select = "M23 {params.FILENAME}\nM24"
    for first, versions, goes, mapping in itertools.product(
            ("", "M23 warm.gcode\n", "M23 warm.gcode\nSDCARD_RESET_FILE\n",
             "M23 {params.FILENAME}\nM23 warm.gcode\n"),
            (False, True), (False, True), (False, True)):
        what = "%s, %s, goes %s, mapping %s" % (
            repr(first), "versions" if versions else "none", goes, mapping)
        w = with_macro(sd_dir, first + "M190 S60\n" + select, mapping)
        w.write("warm.gcode", "G1 X5\n")
        st = w.write("a.gcode")
        w.write("A.GCODE", "G1 X80\n")
        at = max([seen_after(os.stat(w.path + name))
                  for name in ("a.gcode", "A.GCODE")])
        check(w.ask("PRINT_AFTER FILE=a.gcode HOURS=2" + versions
                    * params(st, at))[0] is None, "%s: not set" % (what,))
        w.meanwhile = lambda: goes and os.unlink(w.path + "a.gcode")
        error, ran, m = w.ask("TIMER _PRINT_AFTER")
        kept = mapping and w.mapping.get_status(0.)['kept']
        variables = w.objects["gcode_macro PRINT_AFTER"].variables
        check(not kept and not variables['file'] and not variables['asking'],
              "%s: something is left: %s" % (what, variables))
        if goes:
            check(error and "a.gcode" in error and "A.GCODE" in error
                  and not ran and not m.sd.is_active(), "%s: '%s', ran %s"
                  % (what, error, ran))
            # (a start of its own takes a name as an old host sends it)
            w.meanwhile = lambda: None
            error, ran, m = w.ask("SDCARD_PRINT_FILE FILENAME=a.gcode")
            check(error is None and ran == ["G1 X80"], "%s, a start after it:"
                  " '%s', ran %s" % (what, error, ran))
        else:
            check(error is None and ran == ["G1 X20"], "%s: '%s', ran %s"
                  % (what, error, ran))
        os.unlink(w.path + "A.GCODE")
    print("ok   a delayed print with another file first")

# M24 in such a macro, without an M23 right before it
def test_no_select(sd_dir):
    start = "SDCARD_PRINT_FILE FILENAME=a.gcode"
    # Somebody had selected the file, and it is looked at when it starts
    if_none = ("{% if not printer.virtual_sdcard.file_path %}\n"
               "M23 {params.FILENAME}\n{% endif %}\nM24")
    for script, change in itertools.product(("M24", if_none), (None,) + WAYS):
        w = with_macro(sd_dir, script)
        st = w.write("a.gcode")
        at = seen_after(st)
        w.ask("M23 a.gcode")
        if change is not None:
            write_later(w, change, "a.gcode", at)
        error, ran, m = w.ask(start + params(st, at))
        check(is_right(change, "M23 first", True, error, ran,
                       CHANGED % ("a.gcode",))
              and (error is None or w.is_idle()), "%s, selected before, %s:"
              " '%s', ran %s" % (script, change and change.__name__, error,
                                 ran))
    # No file is loaded: none is printed, and that is all
    if_new = ("{% if printer.print_stats.filename != params.FILENAME %}\n"
              "M23 {params.FILENAME}\n{% endif %}\nM24")
    for script, runs in ((if_new, ["G1 X20"]), ("M24", []),
                         ("M23 {params.FILENAME}\nSDCARD_RESET_FILE\nM24",
                          [])):
        w = with_macro(sd_dir, script)
        st = w.write("a.gcode")
        for i, want in enumerate((runs, [])):
            error, ran, m = w.ask(start + params(st, seen_after(st)))
            check(error is None and ran == want and not m.sd.is_active(),
                  "%s, start %d: '%s', ran %s" % (script, i + 1, error, ran))
    print("ok   a macro that selects no file")

# It is the file that is open that is looked at, not what has its name by
# then; and one that can't be looked at isn't printed
def test_open_file(sd_dir):
    for change in (longer, later, earlier):
        w = World(sd_dir, "M23 first")
        st = w.write("a.gcode")
        w.meanwhile = lambda: change(w, "a.gcode")
        error, ran, m = w.ask("SDCARD_PRINT_FILE FILENAME=a.gcode SIZE=%d"
                              " MODIFIED=%r" % (st.st_size, st.st_mtime))
        check(error is None and ran == ["G1 X20"], "%s, with the one that was"
              " seen open: '%s', ran %s" % (change.__name__, error, ran))
    for macro in ("no macro", "M23 first"):
        w = World(sd_dir, macro)
        st, executor = w.write("a.gcode"), w.machine.sd.executor
        submit = executor.submit
        def fail(func, *args, **kwargs):
            if func is os.fstat:
                raise OSError("no such device")
            return submit(func, *args, **kwargs)
        executor.submit = fail
        try:
            error, ran, m = w.ask("SDCARD_PRINT_FILE FILENAME=a.gcode SIZE=%d"
                                  % (st.st_size,))
        finally:
            executor.submit = submit
        check(error == CHANGED % ("a.gcode",) and not ran and w.is_idle(),
              "%s, can't be looked at: '%s', ran %s" % (macro, error, ran))
    # What was asked for is over with the command, however that ended: what
    # somebody selects later is theirs
    for macro, change in itertools.product(MACROS, (None, longer)):
        w = World(sd_dir, macro)
        st = w.write("a.gcode")
        at = seen_after(st)
        if change is not None:
            write_later(w, change, "a.gcode", at)
        error, ran, m = w.ask("SDCARD_PRINT_FILE FILENAME=a.gcode"
                              + params(st, at))
        check((error is None) == (change is None), "%s: '%s'" % (macro, error))
        write_later(w, later, "a.gcode", at)
        error = w.ask("M23 a.gcode")[0]
        check(error is None, "%s, M23 after it: '%s'" % (macro, error))
        error, ran, m = w.ask("M24")
        check(error is None and ran == ["G1 X30"],
              "%s, M23 and M24 after it: '%s', ran %s" % (macro, error, ran))
    print("ok   the open file")

# What comes at a certain moment
def test_moments():
    # The start comes again while the file prints, to a macro that selects no
    # file then: the print goes on
    for values in ("", " SIZE=1", " SEEN=1"):
        m = timing.Machine(False, True)
        m.add_macro("SDCARD_PRINT_FILE", "M24")
        m.write_file("a.gcode", "SLOW", "SLOW", "MARK")
        m.send("M23 a.gcode\nM24", 2.4)
        asked = m.script(4., "SDCARD_PRINT_FILE FILENAME=a.gcode" + values)
        m.run(40.)
        check(asked['error'] == "SD busy" and m.stats.state == "complete"
              and m.ran == ["SLOW", "SLOW", "MARK"],
              "the start again,%s: %s, %s" % (values, asked, m.state()))
    # A pause that waits for no g-code (that of filament_switch_sensor) while
    # M24 looks at the file: no print starts in it
    for looks_at in (None, 1, 2):
        m = timing.Machine(False, False)
        m.add_macro("SDCARD_PRINT_FILE", "M23 a.gcode\nM24")
        m.write_file("a.gcode", "SLOW", "MARK")
        looks, submit = [], m.sd.executor.submit
        def look(func, *args, **kwargs):
            if func is os.fstat:
                looks.append(func)
                if len(looks) == looks_at:
                    m.resume.send_pause_command()
            return submit(func, *args, **kwargs)
        m.sd.executor.submit = look
        asked = m.script(3., "SDCARD_PRINT_FILE FILENAME=a.gcode MODIFIED=%r"
                         % (os.stat(os.path.join(m.dir.name, "a.gcode"))
                            .st_mtime,))
        m.run(20.)
        want = ["SLOW", "MARK"] if looks_at is None else []
        check(len(looks) == 2 and m.ran == want
              and (asked['error'] is None if want else asked['error']
                   .startswith("Cannot start an SD print while Klipper is")),
              "paused at look %s of %d: %s, %s"
              % (looks_at, len(looks), asked, m.state()))
    print("ok   at a certain moment")

# A delayed print: when it is set, while it waits, while it asks for the
# plate, and while a macro heats the bed for it
def test_delayed(sd_dir):
    for mapping, macro, name in itertools.product(
            (False, True), ("no macro", "the name", "M23 first"), NAMES):
        path = name.lstrip("/")
        if macro == "M23 first" and "/" in path:
            continue
        for change, when in itertools.product((None,) + WAYS, (
                "set", "waits", "asks", "heats")):
            if when == "heats" and macro == "no macro":
                continue
            what = "%s, mapping %s, %s, %s when it %s" % (
                name, mapping, macro, change and change.__name__, when)
            w = World(sd_dir, macro, mapping)
            st = w.write(path)
            at = seen_after(st)
            macro_after = w.objects["gcode_macro PRINT_AFTER"]
            def changes(now):
                if change is not None and when == now:
                    write_later(w, change, path, at)
            def is_kept():
                return mapping and w.mapping.get_status(0.)['kept']
            w.write("other.gcode")
            check(w.ask("PRINT_AFTER FILE=other.gcode HOURS=1")[0] is None,
                  "%s: another one" % (what,))
            before = dict(macro_after.variables)
            changes("set")
            error, ran, m = w.ask('PRINT_AFTER FILE="%s" HOURS=2%s'
                                  % (name, params(st, at)))
            if change is not None and when == "set":
                check(error == NOT_SET % (name,) and not ran
                      and macro_after.variables == before
                      and is_kept() == mapping, "%s: '%s', %s"
                      % (what, error, macro_after.variables))
                continue
            check(error is None and macro_after.variables['file'] == name,
                  "%s: '%s', %s" % (what, error, macro_after.variables))
            changes("waits")
            w.meanwhile = lambda: changes("heats")
            timer = "TIMER _PRINT_AFTER"
            if when == "asks":
                m.stats.job_count += 1
                error, ran, m = w.ask(timer)
                check(error is None and macro_after.variables['asking'],
                      "%s: does not ask, '%s'" % (what, error))
                changes("asks")
                timer = "_PRINT_AFTER_CLEAR"
            error, ran, m = w.ask(timer)
            check(is_right(change, macro, when == "heats",
                           error and error.replace(name, path), ran,
                           NOT_STARTED % (path,))
                  and (error is None or w.is_idle()),
                  "%s: '%s', ran %s" % (what, error, ran))
            check(not macro_after.variables['file'] and not is_kept(),
                  "%s: something is left: %s"
                  % (what, macro_after.variables))
            # (what is there is printed when somebody starts it now)
            error, ran, m = w.ask('SDCARD_PRINT_FILE FILENAME="%s"' % (name,))
            check(error is None and ran, "%s: a start after it: '%s'"
                  % (what, error))
    # It is known before anybody is asked to clear the plate, and before a
    # print that has failed is closed
    for mapping, failed in itertools.product((False, True), (False, True)):
        w = World(sd_dir, None, mapping)
        st = w.write("a.gcode")
        w.ask("PRINT_AFTER FILE=a.gcode HOURS=1" + params(st, seen_after(st)))
        m = w.machine
        w.ask("M23 other.gcode")
        m.stats.job_count += 1
        if failed:
            m.stats.state = "error"
        write_later(w, alike, "a.gcode", seen_after(st))
        error, ran, m = w.ask("TIMER _PRINT_AFTER")
        variables = w.objects["gcode_macro PRINT_AFTER"].variables
        check(error == NOT_STARTED % ("a.gcode",) and not ran
              and not variables['asking'] and not variables['file']
              and m.stats.filename == "other.gcode",
              "before the question, mapping %s, failed %s: '%s', %s, %s"
              % (mapping, failed, error, variables, m.stats.filename))
    # The values are for the print that they came with: one that is set
    # without them prints what is there
    w = World(sd_dir)
    st = w.write("a.gcode")
    w.ask("PRINT_AFTER FILE=a.gcode HOURS=1" + params(st, seen_after(st)))
    w.ask("PRINT_AFTER FILE=a.gcode HOURS=1")
    write_later(w, longer, "a.gcode", seen_after(st))
    error, ran, m = w.ask("TIMER _PRINT_AFTER")
    check(error is None and ran == ["G1 X30", "G1 X40"],
          "without the values: '%s', ran %s" % (error, ran))
    print("ok   a delayed print")

def main():
    logging.disable(logging.CRITICAL)
    for test in (test_start, test_values, test_other_file,
                 test_other_file_in_a_delayed_print, test_no_select,
                 test_open_file, test_delayed):
        with tempfile.TemporaryDirectory() as sd_dir:
            test(sd_dir)
    test_moments()
    print("PASSED")

if __name__ == '__main__':
    main()
