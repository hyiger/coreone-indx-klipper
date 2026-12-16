#!/usr/bin/env python3
# What a safe start of a home needs (klippy/extras/corexy_home_refine.py):
# a home that was asked for with it is refused where it can not be made,
# before anything moves, and so is a configuration that has it on.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import corexy_home_refine

class ConfigError(Exception):
    pass
class CommandError(Exception):
    pass
# The first thing that a home or a start does after the check
class WentOn(Exception):
    pass

class FakePrinter:
    config_error = ConfigError
    command_error = CommandError
    def __init__(self, touch):
        self.touch = touch
    def lookup_object(self, name, *default):
        if name == 'load_cell_touch':
            return self.touch
        raise WentOn(name)

def make(touch, safe_start, feel, dist):
    refine = object.__new__(corexy_home_refine.CoreXYHomeRefine)
    refine.printer = FakePrinter(touch)
    refine.name = "corexy_home_refine"
    refine.toolhead = None
    refine.safe_start, refine.safe_start_feel = safe_start, feel
    refine.safe_start_touch = dist
    def check_stops():
        raise WentOn("stops")
    refine._check_stops = check_stops
    return refine

def outcome(func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except WentOn:
        return "goes on"
    except (ConfigError, CommandError) as e:
        return type(e).__name__ + ": " + str(e)
    return "returned"

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def main():
    touch = object()
    for have, dist, word in ((None, 12., "there is no [load_cell_touch]"),
                             (touch, 0., "safe_start_touch is 0"),
                             (touch, 12., None)):
        for feel in (False, True):
            want = word if not feel else None
            # The option, when klippy starts
            res = outcome(make(have, True, feel, dist)._handle_connect)
            check(res == "goes on" if want is None
                  else res.startswith("ConfigError") and want in res,
                  "safe_start: True, feel %s, step %s: %s" % (feel, dist, res))
            # (a configuration that does not have it on is left alone)
            res = outcome(make(have, False, feel, dist)._handle_connect)
            check(res == "goes on", "safe_start: False: %s" % (res,))
            # The command, whatever the option is
            refine = make(have, False, False, dist)
            res = outcome(refine._home_coarse, safe_start=1, feel=feel)
            check(res == "goes on" if want is None
                  else res.startswith("CommandError") and want in res
                  and "Nothing was moved" in res,
                  "SAFE_START=1 FEEL=%d, step %s: %s" % (feel, dist, res))
            res = outcome(refine._home_coarse, safe_start=0, feel=feel)
            check(res == "goes on", "SAFE_START=0: %s" % (res,))
    print("PASSED")

if __name__ == "__main__":
    main()
