#!/usr/bin/env python3
# A file that was sliced for another filament than a tool has ends in its
# start g-code, before anything is heated or moved: the FILAMENT_CHECK lines
# of coreone/slicer/klipper_start.gcode, read from that file and run with the
# real [filaments] and [indx_tool_mapping], the print job of the real tool
# changer and the parameters as klippy splits them.
#
# - what the lines are, and that nothing that heats or moves is before them
# - the same material, by any of its names and with a blank in it, prints
# - the tool that prints for the one of the file is looked at (M863), and a
#   tool that a spool join adds is not
# - nothing recorded: the material of the file is taken, but not of a file
#   that is refused for another tool; taken out and not told: refused
# - INDX_ALLOW_FILAMENT: what somebody was asked about prints, once
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import itertools, os, re, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import filament_spool_test as spool_test
import print_bound_test

START = os.path.join(TEST_DIR, "..", "..", "slicer", "klipper_start.gcode")
LINE = re.compile(r'\{if \(is_extruder_used\[(\d)\]\)\}(FILAMENT_CHECK TOOL=(\d)'
                  r' MATERIAL="\{filament_type\[(\d)\]\}")\{endif\}')
NONE = spool_test.fm.NONE

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

with open(START) as f:
    TEMPLATE = f.read().split("\n")

# What the slicer makes of the lines, for {tool of the file: its material}
def sliced(types):
    out = []
    for line in TEMPLATE:
        m = LINE.fullmatch(line)
        if m is not None and int(m.group(1)) in types:
            out.append(m.group(2).replace("{filament_type[%s]}" % m.group(4),
                                          types[int(m.group(4))]))
    return out

def test_lines():
    found = [(i, LINE.fullmatch(line).group(1, 3, 4))
             for i, line in enumerate(TEMPLATE)
             if "FILAMENT_CHECK" in line]
    check([tools for i, tools in found]
          == [(str(t),) * 3 for t in range(8)], "the lines: %s" % (found,))
    # Before all that heats, moves or picks a tool, and after the nozzles: a
    # file that those refuse has told nothing of its filaments
    does = re.compile(r"(\{[^}]*\})*(G0|G1|G12|G28|M104|M109|M140|M190|T\d|"
                      r"T\{|CHAMBER_VENT|INDX_|BED_MESH)")
    first = min(i for i, line in enumerate(TEMPLATE) if does.match(line))
    nozzles = [i for i, line in enumerate(TEMPLATE) if "}M862.1 " in line]
    check(len(nozzles) == 8 and max(nozzles) < found[0][0]
          and found[-1][0] < first, "line %d is before the check: %s"
          % (first + 1, TEMPLATE[first]))
    check(sliced({1: "TPU 95A"}) == ['FILAMENT_CHECK TOOL=1'
                                     ' MATERIAL="TPU 95A"'], "a line")

# A printer with what its tools are recorded with
class World:
    numbers = itertools.count()
    def __init__(self, folder, loaded):
        self.machine = m = print_bound_test.Machine()
        self.varfile = os.path.join(folder, "%d.cfg" % (next(self.numbers),))
        self.filaments, self.gcode = spool_test.start(self.varfile)
        objects = self.filaments.printer.objects
        objects['indx_toolchanger'] = m.changer
        objects['indx_tool_mapping'] = self.mapping = m.mapping
        m.objects['filaments'] = self.filaments
        m.register_event_handler("indx_toolchanger:job",
                                 self.filaments._handle_job)
        self.gcode.register_command("INDX_ALLOW_FILAMENT",
                                    self.mapping.cmd_INDX_ALLOW_FILAMENT)
        for tool, name in loaded.items():
            self.gcode.run("SET_FILAMENT TOOL=%d TYPE=%s" % (tool, name))
    def run(self, line):
        return self.gcode.run(line).said
    # The start of a file.  Returns why it is refused, or None, and what the
    # printer said.  The print goes on, if it is not refused, until end()
    def start(self, types):
        m = self.machine
        m.stats.start()
        m.poll()
        said = []
        try:
            for line in sliced(types):
                g = spool_test.Gcmd(line)
                try:
                    self.filaments.cmd_FILAMENT_CHECK(g)
                finally:
                    said += g.said
        except (spool_test.CommandError, print_bound_test.Refused) as e:
            m.stats.state = "error"
            m.poll()
            return str(e), said
        return None, said
    def end(self, state="complete"):
        self.machine.stats.state = state
        self.machine.poll()
    def prints(self, types, what):
        why, said = self.start(types)
        check(why is None, "%s: refused, %s" % (what, why))
        self.end()
        return said
    def refused(self, types, words, what):
        why, said = self.start(types)
        check(why is not None and all(w in why for w in words),
              "%s: %s" % (what, why))
        return said
    def has(self, *loaded):
        now = tuple(self.filaments.loaded[:len(loaded)])
        check(now == loaded, "recorded: %s, not %s" % (now, loaded))

