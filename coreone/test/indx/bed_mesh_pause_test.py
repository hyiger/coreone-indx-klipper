#!/usr/bin/env python3
# BED_MESH_PAUSE / BED_MESH_RESUME and what happens to the mesh in between
# (klippy/extras/bed_mesh.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import bed_mesh

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class FakeGcode:
    error = CommandError
    def respond_info(self, msg, log=True):
        pass

class FakeGcodeMove:
    def __init__(self):
        self.resets = 0
    def reset_last_position(self):
        self.resets += 1

class FakePrinter:
    def __init__(self):
        self.gcode_move = FakeGcodeMove()
    def lookup_object(self, name, default=None):
        return {'gcode_move': self.gcode_move}.get(name, default)

class FakeSplitter:
    def initialize(self, mesh, fade_offset):
        self.mesh = mesh

class FakeProbeManager:
    def start_probe(self, gcmd):
        pass

class FakeGcmd:
    error = CommandError
    def __init__(self, **params):
        self.params = params
    def get(self, name, default=None):
        return self.params.get(name, default)
    def get_float(self, name, default=None):
        return self.params.get(name, default)
    def get_int(self, name, default=None):
        return self.params.get(name, default)
    def respond_info(self, msg, log=True):
        pass

PARAMS = {'min_x': 10., 'max_x': 240., 'min_y': 10., 'max_y': 200.,
          'x_count': 3, 'y_count': 3, 'mesh_x_pps': 2, 'mesh_y_pps': 2,
          'algo': 'lagrange', 'tension': .2}

def profile(height):
    return {'points': [[height] * 3 for i in range(3)],
            'mesh_params': dict(PARAMS)}

# A [bed_mesh] with the profiles "first" (0.1 mm everywhere) and "second"
# (0.3 mm), fade from 1 to 10 mm, without a printer around it
def make_bed_mesh():
    bm = bed_mesh.BedMesh.__new__(bed_mesh.BedMesh)
    bm.printer = FakePrinter()
    bm.gcode = FakeGcode()
    bm.z_mesh = bm.paused_mesh = None
    bm.fade_start, bm.fade_end = 1., 10.
    bm.fade_dist = bm.fade_end - bm.fade_start
    bm.log_fade_complete = False
    bm.base_fade_target = 0.
    bm.fade_target = bm.tool_offset = 0.
    bm.splitter = FakeSplitter()
    pmgr = bed_mesh.ProfileManager.__new__(bed_mesh.ProfileManager)
    pmgr.printer, pmgr.gcode, pmgr.bedmesh = bm.printer, bm.gcode, bm
    pmgr.profiles = {'first': profile(.1), 'second': profile(.3)}
    bm.pmgr = pmgr
    bmc = bed_mesh.BedMeshCalibrate.__new__(bed_mesh.BedMeshCalibrate)
    bmc.bedmesh = bm
    bmc.probe_mgr = FakeProbeManager()
    bmc.update_config = lambda gcmd: None
    bm.bmc = bmc
    bm.update_status()
    return bm

def loaded(bm):
    return bm.z_mesh.get_profile_name() if bm.z_mesh is not None else None

def test_pause_resume():
    # The mesh comes back as it was, with the offsets of BED_MESH_OFFSET
    bm = make_bed_mesh()
    bm.pmgr.load_profile('first')
    bm.cmd_BED_MESH_OFFSET(FakeGcmd(X=1.5, Y=-.5, ZFADE=.25))
    first = bm.z_mesh
    bm.cmd_BED_MESH_PAUSE(FakeGcmd())
    check(bm.z_mesh is None, "a paused mesh is not active")
    check(bm.get_status()['profile_name'] == "", "status while paused")
    bm.cmd_BED_MESH_PAUSE(FakeGcmd())
    resets = bm.printer.gcode_move.resets
    bm.cmd_BED_MESH_RESUME(FakeGcmd())
    check(bm.z_mesh is first, "the paused mesh is active again")
    check(bm.z_mesh.mesh_offsets == [1.5, -.5], "its X and Y offsets")
    check(bm.tool_offset == .25,
          "ZFADE after a resume: %.3f" % (bm.tool_offset,))
    check(bm.printer.gcode_move.resets > resets,
          "the position is worked out again after a resume")
    check(bm.get_z_factor(5.5) == (10. - 5.75) / 9., "fade with ZFADE")
    # A second resume changes nothing
    bm.cmd_BED_MESH_RESUME(FakeGcmd())
    check(bm.z_mesh is first and bm.tool_offset == .25, "second resume")
    # ... and a mesh that is loaded has no ZFADE
    bm.pmgr.load_profile('second')
    check(bm.tool_offset == 0., "ZFADE of a new mesh")

def test_clear():
    bm = make_bed_mesh()
    bm.pmgr.load_profile('first')
    bm.cmd_BED_MESH_PAUSE(FakeGcmd())
    bm.cmd_BED_MESH_CLEAR(FakeGcmd())
    bm.cmd_BED_MESH_RESUME(FakeGcmd())
    check(bm.z_mesh is None,
          "BED_MESH_CLEAR while paused: %s is active after a resume"
          % (loaded(bm),))

def test_load():
    bm = make_bed_mesh()
    bm.pmgr.load_profile('first')
    bm.cmd_BED_MESH_OFFSET(FakeGcmd(ZFADE=.25))
    bm.cmd_BED_MESH_PAUSE(FakeGcmd())
    bm.pmgr.load_profile('second')
    bm.cmd_BED_MESH_RESUME(FakeGcmd())
    check(loaded(bm) == 'second',
          "a profile loaded while paused: %s is active after a resume"
          % (loaded(bm),))
    check(bm.z_mesh.calc_z(125., 100.) == .3, "the height of that mesh")
    check(bm.tool_offset == 0., "ZFADE of the mesh that was dropped")
    # Clear, load, resume (the case of the report)
    bm = make_bed_mesh()
    bm.pmgr.load_profile('first')
    bm.cmd_BED_MESH_PAUSE(FakeGcmd())
    bm.cmd_BED_MESH_CLEAR(FakeGcmd())
    bm.set_mesh(bed_mesh.ZMesh(dict(PARAMS), 'other'))
    bm.cmd_BED_MESH_RESUME(FakeGcmd())
    check(loaded(bm) == 'other', "clear, set, resume: %s" % (loaded(bm),))

def test_calibrate():
    # A calibration that starts, and one that ends in a new mesh
    bm = make_bed_mesh()
    bm.pmgr.load_profile('first')
    bm.cmd_BED_MESH_PAUSE(FakeGcmd())
    bm.bmc.cmd_BED_MESH_CALIBRATE(FakeGcmd())
    bm.cmd_BED_MESH_RESUME(FakeGcmd())
    check(bm.z_mesh is None,
          "BED_MESH_CALIBRATE while paused: %s is active after a resume"
          % (loaded(bm),))

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == '__main__':
    main()
