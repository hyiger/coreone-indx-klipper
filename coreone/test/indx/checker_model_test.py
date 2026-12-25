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

# The same as the lines of a text
def stl_lines(vertices, triangles):
    lines = ["solid box"]
    for triangle in triangles:
        lines += ["facet normal 0 0 1", "outer loop"]
        lines += ["vertex %g %g %g" % tuple(vertices[v]) for v in triangle]
        lines += ["endloop", "endfacet"]
    return lines + ["endsolid box"]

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

# Where the model is on the bed: (X, Y, Z) of its place in the file
def place(path):
    with zipfile.ZipFile(path) as archive:
        model = archive.read("3D/3dmodel.model").decode()
    values = model.split(' transform="')[1].split('"')[0].split()
    return tuple([float(v) for v in values[-3:]])

# (issue #388)
def test_center():
    with tempfile.TemporaryDirectory() as workdir:
        out = os.path.join(workdir, "out.3mf")
        stl = os.path.join(workdir, "box.stl")
        write_stl(stl, *maker.box((0., 0., 0.), (10., 10., 10.)))
        models = (("--boxes", "5,5,1"), ("--stl", stl),
                  ("--stl", os.path.join(workdir, "missing.stl")),
                  ("--block", "10,10,2", "--checker", "2,1,1"))
        for text in ("nan,102", "125,nan", "inf,102", "125,-inf", "-inf,0",
                     "1e999,102", "125", "125,102,3", "125,", ",102", "",
                     "x,y", "125;102", "125 102", "1,2,3,4"):
            for model in models:
                for old in (None, b"what was there"):
                    if old is not None:
                        with open(out, "wb") as f:
                            f.write(old)
                    code, said = script(workdir, "out.3mf", *model,
                                        "--center=" + text)
                    error = said.strip().split("\n")[-1]
                    # (refused as it is read: nothing is said of the model)
                    check(code == 2 and "argument --center" in error
                          and "cells" not in said and "missing" not in said
                          and "Traceback" not in said,
                          "--center %r: %s %s" % (text, code, said))
                    check((read(out) if os.path.exists(out) else None) == old
                          and sorted(os.listdir(workdir)) == [
                              "box.stl"] + ["out.3mf"] * (old is not None),
                          "--center %r: something was written" % (text,))
                if os.path.exists(out):
                    os.unlink(out)
        # A place that is not the middle of the bed: the middle of the model
        for text, want in (("10.5,-20", (10.5, -20.)), ("0,0", (0., 0.)),
                           (" 200 , 1e2", (200., 100.))):
            code, said = script(workdir, "out.3mf", "--stl", stl,
                                "--center=" + text)
            check(not code and place(out) == (want[0] - 5., want[1] - 5., 0.),
                  "--center %r: %s %s" % (text, said, place(out)))
        code, said = script(workdir, "out.3mf", "--stl", stl)
        check(not code and place(out) == (120., 97., 0.),
              "no --center: %s" % (said,))

# A model, or a size, that no file can come of: refused as well, and what
# is there stays
def test_models():
    with tempfile.TemporaryDirectory() as workdir:
        out = os.path.join(workdir, "out.3mf")
        stl = os.path.join(workdir, "model.stl")
        vertices, triangles = maker.box((0., 0., 0.), (10., 10., 10.))
        def with_point(value):
            return [(value, 10., 10.)] + vertices[1:], triangles
        text = "\n".join(stl_lines(vertices, triangles)).replace(
            "vertex 0 0 0", "vertex 0 0 %s", 1)
        cases = [("a point that is %s" % (value,), with_point(value))
                 for value in (float("nan"), float("inf"), -float("inf"))]
        cases += [("nothing", ([], [])), ("one line", ([
            (0., 0., 0.), (1., 0., 0.)], [(0, 1, 1)])),
            ("an empty file", b""), ("no STL", b"PK\x03\x04"),
            ("a text with a nan", (text % ("nan",)).encode()),
            ("a text with a word", (text % ("one",)).encode()),
            ("no file", None)]
        for what, model in cases:
            if model is None:
                os.unlink(stl)
            elif isinstance(model, bytes):
                with open(stl, "wb") as f:
                    f.write(model)
            else:
                write_stl(stl, *model)
            for options in ((), ("--split", "z"), ("--checker", "2,1,1")):
                with open(out, "wb") as f:
                    f.write(b"what was there")
                code, said = script(workdir, "out.3mf", "--stl", stl,
                                    *options)
                check(code == 2 and "Traceback" not in said
                      and read(out) == b"what was there",
                      "%s, %s: %s %s" % (what, options, code, said))
        # A size with a number too few or too many is not left out where
        # another model is there, nor one that is too large to add up
        write_stl(stl, vertices, triangles)
        for args in (("--boxes", "5,5", "--stl", stl),
                     ("--boxes", "5,5,5,5", "--stl", stl),
                     ("--block", "5,5", "--stl", stl, "--checker", "2,1,1"),
                     ("--block", "0,5,5", "--stl", stl),
                     ("--boxes", "1e308,5,5", "--tools", "1,2,3")):
            code, said = script(workdir, "out.3mf", *args)
            check(code == 2 and "Traceback" not in said
                  and read(out) == b"what was there",
                  "%s: %s %s" % (args, code, said))

