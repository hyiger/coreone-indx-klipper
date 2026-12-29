# Configuration of a Core One using the Linux MCU's virtual pins.
# This file may be distributed under the terms of the GNU GPLv3 license.
import fcntl
import os
from pathlib import Path
import re
import sys
import tempfile

CORE = Path(__file__).resolve().parents[1]
TESTS = CORE / "test" / "indx"
sys.path.insert(0, str(TESTS))
import extension_sim
import machine_sim
import run_print_test

PORT = 17125
COMMON = CORE / "config" / "machine-common.cfg"
MODEL = CORE / "config" / "machine.cfg"
SENSOR = "coreone/config/tool_offset_sensor.cfg"
FIRMWARE = "indx/fw-tool_offset_sensor.bin"


def managed_config(text, data):
    """Update owned paths without regenerating calibration or setup choices."""
    for suffix in ("macros/indx.cfg", "config/filtration.cfg"):
        text = re.sub(r"(?m)^(#?[ \t]*\[include[ \t]+).*?/coreone/"
                      + re.escape(suffix) + r"\]",
                      lambda match: match[1] + str(CORE / suffix) + "]", text)
    enabled = "" if re.search(r"(?m)^dock0_position:", text) else "#"
    text = text.replace("[tool_offset_sensor]\nmcu: mcu\n",
                        enabled + "[include " + SENSOR + "]\n")
    options = {"tool_offset_sensor_firmware": data / FIRMWARE,
               "prusa_firmware_directories": "%s, %s" % (data / "config", data / "gcodes")}

    def setup(match):
        body = match[1]
        for key in options:
            body = re.sub(r"(?m)^" + key + r"\s*[:=].*\n?", "", body)
        return ("[indx_setup]\n" + "".join("%s: %s\n" % item for item in options.items())
                + body)
    return re.sub(r"(?ms)^\[indx_setup\]\n(.*?)(?=^\[|\Z)", setup, text)


def sensor_config(data):
    return ("[stock_extension]\ntool_offset_sensor_firmware: %s\n\n"
            "[stock_tool_offset_sensor]\n" % (data / FIRMWARE))


def sections(text):
    """Preserve the Jinja, including indentation and literal percent signs."""
    return {s.splitlines()[0].strip()[1:-1]: s.rstrip() + "\n"
            for s in re.split(r"(?m)^(?=\[)", text) if s.startswith("[")}


