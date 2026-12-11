#!/usr/bin/env python3
# Check the INDX hotend model against the Prusa firmware sources
#
# Builds prusa_model_xcheck.cpp together with the temperature
# compensation and the thermal model of a Prusa-Firmware-Buddy checkout,
# runs the same (random) histories through it and through
# klippy/extras/indx_hotend_model.py and compares the results. Also
# compares the constants that the firmware keeps outside of that code.
#
#   prusa_model_xcheck.py /path/to/Prusa-Firmware-Buddy [--workdir DIR]
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, os, random, re, subprocess, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))

MODEL_DIR = "src/feature/indx_hotend_temp_model"
PRUSA_INCLUDES = ["src", "src/module/utils/buddy_utils"]
PRUSA_SOURCES = [MODEL_DIR + "/indx_hotend_temp_compensation.cpp",
                 MODEL_DIR + "/indx_hotend_thermal_model.cpp"]
HISTORIES = 40
STEPS = 1500
# The firmware calculates with 32bit floats: allow for some thirty times
# of what that was seen to make
COMPENSATION_TOLERANCE = 0.0003
MODEL_TOLERANCE = 0.00002

def fail(msg):
    raise SystemExit("FAIL " + msg)

def build(prusa_dir, workdir):
    exe = os.path.join(workdir, "prusa_model_xcheck")
    cmd = ["g++", "-std=c++23", "-O1", "-Wall"]
    cmd += ["-I" + os.path.join(prusa_dir, d) for d in PRUSA_INCLUDES]
    cmd += [os.path.join(TEST_DIR, "prusa_model_xcheck.cpp")]
    cmd += [os.path.join(prusa_dir, f) for f in PRUSA_SOURCES]
    subprocess.check_call(cmd + ["-o", exe])
    return exe

# A history of a nozzle: phases of heating, printing, cooling, with the
# odd reset - not physical, but it visits every branch of the code
def make_history(rnd):
    steps = []
    energy = rnd.randrange(1 << 32)
    temp_raw = rnd.uniform(15., 60.)
    heat_capacity = rnd.choice([0., 3.9, 4.3, 5.8, 6.1, 7.5])
    board = rnd.uniform(20., 80.)
    chamber = rnd.uniform(15., 60.)
    power = feedrate = 0.
    fan_pwm = 0
    compensation = 0.
    dt = rnd.choice([0.1, 0.1, 0.16, 0.5])
    while len(steps) < STEPS:
        # A new phase
        power = rnd.choice([0., 0., 5., 15., 40., 70.])
        feedrate = rnd.choice([0., 0., 1., 4., 9., 20., 45.])
        fan_pwm = rnd.choice([0, 0, 30, 128, 255])
        temp_rate = rnd.choice([0., 0., 3., 25., -4., -40.])
        if rnd.random() < 0.05:
            # (far more than the head reports: for the limits)
            temp_rate = rnd.choice([-900., 900.])
        if rnd.random() < 0.15:
            board = rnd.uniform(20., 80.)
            chamber = rnd.uniform(15., 60.)
        if rnd.random() < 0.1:
            steps.append(("reset",))
        if rnd.random() < 0.1:
            dt = rnd.choice([0.1, 0.1, 0.16, 0.5])
        for i in range(rnd.randrange(1, 120)):
            step_dt = dt
            if rnd.random() < 0.1:
                step_dt = rnd.uniform(0.02, 0.45)
            energy = (energy + int(power * step_dt * 1e6)) & 0xffffffff
            temp_raw = max(5., min(400., temp_raw + temp_rate * step_dt))
            if rnd.random() < 0.02:
                temp_raw = rnd.uniform(15., 320.)
            compensation += rnd.uniform(-0.5, 0.5)
            steps.append(("step", step_dt, energy, temp_raw,
                          temp_raw - compensation, temp_rate, board, feedrate,
                          fan_pwm, chamber, heat_capacity))
    return steps

def run_prusa(exe, steps):
    lines = []
    for step in steps:
        if step[0] == "reset":
            lines.append("reset")
            continue
        lines.append("step %.9g %d %.9g %.9g %.9g %.9g %.9g %d %.9g %.9g"
                     % step[1:])
    out = subprocess.check_output(
        [exe], input=("\n".join(lines) + "\n").encode()).decode()
    return [line.split() for line in out.splitlines()]