# A model that is not whole is refused, wherever in the file something is
# missing: with one line less, the vertices of the triangles after it were
# taken for those of others, and a triangle was left out (#407)
def test_whole():
    vertices, triangles = maker.box((0., 0., 0.), (10., 20., 30.))
    lines = stl_lines(vertices, triangles)
    binary = bytes(80) + struct.pack("<I", len(triangles)) + b"".join(
        [struct.pack("<12fH", 0., 0., 1., *sum([vertices[v] for v in t], ()),
                     0) for t in triangles])
    def text(lines, end="\n"):
        return (end.join(lines) + end).encode()
    # (the vertices are numbered as they come)
    want = maker.box_parts((10., 20., 30.), [1])[0][3:]
    def shape(model):
        return [[model[0][v] for v in t] for t in model[1]]
    def with_line(number, line):
        return text(lines[:number] + [line] + lines[number + 1:])
    def float_at(offset, value):
        data = bytearray(binary)
        struct.pack_into("<f", data, offset, value)
        return bytes(data)
    middle = 1 + 7 * 5              # a facet in the middle
    check(lines[middle].startswith("facet"), "the lines of the test")
    good = [("a binary one", binary),
            ("a binary one that says solid", b"solid" + binary[5:]),
            ("a binary one with a normal that is none",
             float_at(84, float("nan"))),
            ("a text", text(lines)),
            ("a text without a last line end", text(lines)[:-1]),
            ("a text of another system", text(lines, "\r\n")),
            ("a text with blank and indented lines",
             text(["", " \t"] + ["  " + line + " " for line in lines],
                  "\n\n")),
            ("a text without a name", with_line(0, "solid")),
            ("a text with a normal that is none",
             with_line(middle, "facet normal -nan -nan -nan")),
            ("a text of two solids", text(
                lines[:middle] + ["endsolid box", "solid", "endsolid",
                                  "solid more"] + lines[middle:]))]
    bad = [("a text without line %d" % (i + 1,),
            text(lines[:i] + lines[i + 1:])) for i in range(len(lines))]
    bad += [("a text with line %d twice" % (i + 1,),
             text(lines[:i + 1] + lines[i:])) for i in range(len(lines))]
    bad += [("a text of %d lines" % (i,), text(lines[:i]))
            for i in range(len(lines))]
    bad += [("the line '%s'" % (line,), with_line(middle + 3, line))
            for line in ("vertex", "vertex 1", "vertex 1 2", "vertex 1 2 3 4",
                         "vertex 1 2 x", "vertex 1 2 nan", "vertex 1 -inf 3",
                         "vertex 1 2 1e999", "1 2 3", "ver")]
    bad += [("a binary one of %d bytes" % (size,), binary[:size])
            for size in (0, 5, 80, 83, 84, 134, len(binary) - 1)]
    bad += [("a binary one with more behind it", binary + b"\0"),
            ("a binary one that says solid, and is cut short",
             b"solid" + binary[5:-50])]
    bad += [("a count of %d" % (count,),
             binary[:80] + struct.pack("<I", count) + binary[84:])
            for count in (0, 11, 13, 0xffffffff)]
    bad += [("a binary one with %s" % (value,), float_at(
        84 + 50 * 5 + 12 + 4 * 7, value))
            for value in (float("nan"), float("inf"), -float("inf"))]
    with tempfile.TemporaryDirectory() as workdir:
        out = os.path.join(workdir, "out.3mf")
        stl = os.path.join(workdir, "model.stl")
        def write(path, data):
            with open(path, "wb") as f:
                f.write(data)
        for what, data in good:
            write(stl, data)
            check(shape(maker.read_stl(stl)) == shape(want),
                  "%s: another model" % (what,))
        for what, data in bad:
            write(stl, data)
            try:
                maker.read_stl(stl)
            except ValueError as e:
                check(stl in str(e), "%s: %s" % (what, e))
                continue
            check(False, "%s was taken" % (what,))
        # ... which the script says, and leaves the output that is there
        for what, data in bad[::9] + bad[-24:]:
            write(stl, data)
            write(out, b"what was there")
            code, said = script(workdir, "out.3mf", "--stl", stl)
            check(code == 2 and "Traceback" not in said and " STL model: "
                  in said and read(out) == b"what was there",
                  "%s: %s %s" % (what, code, said))
        write(stl, text(lines[:middle + 3] + lines[middle + 4:]))
        code, said = script(workdir, "out.3mf", "--stl", stl)
        check("line %d is 'endloop', and 'vertex' belongs there"
              % (middle + 5,) in said, "where it is: %s" % (said,))

def main():
    test_volumes()
    test_whole()
    test_script()
    test_same_file()
    test_output()
    test_numbers()
    test_center()
    test_models()
    print("PASSED")

if __name__ == "__main__":
    main()
