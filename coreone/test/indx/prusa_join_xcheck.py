#!/usr/bin/env python3
# Check the bookkeeping of the spool joins against the Prusa firmware
# sources
#
# Cuts the functions that keep the joins out of spool_join.cpp of a
# Prusa-Firmware-Buddy checkout, builds them with prusa_join_xcheck.cpp,
# and has them and klippy/extras/indx_tool_mapping.py do the same
# (random) additions and removals of joins.
#
#   prusa_join_xcheck.py /path/to/Prusa-Firmware-Buddy [--workdir DIR]
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, os, random, re, subprocess, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_tool_mapping as tm

SOURCE = "lib/Marlin/Marlin/src/module/prusa/spool_join.cpp"
# The part of the source that is built: (first line, line after the last)
EXTRACT = (r"^void SpoolJoin::reset\(\) \{$", r"^bool SpoolJoin::do_join\(")
TOOLS = 8
OPERATIONS = 20000

def fail(msg):
    raise SystemExit("FAIL " + msg)

def extract(lines, first, last):
    start = [i for i, l in enumerate(lines) if re.match(first, l)]
    if len(start) != 1:
        fail("spool_join.cpp: %d lines match %r" % (len(start), first))
    end = [i for i, l in enumerate(lines)
           if i > start[0] and re.match(last, l)]
    if not end:
        fail("spool_join.cpp: no line matches %r" % (last,))
    return lines[start[0]:end[0]]

def make_operations(rnd):
    ops = []
    for i in range(OPERATIONS):
        kind = rnd.random()
        # (now and then a tool that is not there)
        a, b = rnd.randrange(-1, TOOLS + 1), rnd.randrange(-1, TOOLS + 1)
        if a < 0 or b < 0:
            a, b = max(a, 0), max(b, 0)
        if kind < 0.6:
            ops.append(("a", a, b))
        elif kind < 0.8:
            ops.append(("r", min(a, TOOLS - 1), 0))
        elif kind < 0.97:
            ops.append(("c", min(a, TOOLS - 1), 0))
        else:
            ops.append(("x", 0, 0))
    return ops

def run_port(ops):
    joins = tm.SpoolJoin(TOOLS)
    out = []
    for op, a, b in ops:
        res = -1
        if op == "a":
            res = int(joins.add_join(a, b))
        elif op == "r":
            res = int(joins.reroute_joins_containing(a))
        elif op == "c":
            res = int(joins.remove_join_chain_containing(a))
        else:
            joins.reset()
        line = ["%d" % (res,)]
        for spool in range(TOOLS):
            spool_2 = joins.get_spool_2(spool)
            line.append("%d:%d:%d" % (
                -1 if spool_2 is None else spool_2,
                joins.get_first_spool_1_from_chain(spool),
                joins.get_last_spool_2_from_chain(spool)))
        line.append("%d" % (len(joins.joins),))
        out.append(" ".join(line))
    return out

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("prusa_dir")
    parser.add_argument("--workdir")
    args = parser.parse_args()
    workdir = args.workdir or tempfile.mkdtemp(prefix="indx_join_xcheck.")
    with open(os.path.join(args.prusa_dir, SOURCE)) as f:
        lines = f.read().split("\n")
    with open(os.path.join(workdir, "spool_join_extract.inc"), "w") as f:
        f.write("\n".join(extract(lines, *EXTRACT)) + "\n")
    binary = os.path.join(workdir, "prusa_join_xcheck")
    subprocess.check_call(
        ["g++", "-std=c++20", "-Wall", "-Werror", "-g",
         "-fsanitize=address,undefined", "-I" + workdir,
         os.path.join(TEST_DIR, "prusa_join_xcheck.cpp"), "-o", binary])
    ops = make_operations(random.Random(1))
    text = "".join(["%s %d %d\n" % op for op in ops])
    prusa = subprocess.run([binary], input=text, stdout=subprocess.PIPE,
                           universal_newlines=True, check=True
                           ).stdout.strip().split("\n")
    port = run_port(ops)
    if len(prusa) != len(ops):
        fail("%d results for %d operations" % (len(prusa), len(ops)))
    counts = {}
    for i, (op, theirs, ours) in enumerate(zip(ops, prusa, port)):
        if theirs != ours:
            fail("operation %d (%s %d %d): the firmware has\n  %s\nand the"
                 " port\n  %s" % ((i,) + op + (theirs, ours)))
        key = (op[0], theirs.split()[0])
        counts[key] = counts.get(key, 0) + 1
    # (the operations must not all have gone one way)
    for key in (("a", "1"), ("a", "0"), ("r", "1"), ("r", "0"), ("c", "1"),
                ("c", "0")):
        if counts.get(key, 0) < 100:
            fail("only %d operations of the kind %s" % (counts.get(key, 0),
                                                        key))
    print("ok   spool joins: %d operations as in the Prusa firmware"
          % (len(ops),))

if __name__ == "__main__":
    main()
