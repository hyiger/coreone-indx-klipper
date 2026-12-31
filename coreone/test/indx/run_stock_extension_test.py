#!/usr/bin/env python3
# Test [stock_extension] against a simulated extension board
#
# The extension board on Prusa's stock firmware switches the power of
# the INDX head.  This starts extension_sim.py and head_sim.py (in this
# process, on one bus), a Klipper micro-controller built for linux and
# klippy, and checks that klippy starts the board, powers the head
# through it and only then starts the head.
#
#   run_stock_extension_test.py --mcu out/klipper.elf [--workdir DIR]
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import argparse, os, sys, tempfile, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import head_sim, extension_sim
from run_sim_test import Session, TestFailure, check, read_log, wait_for

HEAD_SECTIONS = """
[indx_head]
heater: nozzle
tick_interval: 0.0005
poll_interval: 0.002
status_interval: 0.050

[heater_generic nozzle]
heater_pin: indx_head:heater
sensor_type: indx_head
control: watermark
min_temp: 0
max_temp: 300
"""
# The thermistor of the board (the chamber of the printer)
CHAMBER_SECTION = """
[temperature_sensor chamber]
sensor_type: stock_extension
report_time: 1
"""
HEAD_SECTIONS += CHAMBER_SECTION

# Sections that use the fans and the leds of the board as pins (they
# have to come after [stock_extension])
OUTPUT_SECTIONS = """
[fan_generic chamber_fan]
pin: stock_extension:fan1
kick_start_time: 0

[temperature_fan chamber_cooling]
pin: stock_extension:fan2
kick_start_time: 0
sensor_type: stock_extension
report_time: 1
control: watermark
max_delta: 1
min_temp: 0
max_temp: 100
target_temp: 55

[led chamber_light]
white_pin: stock_extension:white_led
initial_WHITE: 0.4

[led status_light]
red_pin: stock_extension:led_red
green_pin: stock_extension:led_green
blue_pin: stock_extension:led_blue
white_pin: stock_extension:led_white
initial_BLUE: 1
"""

# The registers a config without any option must write: everything off
# but the power of the head (and the "activity" value)
DEFAULT_CONFIG = [0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 1]

# The fans of the chamber with what keeps it from getting too hot, and
# a print that can be stopped (the folder of its files is filled in)
PROTECTION_SECTIONS = """
[fan_generic chamber_fans]
pin: stock_extension:fan2
kick_start_time: 0

[fan_generic filtration_fan]
pin: stock_extension:fan3
kick_start_time: 0
max_power: 0.8

[chamber_protection]
fans: fan_generic chamber_fans, fan_generic filtration_fan
max_reading_age: 6
critical_reading_age: 14
overheating_gcode:
    RESPOND MSG="it was {temperature|round|int} when it got hot"
critical_gcode:
    {% if printer["gcode_macro _BREAK"].on %}
    {action_raise_error("a template that fails")}
    {% endif %}
    RESPOND MSG="it was {temperature|round|int} when it got critical"

[gcode_macro _BREAK]
variable_on: False
gcode:

[respond]

[virtual_sdcard]
path: @GCODES@

[pause_resume]
"""

# The fans of the chamber with what keeps it from getting too hot and
# what cools it towards a target (a wait that gives up soon)
COOLING_SECTIONS = """
[fan_generic chamber_fans]
pin: stock_extension:fan2
kick_start_time: 0

[fan_generic filtration_fan]
pin: stock_extension:fan3
kick_start_time: 0

[chamber_protection]
fans: fan_generic chamber_fans, fan_generic filtration_fan

[chamber_cooling]
fans: fan_generic chamber_fans
wait_timeout: 6

[virtual_sdcard]
path: @GCODES@

[pause_resume]
"""

# A filter whose fan cools as well, as with Prusa's advanced filtration:
# a filament that needs it, hot at a temperature that the nozzle of the
# test gets to soon, and seconds for the minutes after a print
FILTRATION_SECTIONS = """
[fan_generic chamber_fans]
pin: stock_extension:fan2
kick_start_time: 0

[fan_generic filtration_fan]
pin: stock_extension:fan3
kick_start_time: 0

[chamber_protection]
fans: fan_generic chamber_fans, fan_generic filtration_fan

[chamber_cooling]
fans: fan_generic filtration_fan
max_auto_speed: 0.7

[chamber_filtration]
fans: fan_generic filtration_fan
heater: nozzle
after_print_time: 6

[filaments]

[filaments SMELLY]
nozzle: 100
preheat: 70
filtration: True

[filaments MILD]
nozzle: 100
preheat: 70

[save_variables]
filename: @GCODES@/variables.cfg

[virtual_sdcard]
path: @GCODES@

[pause_resume]
"""