def test_mismatch(folder):
    w = World(folder, {0: "PLA", 1: "PCTG"})
    w.refused({0: "PCTG"}, ["FILAMENT MISMATCH on tool 0", "sliced for PCTG",
                            "PLA is loaded", "SET_FILAMENT TOOL=0 TYPE=PCTG"],
              "a file for PCTG with PLA in its tool")
    w.has("PLA", "PCTG")
    w.refused({0: "PLA", 1: "PLA"}, ["on tool 1", "TOOL=1 TYPE=PLA"],
              "the second tool")
    # (only the tools that the print uses)
    check(w.prints({0: "PLA"}, "PLA") == [], "a file that fits says nothing")
    check(w.prints({0: "PLA", 1: "PCTG"}, "both") == [], "both")
    # What the message says to do does it
    w.run("SET_FILAMENT TOOL=0 TYPE=PCTG")
    w.prints({0: "PCTG"}, "once the record is right")

def test_names(folder):
    for has, wants in (("TPU", "FLEX"), ("FLEX", "TPU"), ("FLEX", "TPU 95A"),
                       ("TPU-95A", "FLEX"), ("TPU95A", "TPU 95A"),
                       ("NYLON", "PA"), ("PETG-CF", "PETG"),
                       ("PETG", "petg"), ("PCBLEND", "PC Blend"),
                       ("PCTG", "PCTG")):
        World(folder, {2: has}).prints({2: wants}, "%s for a file that asks"
                                       " for %s" % (has, wants))
    for has, wants in (("PC", "PCTG"), ("PCTG", "PC"), ("PETG", "PCTG"),
                       ("PCTG", "PETG"), ("PLA", "TPU 95A"),
                       ("FLEX", "PLA"), ("PA", "PAHT")):
        World(folder, {2: has}).refused({2: wants}, ["tool 2"], "%s for a"
                                        " file that asks for %s"
                                        % (has, wants))

def test_mapping(folder):
    w = World(folder, {0: "PLA", 2: "PCTG"})
    m863 = w.machine.m863
    def swap():
        m863(M="", P=2, L=0)
        m863(E=1)
    swap()
    w.prints({0: "PCTG"}, "tool 0 of the file is tool 2")
    swap()
    w.refused({0: "PLA"}, ["on tool 2", "PCTG is loaded", "TOOL=2"],
              "the tool that prints is looked at")
    # The mapping was that of the print before
    w.prints({0: "PLA"}, "a print without a mapping")
    # One that is switched off changes nothing
    m863(M="", P=2, L=0)
    w.prints({0: "PLA"}, "a mapping that is off")
    # A tool of the file that has none
    swap()
    w.refused({2: "PCTG"}, ["Tool 2 isn't mapped"], "no tool for it")
    # The tool of a spool join is looked at when it takes over, not here
    w.run("SET_FILAMENT TOOL=3 TYPE=PETG")
    w.machine.m864(J="", A=0, B=3)
    w.prints({0: "PLA"}, "another filament in a joined tool")

def test_unknown(folder):
    w = World(folder, {})
    said = w.prints({0: "PCTG"}, "nothing was ever recorded")
    check("no material was recorded for tool 0" in said[0]
          and "TOOL=0" in said[0], "it says so: %s" % (said,))
    w.has("PCTG", NONE)
    w.refused({0: "PLA"}, ["PCTG is loaded"], "and the next file is held"
              " against it")
    w.has("PCTG", NONE)
    # A file that is refused for another tool has told nothing: not in the
    # variables that are kept either
    w = World(folder, {1: "PLA"})
    w.filaments.prev_material[0] = "ASA"
    said = w.refused({0: "PCTG", 1: "PCTG"}, ["on tool 1"], "tool 1")
    w.has(NONE, "PLA")
    check("cleared again" in said[-1]
          and w.filaments.prev_material[0] == "ASA", "said: %s" % (said,))
    kept = spool_test.start(w.varfile)[0]
    check(kept.loaded[:2] == [NONE, "PLA"] and not kept.swapped[0],
          "kept: %s" % (kept.loaded,))
    w.prints({0: "PLA"}, "another file then")
    # What an earlier print has taken stays, and what somebody has said since
    w.refused({1: "PCTG"}, ["on tool 1"], "a later file")
    w.has("PLA", "PLA")
    w = World(folder, {1: "PLA"})
    w.start({0: "PCTG"})
    w.run("SET_FILAMENT TOOL=0 TYPE=PCTG")
    try:
        w.run('FILAMENT_CHECK TOOL=1 MATERIAL="ASA"')
        check(False, "ASA on PLA")
    except spool_test.CommandError:
        pass
    w.has("PCTG", "PLA")
    w.end()
    # Taken out, and nobody has said what is in the tool now
    w = World(folder, {0: "PLA"})
    w.filaments._set(0, NONE, swapped=True)
    w.refused({0: "PLA"}, ["FILAMENT UNKNOWN on tool 0",
                           "SET_FILAMENT TOOL=0 TYPE=PLA"], "swapped")
    w.has(NONE)
    w.run("SET_FILAMENT TOOL=0 TYPE=PLA")
    w.prints({0: "PLA"}, "once it is told")

