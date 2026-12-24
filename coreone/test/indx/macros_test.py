#!/usr/bin/env python3
# The macros of coreone/macros as a set, without a klippy that runs them:
# indx.cfg has all of the files, the templates can be read, and what a
# macro calls by a name of its own (_LIKE_THIS, or in a button of a
# prompt) is there.  The run_macro_..._test.py run them.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import configparser, glob, os, re, sys
import jinja2

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
MACRO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", "macros"))
MAINSAIL_CFG = os.path.join(TEST_DIR, "mainsail.cfg")
EXTRAS_DIR = os.path.normpath(os.path.join(
    TEST_DIR, "..", "..", "..", "klippy", "extras"))

sys.path.insert(0, os.path.dirname(EXTRAS_DIR))
from extras import gcode_macro

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# The sections of a file, as klippy reads them
def read(path):
    with open(path) as f:
        data = f.read()
    data = "\n".join([line.split('#', 1)[0].rstrip() if not line.lstrip()
                      .startswith('#') else "" for line in data.split('\n')])
    parser = configparser.RawConfigParser(
        strict=True, inline_comment_prefixes=(';',))
    parser.read_string(data, path)
    return parser

# The commands of the modules that are named like a macro's own: only the
# macros run them (_FILAMENT_MATERIAL_CHECK of filaments.py)
def module_commands():
    found = set()
    for path in glob.glob(os.path.join(EXTRAS_DIR, "*.py")):
        with open(path, encoding="utf-8") as f:
            found.update(re.findall(
                r'register_command\(\s*"(_[A-Z_]+)"', f.read()))
    return found

def main():
    env = gcode_macro.create_environment()
    with open(os.path.join(MACRO_DIR, "indx.cfg")) as f:
        included = re.findall(r'(?m)^\[include ([^\]]+)\]', f.read())
    names = [os.path.basename(p)
             for p in glob.glob(os.path.join(MACRO_DIR, "*.cfg"))]
    check(sorted(included + ["indx.cfg"]) == sorted(names),
          "indx.cfg includes %s, the directory has %s" % (included, names))
    defined, delayed, scripts = {}, set(), []
    for name in [MAINSAIL_CFG] + included:
        path = os.path.join(MACRO_DIR, name)
        parser = read(path)
        for section in parser.sections():
            kind, _, ident = section.partition(' ')
            if kind == 'gcode_macro':
                check(name == MAINSAIL_CFG or ident.upper() not in defined,
                      "%s is in %s and in %s"
                      % (ident, defined.get(ident.upper()), name))
                # (klippy reads a command up to the first digit)
                check(not re.match(r'_.*[A-Z]\d', ident),
                      "a command can not be called %s" % (ident,))
                defined[ident.upper()] = name
            elif kind == 'delayed_gcode':
                delayed.add(ident)
            for option, value in parser.items(section):
                if option.endswith('gcode'):
                    what = "%s of [%s] in %s" % (option, section, name)
                    try:
                        env.parse(value)
                    except jinja2.TemplateSyntaxError as e:
                        check(False, "%s: %s" % (what, e))
                    scripts.append((what, value))
    calls, modules = 0, module_commands()
    for what, value in scripts:
        # What begins a line, and what a button sends
        for ident in (re.findall(r'(?m)^\s*(_[A-Z_]+)\b', value)
                      + re.findall(r'\|(_[A-Z_]+)', value)):
            calls += 1
            check(ident in defined or ident in modules,
                  "%s calls %s, which is nowhere"
                  % (what, ident))
        for ident in re.findall(r'MACRO=(\w+)', value):
            check(ident.upper() in defined, "%s sets a variable of %s"
                  % (what, ident))
        for ident in re.findall(r'UPDATE_DELAYED_GCODE ID=(\w+)', value):
            check(ident in delayed, "%s starts %s" % (what, ident))
    print("ok   %d files, %d macros, %d calls among them"
          % (len(included), len(defined), calls))
    print("PASSED")

if __name__ == "__main__":
    main()
