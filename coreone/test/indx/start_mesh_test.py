#!/usr/bin/env python3
# The mesh that the start g-code of the slicer asks for, for parts all over
# the bed (coreone/slicer/klipper_start.gcode)
#
# The lines that work it out use nothing that Python does not have under
# the same names: they are read from the file and run here.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import configparser, math, os, re, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
COREONE_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", ".."))
START = os.path.join(COREONE_DIR, "slicer", "klipper_start.gcode")
MACHINE = os.path.join(COREONE_DIR, "config", "machine.cfg")
BED = (248., 205.)

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def main():
    with open(START) as f:
        lines = re.findall(r"(?m)^\{local (mesh_\w+) = (.*)\}$", f.read())
    check([name for name, expr in lines] == [
        "mesh_x0", "mesh_y0", "mesh_x1", "mesh_y1", "mesh_nx", "mesh_ny"],
        "the lines of the mesh: %s" % (lines,))
    config = configparser.RawConfigParser(strict=False, inline_comment_prefixes="#")
    config.read(MACHINE)
    low, high = [[float(v) for v in config.get("bed_mesh", option).split(",")]
                 for option in ("mesh_min", "mesh_max")]
    def mesh(x0, y0, x1, y1):
        names = {"first_layer_print_min": (x0, y0),
                 "first_layer_print_max": (x1, y1),
                 "min": min, "max": max, "int": int}
        for name, expr in lines:
            names[name] = eval(expr, {"__builtins__": {}}, names)
        return names
    count = 0
    for w, h in ((1., 1.), (18., 2.), (2., 18.), (30., 30.), (60., 5.),
                 (200., 2.), (2., 200.), BED):
        for fx in range(11):
            for fy in range(11):
                x0, y0 = (BED[0] - w) * fx / 10., (BED[1] - h) * fy / 10.
                m = mesh(x0, y0, x0 + w, y0 + h)
                what = ("a part of %.0f x %.0f at %.1f, %.1f: X %.1f to %.1f,"
                        " Y %.1f to %.1f, %d x %d points" % (
                            w, h, x0, y0, m["mesh_x0"], m["mesh_x1"],
                            m["mesh_y0"], m["mesh_y1"], m["mesh_nx"],
                            m["mesh_ny"]))
                for axis, name, at, size in ((0, "x", x0, w), (1, "y", y0, h)):
                    start, end = m["mesh_%s0" % name], m["mesh_%s1" % name]
                    points = m["mesh_n%s" % name]
                    check(low[axis] <= start and end <= high[axis]
                          and end - start >= 30. - 1e-9
                          and 4 <= points <= 7, what)
                    # (bed_mesh.py refuses less than 1 mm)
                    check((end - start) / (points - 1) >= 8., what)
                    # The part is on it, as far as a mesh may go
                    check(start <= max(low[axis], at) + 1e-9
                          and end >= min(high[axis], at + size) - 1e-9, what)
                count += 1
    print("ok   the mesh of %d parts" % (count,))
    print("PASSED")

if __name__ == "__main__":
    main()
