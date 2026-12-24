#!/usr/bin/env python3
# Make a model for PrusaSlicer that is printed with several tools
#
#   make_multicolor_3mf.py out.3mf --boxes 20,20,0.6 --tools 1,2
#       boxes of that size side by side, one for each tool
#   make_multicolor_3mf.py out.3mf --stl 3DBenchy.stl --tools 1,2,3,4 \
#       --split x
#       a model cut into as many parts as there are tools, along X, Y or
#       Z (the first tool has the model, and the others a share of it
#       each: a "modifier" that says which tool prints what is inside)
#   make_multicolor_3mf.py out.3mf --block 40,40,4.8 --tools 1,2 \
#       --checker 2,2,2
#       a block (or with --stl a model) whose cells along X, Y and Z
#       take turns between the tools, like a chess board in three
#       directions: two cells that touch never have the same tool, and
#       a nozzle that is not where its offset says shows as a step where
#       they meet - along X and Y on the walls, along Z on the top.
#       Every tool gets a cell with some of the model in it, or the
#       command says that it can not be done; which tools each band of
#       cells along Z has is printed (a band of NX by NY cells has room
#       for that many at most).
#
# The tools and the numbers of cells are whole numbers from 1 up, sizes
# are numbers over 0, and --center X,Y is a place on the bed.  The output is
# a file of its own, and one that is there stays as it was when anything
# goes wrong.
#
# The file is a 3MF project without settings: slice it with a
# configuration (PrusaSlicer --load klipper.ini --export-gcode out.3mf).
# It is for trying tool changes, not for a nice print.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, math, os, struct, sys, tempfile, zipfile

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>
"""
RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""
MODEL_HEAD = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:slic3rpe="http://schemas.slic3r.org/3mf/2017/06">
 <metadata name="slic3rpe:Version3mf">1</metadata>
 <metadata name="Application">make_multicolor_3mf.py</metadata>
 <resources>
  <object id="1" type="model">
   <mesh>
"""
MODEL_TAIL = """   </mesh>
  </object>
 </resources>
 <build>
  <item objectid="1" transform="1 0 0 0 1 0 0 0 1 %.4f %.4f %.4f" printable="1"/>
 </build>
</model>
"""