def printer_config(data, fresh=False):
    # The motion, bus, heater and load cell pins are the ones
    # exercised by the end-to-end sliced print in this fork.
    base = run_print_test.build_config((TESTS / "sim_toolchanger.cfg").read_text())
    cfg = sections(base)
    common = sections(COMMON.read_text())
    model = sections(MODEL.read_text())
    defaults = sections((CORE / "config/printer.cfg").read_text())
    for name in ("bed_mesh slope", "display", "respond"):
        cfg.pop(name)
    for name in ("printer", "indx_model", "resonance_tester"):
        cfg[name] = model[name]
    cfg["printer"] += "kinematics: corexy\n"
    cfg["resonance_tester"] += "accel_chip: indx_accelerometer\n"
    cfg["homing_override"] = model["homing_override"].replace(
        "[homing_override]", "[homing_override]\naxes: xyz")
    # Put the extension before the head, as on the USB printer.
    cfg = {"stock_extension": common["stock_extension"], **cfg}
    for name in ("temperature_sensor chamber", "temperature_sensor indx_board",
                 "fan_generic chamber_fans", "led chamber_light",
                 "led status_light", "gcode_macro _CHAMBER_LIGHT_FOLLOW",
                 "delayed_gcode chamber_light_follow", "chamber_protection",
                 "chamber_cooling", "indx_tool_mapping", "indx_filament_sensors",
                 "indx_stuck_filament", "indx_heatbreak_fan", "indx_fan_watch",
                 "indx_selftest", "indx_setup", "indx_heater_selftest",
                 "load_cell_touch", "indx_pressure_advance", "gc_tune"):
        cfg[name] = common[name]
    # Preserve the steps/mm and ADC scale of the simulated hardware. Use
    # production speeds, clearances and PID gains instead of the CI values.
    for axis in ("stepper_x", "stepper_y", "stepper_z"):
        for key in ("homing_speed", "second_homing_speed", "homing_retract_dist",
                    "position_min"):
            option = re.search(r"(?m)^%s: .*" % key, common[axis])
            if option:
                cfg[axis] = re.sub(r"(?m)^%s: .*\n" % key, "", cfg[axis])
                cfg[axis] += option.group() + "\n"
    cfg["bed_mesh"] = model["bed_mesh"] + common["bed_mesh"].split("\n", 1)[1]
    cfg["load_cell_probe"] = cfg["load_cell_probe"].split("\nspeed:")[0] + """
speed: 1.2
lift_speed: 5
sample_retract_dist: 2
"""
    # A frame crosses two scheduled processes on the Pi. Keep the head's
    # normal 2 ms polling and allow a slow reply before declaring it lost.
    cfg["indx_head"] += "response_timeout: 0.050\n"
    cfg["extruder"] = cfg["extruder"].replace("max_temp: 320", "max_temp: 290")
    cfg["extruder"] += "max_extrude_only_velocity: 40\nmax_extrude_only_accel: 1200\n"
    cfg["heater_bed"] = cfg["heater_bed"].replace(
        "control: watermark\nmax_power: 0.8", defaults["heater_bed"].split("\n", 1)[1])
    cfg["input_shaper"] = defaults["input_shaper"]
    # An electrical cycle of the virtual motors spans 1.28 mm. GPIO 40
    # indicates the one-motor calibration phase to the virtual drivers.
    cfg["refine"] = """[corexy_home_refine]
origin_offset: 8
retract_dist: 15
settle_time: 0.1
speed: 100
accel: 500
max_error: 3
max_stop_offset: 5
safe_start: True
measure_start_gcode:
    SET_PIN PIN=measuring VALUE=1
measure_end_gcode:
    SET_PIN PIN=measuring VALUE=0

[output_pin measuring]
pin: gpio40

[output_pin aux_light]
pin: gpio31

[gcode_button door]
pin: gpio32
press_gcode:
    RESPOND MSG="Simulated door open"
release_gcode:
    RESPOND MSG="Simulated door closed"
"""
    cfg["indx_toolchanger"] = """[indx_toolchanger]
state_file: @STATE_FILE@
tools: 8
dock_speed: 100
open_head_speed: 20
dock_tolerance: 3
"""
    if not fresh:
        for i, x in enumerate(machine_sim.NOMINAL_DOCK_X):
            cfg["indx_toolchanger"] += "dock%d_position: %s, %s\n" % (
                i, x, machine_sim.NOMINAL_DOCK_Y)
        cfg["indx_filament_sensors"] += "polarity: " + ", ".join(["normal"] * 8) + "\n"
    for i in range(8):
        cfg["filaments"] += "sensor_tool%d: filament_switch_sensor tool%d\n" % (i, i)
    cfg["virtual_sdcard"] = "[virtual_sdcard]\npath: @GCODE_DIR@\non_error_gcode: CANCEL_PRINT\n"
    mainsail = sections((TESTS / "mainsail.cfg").read_text())
    mainsail.pop("virtual_sdcard")
    cfg.update(mainsail)
    cfg["macros"] = "[include %s]\n" % (CORE / "macros" / "indx.cfg")
    cfg["filter"] = "[include %s]\n" % (CORE / "config" / "filtration.cfg")
    text = "# INDX simulator only. Never use on a physical machine.\n\n" + "\n".join(cfg.values())
    for key, path in {"MCU_SERIAL": "comms/mcu", "GCODE_DIR": "gcodes",
                      "BED_TEMP_FILE": "comms/bed", "VARS_FILE": "config/variables.cfg",
                      "STATE_FILE": "comms/tool.state"}.items():
        text = text.replace("@%s@" % key, str(data / path))
    return managed_config(text, data)


def moon_config(data, port):
    return """[server]
host: 127.0.0.1
port: %d
klippy_uds_address: %s

[machine]
provider: none
validate_service: False

[authorization]
trusted_clients:
    127.0.0.1
cors_domains:
    http://127.0.0.1:8127

[file_manager]
enable_object_processing: False
""" % (port, data / "comms/klippy.sock")


def write_config(path, text):
    if path.exists() and path.read_text() == text:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        tmp.write(text)
    os.replace(tmp.name, path)


def initialize(data, fresh, stack=None):
    marker = data / ".indx-simulator"
    if not marker.is_file():
        if data.exists() and any(data.iterdir()):
            raise SystemExit("Refusing to use a nonempty, unmarked printer directory")
        data.mkdir(parents=True, exist_ok=True)
        marker.write_text("Core One INDX simulator\n")
    if stack is not None:
        lock = stack.enter_context((data / ".lock").open("a"))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("This simulator is already running")
    for name in ("comms", "config", "gcodes", "logs", "indx"):
        (data / name).mkdir(exist_ok=True)
    # Provision the fixture before writing any include that enables it.
    # An extraction through INDX_SETUP_SENSOR_FIRMWARE survives a restart.
    firmware = data / FIRMWARE
    if not firmware.exists():
        with tempfile.NamedTemporaryFile(dir=firmware.parent, delete=False) as tmp:
            tmp.write(extension_sim.ExtensionSim().sensor_firmware)
        os.replace(tmp.name, firmware)
    write_config(data / "config" / SENSOR, sensor_config(data))
    cfg = data / "config/printer.cfg"
    if cfg.exists():
        write_config(cfg, managed_config(cfg.read_text(), data))
    else:
        write_config(cfg, printer_config(data, fresh))
        variables = data / "config/variables.cfg"
        if not variables.exists():
            variables.write_text("[Variables]\n" + ("" if fresh else
                                  "fil_tool0 = 'PLA'\nfil_tool1 = 'PLA'\n"))
    if not (data / "config/moonraker.conf").exists():
        (data / "config/moonraker.conf").write_text(moon_config(data, PORT))
