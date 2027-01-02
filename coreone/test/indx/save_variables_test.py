#!/usr/bin/env python3
# SAVE_VARIABLE (klippy/extras/save_variables.py): what it has saved can be
# loaded at the next start, a value that can't be is refused with an error,
# and the file is as it was then (#499, #501).
#
# Nothing that was saved is lost when the file can't be read for once (#514),
# and no other file beside it is touched (#516).  SAVE_CONFIG has something to
# save until that is in printer.cfg, and not after it.
#
# With klippy's own g-code and files, on the machine of wait_end_test.py, which
# stops the test when a command shuts klippy down.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import errno, os, tempfile

import wait_end_test as base
from wait_end_test import check
import configfile, webhooks
from extras import save_variables, sheets

FIRST = {'question_asked': 12, 'spools': {'0': 'PLA', '1': None}}

class Saved:
    def __init__(self, path):
        self.path = path
        self.m = base.Machine(protection=False)
        self.m.printer.send_event("klippy:ready")
        self.start()
    # As klippy does when it starts
    def start(self):
        config = base.FakeConfig(self.m.printer, "save_variables",
                                 filename=self.path)
        self.m.gcode.register_command("SAVE_VARIABLE", None)
        self.vars = save_variables.load_config(config)
        return self.get()
    def get(self):
        return self.vars.get_status(0.)['variables']
    # (the error of that line, or None)
    def run(self, line):
        try:
            self.m.gcode.run_script(line)
        except self.m.gcode.error as e:
            return str(e)
    def read(self):
        with open(self.path, "rb") as f:
            return f.read()

def saved_with_first(path):
    if os.path.exists(path):
        os.unlink(path)
    s = Saved(path)
    for name, value in FIRST.items():
        check(s.run("SAVE_VARIABLE VARIABLE=%s VALUE=\"%r\"" % (name, value))
              is None, "%s is not saved" % (name,))
    check(s.start() == FIRST, "the first ones: %s" % (s.get(),))
    return s

# The command line for a value: in quotes as shlex reads them
def quote(text):
    return '"%s"' % (text.replace("\\", "\\\\").replace('"', '\\"'),)

# Whether a client can be sent that (msgspec sends bytes, and no None as a key;
# without it that is the other way around)
def is_sent(value):
    try:
        webhooks.json_dumps(value)
    except TypeError:
        return False
    return True

def test_saved(path):
    for value in ("50%", "%", "%%", "%(name)s", "%(question_asked)s", "100 %d",
                  "a = b", "a: b", "[Variables]", "  spaces  ", "", "it's",
                  'a "quote"', "back\\slash", "two\nlines", "\n\n[x]\ny = 1",
                  "tab\t", "\r", "\u00e4\u00f6 \u2603", "\x00", 5,
                  -1, 1.5, -0., 1e300, True, None, [1, [2, "50%"]], (1,), (),
                  {'a': {'b': "%"}}, {1: 2}, "x" * 20000) + (
                      (b"%\xff",) if is_sent(b"") else ()):
        s = saved_with_first(path)
        # (one line of g-code: a line break only as Python writes it)
        error = s.run("SAVE_VARIABLE VARIABLE=label VALUE=%s"
                      % (quote(repr(value)),))
        wanted = dict(FIRST, label=value)
        check(error is None and s.get() == wanted, "%r: '%s', %s"
              % (value, error, s.get()))
        check(s.start() == wanted and type(s.get()['label']) is type(value),
              "%r, after a restart: %s" % (value, s.get()))
        # It is saved again with each other one
        for i in range(2):
            check(s.run("SAVE_VARIABLE VARIABLE=other VALUE=%d" % (i,)) is None
                  and s.start() == dict(wanted, other=i),
                  "%r, saved again: %s" % (value, s.get()))