def test_allowed(folder):
    wrong = ["FILAMENT MISMATCH on tool 0"]
    allow = 'INDX_ALLOW_FILAMENT TOOL=0 MATERIAL="PCTG"'
    w = World(folder, {0: "PLA", 1: "PLA"})
    check("tool 0 for PCTG" in w.run(allow)[0], "it says what it does")
    said = w.prints({0: "PCTG"}, "allowed")
    check("continuing anyway" in said[0], "it still says it: %s" % (said,))
    w.has("PLA", "PLA")
    w.refused({0: "PCTG"}, wrong, "only once")
    # Not another tool, another file, or with another filament since
    w.run(allow)
    w.refused({0: "PCTG", 1: "PCTG"}, ["on tool 1"], "another tool")
    w.run(allow)
    w.refused({0: "ASA"}, wrong, "a file for something else")
    w.run(allow)
    w.run("SET_FILAMENT TOOL=0 TYPE=PETG")
    w.refused({0: "PCTG"}, wrong, "another filament since")
    w.run("SET_FILAMENT TOOL=0 TYPE=PLA")
    # Forgotten, also by who could not start the print
    w.run(allow)
    w.run("INDX_ALLOW_FILAMENT CLEAR=1")
    w.refused({0: "PCTG"}, wrong, "CLEAR=1")
    # The end of the last print was not seen yet: it does not take it along
    w.start({0: "PLA"})
    w.machine.stats.state = "complete"
    w.run(allow)
    w.prints({0: "PCTG"}, "allowed right after a print")
    # A mapped tool is named as the printer has it
    w.machine.m863(M="", P=0, L=1)
    w.machine.m863(E=1)
    w.run(allow)
    w.prints({1: "PCTG"}, "tool 1 of the file is tool 0")
    # A name with a blank, and a tool whose filament was taken out
    w.run('INDX_ALLOW_FILAMENT TOOL=0 MATERIAL="TPU 95A"')
    w.prints({0: "TPU 95A"}, "TPU 95A")
    w.filaments._set(0, NONE, swapped=True)
    w.run(allow)
    w.prints({0: "PCTG"}, "not known what is in it")
    w.has("PCTG", "PLA")
    for name in ("---", ""):
        try:
            w.run('INDX_ALLOW_FILAMENT TOOL=0 MATERIAL="%s"' % (name,))
        except spool_test.CommandError as e:
            check("needs MATERIAL" in str(e), "'%s': %s" % (name, e))
        else:
            check(False, "MATERIAL='%s' was taken" % (name,))

# What was allowed for a print that starts later is not for one before
def test_allowed_later(folder):
    w = World(folder, {0: "PLA"})
    w.run('INDX_ALLOW_FILAMENT TOOL=0 MATERIAL=PCTG')
    w.machine.tool_mapping(KEEP=1)
    w.refused({0: "PCTG"}, ["on tool 0"], "a print before it")
    w.machine.tool_mapping(RESTORE=1)
    w.prints({0: "PCTG"}, "its own print")
    w.refused({0: "PCTG"}, ["on tool 0"], "a print after it")
    w.run('INDX_ALLOW_FILAMENT TOOL=0 MATERIAL=PCTG')
    w.machine.tool_mapping(KEEP=1)
    w.machine.tool_mapping(DROP=1)
    w.refused({0: "PCTG"}, ["on tool 0"], "dropped")

def main():
    test_lines()
    print("ok   the lines of the start g-code")
    with tempfile.TemporaryDirectory() as folder:
        for test in (test_mismatch, test_names, test_mapping, test_unknown,
                     test_allowed, test_allowed_later):
            test(folder)
            print("ok   %s" % (test.__name__,))
    print("PASSED")

if __name__ == "__main__":
    main()
