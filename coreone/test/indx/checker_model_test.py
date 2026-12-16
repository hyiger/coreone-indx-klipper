#!/usr/bin/env python3
# The checker models of coreone/slicer/make_multicolor_3mf.py: every tool
# that is named has something to print
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, struct, subprocess, sys, tempfile, zipfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
SLICER_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", "slicer"))
sys.path.insert(0, SLICER_DIR)
sys.dont_write_bytecode = True
import make_multicolor_3mf as maker

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def near(a, b, tolerance=1e-6):
    return abs(a - b) <= tolerance

# Several solids as one model
def join(*solids):
    vertices, triangles = [], []
    for more_vertices, more_triangles in solids:
        first = len(vertices)
        vertices += more_vertices
        triangles += [tuple([v + first for v in t]) for t in more_triangles]
    return vertices, triangles

def write_stl(path, vertices, triangles):
    with open(path, "wb") as f:
        f.write(bytes(80) + struct.pack("<I", len(triangles)))
        for triangle in triangles:
            f.write(struct.pack("<3f", 0., 0., 0.))
            for v in triangle:
                f.write(struct.pack("<3f", *vertices[v]))
            f.write(bytes(2))

def test_volumes():
    vertices, triangles = maker.box((0., 0., 0.), (20., 10., 6.))
    volumes = maker.cell_volumes(vertices, triangles, (2, 2, 3))
    check(len(volumes) == 12 and all([near(v, 100.) for v in
                                      volumes.values()]),
          "a block in 12 cells: %s" % (volumes,))
    # Inside out
    flipped = [(a, c, b) for a, b, c in triangles]
    volumes = maker.cell_volumes(vertices, flipped, (1, 1, 2))
    check(all([near(v, 600.) for v in volumes.values()]),
          "a block that is inside out: %s" % (volumes,))
    # A pyramid: in the upper half an eighth of it is
    vertices = [(0., 0., 0.), (12., 0., 0.), (12., 12., 0.), (0., 12., 0.),
                (6., 6., 12.)]
    triangles = [(0, 2, 1), (0, 3, 2), (0, 1, 4), (1, 2, 4), (2, 3, 4),
                 (3, 0, 4)]
    volumes = maker.cell_volumes(vertices, triangles, (2, 2, 2))
    total = 12. * 12. * 12. / 3.
    check(all([near(v, total * (7. / 8. if not cell[2] else 1. / 8.) / 4.)
               for cell, v in volumes.items()]),
          "a pyramid: %s" % (volumes,))
    # A table: nothing between its legs
    model = join(maker.box((0., 0., 10.), (30., 30., 12.)),
                 maker.box((0., 0., 0.), (5., 30., 10.)),
                 maker.box((25., 0., 0.), (30., 30., 10.)))
    volumes = maker.cell_volumes(*model, (3, 1, 2))
    check(near(volumes[(1, 0, 0)], 0.) and near(volumes[(0, 0, 0)], 900.)
          and near(volumes[(1, 0, 1)], 600.)
          and near(sum(volumes.values()), 4800.), "a table: %s" % (volumes,))

def run(workdir, model, *options):
    stl, out = [os.path.join(workdir, n) for n in ("model.stl", "out.3mf")]
    write_stl(stl, *model)
    if os.path.exists(out):
        os.remove(out)
    res = subprocess.run(
        [sys.executable, os.path.join(SLICER_DIR, "make_multicolor_3mf.py"),
         out, "--stl", stl] + list(options), stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT)
    return res.returncode, res.stdout.decode(), os.path.exists(out)

def test_script():
    with tempfile.TemporaryDirectory() as workdir:
        # Two solids in opposite corners: both are cells of one tool,
        # however two tools take turns in two by two cells
        corners = join(maker.box((0., 0., 0.), (5., 5., 5.)),
                       maker.box((25., 25., 0.), (30., 30., 5.)))
        code, out, written = run(workdir, corners, "--tools", "1,2",
                                 "--checker", "2,2,1")
        check(code and not written and "2 of the 4 cells have nothing" in out,
              "opposite corners: %s" % (out,))
        # ... but not in two by one
        code, out, written = run(workdir, corners, "--tools", "1,2",
                                 "--checker", "2,1,1")
        check(not code and written and "cells 1 along Z: tools 1, 2" in out,
              "opposite corners, two cells: %s" % (out,))
        # Three tools, with one cell of the chess board's pattern empty:
        # another pattern has something for each
        ell = join(maker.box((0., 0., 0.), (30., 10., 5.)),
                   maker.box((0., 0., 0.), (10., 30., 5.)))
        code, out, written = run(workdir, ell, "--tools", "1,2,3",
                                 "--checker", "2,2,1")
        check(not code and written and "tools 1, 2, 3" in out,
              "an L with three tools: %s" % (out,))
        # A tower on one side: what is named for the upper band is what
        # is there, and a band without anything says so
        tower = join(maker.box((0., 0., 0.), (30., 30., 5.)),
                     maker.box((0., 0., 5.), (5., 5., 10.)),
                     maker.box((0., 0., 14.), (5., 5., 15.)))
        code, out, written = run(workdir, tower, "--tools", "1,2",
                                 "--checker", "2,2,3")
        lines = out.strip().split("\n")
        check(not code and len(lines) == 3 and lines[0].endswith("tools 1, 2")
              and lines[1].endswith(("tools 1", "tools 2"))
              and lines[2].endswith(("tools 1", "tools 2")),
              "a tower: %s" % (out,))
        with zipfile.ZipFile(os.path.join(workdir, "out.3mf")) as archive:
            check("Metadata/Slic3r_PE_model.config" in archive.namelist(),
                  "the file: %s" % (archive.namelist(),))

def main():
    test_volumes()
    test_script()
    print("PASSED")

if __name__ == "__main__":
    main()
