#!/usr/bin/env python3
# The table of coreone/macros/README.md says which files each file of
# the macros needs before it.  A file that runs a macro of another file
# needs that file: here each macro that a file runs is looked up, and its
# file must be in the table's "Files before it" of that file, or before
# one of those (#233).  Mainsail's file (mainsail.cfg, here the copy of
# the tests) is the client's.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
MACRO_DIR = os.path.join(TEST_DIR, "..", "..", "macros")
MAINSAIL = os.path.join(TEST_DIR, "mainsail.cfg")
README = os.path.join(MACRO_DIR, "README.md")

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# {name: [lines of its g-code]} of the macros and delayed g-codes of a file
def macros(path):
    found, name = {}, None
    with open(path) as f:
        for line in f:
            m = re.match(r'\[(?:gcode_macro|delayed_gcode) (\S+)\]', line)
            if m:
                name = m.group(1).upper()
                found[name] = []
            elif line.startswith('['):
                name = None
            elif name is not None:
                found[name].append(line)
    return found

def macro_files():
    return sorted(name for name in os.listdir(MACRO_DIR)
                  if name.endswith(".cfg") and name != "indx.cfg")

# {file: set of the files it runs macros of}
def runs():
    defined = {}
    for name in macro_files():
        for macro in macros(os.path.join(MACRO_DIR, name)):
            defined.setdefault(macro, name)
    for macro in macros(MAINSAIL):
        defined.setdefault(macro, "mainsail.cfg")
    used = {}
    for name in macro_files():
        used[name] = set()
        for macro, lines in macros(os.path.join(MACRO_DIR, name)).items():
            for line in lines:
                line = re.sub(r'\{%.*?%\}', '', line.strip()).strip()
                if not line or line.startswith('#'):
                    continue
                word = line.split()[0].upper()
                if defined.get(word, name) != name:
                    used[name].add(defined[word])
    return used

# {file: set of the files before it}, from the table of the README
def table():
    before = {}
    with open(README) as f:
        for line in f:
            cells = [c.strip() for c in line.split('|')]
            if len(cells) < 5 or not re.match(r'`[a-z_]+\.cfg`$', cells[1]):
                continue
            if cells[1].strip('`') in before:
                continue        # (the table of the commands comes later)
            before[cells[1].strip('`')] = set(
                re.findall(r'`([a-z_]+\.cfg)`', cells[2]))
    return before

def test_table_has_every_file():
    before = table()
    for name in macro_files():
        check(name in before, "%s is not in the table of the README"
              % (name,))

def test_what_runs_is_before_it():
    before = table()
    def closure(name, seen):
        for other in before.get(name, ()):
            if other not in seen:
                seen.add(other)
                closure(other, seen)
        return seen
    for name, used in sorted(runs().items()):
        missing = used - closure(name, set())
        check(not missing, "%s runs macros of %s, which the table does not"
              " have before it" % (name, ", ".join(sorted(missing))))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
