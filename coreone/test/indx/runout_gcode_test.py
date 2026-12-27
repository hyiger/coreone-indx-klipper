#!/usr/bin/env python3
# The script of a runout of [indx_filament_sensors]
# (klippy/extras/indx_filament_sensors.py): one that a later section takes
# away again, with an empty runout_gcode, is none (#209).  The join or the
# pause of a runout is then made, and the print does not go on without
# filament.  A script that is there stays the script.
#
# And what the scripts of machine.cfg do: the join of the tool that ran out,
# or the filament change, as they are and with what an owner has after them.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import configfile
from extras import gcode_macro, indx_filament_sensors

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class FakeMacros:
    def load_template(self, config, option):
        return ("template", config.get(option).strip())

class FakePrinter:
    def load_object(self, config, name):
        check(name == "gcode_macro", "loads %s" % (name,))
        return FakeMacros()

# machine.cfg as a printer.cfg includes it, and what that may have after it
def read_config(text=""):
    path = os.path.join(REPO_DIR, "coreone", "config", "printer.cfg")
    return configfile.ConfigFileReader().build_fileconfig_with_includes(
        "[include machine.cfg]\n" + text, path)

def script(*later):
    text = "".join(["[indx_filament_sensors]\n%s\n" % (part,)
                    for part in later])
    config = configfile.ConfigWrapper(FakePrinter(), read_config(text), {},
                                      "indx_filament_sensors")
    return indx_filament_sensors.load_runout_gcode(config)

# What runs when the filament of a tool runs out, and when its join is
# declined: the commands of the two scripts.  (Klipper's own templates)
class Status(dict):
    __getattr__ = dict.__getitem__

def rendered(fileconfig, joins, tool, runout_tool, refilled=False):
    env = gcode_macro.create_environment()
    context = {'printer': Status(
        indx_tool_mapping=Status(joins=[list(j) for j in joins]),
        indx_filament_sensors=Status(runout_tool=runout_tool,
                                     filament_detected=[
            i != runout_tool or refilled for i in range(8)]))}
    res = []
    for section, option, params in (
            ("indx_filament_sensors", "runout_gcode", {'tool': tool}),
            ("indx_tool_mapping", "no_join_gcode",
             {'old_tool': tool, 'new_tool': None, 'temperature': 215.})):
        text = ""
        if fileconfig.has_option(section, option):
            text = fileconfig.get(section, option)
        res.append(env.from_string(text).render(
            dict(context, **params)).split())
    return res

JOIN, CHANGE = ["INDX_SPOOL_JOIN"], ["M600"]

def test_shipped():
    config = read_config()
    # (Dockside looks for the name, and offers a backup spool by it)
    check("INDX_SPOOL_JOIN" in config.get("indx_filament_sensors",
                                          "runout_gcode"), "the name")
    for joins, tool, ran_out, want in (
            # (the tool in the head, the tool whose filament ran out)
            ([], 0, 0, [CHANGE, []]),
            ([(0, 1)], 0, 0, [JOIN, CHANGE]),
            ([(0, 1)], 1, 1, [CHANGE, []]),
            ([(1, 2), (0, 1)], 0, 0, [JOIN, CHANGE]),
            ([(1, 2), (0, 1)], 1, 1, [JOIN, CHANGE]),
            ([(1, 2), (0, 1)], 2, 2, [CHANGE, []]),
            # INDX_SPOOL_JOIN by hand, whose join is declined: an error, and
            # good filament stays in its tool
            ([(0, 1)], 0, None, [JOIN, []]),
            ([(0, 1)], 0, 3, [JOIN, []])):
        got = rendered(config, joins, tool, ran_out)
        check(got == want, "joins %s, tool %d, ran out %s: %s"
              % (joins, tool, ran_out, got))
    # ... also when the filament of that tool was changed since: the record
    # of its runout stays until the print ends
    check(rendered(config, [(0, 1)], 0, 0, refilled=True)[1] == [],
          "INDX_SPOOL_JOIN by hand after a runout and a change")
    # With what an owner has after it: a join, no join, a declined join
    for what, text, want in (
            ("nothing of his own", "", (JOIN, CHANGE, CHANGE)),
            ("always the change",
             "[indx_filament_sensors]\nrunout_gcode: M600\n",
             (CHANGE, CHANGE, CHANGE)),
            ("the older lines of INDX.md",
             "[indx_tool_mapping]\nno_join_gcode:\n    M600\n"
             "[indx_filament_sensors]\nrunout_gcode:\n    INDX_SPOOL_JOIN\n",
             (JOIN, JOIN, CHANGE)),
            ("the join by itself",
             "[indx_filament_sensors]\nrunout_gcode: INDX_SPOOL_JOIN\n",
             (JOIN, JOIN, CHANGE)),
            ("another option", "[indx_tool_mapping]\nz_hop: 5\n",
             (JOIN, CHANGE, CHANGE)),
            ("a plain pause",
             "[indx_tool_mapping]\nno_join_gcode:\n"
             "[indx_filament_sensors]\nrunout_gcode:\n", ([], [], []))):
        config = read_config(text)
        got = (rendered(config, [(0, 1)], 0, 0)[0],
               rendered(config, [], 0, 0)[0],
               rendered(config, [(0, 1)], 0, 0)[1])
        check(got == want, "%s: %s" % (what, got))
    # (INDX_SPOOL_JOIN of the older lines without a join: their M600)
    check(rendered(read_config("[indx_tool_mapping]\nno_join_gcode: M600\n"),
                   [], 0, 0)[1] == CHANGE, "the older no_join_gcode")

def main():
    got = script()
    check(got is not None and "INDX_SPOOL_JOIN" in got[1]
          and "M600" in got[1], "the script of machine.cfg: %s" % (got,))
    for later in ("runout_gcode:", "runout_gcode:   ",
                  "runout_gcode:\n    \n"):
        got = script(later)
        check(got is None, "%r after machine.cfg leaves %r" % (later, got))
    print("ok   an empty runout_gcode is no script")
    check(script("runout_gcode: INDX_SPOOL_JOIN")
          == ("template", "INDX_SPOOL_JOIN"), "a script of one's own")
    got = script("runout_gcode:\n    RESPOND MSG=\"out\"\n    M600")
    check(got == ("template", "RESPOND MSG=\"out\"\nM600"),
          "a script of several lines: %r" % (got,))
    print("ok   a script that is there stays")
    test_shipped()
    print("ok   a runout with machine.cfg: the join, or the filament change")
    print("PASSED")

if __name__ == "__main__":
    main()