def check_histories(exe, hotend_model):
    rnd = random.Random(8630)
    count = updates = 0
    max_comp = max_model = 0.
    for history in range(HISTORIES):
        steps = make_history(rnd)
        results = iter(run_prusa(exe, steps))
        compensator = hotend_model.HotendTempCompensator()
        model = hotend_model.HotendThermalModel()
        for num, step in enumerate(steps):
            if step[0] == "reset":
                compensator.reset_state()
                model.reset_state()
                continue
            (dt, energy, temp_raw, temp, temp_rate, board, feedrate, fan_pwm,
             chamber, heat_capacity) = step[1:]
            fan = fan_pwm / 255.
            compensation = compensator.step(
                dt, chamber, feedrate, temp_raw, temp_rate, fan,
                heat_capacity)
            ref_temp = (
                temp_raw * (1. - hotend_model.REFERENCE_WEIGHT)
                + temp * hotend_model.REFERENCE_WEIGHT)
            updated = model.step(dt, energy, ref_temp, board, feedrate, fan,
                                 chamber, heat_capacity)
            want = next(results)
            where = "history %d step %d" % (history, num)
            diff = abs(compensation - float(want[0]))
            if diff > COMPENSATION_TOLERANCE:
                fail("%s: compensation %.4f instead of %s"
                     % (where, compensation, want[0]))
            if int(updated) != int(want[1]):
                fail("%s: model update %d instead of %s"
                     % (where, updated, want[1]))
            # (32bit floats lose more on a large number)
            scale = max(1., abs(float(want[2])))
            model_diff = abs(model.modelled_temp - float(want[2])) / scale
            if model_diff > MODEL_TOLERANCE:
                fail("%s: modelled temperature %.4f instead of %s"
                     % (where, model.modelled_temp, want[2]))
            max_comp = max(max_comp, diff)
            max_model = max(max_model, model_diff)
            count += 1
            updates += int(updated)
    print("ok   %d steps (%d model updates): compensation within %.5fC,"
          " model within %.5f%%" % (count, updates, max_comp,
                                    max_model * 100.))

# Constants that the firmware does not keep in the code that is compiled
# above
def read_source(prusa_dir, name):
    with open(os.path.join(prusa_dir, name)) as f:
        return f.read()

def check_constants(prusa_dir, hotend_model):
    # The heat capacity of each filament
    src = read_source(prusa_dir, MODEL_DIR + "/indx_filament_params.cpp")
    table = dict([(name, float(value)) for name, value in re.findall(
        r"PresetFilamentType::(\w+),\s*FilamentParameters\s*{\s*"
        r"\.linear_heat_capacity_J_C_m\s*=\s*([0-9.]+)f?", src)])
    if len(table) < 10:
        fail("unable to read the filament table of the firmware")
    if table != hotend_model.FILAMENT_HEAT_CAPACITY:
        fail("filament table: %r instead of %r"
             % (hotend_model.FILAMENT_HEAT_CAPACITY, table))
    named = dict([(name, float(value)) for name, value in re.findall(
        r"constexpr FilamentParameters (\w+)\s*{\s*"
        r"\.linear_heat_capacity_J_C_m\s*=\s*([0-9.]+)f?", src)])
    # (the port has no use for the parameters of "no filament")
    if (named.get('fallback_parameters')
        != hotend_model.UNKNOWN_FILAMENT_HEAT_CAPACITY):
        fail("heat capacity of a filament that is not known")
    # How the two models are put to use
    src = read_source(prusa_dir, MODEL_DIR + "/hotend_temp_model.cpp")
    checks = [
        (r"hotend_temp_compensation_weight = ([0-9.]+)f",
         hotend_model.REFERENCE_WEIGHT),
        (r"model_temp_C > ([0-9.]+) && model_temp_C > ref_temp_C",
         hotend_model.RUNAWAY_MIN_TEMP),
        (r"model_temp_C > ref_temp_C \+ ([0-9.]+)\)",
         hotend_model.RUNAWAY_MAX_DIFF),
    ]
    src2 = read_source(
        prusa_dir, "src/feature/filament_tracker/filament_tracker.hpp")
    m = re.search(r"#elif HAS_INDX_HEAD\(\)\s*static constexpr float"
                  r" extruder_to_nozzle_distance = ([0-9.]+)f", src2)
    if m is None or float(m.group(1)) != (
            hotend_model.EXTRUDER_TO_NOZZLE_DISTANCE):
        fail("extruder_to_nozzle_distance")
    for pattern, value in checks:
        m = re.search(pattern, src)
        if m is None:
            fail("unable to find '%s' in the firmware" % (pattern,))
        if float(m.group(1)) != value:
            fail("'%s': %r instead of %s" % (pattern, value, m.group(1)))
    print("ok   constants")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prusa_dir", help="Prusa-Firmware-Buddy checkout")
    parser.add_argument("--workdir", help="directory for the build")
    args = parser.parse_args()
    workdir = args.workdir
    if workdir is None:
        workdir = tempfile.mkdtemp(prefix="indx_model_xcheck_")
    os.makedirs(workdir, exist_ok=True)
    prusa_dir = os.path.abspath(args.prusa_dir)
    exe = build(prusa_dir, workdir)
    from extras import indx_hotend_model
    check_constants(prusa_dir, indx_hotend_model)
    check_histories(exe, indx_hotend_model)
    print("indx_hotend_model.py agrees with the Prusa sources")

if __name__ == "__main__":
    main()
