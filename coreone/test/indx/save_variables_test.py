#!/usr/bin/env python3
# SAVE_VARIABLE (klippy/extras/save_variables.py): what it has saved can be
# loaded at the next start, a value that can't be is refused with an error,
# and the file is as it was then (#499, #501).
#
# With klippy's own g-code and files, on the machine of wait_end_test.py, which
# stops the test when a command shuts klippy down.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, tempfile

import wait_end_test as base
from wait_end_test import check
from extras import save_variables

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

def test_saved(path):
    for value in ("50%", "%", "%%", "%(name)s", "%(question_asked)s", "100 %d",
                  "a = b", "a: b", "[Variables]", "  spaces  ", "", "it's",
                  'a "quote"', "back\\slash", "two\nlines", "\n\n[x]\ny = 1",
                  "tab\t", "\r", "\u00e4\u00f6 \u2603", "\x00", 5,
                  -1, 1.5, -0., 1e300, True, None, [1, [2, "50%"]], (1,), (),
                  {'a': {'b': "%"}}, {1: 2}, b"%\xff", "x" * 20000):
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
        "2+3j", '"{(1, 2): 3}"', '"{None: 1}"', '"[1, 2j]"',
        "\"'\\\\ud800'\"", "\"'\\\\ud83d\\\\ude00'\"")]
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

if __name__ == '__main__':
    base.logging.disable(base.logging.CRITICAL)
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "variables.cfg")
        for name, func in sorted(globals().items()):
            if name.startswith("test_"):
                func(path)
                print("ok   %s" % (name,))
    print("PASSED")