class Tests:
    def __init__(self, args, workdir):
        self.args = args
        self.workdir = workdir
        self.bus_path = os.path.join(workdir, "puppybus")
        self.ext = extension_sim.ExtensionSim()
        self.sim = head_sim.HeadSim(self.bus_path)
        self.sim.extension = self.ext
        self.sim.start()
        self.session = self.new_session("head", "", HEAD_SECTIONS)
    def new_session(self, name, options, head_sections, early_sections=""):
        workdir = os.path.join(self.workdir, name)
        os.makedirs(workdir, exist_ok=True)
        return Session(self.args, workdir, self.bus_path,
                       cfg_name="sim_stock_extension.cfg",
                       cfg_values={'EXTENSION_OPTIONS': options,
                                   'HEAD_SECTIONS': head_sections,
                                   'EARLY_SECTIONS': early_sections})
    def board(self):
        return self.session.api.query("stock_extension")
    def head(self):
        return self.session.api.query("indx_head")
    def chamber(self):
        return self.session.api.query(
            "temperature_sensor chamber")['temperature']
    def wait_chamber(self, temp):
        wait_for(lambda: abs(self.chamber() - temp) < 0.06, 5.,
                 "the chamber sensor to read %.1f (it reads %.1f)"
                 % (temp, self.chamber()))
    # A FIRMWARE_RESTART resets the xBuddy, which takes the power of the
    # extension port away for a moment: the board starts over
    def firmware_restart(self):
        self.ext.power_on()
        self.session.firmware_restart()
    def restart_fails_with(self, text):
        self.firmware_restart()
        msg = self.session.wait_state("error")
        check(text in msg, "error names the cause (%s): %s" % (text, msg))
        check("The extension board didn't start" in msg,
              "error names the board: %s" % (msg,))

    def test_startup(self):
        ext, sim, s = self.ext, self.sim, self.session
        check(ext.mode == "bootloader" and not ext.head_power,
              "board starts in its bootloader, head without power")
        s.start()
        s.wait_state("ready")
        check(ext.mode == "app" and ext.app_starts == 1,
              "host started the firmware of the board")
        check(ext.config == DEFAULT_CONFIG,
              "outputs of the board: %s" % (ext.config,))
        check(ext.head_power and sim.powered, "head is powered")
        check(sim.mode == "app" and sim.app_starts == 1,
              "host started the head firmware")
        check(self.head()["state"] == "ready", "head is ready")
        board = self.board()
        check(board["state"] == "ready" and board["head_power"] is True,
              "board status %s" % (board,))
        check(abs(board["temperature"] - 22.4) < .01
              and board["fan_rpm"] == [0, 0, 0],
              "board readings %s" % (board,))
        self.wait_chamber(22.4)

    def test_status(self):
        # The head is polled: the bus is the micro-controller's, which
        # asks the board between two requests to the head
        ext, api = self.ext, self.session.api
        ext.temperature = 30.
        with ext.lock:
            ext.filament_sensors[5] = extension_sim.FS_HAS_FILAMENT
        pos = api.output_pos()
        api.gcode_ok("STOCK_EXTENSION_STATUS")
        out = api.output_since(pos)
        check("now: 30.0C" in out and "head power on" in out
              and "4 no_filament, 5 has_filament, 6 no_filament" in out,
              "status output: %s" % (out,))
        status = self.board()
        check(abs(status['temperature'] - 30.) < 0.01
              and status['filament_sensors'] == [1] * 5 + [2, 1, 1],
              "status: %s" % (status,))
        # The thermistor of the board as a temperature sensor: it
        # follows, and the board is asked once in its report_time (1s
        # here), not more
        ext.temperature = 41.5
        self.wait_chamber(41.5)
        reads = ext.status_reads
        time.sleep(3.5)
        reads = ext.status_reads - reads
        check(3 <= reads <= 4, "the board was asked %d times in 3.5s for"
              " the temperature sensor" % (reads,))
        ext.temperature = 30.
        self.wait_chamber(30.)
        # The CAN FD bus of the board: nothing on it ...
        pos = api.output_pos()
        api.gcode_ok("STOCK_EXTENSION_STATUS")
        out = api.output_since(pos)
        check("devices on the bus of the board: none" in out
              and "asks for" not in out and "tool offset sensor" not in out
              and self.board()['nodes'] == [],
              "status output without a device: %s" % (out,))
        # ... a tool offset sensor that the board wants to check first
        # (the digest of its firmware) ...
        with ext.lock:
            ext.nodes = {1: (3, 1)}
            ext.digest_request = (3, 0x89abcdef)
        pos = api.output_pos()
        api.gcode_ok("STOCK_EXTENSION_STATUS")
        out = api.output_since(pos)
        check("device 1 on the bus of the board: tool_offset_sensor, verify"
              in out and "asks for the digest of the firmware of the tool"
              " offset sensor (salt 0x89abcdef)" in out
              and "tool offset sensor:" not in out,
              "status output with a sensor to verify: %s" % (out,))
        status = self.board()
        check(status['nodes'] == [[1, "tool_offset_sensor", "verify"]]
              and status['digest_request'] == [3, 0x89abcdef]
              and status['chunk_request'] == [0, 0],
              "status with a sensor to verify: %s" % (status,))
        # ... one that it wants to flash, and one that is ready
        with ext.lock:
            ext.nodes = {1: (3, 2), 5: (2, 3)}
            ext.digest_request = (0, 0)
            ext.chunk_request = (3, 70000)
        pos = api.output_pos()
        api.gcode_ok("STOCK_EXTENSION_STATUS")
        out = api.output_since(pos)
        check("tool_offset_sensor, flash" in out
              and "device 5 on the bus of the board: nfc, ready" in out
              and "asks for the firmware of the tool offset sensor from"
              " byte 70000 on" in out,
              "status output with a sensor to flash: %s" % (out,))
        with ext.lock:
            ext.nodes = {1: (3, 3)}
            ext.chunk_request = (0, 0)
            ext.tool_offset_sensor = (0x2, 0x0010)
        pos = api.output_pos()
        api.gcode_ok("STOCK_EXTENSION_STATUS")
        out = api.output_since(pos)
        check("tool_offset_sensor, ready" in out
              and "tool offset sensor: channel 1 on, errors 0x0010" in out,
              "status output with a sensor that is ready: %s" % (out,))
        with ext.lock:
            ext.nodes = {}
        # A board that stopped answering: what was read last, and why
        ext.silent = True
        pos = api.output_pos()
        api.gcode_ok("STOCK_EXTENSION_STATUS")
        out = api.output_since(pos)
        time.sleep(1.5)
        ext.silent = False
        check("s ago (no answer): 30.0C" in out,
              "status output without an answer: %s" % (out,))
        check(abs(self.chamber() - 30.) < 0.06
              and self.session.api.query("webhooks")['state'] == "ready",
              "the chamber sensor reads %.1f while the board does not"
              " answer" % (self.chamber(),))
        err = api.gcode("PUPPY_RAW ADDR=33 CMD=4 DATA=8000000F")
        check(err is not None and "in use" in err,
              "raw bus access is refused while the head is polled")
        head = self.head()
        check(head['bus_timeouts'] == 0 and head['bus_bad_frames'] == 0,
              "the bus of the head: %s" % (head,))
        with ext.lock:
            ext.filament_sensors[5] = extension_sim.FS_NO_FILAMENT
        ext.temperature = 22.4

    def test_host_restart(self):
        # RESTART: the micro-controller is not reset and keeps polling
        # the head.  The board and the head keep running, the outputs
        # are written again.
        ext, sim, s = self.ext, self.sim, self.session
        starts, writes = sim.app_starts, ext.config_writes
        s.firmware_restart("gcode/restart")
        s.wait_state("ready")
        check(ext.app_starts == 1, "firmware of the board kept running")
        check(ext.config_writes == writes + 1 and ext.config == DEFAULT_CONFIG,
              "outputs written again")
        check(sim.app_starts == starts, "head firmware was not restarted")
        check(self.head()["state"] == "ready", "head ready after restart")

    def test_firmware_restart(self):
        ext, sim, s = self.ext, self.sim, self.session
        starts = sim.app_starts
        self.firmware_restart()
        s.wait_state("ready")
        check(ext.app_starts == 2 and ext.head_power,
              "board started again, head powered")
        check(sim.app_starts == starts + 1, "head started again")
        check(self.head()["state"] == "ready", "head ready after restart")

    def test_thermal_fault(self):
        # The head stops on a thermal fault and klippy shuts down.  The
        # FIRMWARE_RESTART that this calls for resets the xBuddy, which
        # takes the power of the board and so that of the head - and a
        # head without power has forgotten its faults.  The lockout of a
        # head that keeps its power (test_thermal_fault of
        # run_sim_test.py) is not there then, as INDX.md says under
        # "Safety": nothing is latched but the loss of power, which the
        # log has, and the nozzle is heated again (#560)
        ext, sim, s = self.ext, self.sim, self.session
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=220")
        wait_for(lambda: sim.target == 220, 2., "target 220")
        sim.thermal_fault()
        wait_for(lambda: s.state()[0] == "shutdown", 3., "shutdown on fault")
        check(sim.faults & head_sim.FAULT_NOZZLE_MAX_TEMP,
              "the head keeps the fault while it has power (0x%x)"
              % (sim.faults,))
        # (read_log(): klippy may start a new log at midnight meanwhile)
        log_state = read_log(s.log_path, None)[1]
        self.firmware_restart()
        s.wait_state("ready")
        check(ext.head_power and sim.powered, "head is powered again")
        head = self.head()
        check(head["state"] == "ready" and head["latched_faults"] == []
              and sim.faults == 0, "a head that was without power: latched"
              " faults %s, its own 0x%x" % (head["latched_faults"],
                                            sim.faults))
        def logged():
            text = read_log(s.log_path, log_state)[0]
            return [line.strip() for line in text.splitlines()
                    if "latched faults" in line]
        log = wait_for(logged, 2., "the faults of the head in the log")
        check(log == ["indx_head: latched faults: power_reset"],
              "the log of the start after the fault: %s" % (log,))
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=200")
        wait_for(lambda: sim.target == 200, 2., "target 200 after the fault")
        s.api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=0")
        wait_for(lambda: sim.target == 0, 2., "target 0")

    def test_slow_fingerprint(self):
        # A bootloader that takes longer than expected for its hash
        ext, s = self.ext, self.session
        ext.fingerprint_time = 1.7
        waits = ext.fingerprint_waits
        try:
            self.firmware_restart()
            s.wait_state("ready")
        finally:
            ext.fingerprint_time = 0.6
        check(ext.fingerprint_waits > waits, "host waited for the hash")
        check(self.head()["state"] == "ready", "head ready")

    def test_no_board(self):
        ext = self.ext
        ext.silent = True
        try:
            self.restart_fails_with("neither the board's firmware nor its"
                                    " bootloader answers")
        finally:
            ext.silent = False
        check(not self.sim.powered, "head stays without power")

    def test_wrong_board(self):
        ext = self.ext
        ext.hardware_type = 45
        try:
            self.restart_fails_with("is not an extension board")
        finally:
            ext.hardware_type = extension_sim.HARDWARE_TYPE

    def test_settings_refused(self):
        ext = self.ext
        ext.reject_config = True
        try:
            self.restart_fails_with("didn't accept its settings")
        finally:
            ext.reject_config = False
        check(not self.sim.powered, "head stays without power")
        self.firmware_restart()
        self.session.wait_state("ready")
        check(self.head()["state"] == "ready", "head ready again")

    def test_outputs(self):
        # Without a head: every output from the config, the board can be
        # asked at any time
        ext = self.ext
        self.session.stop()
        ext.power_on()
        options = "\n".join([
            "head_power: False", "fan1_speed: 0.5", "fan3_speed: 1",
            "white_led: 0.2", "rgbw_led: 1, 0, 0.5, 0.1",
            "usb_power: True", "port_nreset: True"])
        # (the temperature sensor comes before the section of the board
        # in this configuration: the order of the two does not matter)
        self.session = s = self.new_session("outputs", options, "",
                                            CHAMBER_SECTION)
        s.start()
        s.wait_state("ready")
        check(ext.config == [128, 0, 255, 51, 255, 0, 128, 26, 1, 0, 1, 0, 1],
              "outputs of the board: %s" % (ext.config,))
        check(not self.sim.powered, "head without power")
        ext.temperature, ext.fan_rpm = 31.5, [1200, 0, 3400]
        pos = s.api.output_pos()
        s.api.gcode_ok("STOCK_EXTENSION_STATUS")
        out = s.api.output_since(pos)
        check("now: 31.5C, fans 1200/0/3400 rpm" in out
              and "head power off" in out, "status output: %s" % (out,))
        board = self.board()
        check(board["fan_rpm"] == [1200, 0, 3400]
              and board["head_power"] is False, "board status %s" % (board,))
        # (without a head that is polled the board is asked directly)
        with open(s.cfg_path) as f:
            cfg = f.read()
        check(0 <= cfg.find("[temperature_sensor chamber]")
              < cfg.find("[stock_extension]"),
              "the test has the sensor in front of the board")
        ext.temperature = 27.
        self.wait_chamber(27.)

    # The fans and the leds of the board as pins of other sections: what
    # those set reaches the board while the head is polled
    def wait_outputs(self, want, what):
        ext = self.ext
        wait_for(lambda: ext.config[:8] == want, 5.,
                 "%s: outputs %s (the board has %s)"
                 % (what, want, ext.config[:8]))
    def test_output_pins(self):
        ext, sim = self.ext, self.sim
        self.session.stop()
        ext.power_on()
        ext.temperature = 30.
        self.session = s = self.new_session("pins", "usb_power: True",
                                            HEAD_SECTIONS + OUTPUT_SECTIONS)
        writes = ext.config_writes
        s.start()
        s.wait_state("ready")
        api = s.api
        # What the sections start with, in the one write of the start
        check(ext.config == [0, 0, 0, 102, 0, 0, 255, 0, 1, 1, 0, 0, 1]
              and ext.config_writes == writes + 1,
              "outputs after the start: %s in %d writes"
              % (ext.config, ext.config_writes - writes))
        check(self.head()["state"] == "ready" and sim.powered,
              "head is ready")
        api.gcode_ok("SET_FAN_SPEED FAN=chamber_fan SPEED=0.5")
        self.wait_outputs([128, 0, 0, 102, 0, 0, 255, 0], "a fan")
        writes = ext.config_writes
        api.gcode_ok("SET_LED LED=status_light RED=1 GREEN=0.5 BLUE=0"
                     " WHITE=0.1")
        api.gcode_ok("SET_LED LED=chamber_light WHITE=1")
        self.wait_outputs([128, 0, 0, 255, 255, 128, 0, 26], "the leds")
        time.sleep(0.5)
        check(1 <= ext.config_writes - writes <= 5,
              "%d writes for five leds" % (ext.config_writes - writes,))
        # (the rest of the settings stays as it was: the head has power)
        check(ext.config[8:] == [1, 1, 0, 0, 1] and sim.powered
              and self.head()["state"] == "ready",
              "the other settings: %s" % (ext.config,))
        board = self.board()
        check(board["fan_speed"] == [0.502, 0., 0.]
              and board["white_led"] == 1.
              and board["rgbw_led"] == [1., 0.502, 0., 0.102]
              and board["outputs_pending"] is False,
              "status of the outputs: %s" % (board,))
        pos = api.output_pos()
        api.gcode_ok("STOCK_EXTENSION_STATUS")
        out = api.output_since(pos)
        check("outputs: fans 50%/0%/0%, white led 100%, rgbw led"
              " 100%/50%/0%/10%" in out and "not with the board" not in out,
              "status output: %s" % (out,))
        # A fan that follows the thermistor of the board
        ext.temperature = 58.
        self.wait_outputs([128, 255, 0, 255, 255, 128, 0, 26],
                          "a hot chamber")
        ext.temperature = 40.
        self.wait_outputs([128, 0, 0, 255, 255, 128, 0, 26],
                          "a chamber that has cooled")
        # A board that does not take its settings is told again
        ext.reject_config = True
        api.gcode_ok("SET_FAN_SPEED FAN=chamber_fan SPEED=1")
        # (the change waits for its print time, then the board refuses
        # it: the status says so once that has happened)
        def pending_output():
            pos = api.output_pos()
            api.gcode_ok("STOCK_EXTENSION_STATUS")
            out = api.output_since(pos)
            if "a change is not with the board yet (" in out:
                return out
            time.sleep(0.2)
            return None
        out = wait_for(pending_output, 5., "a status with a change that the"
                       " board refuses")
        check("outputs: fans 50%/0%/0%" in out
              and self.board()["outputs_pending"],
              "status output with a change that is pending: %s" % (out,))
        check(self.head()["state"] == "ready", "head is ready")
        ext.reject_config = False
        self.wait_outputs([255, 0, 0, 255, 255, 128, 0, 26],
                          "the board takes its settings again")
        wait_for(lambda: not self.board()["outputs_pending"], 3.,
                 "nothing is pending any more")
        # A board that takes a change and whose answer is lost has it,
        # and klippy does not know: a change back to what the board
        # had before still has to reach it
        ext.drop_config_answer = True
        api.gcode_ok("SET_FAN_SPEED FAN=chamber_fan SPEED=0.2")
        self.wait_outputs([51, 0, 0, 255, 255, 128, 0, 26],
                          "a change whose answer is lost")
        api.gcode_ok("SET_FAN_SPEED FAN=chamber_fan SPEED=1")
        self.wait_outputs([255, 0, 0, 255, 255, 128, 0, 26],
                          "back to what the board had, the answer lost")
        check(self.board()["outputs_pending"],
              "a write without an answer is pending")
        ext.drop_config_answer = False
        wait_for(lambda: not self.board()["outputs_pending"], 3.,
                 "nothing is pending once the board answers")
        check(self.head()["state"] == "ready", "head is ready")
        # A restart of klippy: the board runs on, and gets what the
        # sections start with
        s.firmware_restart("gcode/restart")
        s.wait_state("ready")
        check(ext.config == [0, 0, 0, 102, 0, 0, 255, 0, 1, 1, 0, 0, 1],
              "outputs after a restart: %s" % (ext.config,))
        s.stop()
        # Without a head the bus is klippy's own
        ext.power_on()
        self.session = s = self.new_session(
            "pins_alone", "head_power: False\nfan3_speed: 0.2",
            OUTPUT_SECTIONS)
        s.start()
        s.wait_state("ready")
        check(ext.config[:8] == [0, 0, 51, 102, 0, 0, 255, 0],
              "outputs after the start, no head: %s" % (ext.config,))
        s.api.gcode_ok("SET_FAN_SPEED FAN=chamber_fan SPEED=0.25")
        self.wait_outputs([64, 0, 51, 102, 0, 0, 255, 0],
                          "a fan, no head")
        s.stop()
        # An output has one master
        ext.power_on()
        self.session = s = self.new_session(
            "pins_twice", "fan1_speed: 0.5", HEAD_SECTIONS + OUTPUT_SECTIONS)
        s.start()
        msg = s.wait_state("error")
        check("'fan1'" in msg and "fan1_speed" in msg,
              "error of an output that is set twice: %s" % (msg,))
        s.stop()
        # ... and is no pin for a heater: the board would leave it on
        # when klippy is gone
        ext.power_on()
        self.session = s = self.new_session(
            "pins_heater", "", HEAD_SECTIONS + """
[heater_generic chamber_heater]
heater_pin: stock_extension:fan1
sensor_type: stock_extension
control: watermark
min_temp: 0
max_temp: 80
""")
        s.start()
        msg = s.wait_state("error")
        check("'fan1' is not suitable for a heater" in msg,
              "error of a heater on an output: %s" % (msg,))
        s.stop()
        ext.power_on()
        ext.temperature = 22.4
        self.session = self.new_session("after_pins", "", HEAD_SECTIONS)
        self.session.start()
        self.session.wait_state("ready")

    # The board asks for the digest of the firmware of the tool offset
    # sensor: with the file that the sensor has, the sensor is taken
    # into use; with another one the board wants the sensor flashed,
    # which klippy says and leaves at that
    def test_sensor_digest(self):
        ext = self.ext
        self.session.stop()
        for name, firmware, want in (
                ("digest", ext.sensor_firmware, (3, 3)),
                ("baddigest", ext.sensor_firmware[:-1] + b'\x00', (3, 2))):
            path = os.path.join(self.workdir, name + ".bin")
            with open(path, "wb") as f:
                f.write(firmware)
            ext.power_on()
            with ext.lock:
                ext.nodes = {1: (3, 1)}
                ext.digest_request = (3, 0x9f3c0a71)
                ext.chunk_request = (0, 0)
                ext.tool_offset_sensor = (0, 0)
                writes = ext.digest_writes
            options = "tool_offset_sensor_firmware: %s" % (path,)
            self.session = s = self.new_session(name, options, HEAD_SECTIONS)
            s.start()
            s.wait_state("ready")
            check(ext.digest_writes == writes + 1 and ext.nodes[1] == want
                  and ext.digest_request == (0, 0),
                  "%s: %d answers to the digest request, sensor %s, request"
                  " %s" % (name, ext.digest_writes - writes, ext.nodes,
                           ext.digest_request))
            check(self.head()["state"] == "ready", "head is not ready")
            pos = s.api.output_pos()
            s.api.gcode_ok("STOCK_EXTENSION_STATUS")
            out = s.api.output_since(pos)
            if want == (3, 3):
                check("tool_offset_sensor, ready" in out
                      and "answered (salt 0x9f3c0a71): the sensor is ready"
                      in out and "tool offset sensor: no channel on" in out,
                      "status output after the digest: %s" % (out,))
                # A restart of klippy: the board runs on, the sensor is
                # ready, and nothing is asked
                s.firmware_restart("gcode/restart")
                s.wait_state("ready")
                check(ext.digest_writes == writes + 1, "the digest was"
                      " answered again after a restart")
            else:
                check("tool_offset_sensor, flash" in out
                      and "the sensor is flash" in out
                      and "asks for the firmware of the tool offset sensor"
                      in out, "status output after a wrong digest: %s"
                      % (out,))
            s.stop()
        with ext.lock:
            ext.nodes = {}
            ext.chunk_request = (0, 0)
        ext.power_on()
        self.session = self.new_session("after", "", HEAD_SECTIONS)
        self.session.start()
        self.session.wait_state("ready")

    # The chamber is kept from getting too hot (chamber_protection.py):
    # its fans at full power from 60C, the print stopped and the heaters
    # off from 65C, as they were set below 55C
    def test_chamber_protection(self):
        ext = self.ext
        self.session.stop()
        ext.power_on()
        ext.temperature = 30.
        gcodes = os.path.join(self.workdir, "protect_gcodes")
        os.makedirs(gcodes, exist_ok=True)
        with open(os.path.join(gcodes, "long.gcode"), "w") as f:
            f.write("G4 P200\n" * 600)
        self.session = s = self.new_session(
            "protect", "usb_power: True",
            HEAD_SECTIONS + PROTECTION_SECTIONS.replace("@GCODES@", gcodes))
        s.start()
        s.wait_state("ready")
        api = s.api
        def fans():
            return ext.config[1:3]
        def state():
            return api.query("chamber_protection")
        def target():
            return api.query("heater_generic nozzle")['target']
        def print_state():
            return api.query("print_stats")['state']
        def wait_fans(want, what):
            wait_for(lambda: fans() == want, 6., "%s: fans %s (the board has"
                     " %s)" % (what, want, fans()))
        # (the filtration fan has a max_power of 0.8: 204 is its full
        # power, and 102 the half of it)
        api.gcode_ok("SET_FAN_SPEED FAN=chamber_fans SPEED=0.3")
        api.gcode_ok("SET_FAN_SPEED FAN=filtration_fan SPEED=0.5")
        wait_fans([77, 102], "fans that are set")
        wait_for(lambda: state()['temperature'] is not None, 5.,
                 "a reading of the chamber")
        check(state()['state'] == "ok" and state()['held_fans'] == []
              and abs(state()['temperature'] - 30.) < 0.1,
              "a cool chamber: %s" % (state(),))
        # Warm is nothing yet
        ext.temperature = 59.
        self.wait_chamber(59.)
        time.sleep(2.5)
        check(fans() == [77, 102] and state()['state'] == "ok",
              "at 59C: fans %s, %s" % (fans(), state()))
        # Too hot: full power, whatever the fans are set to meanwhile
        pos = api.output_pos()
        ext.temperature = 61.
        wait_fans([255, 204], "a chamber at 61C")
        check(state()['state'] == "overheating"
              and state()['held_fans'] == ["fan_generic chamber_fans",
                                           "fan_generic filtration_fan"]
              and "chamber fans will run at full power" in api.output_since(pos)
              and "it was 61 when it got hot" in api.output_since(pos),
              "at 61C: %s\n%s" % (state(), api.output_since(pos)))
        # (a fan that is set meanwhile stays where it is - not for a
        # moment anything else - and gets that when it is released: also
        # one that is set to full power)
        api.gcode_ok("SET_FAN_SPEED FAN=chamber_fans SPEED=0.5")
        api.gcode_ok("SET_FAN_SPEED FAN=filtration_fan SPEED=1")
        seen, end = set(), time.monotonic() + 3.
        while time.monotonic() < end:
            seen.add(tuple(fans()))
            time.sleep(0.02)
        check(seen == {(255, 204)}, "the fans after they were set in a hot"
              " chamber: %s" % (sorted(seen),))
        # ... until it is below 55C
        ext.temperature = 57.
        self.wait_chamber(57.)
        time.sleep(2.5)
        check(fans() == [255, 204] and state()['state'] == "overheating",
              "at 57C, cooling down: fans %s, %s" % (fans(), state()))
        ext.temperature = 54.
        wait_fans([128, 204], "a chamber that has cooled to 54C")
        check(state()['state'] == "ok" and state()['held_fans'] == []
              and "return to the speed they were set to"
              in api.output_since(pos),
              "at 54C: %s\n%s" % (state(), api.output_since(pos)))
        api.gcode_ok("SET_FAN_SPEED FAN=filtration_fan SPEED=0.5")
        wait_fans([128, 102], "fans that are set again")
        # Critical in a print: it is stopped, and the heaters are off
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=100")
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=long.gcode", 30.)
        wait_for(lambda: print_state() == "printing", 5., "the print to"
                 " start", api)
        check(target() == 100., "the nozzle's target: %s" % (target(),))
        pos = api.output_pos()
        ext.temperature = 66.
        wait_for(lambda: print_state() == "cancelled", 10.,
                 "the print to be stopped", api)
        wait_for(lambda: target() == 0., 5., "the heater to be off after the"
                 " print was stopped")
        wait_fans([255, 204], "a chamber at 66C")
        out = api.output_since(pos)
        check(state()['state'] == "critical" and "That's critical" in out
              and ", the print is stopped" in out
              and "it was 66 when it got critical" in out and "!!" not in out,
              "at 66C: %s\n%s" % (state(), out))
        # A heater that is set in a critical chamber is turned off again
        pos = api.output_pos()
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=100")
        wait_for(lambda: target() == 0., 4., "a heater that is set in a"
                 " critical chamber to be off again (target %s)"
                 % (target(),))
        check("that was turned on is off again" in api.output_since(pos),
              "a heater in a critical chamber: %s" % (api.output_since(pos),))
        # A print that is started in a critical chamber is stopped again
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=100")
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=long.gcode", 30.)
        wait_for(lambda: print_state() == "cancelled", 10.,
                 "a print in a critical chamber to be stopped", api)
        wait_for(lambda: target() == 0., 5., "the heater to be off after a"
                 " print in a critical chamber")
        # Critical until it is below 55C, however it cools down
        ext.temperature = 62.
        self.wait_chamber(62.)
        time.sleep(2.5)
        check(state()['state'] == "critical" and fans() == [255, 204],
              "at 62C after 66C: %s, fans %s" % (state(), fans()))
        ext.temperature = 50.
        wait_fans([128, 102], "a chamber that has cooled to 50C")
        check(state()['state'] == "ok", "at 50C: %s" % (state(),))
        # A print that waits for a temperature keeps g-code to itself:
        # the heaters go off all the same, and the wait ends with an
        # error (also one for something to cool down), so that the print
        # is cancelled - also with a template that fails
        with open(os.path.join(gcodes, "wait.gcode"), "w") as f:
            f.write("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=100\n"
                    "TEMPERATURE_WAIT SENSOR=\"heater_generic nozzle\""
                    " MINIMUM=95\n"
                    "TEMPERATURE_WAIT SENSOR=\"heater_generic nozzle\""
                    " MAXIMUM=60\n" + "G4 P200\n" * 600)
        def nozzle():
            return api.query("heater_generic nozzle")['temperature']
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=_BREAK VARIABLE=on VALUE=True")
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=wait.gcode", 30.)
        wait_for(lambda: nozzle() >= 96., 180., "the nozzle to get hot", api)
        time.sleep(2.5)
        check(print_state() == "printing" and target() == 100.,
              "a print that waits for the nozzle to cool: '%s', target %s"
              % (print_state(), target()))
        pos = api.output_pos()
        ext.temperature = 66.
        wait_for(lambda: target() == 0., 4., "the heater to be off while the"
                 " print waits", api)
        # (the wait ended with an error, and CANCEL_PRINT unloads the file)
        wait_for(lambda: print_state() == "standby", 10.,
                 "the print to be stopped in its wait", api)
        check(nozzle() > 60. and "Chamber too hot during temperature wait"
              in api.output_since(pos), "a wait in a print that is stopped:"
              " nozzle %.0fC\n%s" % (nozzle(), api.output_since(pos)))
        wait_for(lambda: "failed (see the log)" in api.output_since(pos), 5.,
                 "the word about the template that failed")
        check(target() == 0. and state()['state'] == "critical"
              and fans() == [255, 204],
              "after a critical chamber in a wait: target %s, %s, fans %s"
              % (target(), state(), fans()))
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=_BREAK VARIABLE=on VALUE=False")
        ext.temperature = 50.
        wait_fans([128, 102], "a chamber that has cooled again")
        pos = api.output_pos()
        api.gcode_ok("CHAMBER_PROTECTION_STATUS")
        out = api.output_since(pos)
        check("chamber: 50.0C, ok (fans at full power from 60C" in out,
              "the status: %s" % (out,))
        # A board that does not answer any more, with a chamber that was
        # cool when it last did: the heaters do not stay on for that
        # (the fans hang on the board, and get what they are to have when
        # it is back)
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=100")
        pos = api.output_pos()
        ext.silent = True
        wait_for(lambda: state()['state'] == "overheating", 12.,
                 "a chamber without a reading to count as hot: %s"
                 % (state(),))
        check(state()['temperature'] is None and target() == 100.
              and "hasn't been read for" in api.output_since(pos),
              "without a reading: %s, target %s\n%s"
              % (state(), target(), api.output_since(pos)))
        wait_for(lambda: target() == 0., 14., "the heater to be off without a"
                 " reading: %s" % (state(),))
        check(state()['state'] == "critical", "without a reading: %s"
              % (state(),))
        ext.silent = False
        wait_for(lambda: state()['state'] == "ok", 10., "a chamber that is"
                 " read again to be as it was: %s" % (state(),))
        check(abs(state()['temperature'] - 50.) < 0.1
              and state()['held_fans'] == [], "read again: %s" % (state(),))
        wait_fans([128, 102], "fans after the board was silent")
        # A thermistor that is unplugged or broken: the board answers, and
        # says 0 for it.  That is no temperature either, klippy goes on,
        # and the message says which of the two it is
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=100")
        pos = api.output_pos()
        ext.temperature = 0.
        wait_for(lambda: state()['state'] == "overheating", 12.,
                 "a chamber without a thermistor to count as hot: %s"
                 % (state(),))
        wait_fans([255, 204], "a chamber without a thermistor")
        check(state()['temperature'] is None and target() == 100.
              and "sensor has given no reading for" in api.output_since(pos)
              and "hasn't been read" not in api.output_since(pos),
              "without a thermistor: %s, target %s\n%s"
              % (state(), target(), api.output_since(pos)))
        wait_for(lambda: target() == 0., 14., "the heater to be off without a"
                 " thermistor: %s" % (state(),))
        check(state()['state'] == "critical" and self.chamber() == 0.,
              "without a thermistor: %s, the sensor reads %s"
              % (state(), self.chamber()))
        pos = api.output_pos()
        api.gcode_ok("STOCK_EXTENSION_STATUS")
        api.gcode_ok("CHAMBER_PROTECTION_STATUS")
        out = api.output_since(pos)
        check("now: no temperature (is the thermistor plugged in?), fans"
              in out and "chamber: no reading for" in out,
              "the status without a thermistor: %s" % (out,))
        ext.temperature = 50.
        wait_for(lambda: state()['state'] == "ok", 10., "a thermistor that"
                 " reads again to count: %s" % (state(),))
        check(abs(state()['temperature'] - 50.) < 0.1
              and state()['held_fans'] == [], "plugged in: %s" % (state(),))
        wait_fans([128, 102], "fans after the thermistor was unplugged")
        # A printer without [pause_resume] has no CANCEL_PRINT: its
        # print is stopped all the same
        self.session.stop()
        ext.power_on()
        ext.temperature = 30.
        plain = PROTECTION_SECTIONS.replace("\n[pause_resume]\n", "\n")
        check(plain != PROTECTION_SECTIONS, "the sections of the test changed")
        self.session = s = self.new_session(
            "protect_plain", "usb_power: True",
            HEAD_SECTIONS + plain.replace("@GCODES@", gcodes))
        s.start()
        s.wait_state("ready")
        api = s.api
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=100")
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=long.gcode", 30.)
        wait_for(lambda: print_state() == "printing", 5., "the print to"
                 " start", api)
        pos = api.output_pos()
        ext.temperature = 66.
        wait_for(lambda: print_state() == "cancelled", 10.,
                 "a print to be stopped without CANCEL_PRINT", api)
        wait_for(lambda: target() == 0., 5., "the heater to be off without"
                 " CANCEL_PRINT")
        check("Unknown command" not in api.output_since(pos),
              "stopping a print without CANCEL_PRINT: %s"
              % (api.output_since(pos),))
        ext.temperature = 22.4
        check(self.head()["state"] == "ready", "head is ready")
    # The chamber is cooled towards the temperature that a file asks for
    # (chamber_cooling.py): M141, the fans as Prusa's firmware runs them,
    # no target after a print, and M191 waits
    def test_chamber_cooling(self):
        import threading
        sys.path.insert(0, os.path.join(TEST_DIR, "..", "..", "..", "klippy"))
        from extras import chamber_cooling
        # The temperature that counts, and the regulator, as numbers
        corrected = chamber_cooling.corrected_temperature
        check(abs(corrected(35., 60.) - 35.919) < 0.001
              and corrected(19., 60.) == 19. and corrected(35., 30.) == 35.
              and corrected(None, 60.) is None and corrected(35., None) == 35.,
              "the chamber under a bed of 60C: %s" % (corrected(35., 60.),))
        out, steps = 0., []
        for i in range(8):
            out, pwm = chamber_cooling.regulate(out, 30., 20., 102., i < 2)
            steps.append(int(pwm))
        check(steps == [100, 100, 45, 60, 75, 90, 102, 102],
              "the regulator, 10C above its target: %s" % (steps,))
        # (a limit below what fans that run get at least is the limit)
        out, steps = 0., []
        for i in range(6):
            out, pwm = chamber_cooling.regulate(out, 30., 20., 25.5, i < 2)
            steps.append(pwm)
        check(max(steps) == 25.5, "the regulator with a limit of 10%%: %s"
              % (steps,))
        ext = self.ext
        self.session.stop()
        ext.power_on()
        ext.temperature = 30.
        gcodes = os.path.join(self.workdir, "cooling_gcodes")
        os.makedirs(gcodes, exist_ok=True)
        with open(os.path.join(gcodes, "pla.gcode"), "w") as f:
            f.write("M141 S20\n" + "G4 P200\n" * 600)
        with open(os.path.join(gcodes, "short.gcode"), "w") as f:
            f.write("M141 S20\n")
        self.session = s = self.new_session(
            "cooling", "usb_power: True",
            HEAD_SECTIONS + COOLING_SECTIONS.replace("@GCODES@", gcodes))
        s.start()
        s.wait_state("ready")
        api = s.api
        def fan():
            return ext.config[1]
        def state():
            return api.query("chamber_cooling")
        def print_state():
            return api.query("print_stats")['state']
        def watch(seconds):
            seen, end = [], time.monotonic() + seconds
            while time.monotonic() < end:
                seen.append(fan())
                time.sleep(0.05)
            return seen
        def later(delay, temp):
            def run():
                time.sleep(delay)
                ext.temperature = temp
            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            return thread
        wait_for(lambda: state()['temperature'] is not None, 5.,
                 "a reading of the chamber")
        # Without a target the fans are left alone
        api.gcode_ok("SET_FAN_SPEED FAN=chamber_fans SPEED=0.2")
        wait_for(lambda: fan() == 51, 5., "a fan that is set (%s)" % (fan(),))
        time.sleep(2.5)
        check(fan() == 51 and state()['target'] is None
              and state()['speed'] == 0.,
              "without a target: fan %s, %s" % (fan(), state()))
        # A target below the chamber: the fans start, and run at 40%
        api.gcode_ok("M141 S20")
        seen = watch(12.)
        check(fan() == 102 and 100 in seen and max(seen) == 102
              and state()['target'] == 20. and state()['speed'] == 0.4,
              "10C above the target: the fans had %s, %s"
              % (sorted(set(seen)), state()))
        # Below the target they slow down - never slower than they run
        # at all - and stop
        ext.temperature = 15.
        seen = watch(22.)
        running = [v for v in seen if v]
        check(fan() == 0 and running and min(running) == 40,
              "5C below the target: the fans had %s" % (sorted(set(seen)),))
        # No target above what the printer may get to
        pos = api.output_pos()
        api.gcode_ok("M141 S70")
        check(state()['target'] == 55.
              and "must not get hotter than 55C" in api.output_since(pos),
              "M141 S70: %s\n%s" % (state(), api.output_since(pos)))
        # A chamber that is too hot: the protection has the fans, and
        # nothing else is written meanwhile
        ext.temperature = 30.
        api.gcode_ok("M141 S20")
        wait_for(lambda: fan() == 102, 15., "the fans at 40%% (%s)" % (fan(),))
        ext.temperature = 61.
        wait_for(lambda: fan() == 255, 6., "the fans at full power (%s)"
                 % (fan(),))
        seen = watch(4.)
        check(set(seen) == {255} and state()['held'],
              "in a hot chamber the fans had %s, %s"
              % (sorted(set(seen)), state()))
        ext.temperature = 54.
        wait_for(lambda: fan() == 102 and not state()['held'], 8.,
                 "the fans at 40%% again (%s)" % (fan(),))
        seen = watch(3.)
        check(set(seen) == {102}, "after the hot chamber the fans had %s"
              % (sorted(set(seen)),))
        api.gcode_ok("M141 S0")
        wait_for(lambda: fan() == 0, 5., "the fans off without a target")
        check(state()['target'] is None, "M141 S0: %s" % (state(),))
        # A target that goes while the fans are held: they are off when
        # they are released
        api.gcode_ok("M141 S20")
        wait_for(lambda: fan() == 102, 15., "the fans at 40%% (%s)" % (fan(),))
        ext.temperature = 61.
        wait_for(lambda: fan() == 255, 6., "the fans at full power (%s)"
                 % (fan(),))
        api.gcode_ok("M141 S0")
        time.sleep(2.5)
        check(fan() == 255 and state()['target'] is None,
              "no target in a hot chamber: fan %s, %s" % (fan(), state()))
        ext.temperature = 54.
        wait_for(lambda: fan() == 0, 8., "the fans off after a hot chamber"
                 " (%s)" % (fan(),))
        time.sleep(2.5)
        check(fan() == 0, "the fans came on again: %s" % (fan(),))
        # The target of a print ends with it
        ext.temperature = 30.
        pos = api.output_pos()
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=pla.gcode", 30.)
        wait_for(lambda: print_state() == "printing" and fan() == 102, 20.,
                 "the fans of a print at 40%", api)
        api.gcode_ok("CANCEL_PRINT", 30.)
        wait_for(lambda: state()['target'] is None and fan() == 0, 6.,
                 "no target after the print (%s, fan %s)" % (state(), fan()))
        check("the chamber no longer has a target" in api.output_since(pos),
              "after the print: %s" % (api.output_since(pos),))
        # ... also that of a file which is over between two checks
        for i in range(3):
            api.gcode_ok("SDCARD_PRINT_FILE FILENAME=short.gcode", 30.)
            wait_for(lambda: print_state() == "complete", 10.,
                     "a short file to end", api)
            wait_for(lambda: state()['target'] is None and fan() == 0, 5.,
                     "no target after a short file (%s, fan %s)"
                     % (state(), fan()))
        # A target that is set without a print stays
        api.gcode_ok("M141 S40")
        time.sleep(2.5)
        check(state()['target'] == 40., "M141 without a print: %s"
              % (state(),))
        api.gcode_ok("M141 S0")
        # M191 waits: for a chamber that warms up
        start = time.monotonic()
        later(3., 38.)
        api.gcode_ok("M191 S40", 30.)
        took = time.monotonic() - start
        check(2.5 < took < 12. and state()['target'] == 40.,
              "M191 S40 took %.1fs, %s" % (took, state()))
        # ... for one that cools down
        start = time.monotonic()
        later(3., 27.)
        api.gcode_ok("M191 C25", 30.)
        took = time.monotonic() - start
        check(2.5 < took < 12. and state()['target'] == 25.,
              "M191 C25 took %.1fs, %s" % (took, state()))
        # ... and not for ever
        pos = api.output_pos()
        start = time.monotonic()
        api.gcode_ok("M191 S55", 30.)
        took = time.monotonic() - start
        check(5. < took < 11.
              and "didn't reach 55C" in api.output_since(pos),
              "M191 S55 took %.1fs: %s" % (took, api.output_since(pos)))
        pos = api.output_pos()
        api.gcode_ok("SET_CHAMBER_TEMPERATURE TARGET=0")
        out = api.output_since(pos)
        check("chamber: 27.0C, target none, fans left alone" in out
              and "!!" not in out, "the status: %s" % (out,))
        ext.temperature = 22.4
        check(self.head()["state"] == "ready", "head is ready")
    # The fan of the filter (chamber_filtration.py): for a filament that
    # needs it while the nozzle is hot, to the end of the print and a
    # while after it, and shared with what cools the chamber
    def test_chamber_filtration(self):
        ext = self.ext
        self.session.stop()
        ext.power_on()
        ext.temperature = 22.
        gcodes = os.path.join(self.workdir, "filtration_gcodes")
        os.makedirs(gcodes, exist_ok=True)
        with open(os.path.join(gcodes, "long.gcode"), "w") as f:
            f.write("G4 P200\n" * 900)
        self.session = s = self.new_session(
            "filtration", "usb_power: True",
            HEAD_SECTIONS + FILTRATION_SECTIONS.replace("@GCODES@", gcodes))
        s.start()
        s.wait_state("ready")
        api = s.api
        def fans():
            return ext.config[1:3]
        def state():
            return api.query("chamber_filtration")
        def print_state():
            return api.query("print_stats")['state']
        def nozzle():
            return api.query("heater_generic nozzle")['temperature']
        # (with the printer in a print: see wait_for())
        def wait_fans(want, what, timeout=8., printer=None):
            wait_for(lambda: fans() == want, timeout, "%s: fans %s (the board"
                     " has %s, %s)" % (what, want, fans(), state()), printer)
        def heat(target, reached, printer=None):
            api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=%d"
                         % (target,))
            wait_for(reached, 240., "the nozzle to get to its temperature"
                     " (%.0fC)" % (nozzle(),), printer)
        # A filament that needs no filter, hot: the fan is left alone
        api.gcode_ok("SET_FILAMENT TYPE=MILD")
        api.gcode_ok("SET_FAN_SPEED FAN=filtration_fan SPEED=0.2")
        wait_fans([0, 51], "a fan that is set")
        heat(90, lambda: nozzle() > 85.)
        time.sleep(2.5)
        check(fans() == [0, 51] and state()['state'] == "off",
              "a filament that needs no filter: fans %s, %s" % (fans(), state()))
        # One that needs it
        api.gcode_ok("SET_FILAMENT TYPE=SMELLY")
        wait_fans([0, 102], "a filament that needs the filter")
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=long.gcode", 30.)
        wait_for(lambda: print_state() == "printing", 5., "the print to"
                 " start", api)
        # ... in a print also while the nozzle is cold
        heat(0, lambda: nozzle() < 65., api)
        time.sleep(8.)
        check(fans() == [0, 102] and state()['state'] == "filtering",
              "a cold nozzle in the print: fans %s, %s" % (fans(), state()))
        # The fan cools as well: the more of the two, and the protection
        # before both
        ext.temperature = 35.
        api.gcode_ok("M141 S20")
        wait_fans([0, 178], "a chamber that is too warm", 15., api)
        ext.temperature = 61.
        wait_fans([255, 255], "a hot chamber", printer=api)
        ext.temperature = 15.
        wait_fans([0, 102], "a chamber that is cool", 40., api)
        # M148 and M147
        api.gcode_ok("M141 S0")
        api.gcode_ok("M148")
        wait_fans([0, 0], "M148", 12., api)
        api.gcode_ok("SET_FILAMENT TYPE=MILD")
        heat(90, lambda: nozzle() > 85., api)
        time.sleep(2.5)
        check(fans() == [0, 0], "another filament after M148: fans %s" % (fans(),))
        api.gcode_ok("M147")
        wait_fans([0, 102], "M147", printer=api)
        # The end of the print: a while more, and off
        api.gcode_ok("SET_HEATER_TEMPERATURE HEATER=nozzle TARGET=0")
        wait_for(lambda: nozzle() < 65., 240., "the nozzle to cool", api)
        pos = api.output_pos()
        api.gcode_ok("CANCEL_PRINT", 30.)
        time.sleep(3.)
        check(fans() == [0, 102] and state()['state'] == "after"
              and state()['override'] is None,
              "right after the print: fans %s, %s" % (fans(), state()))
        wait_fans([0, 0], "a while after the print")
        check(state()['state'] == "off", "the state: %s" % (state(),))
        # The hours of the filter were kept
        hours = state()['filter_hours']
        saved = api.query("save_variables")['variables'].get(
            'chamber_filter_seconds', 0.)
        check(saved > 30. and abs(saved / 3600. - hours) < 0.02,
              "the filter ran for %s hours, saved %s s" % (hours, saved))
        api.gcode_ok("CHAMBER_FILTRATION")
        api.gcode_ok("CHAMBER_FILTER_CHANGED")
        out = api.output_since(pos)
        check("filtration: off (0%), for filaments that need it" in out
              and "start at zero again" in out and "!!" not in out
              and state()['filter_hours'] == 0., "the reports: %s" % (out,))
        ext.temperature = 22.4
        check(self.head()["state"] == "ready", "head is ready")
    def run(self):
        tests = [
            self.test_startup, self.test_status, self.test_host_restart,
            self.test_firmware_restart, self.test_thermal_fault,
            self.test_slow_fingerprint,
            self.test_sensor_digest, self.test_output_pins,
            self.test_chamber_protection, self.test_chamber_cooling,
            self.test_chamber_filtration,
            self.test_no_board, self.test_wrong_board,
            self.test_settings_refused, self.test_outputs]
        failed = 0
        try:
            for test in tests:
                name = test.__name__
                start = time.monotonic()
                try:
                    test()
                except TestFailure as e:
                    failed += 1
                    print("FAIL %s: %s" % (name, e))
                    if name == "test_startup" or self.args.stop:
                        break
                else:
                    print("ok   %s (%.1fs)" % (name, time.monotonic() - start))
                sys.stdout.flush()
        finally:
            self.session.stop()
            self.sim.stop()
        return failed

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mcu", required=True,
                        help="klipper.elf built for the linux process mcu")
    parser.add_argument("--python", default=sys.executable,
                        help="python interpreter for klippy")
    parser.add_argument("--workdir", help="directory for logs and sockets")
    parser.add_argument("--stop", action="store_true",
                        help="stop at the first failure")
    args = parser.parse_args()
    args.mcu = os.path.abspath(args.mcu)
    workdir = args.workdir
    if workdir is None:
        workdir = tempfile.mkdtemp(prefix="indx_ext_")
    os.makedirs(workdir, exist_ok=True)
    failed = Tests(args, workdir).run()
    print("%s - logs are in %s" % ("FAILED" if failed else "PASSED", workdir))
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
