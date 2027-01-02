#!/usr/bin/env python3
# The configuration of a printer in coreone/config: printer.cfg as an
# owner copies it, with what it includes.
#
#   printer_config_test.py                 the files by themselves
#   printer_config_test.py --dict <file>   klippy (batch mode) takes them
#       too, with the data dictionary of the xBuddy's firmware
#       (out/klipper.dict): every pin, every option, every section
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, os, re, shutil, subprocess, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
CONFIG_DIR = os.path.join(REPO_DIR, "coreone", "config")
OPTIONAL = ["tool_offset_sensor.cfg", "filtration.cfg", "gpio_board.cfg"]
# The machine: what the printers share, and the file of each model (the
# one that printer.cfg includes)
MACHINE = ["machine-common.cfg", "machine.cfg"]
# What a calibration saves.  SAVE_CONFIG refuses to save an option that is
# in an included file, and with it everything else.
SAVED = {
    'indx_toolchanger': r'dock\d_position|tool\d_offset',
    'corexy_home_refine': r'calibrated_origin',
    'indx_filament_sensors': r'polarity',
    'indx_tool_offset': r'calibrated_sensor_position',
    'indx_nozzle_cleaner': r'origin_offset',
    'heater_bed': r'control|pid_k[pid]',
    'input_shaper': r'shaper_(type|freq)_[xyz]',
    'load_cell_probe': r'counts_per_gram|reference_tare_counts|z_offset',
}
# ... as it looks at the end of printer.cfg
CALIBRATED = """
[indx_toolchanger]
dock0_position = 2.500, -29.000
dock1_position = 37.500, -29.000
dock2_position = 72.500, -29.000
dock3_position = 107.500, -29.000
tool0_offset = 0.010, -0.050, 0.000
tool1_offset = -0.060, 0.030, 0.020

[corexy_home_refine]
calibrated_origin = 32.5000, -1.5000

[indx_filament_sensors]
polarity = inverted, inverted, inverted, inverted, inverted, inverted, inverted, inverted

[heater_bed]
control = pid
pid_kp = 55.000
pid_ki = 0.900
pid_kd = 860.000

[input_shaper]
shaper_type_x = mzv
shaper_freq_x = 61.0
shaper_type_y = mzv
shaper_freq_y = 45.0

[indx_tool_offset]
calibrated_sensor_position = 256.700, 9.700

[indx_nozzle_cleaner]
origin_offset = 0.500, 0.500

[load_cell_probe]
z_offset = -0.030
"""
AUTOSAVE_HEADER = """
#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
"""

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def read(name):
    with open(os.path.join(CONFIG_DIR, name)) as f:
        return f.read()

# section -> options, of what is not a comment
def options(data):
    res, section = {}, None
    for line in data.split('\n'):
        m = re.match(r'\[([^\]]+)\]', line)
        if m is not None:
            section = m.group(1)
            res.setdefault(section, [])
            continue
        m = re.match(r'(\w+)\s*[:=]', line)
        if m is not None:
            res[section].append(m.group(1).lower())
    return res

def check_files():
    names = sorted(n for n in os.listdir(CONFIG_DIR) if n.endswith('.cfg'))
    check(names == sorted(OPTIONAL + MACHINE + ['printer.cfg']),
          "the files of coreone/config are %s" % (names,))
    for name in names:
        if name == 'printer.cfg':
            continue
        for section, opts in options(read(name)).items():
            for opt in opts:
                check(re.fullmatch(SAVED.get(section, '-'), opt) is None,
                      "%s of [%s] is in %s: SAVE_CONFIG could not save it"
                      % (opt, section, name))
    # A full garbage collection of all that this configuration makes takes
    # nearly as long as a homing move has steps for
    tune = options(read('machine-common.cfg')).get('gc_tune')
    check(tune is not None and 'enabled' not in tune,
          "machine-common.cfg keeps the garbage collection short ([gc_tune])")
    # Tool mapping and spool joins are there, and a runout knows of them
    common = options(read('machine-common.cfg'))
    check('no_join_gcode' in common.get('indx_tool_mapping', {})
          and 'runout_gcode' in common.get('indx_filament_sensors', {}),
          "machine-common.cfg has the tool mapping and the runout")
    data = read('printer.cfg')
    for name in OPTIONAL:
        check("#[include ../../klipper/coreone/config/%s]\n" % (name,)
              in data, "%s is not offered in printer.cfg" % (name,))
    for path in re.findall(r'\[include ../../klipper/([^\]]+)\]', data):
        check(os.path.exists(os.path.join(REPO_DIR, path)),
              "printer.cfg includes %s" % (path,))
    # A tool forgets its filament when that leaves the sensor of the tool
    tools = re.findall(r'(?m)^sensor_tool(\d): (.*)$', data)
    check(tools == [(str(i), "filament_switch_sensor tool%d" % (i,))
                    for i in range(8)], "the sensors of [filaments]: %s"
          % (tools,))
    # Nothing of the printer that it was made on
    for name in names:
        check(re.search(r'stm32f427xx_[0-9A-F]{6}|/home/', read(name)) is None,
              "%s has something of a single printer" % (name,))
    print("ok   the files")