# A box as triangles: (vertices, triangles)
def box(low, high):
    (x0, y0, z0), (x1, y1, z1) = low, high
    vertices = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    triangles = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
                 (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
                 (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return vertices, triangles

# The lines of a triangle in an STL file that is text.  (The numbers behind
# "facet normal" are not looked at: what they say is in the vertices.)
FACET = (["facet", "normal"], ["outer", "loop"], ["vertex"], ["vertex"],
         ["vertex"], ["endloop"], ["endfacet"])

# The triangles of an STL file that is text: whole ones only, from "solid" to
# "endsolid" (there may be several of those).  A line that is missing or cut
# short is an error where it is: without it, the vertices of the triangles
# after it would be taken for those of others.
def read_text_stl(text):
    facets, points = [], []
    step, inside = 0, False
    for number, line in enumerate(text.splitlines(), 1):
        words = line.split()
        if not words:
            continue
        if not step and words[0] == ("endsolid" if inside else "solid"):
            inside = not inside
            continue
        want = FACET[step] if inside else ["solid"]
        if words[:len(want)] != want:
            raise ValueError("line %d is %r, and '%s' belongs there"
                             % (number, line.strip()[:40], " ".join(want)))
        if want == ["vertex"]:
            try:
                point = tuple([float(v) for v in words[1:]])
            except ValueError:
                point = ()
            if len(point) != 3:
                raise ValueError("line %d is %r, and a vertex has three"
                                 " numbers" % (number, line.strip()[:40]))
            points.append(point)
        step = (step + 1) % len(FACET)
        if not step:
            facets.append(tuple(points))
            points = []
    if inside:
        raise ValueError("it ends before its 'endsolid'")
    return facets

# The triangles of an STL file (binary or text), with shared vertices
def read_stl(path):
    with open(path, "rb") as f:
        data = f.read()
    facets = []
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else 0
    if len(data) == 84 + 50 * count:
        for i in range(count):
            values = struct.unpack_from("<12f", data, 84 + 50 * i)
            facets.append((values[3:6], values[6:9], values[9:12]))
    elif data.split(None, 1)[:1] == [b"solid"]:
        try:
            facets = read_text_stl(data.decode("ascii", "replace"))
        except ValueError as e:
            raise ValueError("%s is no whole STL model: %s" % (path, e))
    else:
        raise ValueError(
            "%s is no STL model: it does not start with 'solid', and has %d"
            " bytes where a binary one with its count of triangles (%d) has %d"
            % (path, len(data), count, 84 + 50 * count))
    for number, facet in enumerate(facets, 1):
        if not all([math.isfinite(v) for point in facet for v in point]):
            raise ValueError("%s is no STL model: triangle %d has a place that"
                             " is no finite number" % (path, number))
    index, vertices, triangles = {}, [], []
    for facet in facets:
        triangle = []
        for point in facet:
            key = tuple([round(v, 5) for v in point])
            if key not in index:
                index[key] = len(vertices)
                vertices.append(key)
            triangle.append(index[key])
        if len(set(triangle)) == 3:
            triangles.append(tuple(triangle))
    if not triangles:
        raise ValueError("%s is no STL model: it has no triangles" % (path,))
    return vertices, triangles

def bounds(vertices):
    return ([min([v[axis] for v in vertices]) for axis in range(3)],
            [max([v[axis] for v in vertices]) for axis in range(3)])

# The parts of the model: (name, kind, tool, vertices, triangles)
def box_parts(size, tools):
    parts = []
    for i, tool in enumerate(tools):
        vertices, triangles = box((i * size[0], 0., 0.),
                                  ((i + 1) * size[0], size[1], size[2]))
        parts.append(("box %d" % (i + 1,), "ModelPart", tool, vertices,
                      triangles))
    return parts
def split_parts(path, tools, axis):
    vertices, triangles = read_stl(path)
    low, high = bounds(vertices)
    parts = [("model", "ModelPart", tools[0], vertices, triangles)]
    step = (high[axis] - low[axis]) / len(tools)
    for i, tool in enumerate(tools[1:], 1):
        part_low = [v - 1. for v in low]
        part_high = [v + 1. for v in high]
        part_low[axis] = low[axis] + i * step
        if i < len(tools) - 1:
            part_high[axis] = low[axis] + (i + 1) * step
        box_vertices, box_triangles = box(part_low, part_high)
        parts.append(("part %d" % (i + 1,), "ParameterModifier", tool,
                      box_vertices, box_triangles))
    return parts

# A cell with less of the model than this in it (mm^3: a line of a few
# millimeters in one layer) is as good as empty
MIN_CELL_VOLUME = 0.5

# The part of a polygon on one side of a plane across an axis
def clip(points, axis, value, above):
    res = []
    for p, q in zip(points, points[1:] + points[:1]):
        dp, dq = p[axis] - value, q[axis] - value
        if not above:
            dp, dq = -dp, -dq
        if dp >= 0.:
            res.append(p)
        if dp * dq < 0.:
            share = dp / (dp - dq)
            res.append(tuple([a + share * (b - a) for a, b in zip(p, q)]))
    return res

# How much of a closed model is in each cell of the grid (mm^3).  The
# volume between z0 and z1 in a column of cells is the sum, over the
# surface in that column, of its area seen from above (that of what faces
# down taken off) times its height over z0, that of z1 at most: what
# stands upright, as the sides of the column do, has no such area.
def cell_volumes(vertices, triangles, counts):
    low, high = bounds(vertices)
    edges = [[low[axis] + i * (high[axis] - low[axis]) / counts[axis]
              for i in range(counts[axis] + 1)] for axis in range(3)]
    volumes = {(i, j, k): 0. for i in range(counts[0])
               for j in range(counts[1]) for k in range(counts[2])}
    def pieces(polygon, axis):
        for i in range(counts[axis]):
            start, end = edges[axis][i:i + 2]
            if (max([p[axis] for p in polygon]) <= start
                or min([p[axis] for p in polygon]) >= end):
                continue
            part = clip(clip(polygon, axis, start, True), axis, end, False)
            if len(part) >= 3:
                yield i, part
    for triangle in triangles:
        corners = [vertices[v] for v in triangle]
        (ax, ay), (bx, by), (cx, cy) = [p[:2] for p in corners]
        if abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) < 1e-12:
            continue
        for i, column in pieces(corners, 0):
            for j, part in pieces(column, 1):
                for k in range(counts[2]):
                    z0, z1 = edges[2][k:k + 2]
                    # (below z0 it counts for nothing, above z1 in full;
                    # a face right at z1 is in the first of the two)
                    halves = [(clip(clip(part, 2, z0, True), 2, z1, False),
                               False)]
                    if max([p[2] for p in part]) > z1:
                        halves.append((clip(part, 2, z1, True), True))
                    for piece, full in halves:
                        for p, q in zip(piece[1:], piece[2:]):
                            o = piece[0]
                            area = .5 * ((p[0] - o[0]) * (q[1] - o[1])
                                         - (q[0] - o[0]) * (p[1] - o[1]))
                            height = z1 - z0
                            if not full:
                                height = (o[2] + p[2] + q[2]) / 3. - z0
                            volumes[(i, j, k)] += area * height
    # (a model that is inside out)
    if sum(volumes.values()) < 0.:
        volumes = {cell: -volume for cell, volume in volumes.items()}
    return volumes

# Which tool each cell of a grid of counts[0] by counts[1] by counts[2]
# gets: {(i, j, k): index into the tools}.  Two cells that share a face
# never have the same tool, and every tool has one of the cells that are
# "used" (all of them, if it is not given) where that can be done; None
# where it can not (more tools than cells, or no such layout).  The index
# is (i + a*j + b*k) modulo the number of tools: with a = b = 1, the
# pattern of a chess board, wherever that gets all tools in.
def checker_layout(count, counts, used=None):
    cells = [(i, j, k) for i in range(counts[0]) for j in range(counts[1])
             for k in range(counts[2])]
    if used is None:
        used = cells
    if count == 1:
        return {cell: 0 for cell in cells}
    if count > len(used):
        return None
    for a in range(1, count):
        for b in range(1, count):
            layout = {(i, j, k): (i + a * j + b * k) % count
                      for i, j, k in cells}
            if len(set([layout[cell] for cell in used])) == count:
                return layout
    return None

# The tools of each band of cells along Z, lowest first: those that have
# one of the cells that are used
def checker_bands(layout, tools, counts, used):
    return [sorted(set([tools[layout[cell]] for cell in used
                        if cell[2] == band])) for band in range(counts[2])]

# Cells that take turns between the tools: the first tool has the
# model, and each cell of another tool is a modifier.  Returns the parts
# and the tools of each band of cells.
def checker_parts(vertices, triangles, tools, counts):
    low, high = bounds(vertices)
    volumes = cell_volumes(vertices, triangles, counts)
    used = [cell for cell, volume in sorted(volumes.items())
            if volume >= MIN_CELL_VOLUME]
    layout = checker_layout(len(tools), counts, used)
    if layout is None:
        empty = ""
        if len(used) < len(volumes):
            empty = (" (%d of the %d cells have nothing of the model in"
                     " them)" % (len(volumes) - len(used), len(volumes)))
        raise ValueError(
            "%d tools can not take turns in %d by %d by %d cells so that"
            " each of them has a cell to print and no two cells that touch"
            " have the same one%s"
            % ((len(tools),) + tuple(counts) + (empty,)))
    parts = [("model", "ModelPart", tools[0], vertices, triangles)]
    steps = [(high[axis] - low[axis]) / counts[axis] for axis in range(3)]
    for i in range(counts[0]):
        for j in range(counts[1]):
            for k in range(counts[2]):
                tool = tools[layout[(i, j, k)]]
                if tool == tools[0]:
                    continue
                cell = (i, j, k)
                # (a cell at the outside reaches past the model)
                cell_low = [low[axis] + cell[axis] * steps[axis]
                            - (0. if cell[axis] else 1.) for axis in range(3)]
                cell_high = [
                    low[axis] + (cell[axis] + 1) * steps[axis]
                    + (0. if cell[axis] < counts[axis] - 1 else 1.)
                    for axis in range(3)]
                box_vertices, box_triangles = box(cell_low, cell_high)
                parts.append(("cell %d %d %d" % (i + 1, j + 1, k + 1),
                              "ParameterModifier", tool, box_vertices,
                              box_triangles))
    return parts, checker_bands(layout, tools, counts, used)

def write_3mf(path, parts, center):
    all_vertices = [v for part in parts for v in part[3]]
    low, high = bounds([v for part in parts if part[1] == "ModelPart"
                        for v in part[3]])
    # On the bed: its middle over the given place, its lowest point at 0
    place = (center[0] - .5 * (low[0] + high[0]),
             center[1] - .5 * (low[1] + high[1]), -low[2])
    if not all([math.isfinite(v) for point in all_vertices + [place]
                for v in point]):
        raise ValueError("the model has a place that is no finite number")
    model = [MODEL_HEAD, "    <vertices>\n"]
    for vertex in all_vertices:
        model.append('     <vertex x="%.5f" y="%.5f" z="%.5f"/>\n' % vertex)
    model.append("    </vertices>\n    <triangles>\n")
    config = ['<?xml version="1.0" encoding="UTF-8"?>\n<config>\n'
              ' <object id="1" instances_count="1">\n'
              '  <metadata type="object" key="name" value="%s"/>\n'
              '  <metadata type="object" key="extruder" value="%d"/>\n'
              % (parts[0][0], parts[0][2])]
    first_vertex = first_triangle = 0
    for name, kind, tool, vertices, triangles in parts:
        for triangle in triangles:
            model.append('     <triangle v1="%d" v2="%d" v3="%d"/>\n'
                         % tuple([v + first_vertex for v in triangle]))
        config.append(
            '  <volume firstid="%d" lastid="%d">\n'
            '   <metadata type="volume" key="name" value="%s"/>\n'
            '   <metadata type="volume" key="volume_type" value="%s"/>\n'
            '   <metadata type="volume" key="matrix"'
            ' value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n'
            '   <metadata type="volume" key="extruder" value="%d"/>\n'
            '  </volume>\n'
            % (first_triangle, first_triangle + len(triangles) - 1, name,
               kind, tool))
        first_vertex += len(vertices)
        first_triangle += len(triangles)
    model.append("    </triangles>\n")
    model.append(MODEL_TAIL % place)
    config.append(' </object>\n</config>\n')
    # (whole or not at all, as make_profile.py writes: a new file next to
    # it, put in its place once it is written)
    path = os.path.realpath(path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path),
                               prefix=".%s." % (os.path.basename(path),))
    try:
        with os.fdopen(fd, "wb") as f, zipfile.ZipFile(
                f, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", CONTENT_TYPES)
            archive.writestr("_rels/.rels", RELS)
            archive.writestr("3D/3dmodel.model", "".join(model))
            archive.writestr("Metadata/Slic3r_PE_model.config",
                             "".join(config))
        if os.path.exists(path):
            os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        else:
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise

# A place, a size, tools or cells: (argparse puts the option before the
# message)
def finite_list(text, count):
    try:
        values = [float(v) for v in text.split(",")]
    except ValueError:
        values = []
    if len(values) != count or not all([math.isfinite(v) for v in values]):
        raise argparse.ArgumentTypeError(
            "%r is not %d finite numbers with commas between them"
            % (text, count))
    return values

def place_on_bed(text):
    return finite_list(text, 2)

def size_list(text):
    values = finite_list(text, 3)
    if min(values) <= 0.:
        raise argparse.ArgumentTypeError("%r: sizes are over 0" % (text,))
    return values

def whole_list(text):
    for v in text.split(","):
        if not v.strip().isdecimal() or int(v) < 1:
            raise argparse.ArgumentTypeError(
                "%r is not a whole number from 1 up" % (v,))
    return [int(v) for v in text.split(",")]

def main():
    parser = argparse.ArgumentParser(
        description="Make a 3MF model that is printed with several tools")
    parser.add_argument("output")
    parser.add_argument("--boxes", type=size_list, metavar="X,Y,Z",
                        help="boxes of this size, one for each tool")
    parser.add_argument("--stl", help="a model to cut into parts")
    parser.add_argument("--split", choices="xyz", default="x",
                        help="the direction that the model is cut along")
    parser.add_argument("--block", type=size_list, metavar="X,Y,Z",
                        help="one block of this size (with --checker)")
    parser.add_argument("--checker", type=whole_list, metavar="NX,NY,NZ",
                        help="cells along X, Y and Z that take turns"
                        " between the tools")
    parser.add_argument("--tools", type=whole_list, default="1,2",
                        help="the tools (1 is the first), comma separated")
    parser.add_argument("--center", type=place_on_bed, default=[125., 102.],
                        metavar="X,Y", help="where on the bed it goes")
    args = parser.parse_args()
    try:
        make(parser, args)
    except (OSError, ValueError) as e:
        parser.error(str(e))

# Make the model that the arguments say, and write it
def make(parser, args):
    tools = args.tools
    if (args.stl is not None and os.path.exists(args.stl)
        and os.path.exists(args.output)
        and os.path.samefile(args.stl, args.output)):
        parser.error("%s is the --stl file as well: the output needs a file"
                     " of its own" % (args.output,))
    if args.checker is not None:
        counts = args.checker
        if len(counts) != 3:
            parser.error("--checker NX,NY,NZ")
        if args.block is not None:
            vertices, triangles = box((0., 0., 0.), args.block)
        elif args.stl is not None:
            vertices, triangles = read_stl(args.stl)
        else:
            parser.error("--checker goes with --block X,Y,Z or --stl FILE")
        if len(set(tools)) != len(tools):
            parser.error("--checker takes every tool once")
        parts, bands = checker_parts(vertices, triangles, tools, counts)
        for band, band_tools in enumerate(bands):
            print("cells %d along Z: tools %s"
                  % (band + 1, ", ".join([str(t) for t in band_tools])
                     or "none (nothing of the model is there)"))
    elif args.boxes is not None:
        parts = box_parts(args.boxes, tools)
    elif args.stl is not None:
        parts = split_parts(args.stl, tools, "xyz".index(args.split))
    else:
        parser.error("--boxes X,Y,Z or --stl FILE")
    write_3mf(args.output, parts, args.center)

if __name__ == "__main__":
    main()