def test_refused(path):
    refused = ["VARIABLE=label VALUE=" + v for v in (
        "1e999", "-1e999", "'[1e999]'", "\"{'a': (1, -1e999)}\"", "'1e999j'",
        "[1,", "(", "'[1'", "abc", "nan", "inf", "'1 +'", "'a b'", "''", "'\"'",
        "'0777'", "'__import__(1)'", "'{[]: 1}'", "'{{}}'", "'\\'",
        "'" + "[" * 300 + "]" * 300 + "'", "'" + "-" * 5000 + "1'",
        "\"'\\x'\"", "1_", "'\x00'",
        # (a file can hold these, and no message to a client can)
        "2+3j", '"{(1, 2): 3}"', '"[1, 2j]"',
        "\"'\\\\ud800'\"", "\"'\\\\ud83d\\\\ude00'\"")]
    refused += ["VARIABLE=label VALUE=%s" % (quote(repr(v)),)
                for v in ({None: 1}, b"%\xff") if not is_sent(v)]
    # Names that such a file can't hold
    refused += ["VARIABLE=%s VALUE=1" % (n,) for n in (
        "Label", "'a=b'", "'a:b'", "'#a'", "';a'", "'[a]'", "' a'", "'a '",
        "''", "'[variables]'")]
    refused += ["VARIABLE=label", "VALUE=1", ""]
    for params in refused:
        s = saved_with_first(path)
        before = s.read()
        error = s.run("SAVE_VARIABLE " + params)
        what = params[:60]
        check(error, "%s: no error, %s" % (what, s.get()))
        check(s.get() == FIRST and s.read() == before
              and os.listdir(os.path.dirname(path)) == ["variables.cfg"],
              "%s: %s, %s" % (what, s.get(), os.listdir(
                  os.path.dirname(path))))
        check(s.start() == FIRST, "%s, after a restart: %s" % (what, s.get()))
        # The next one is saved
        check(s.run("SAVE_VARIABLE VARIABLE=label VALUE=1") is None
              and s.start() == dict(FIRST, label=1),
              "%s, the next one: %s" % (what, s.get()))

# A file as an older version wrote it, which has a "%" as "%%" if somebody
# found out that this can be saved
def test_older_file(path):
    with open(path, "w") as f:
        f.write("[Variables]\nlabel = '50%%'\nnumber = 3\n\n")
    s = Saved(path)
    wanted = {'label': "50%", 'number': 3}
    check(s.get() == wanted, "an older file: %s" % (s.get(),))
    error = s.run("SAVE_VARIABLE VARIABLE=number VALUE=4")
    check(error is None and s.start() == dict(wanted, number=4)
          and b"label = '50%%'\n" in s.read(), "saved again: '%s', %s"
          % (error, s.read()))
    # It has a value that no message to a client can hold: the others are saved
    with open(path, "w") as f:
        f.write("[Variables]\nmine = {None: 1}\nnumber = 3\n\n")
    s.start()
    error = s.run("SAVE_VARIABLE VARIABLE=number VALUE=4")
    check(error is None and s.start() == {'mine': {None: 1}, 'number': 4},
          "beside an old value: '%s', %s" % (error, s.get()))
    # One that is damaged stops klippy at its start, and stays as it is
    with open(path, "w") as f:
        f.write("[Variables]\nlabel = inf\n")
    try:
        s.start()
        check(False, "a damaged file is loaded")
    except base.ConfigError as e:
        check("variable file" in str(e), "a damaged file: %s" % (e,))
    check(s.read() == b"[Variables]\nlabel = inf\n", "it was written to")

# A file that is there and can't be read for once is no empty one: klippy says
# so, at its start, and what is saved in it stays (#514)
def test_not_read(path):
    s = saved_with_first(path)
    before, exists = s.read(), os.path.exists
    def refuse(name, *args, **kwargs):
        raise OSError(errno.EIO, "transient read error")
    save_variables.open = refuse
    try:
        s.start()
        check(False, "a file that can't be read is taken for an empty one: %s"
              % (s.get(),))
    except base.ConfigError as e:
        check("variable file" in str(e), "not read: %s" % (e,))
    finally:
        del save_variables.open
    check(s.read() == before and s.start() == FIRST, "read again: %s"
          % (s.get(),))
    # Nor does one that can't even be looked at get emptied
    os.path.exists = lambda name: False
    try:
        check(s.start() == FIRST and s.read() == before,
              "a file that is not seen: %s" % (s.get(),))
    finally:
        os.path.exists = exists
    # What was just saved is there, also if the file can't be read after it
    def refuse_it(name, *args, **kwargs):
        if name == path and args[:1] != ("a",):
            raise OSError(errno.EIO, "transient read error")
        return open(name, *args, **kwargs)
    save_variables.open = refuse_it
    try:
        for i in range(2):
            error = s.run("SAVE_VARIABLE VARIABLE=other%d VALUE=1" % (i,))
            check(error is None, "saved, and not read since: %s" % (error,))
    finally:
        del save_variables.open
    wanted = dict(FIRST, other0=1, other1=1)
    check(s.get() == wanted and s.start() == wanted, "after that: %s"
          % (s.get(),))
    # The first start, without a file
    os.unlink(path)
    check(s.start() == {} and s.read() == b"", "the first start")

