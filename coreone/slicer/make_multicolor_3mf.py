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
#       Every tool gets a cell, or the command says that it can not be
#       done; which tools each band of cells along Z has is printed (a
#       band of NX by NY cells has room for that many at most).
#
# The file is a 3MF project without settings: slice it with a
# configuration (PrusaSlicer --load klipper.ini --export-gcode out.3mf).
# It is for trying tool changes, not for a nice print.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, struct, sys, zipfile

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
    else:
        points = []
        for line in data.decode("ascii", "replace").splitlines():
            parts = line.split()
            if parts[:1] == ["vertex"]:
                points.append(tuple([float(v) for v in parts[1:4]]))
        facets = [tuple(points[i:i + 3]) for i in range(0, len(points), 3)]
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

# Which tool each cell of a grid of counts[0] by counts[1] by counts[2]
# gets: {(i, j, k): index into the tools}.  Two cells that share a face
# never have the same tool, and every tool has a cell where that can be
# done; None where it can not (more tools than cells, or no such
# layout).  The index is (i + a*j + b*k) modulo the number of tools:
# with a = b = 1, the pattern of a chess board, wherever that gets all
# tools in.
def checker_layout(count, counts):
    cells = [(i, j, k) for i in range(counts[0]) for j in range(counts[1])
             for k in range(counts[2])]
    if count == 1:
        return {cell: 0 for cell in cells}
    if count > len(cells):
        return None
    for a in range(1, count):
        for b in range(1, count):
            layout = {(i, j, k): (i + a * j + b * k) % count
                      for i, j, k in cells}
            if len(set(layout.values())) == count:
                return layout
    return None

# The tools of each band of cells along Z, lowest first
def checker_bands(layout, tools, counts):
    return [sorted(set([tools[index] for (i, j, k), index in layout.items()
                        if k == band])) for band in range(counts[2])]

# Cells that take turns between the tools: the first tool has the
# model, and each cell of another tool is a modifier
def checker_parts(vertices, triangles, tools, counts):
    low, high = bounds(vertices)
    layout = checker_layout(len(tools), counts)
    if layout is None:
        raise ValueError(
            "%d tools can not take turns in %d by %d by %d cells so that"
            " each of them has a cell and no two cells that touch have the"
            " same one" % ((len(tools),) + tuple(counts)))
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
    return parts

def write_3mf(path, parts, center):
    all_vertices = [v for part in parts for v in part[3]]
    low, high = bounds([v for part in parts if part[1] == "ModelPart"
                        for v in part[3]])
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
    # On the bed: its middle over the given place, its lowest point at 0
    model.append(MODEL_TAIL % (center[0] - .5 * (low[0] + high[0]),
                               center[1] - .5 * (low[1] + high[1]),
                               -low[2]))
    config.append(' </object>\n</config>\n')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("_rels/.rels", RELS)
        archive.writestr("3D/3dmodel.model", "".join(model))
        archive.writestr("Metadata/Slic3r_PE_model.config", "".join(config))

def float_list(text):
    return [float(v) for v in text.split(",")]

def main():
    parser = argparse.ArgumentParser(
        description="Make a 3MF model that is printed with several tools")
    parser.add_argument("output")
    parser.add_argument("--boxes", type=float_list, metavar="X,Y,Z",
                        help="boxes of this size, one for each tool")
    parser.add_argument("--stl", help="a model to cut into parts")
    parser.add_argument("--split", choices="xyz", default="x",
                        help="the direction that the model is cut along")
    parser.add_argument("--block", type=float_list, metavar="X,Y,Z",
                        help="one block of this size (with --checker)")
    parser.add_argument("--checker", type=float_list, metavar="NX,NY,NZ",
                        help="cells along X, Y and Z that take turns"
                        " between the tools")
    parser.add_argument("--tools", default="1,2",
                        help="the tools (1 is the first), comma separated")
    parser.add_argument("--center", type=float_list, default=[125., 102.],
                        metavar="X,Y", help="where on the bed it goes")
    args = parser.parse_args()
    tools = [int(v) for v in args.tools.split(",")]
    if args.checker is not None:
        counts = [int(v) for v in args.checker]
        if len(counts) != 3 or min(counts) < 1:
            parser.error("--checker NX,NY,NZ")
        if args.block is not None and len(args.block) == 3:
            vertices, triangles = box((0., 0., 0.), args.block)
        elif args.stl is not None:
            vertices, triangles = read_stl(args.stl)
        else:
            parser.error("--checker goes with --block X,Y,Z or --stl FILE")
        if len(set(tools)) != len(tools):
            parser.error("--checker takes every tool once")
        try:
            parts = checker_parts(vertices, triangles, tools, counts)
        except ValueError as e:
            parser.error(str(e))
        bands = checker_bands(checker_layout(len(tools), counts), tools,
                              counts)
        for band, band_tools in enumerate(bands):
            print("cells %d along Z: tools %s"
                  % (band + 1, ", ".join([str(t) for t in band_tools])))
    elif args.boxes is not None and len(args.boxes) == 3:
        parts = box_parts(args.boxes, tools)
    elif args.stl is not None:
        parts = split_parts(args.stl, tools, "xyz".index(args.split))
    else:
        parser.error("--boxes X,Y,Z or --stl FILE")
    write_3mf(args.output, parts, args.center)

if __name__ == "__main__":
    main()
