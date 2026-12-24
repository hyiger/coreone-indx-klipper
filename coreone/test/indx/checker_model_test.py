#!/usr/bin/env python3
# The checker models of coreone/slicer/make_multicolor_3mf.py: every tool
# that is named has something to print; what it is asked for that it can
# not do; and the files: the model that is read stays as it is, and so
# does an output that is there when anything goes wrong
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, stat, struct, subprocess, sys, tempfile, zipfile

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

def read(path):
    with open(path, "rb") as f:
        return f.read()

# The script as it is run: (exit code, what it says)
def script(workdir, *args):
    res = subprocess.run(
        [sys.executable, os.path.join(SLICER_DIR, "make_multicolor_3mf.py")]
        + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        cwd=workdir)
    return res.returncode, res.stdout.decode()

# The extruders in the settings of the model and of its volumes
def extruders(path):
    with zipfile.ZipFile(path) as archive:
        config = archive.read("Metadata/Slic3r_PE_model.config").decode()
    return sorted(set([line.split('value="')[1].split('"')[0]
                       for line in config.splitlines()
                       if 'key="extruder"' in line]))

# (issue #364)
def test_same_file():
    with tempfile.TemporaryDirectory() as workdir:
        stl = os.path.join(workdir, "box.stl")
        write_stl(stl, *maker.box((0., 0., 0.), (10., 10., 10.)))
        model = read(stl)
        os.symlink(stl, os.path.join(workdir, "symlink.3mf"))
        os.link(stl, os.path.join(workdir, "hardlink.3mf"))
        files = sorted(os.listdir(workdir))
        for out in (stl, "box.stl", os.path.join(".", "box.stl"),
                    "symlink.3mf", "hardlink.3mf"):
            for options in ((), ("--checker", "2,1,1"),
                            ("--block", "9,9,9", "--checker", "2,1,1")):
                code, said = script(workdir, out, "--stl", stl, *options)
                check(code and "--stl file as well" in said
                      and "Traceback" not in said,
                      "%s for the model: %s %s" % (out, code, said))
                check(read(stl) == model, "%s: the model was changed" % (out,))
        # ... and the other way round, the link as the model
        code, said = script(workdir, "box.stl", "--stl", "symlink.3mf")
        check(code and read(stl) == model,
              "the link as the model: %s" % (said,))
        check(sorted(os.listdir(workdir)) == files,
              "files: %s" % (os.listdir(workdir),))
        # A copy of the model is a file of its own, and is written over
        with open(os.path.join(workdir, "copy.3mf"), "wb") as f:
            f.write(model)
        code, said = script(workdir, "copy.3mf", "--stl", "box.stl")
        check(not code and read(stl) == model
              and extruders(os.path.join(workdir, "copy.3mf")) == ["1", "2"],
              "a copy of the model: %s" % (said,))

def test_output():
    with tempfile.TemporaryDirectory() as workdir:
        out = os.path.join(workdir, "out.3mf")
        parts = maker.box_parts((5., 5., 5.), [1, 2])
        umask = os.umask(0o022)
        try:
            maker.write_3mf(out, parts, (125., 102.))
        finally:
            os.umask(umask)
        check(stat.S_IMODE(os.stat(out).st_mode) == 0o644,
              "the mode of a new file: %o" % (os.stat(out).st_mode,))
        # Written over: with the mode it had, and through a link
        os.chmod(out, 0o640)
        link = os.path.join(workdir, "link.3mf")
        os.symlink(out, link)
        maker.write_3mf(link, maker.box_parts((5., 5., 5.), [3]), (0., 0.))
        check(os.path.islink(link) and extruders(out) == ["3"]
              and stat.S_IMODE(os.stat(out).st_mode) == 0o640,
              "written over through a link: %s" % (extruders(out),))
        with zipfile.ZipFile(out) as archive:
            check(archive.testzip() is None and archive.namelist() == [
                "[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model",
                "Metadata/Slic3r_PE_model.config"], "the archive")
        # A write that fails, in the middle or as it is put in its place:
        # the file that is there stays
        old = read(out)
        for owner, name in ((zipfile.ZipFile, "writestr"), (os, "replace")):
            method, calls = getattr(owner, name), []
            def fail(*args, **kwargs):
                calls.append(name)
                if name == "writestr" and len(calls) < 3:
                    return method(*args, **kwargs)
                raise OSError(28, "No space left on device")
            setattr(owner, name, fail)
            try:
                maker.write_3mf(out, parts, (0., 0.))
                check(False, "%s did not fail" % (name,))
            except OSError:
                pass
            finally:
                setattr(owner, name, method)
            check(calls and read(out) == old, "%s failed: the file that was"
                  " there is changed" % (name,))
            check(sorted(os.listdir(workdir)) == ["link.3mf", "out.3mf"],
                  "%s: files left behind: %s" % (name, os.listdir(workdir)))

# (issue #365)
def test_numbers():
    with tempfile.TemporaryDirectory() as workdir:
        out = os.path.join(workdir, "out.3mf")
        block = ("--block", "10,10,2")
        for args, option in (
                (block + ("--tools", "0,1", "--checker", "2,1,1"), "--tools"),
                (block + ("--tools", "1,2.0", "--checker", "2,1,1"),
                 "--tools"),
                (block + ("--tools=-1,2", "--checker", "2,1,1"), "--tools"),
                (block + ("--tools", "1,,2", "--checker", "2,1,1"),
                 "--tools"),
                (("--boxes", "5,5,1", "--tools", "0"), "--tools"),
                (("--boxes", "5,5,1", "--tools", "one"), "--tools"),
                (block + ("--checker", "2.9,1,1"), "--checker"),
                (block + ("--checker", "2,1,0"), "--checker"),
                (block + ("--checker=-2,1,1",), "--checker"),
                (block + ("--checker", "2,nan,1"), "--checker"),
                (block + ("--checker", "inf,1,1"), "--checker"),
                (block + ("--checker", "2,1"), "--checker"),
                (block + ("--checker", "2,1,1,1"), "--checker"),
                (("--block", "10,0,2", "--checker", "2,1,1"), "--block"),
                (("--block", "10,nan,2", "--checker", "2,1,1"), "--block"),
                (("--boxes", "5,5,inf"), "--boxes"),
                (("--boxes=-5,5,1",), "--boxes")):
            for old in (None, b"what was there"):
                if old is not None:
                    with open(out, "wb") as f:
                        f.write(old)
                code, said = script(workdir, "out.3mf", *args)
                error = said.strip().split("\n")[-1]
                check(code == 2 and option in error
                      and "Traceback" not in said,
                      "%s: %s %s" % (args, code, said))
                check((read(out) if os.path.exists(out) else None) == old,
                      "%s: something was written" % (args,))
                if old is not None:
                    os.unlink(out)
        code, said = script(workdir, "out.3mf", *block, "--tools", "2, 3",
                            "--checker", "2,1,1")
        check(not code and "cells 1 along Z: tools 2, 3" in said
              and extruders(out) == ["2", "3"], "tools 2 and 3: %s" % (said,))
        code, said = script(workdir, "out.3mf", "--boxes", "5,5,.5")
        check(not code and extruders(out) == ["1", "2"],
              "the tools that are not given: %s" % (said,))

def main():
    test_volumes()
    test_script()
    test_same_file()
    test_output()
    test_numbers()
    print("PASSED")

if __name__ == "__main__":
    main()