# Whatever else is in that folder is somebody else's (#516)
def test_neighbors(path):
    names = [path + end for end in (".tmp", ".tmp0", "~", ".new", ".bak")]
    for name in names:
        with open(name, "w") as f:
            f.write("unrelated edit in progress")
    try:
        for line, is_saved in (("VARIABLE=other VALUE=1", True),
                               ("VARIABLE=other VALUE=1e999", False)):
            s = saved_with_first(path)
            check((s.run("SAVE_VARIABLE " + line) is None) == is_saved,
                  "%s: %s" % (line, s.get()))
            texts = []
            for name in names:
                with open(name) as f:
                    texts.append(f.read())
            check(set(texts) == {"unrelated edit in progress"}
                  and len(os.listdir(os.path.dirname(path))) == len(names) + 1,
                  "%s: the files beside it: %s, %s" % (
                      line, texts, os.listdir(os.path.dirname(path))))
    finally:
        for name in names:
            os.unlink(name)

# A sheet that can't be saved is not the one that a screen shows then: the next
# start would have another one (#519)
def test_save_config(path):
    path = path.replace("variables", "printer")
    with open(path, "w") as f:
        f.write("[printer]\nkinematics: none\n")
    restarts = []
    class Gcode:
        register_command = lambda *args, **kwargs: None
        request_restart = lambda self, result: restarts.append(result)
    class Printer:
        config_error = command_error = base.klippy_gcode.CommandError
        lookup_object = lambda self, name: Gcode()
        get_start_args = lambda self: {'config_file': path}
    class Gcmd:
        error = base.klippy_gcode.CommandError
    saver = configfile.ConfigAutoSave(Printer())
    saver.load_main_config()
    pending = lambda: (saver.get_status(0.)['save_config_pending'],
                       saver.get_status(0.)['save_config_pending_items'])
    saver.set("extruder", "pressure_advance", "0.05")
    waits = (True, {'extruder': {'pressure_advance': "0.05"}})
    check(pending() == waits, "before: %s" % (pending(),))
    rename = os.rename
    def refuse(*args):
        raise OSError(errno.ENOSPC, "No space left on device")
    os.rename = refuse
    try:
        saver.cmd_SAVE_CONFIG(Gcmd())
        check(False, "a full disk was no error")
    except base.klippy_gcode.CommandError as e:
        check("Unable to write" in str(e), str(e))
    finally:
        os.rename = rename
    check(pending() == waits and not restarts, "not saved: %s, %s"
          % (pending(), restarts))
    saver.cmd_SAVE_CONFIG(Gcmd())
    check(pending() == (False, {}) and restarts == ['restart']
          and "#*# pressure_advance = 0.05" in open(path).read(),
          "saved: %s, %s" % (pending(), restarts))

def test_sheets(path):
    s = saved_with_first(path)
    m, applied = s.m, []
    m.gcode.register_command("SET_GCODE_OFFSET", None)
    m.gcode.register_command("SET_GCODE_OFFSET", lambda gcmd: applied.append(
        gcmd.get_float('Z')))
    class Move:
        z = -.05
        def get_status(self, eventtime):
            return {'homing_origin': [0., 0., self.z, 0.]}
    m.objects['gcode_move'] = Move()
    def start():
        for name in ("SET_SHEET", "SHEET_SAVE_Z", "APPLY_SHEET", "LIST_SHEETS",
                     "SHEET_CHECK"):
            m.gcode.register_command(name, None)
        s.start()
        m.objects['save_variables'] = s.vars
        module = sheets.load_config(base.FakeConfig(
            m.printer, "sheets", sheets="smooth textured"))
        module._connect()
        return module
    module, rename = start(), os.rename
    def refuse(*args):
        raise OSError(errno.ENOSPC, "No space left on device")
    for line in ("SET_SHEET NAME=textured", "SHEET_SAVE_Z"):
        before = module.get_status(0.)
        os.rename = refuse
        try:
            for i in range(2):
                check(s.run(line) == "Unable to save variable"
                      and module.get_status(0.) == before and not applied,
                      "%s, not saved: %s" % (line, module.get_status(0.)))
        finally:
            os.rename = rename
        check(start().get_status(0.) == before, "%s, after a restart" % (line,))
        module = start()
        check(s.run(line) is None and module.get_status(0.) != before
              and start().get_status(0.) == module.get_status(0.),
              "%s, saved: %s" % (line, module.get_status(0.)))
        module = start()
        del applied[:]
    check(module.get_status(0.)['offsets'] == {'smooth': 0., 'textured': -.05},
          "the sheets: %s" % (module.get_status(0.),))

if __name__ == '__main__':
    base.logging.disable(base.logging.CRITICAL)
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "variables.cfg")
        for name, func in sorted(globals().items()):
            if name.startswith("test_"):
                func(path)
                print("ok   %s" % (name,))
    print("PASSED")