# Klippy in batch mode, in a home directory as MainsailOS has it
def run_klippy(workdir, what, printer_cfg, dictionary, commands):
    home = os.path.join(workdir, what.replace(' ', '_'))
    config = os.path.join(home, "printer_data", "config")
    os.makedirs(config)
    os.makedirs(os.path.join(home, "printer_data", "gcodes"))
    os.symlink(REPO_DIR, os.path.join(home, "klipper"))
    shutil.copy(os.path.join(TEST_DIR, "mainsail.cfg"), config)
    sensor = os.path.join(home, "printer_data", "indx")
    os.mkdir(sensor)
    with open(os.path.join(sensor, "fw-tool_offset_sensor.bin"), "wb") as f:
        f.write(bytes(1024))
    paths = [os.path.join(home, n) for n in ("test.gcode", "klippy.log")]
    with open(os.path.join(config, "printer.cfg"), "w") as f:
        f.write(printer_cfg)
    with open(paths[0], "w") as f:
        f.write("\n".join(commands) + "\n")
    res = subprocess.run(
        [sys.executable, os.path.join(REPO_DIR, "klippy", "klippy.py"),
         os.path.join(config, "printer.cfg"), "-i", paths[0],
         "-o", os.path.join(home, "serial"), "-d", dictionary,
         "-l", paths[1]], env=dict(os.environ, HOME=home),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    with open(paths[1], errors='replace') as f:
        log = f.read()
    bad = re.findall(r'(?m)^(?:!! .*|.*Unknown command.*|Traceback.*'
                     r'|Config error.*|.*[Ee]rror: .*)', log)
    if res.returncode or bad:
        print(res.stdout.decode(errors='replace')[-2000:])
        print(log[-3000:])
        check(False, "%s: klippy ended with %d, %s"
              % (what, res.returncode, bad[:5]))
    print("ok   %s" % (what,))

def check_klippy(dictionary):
    template = read('printer.cfg')
    every = re.sub(r'(?m)^#(?=\[|usb_power|sheets:)', '', template)
    for name in OPTIONAL:
        check("\n[include ../../klipper/coreone/config/%s]" % (name,)
              in every, "%s is still off" % (name,))
    # (as SAVE_CONFIG does it: what it saves is turned into a comment)
    saved = []
    calibrated = options(CALIBRATED)
    section = None
    for line in every.split('\n'):
        m = re.match(r'\[([^\]]+)\]', line)
        if m is not None:
            section = m.group(1)
        m = re.match(r'(\w+)\s*:', line)
        if m is not None and m.group(1) in calibrated.get(section, []):
            line = '#' + line
        saved.append(line)
    saved = "\n".join(saved) + AUTOSAVE_HEADER + "\n".join(
        ("#*# " + line).strip() for line in CALIBRATED.strip().split('\n'))
    safe = ["INDX_HEAD_STATUS", "STOCK_EXTENSION_STATUS", "M106 S128",
            "M107", "M141 S30", "M141 S0", "M140 S60", "M140 S0",
            "SET_LED LED=status_light GREEN=1", "SET_LED LED=chamber_light",
            "_CHAMBER_LIGHT_FOLLOW", "SET_FAN_SPEED FAN=dock_fan SPEED=1",
            "WASTEBIN", "M863", "M863 M P1 L0", "M863 E1", "M863 R",
            "M864 J A0 B1", "M864", "M864 R", "G4 P3000"]
    workdir = tempfile.mkdtemp(prefix="indx_config_logs.")
    run_klippy(workdir, "as it is copied", template, dictionary,
               safe + ["G28 X Y"])
    run_klippy(workdir, "with every part", every, dictionary,
               safe + ["SET_PIN PIN=aux_light VALUE=1", "M147", "M148",
                       "STOCK_TOOL_OFFSET_SENSOR_STATUS", "G28 X Y"])
    # (a precise home reads the phase of the motors, which is not there in
    # batch mode: the simulated machine has that)
    run_klippy(workdir, "calibrated", saved, dictionary,
               safe + ["SET_KINEMATIC_POSITION X=100 Y=100 Z=10",
                       "INDX_TOOLCHANGER_STATUS", "T0", "T1", "G1 X50 Y50",
                       "P0"])
    # The lines that INDX.md had for a join, in a printer.cfg of then
    marker = "\n#*# <"
    check(saved.count(marker) == 1, "the saved part of printer.cfg")
    run_klippy(workdir, "with a join of its own", saved.replace(marker, """
[indx_tool_mapping]
no_join_gcode:
    M600

[indx_filament_sensors]
runout_gcode:
    INDX_SPOOL_JOIN
""" + marker), dictionary, safe)
    shutil.rmtree(workdir)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dict', help="out/klipper.dict of the xBuddy")
    args = parser.parse_args()
    check_files()
    if args.dict is not None:
        check_klippy(os.path.abspath(args.dict))
    print("PASSED")

if __name__ == "__main__":
    main()
