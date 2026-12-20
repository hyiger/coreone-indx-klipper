#!/usr/bin/env python3
# The printer models of the simulated machine (machine_sim.py, MODELS):
# the Core One's numbers are the ones that the simulated machine had
# before it had models, and the Core One L's fit together - its docks,
# bin, sensor and sheet inside its frame, in the order in which they sit
# on the printer - and are Prusa's where Prusa has them.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, subprocess, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# The numbers of the simulated machine before it had models
CORE_ONE = {
    'XY_STEPS': 25., 'XY_CYCLE_STEPS': 32, 'Z_STEPS': 100.,
    'X_MIN': -1., 'X_MAX': 262., 'Y_MIN': -34.5, 'Y_MAX': 208.,
    'NOMINAL_DOCK_X': (2., 37., 72., 107., 154., 189., 224., 259.),
    'NOMINAL_DOCK_Y': -29.,
    'VENT_TOOL': 3, 'VENT_ROOM': (106., 125., -12.5), 'VENT_FRONT': -5.,
    'VENT_OPENS': (119., 115.5, -6.5), 'VENT_CLOSES': (110., 116.5, -11.),
    'BED_SHEET': ((0., 250.), (0., 205.5)),
    'BIN_WALLS': ((253.475, 255.165, 57.2, 158.5),
                  (253.475, 264., 57.2, 58.9)),
    'BIN_PART': (255.165, 260.35 - 1.95, 63.5 + 87., 63.5 + 93.5),
    'SENSOR_POSITION': (257.5, 8.6),
    'SENSOR_BLOCK': ((251., 263.), (-2., 20.)),
    'CLEANER_ORIGIN': (260.35, 63.5),
    'BIN_WALL_X': 260.35 - 6.03,
    'BIN_WALL_Y': (63.5 - 8., 63.5 + 95.),
    'BIN_PURGE_Y': (63.5 + 70., 63.5 + 96.),
    'BRUSH_X': (260.35 - 9.5, 260.35 + 1.),
    'BRUSH_Y': 63.5 + 108.,
}
# Prusa's for the Core One L (Configuration_COREONEL.h,
# indx_dock_position_defaults.hpp, clo_config.hpp; prusa_machine_xcheck.py
# reads them from the sources)
CORE_ONE_L = {
    'X_MIN': -1., 'X_MAX': 312., 'Y_MIN': -36.,
    'NOMINAL_DOCK_X': (25., 60., 95., 130., 180., 215., 250., 285.),
    'NOMINAL_DOCK_Y': -32.,
    'BED_SHEET': ((0., 301.), (0., 275.)),
    'CLEANER_ORIGIN': (310.325, 86.559),
}
NAMES = sorted(set(CORE_ONE) | {'MODEL', 'VENT'})

# The numbers of the simulated machine, as a process with this model in
# its environment has them
def numbers(model):
    env = dict(os.environ)
    if model is None:
        env.pop('INDX_SIM_MODEL', None)
    else:
        env['INDX_SIM_MODEL'] = model
    script = ("import machine_sim; print(repr({n: getattr(machine_sim, n)"
              " for n in %r}))" % (NAMES,))
    res = subprocess.run([sys.executable, "-c", script], cwd=TEST_DIR,
                         env=env, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, universal_newlines=True)
    if res.returncode:
        return None, res.stderr
    return eval(res.stdout), None

def same(a, b):
    if isinstance(a, (tuple, list)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return abs(a - b) < 1e-9

def test_core_one():
    for model in (None, 'coreone'):
        values, err = numbers(model)
        check(values is not None, "machine_sim with %s: %s" % (model, err))
        check(values['MODEL'] == 'coreone', "the model: %s" % (values['MODEL'],))
        for name, want in CORE_ONE.items():
            # (exactly: the simulated Core One is the one it was)
            check(values[name] == want, "%s with INDX_SIM_MODEL %s: %r, was %r"
                  % (name, model, values[name], want))
    print("ok   the Core One is the machine it was")

def test_core_one_l():
    values, err = numbers('coreone_l')
    check(values is not None, "machine_sim of the L: %s" % (err,))
    for name, want in CORE_ONE_L.items():
        check(same(values[name], want), "the L's %s: %r, Prusa's %r"
              % (name, values[name], want))
    v = values
    # Half the full steps per mm of the Core One, the same cycle in steps:
    # a cycle twice as long
    check(v['XY_STEPS'] == CORE_ONE['XY_STEPS'] / 2.
          and v['XY_CYCLE_STEPS'] == CORE_ONE['XY_CYCLE_STEPS']
          and v['Z_STEPS'] == CORE_ONE['Z_STEPS'] * 2., "the motors")
    check(v['VENT'] is None and v['VENT_ROOM'] is None, "no vent")
    # Everything inside the frame, and where it sits on the printer
    docks = v['NOMINAL_DOCK_X']
    check(v['X_MIN'] < docks[0] and docks[-1] < v['X_MAX']
          and list(docks) == sorted(docks), "the docks along the front")
    check(v['Y_MIN'] < v['NOMINAL_DOCK_Y'] < 0., "the docks in front")
    (bx0, bx1), (by0, by1) = v['BED_SHEET']
    check(v['X_MIN'] <= bx0 and v['Y_MIN'] < by0 and by1 <= v['Y_MAX'],
          "the sheet in the frame")
    for x0, x1, y0, y1 in v['BIN_WALLS'] + (v['BIN_PART'],):
        check(bx1 < x0 < x1 <= v['X_MAX'] + 2. and by0 < y0 < y1 < v['Y_MAX'],
              "the bin to the right of the sheet: %s" % ((x0, x1, y0, y1),))
    check(bx1 < v['BIN_WALL_X'] < v['CLEANER_ORIGIN'][0] < v['X_MAX'],
          "the wall between the sheet and the cleaner's lane")
    (sx0, sx1), (sy0, sy1) = v['SENSOR_BLOCK']
    sx, sy = v['SENSOR_POSITION']
    # (Prusa's L has its sensor 6 mm from the sheet, the Core One 7: the
    # Core One's block, moved with the sensor, begins at the sheet's edge)
    check(bx1 <= sx0 < sx < sx1 and sy0 < sy < sy1 and sx < v['X_MAX'],
          "the sensor to the right of the sheet, inside the frame")
    check(sy1 < v['BIN_WALL_Y'][0], "the sensor in front of the bin")
    # The parts that were moved are the Core One's, where they are on it
    for name in ('BIN_WALL_X', 'BRUSH_Y'):
        dx = v['CLEANER_ORIGIN'][0] - CORE_ONE['CLEANER_ORIGIN'][0]
        dy = v['CLEANER_ORIGIN'][1] - CORE_ONE['CLEANER_ORIGIN'][1]
        d = dx if name.endswith('_X') else dy
        check(same(v[name], CORE_ONE[name] + d), "%s moved with the origin"
              % (name,))
    print("ok   the Core One L fits together")

def test_unknown():
    values, err = numbers('mk4')
    check(values is None and "no model 'mk4'" in err, "an unknown model")
    print("ok   an unknown model")

if __name__ == "__main__":
    test_core_one()
    test_core_one_l()
    test_unknown()
    print("PASSED")
