# Run with python3 coreone/simulator/test_simulator.py. GPLv3.
import configparser
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import run
import printer


class ConfigurationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.config = self.data / "config"

    def read(self, filename):
        cfg = configparser.RawConfigParser(strict=False, allow_no_value=True)
        if filename == "printer.cfg":
            cfg.read(self.config / printer.MACHINE)
        with (self.config / filename).open() as f:
            cfg.read_file(f)
        return cfg

    def test_isolation(self):
        real = self.data / "printer.cfg"
        real.write_text("keep")
        with self.assertRaises(SystemExit):
            printer.initialize(self.data, False)
        self.assertEqual(real.read_text(), "keep")
        self.assertEqual(list(self.data.iterdir()), [real])

    def test_default(self):
        printer.initialize(self.data, False)
        cfg = self.read("printer.cfg")
        self.assertEqual(cfg["mcu"]["serial"], str(self.data / "comms/mcu"))
        self.assertEqual(cfg["virtual_sdcard"]["path"], str(self.data / "gcodes"))
        self.assertEqual(cfg["printer"]["kinematics"], "corexy")
        self.assertEqual(cfg["printer"].getfloat("max_accel"), 7000.)
        self.assertEqual(cfg["heater_bed"]["control"], "pid")
        self.assertEqual(cfg["bed_mesh"].getfloat("speed"), 50.)
        self.assertEqual(cfg["resonance_tester"].getfloat("accel_per_hz"), 12.)
        for option in ("probing_temp", "max_safe_temp", "z_probe_start", "z_probe_end"):
            self.assertNotIn(option, cfg["indx_tool_offset"])
        self.assertNotIn("clean_before_measuring", cfg["indx_nozzle_cleaner"])
        self.assertNotIn("display", cfg)
        self.assertNotIn("calibrate_in_print", cfg["indx_pressure_advance"])
        for i in range(8):
            self.assertIn("dock%d_position" % i, cfg["indx_toolchanger"])
            self.assertIn("sensor_tool%d" % i, cfg["filaments"])
        variables = self.read("variables.cfg")["Variables"]
        self.assertEqual([variables["fil_tool%d" % i] for i in (0, 1)], ["'PLA'"] * 2)
        api = self.read("moonraker.conf")
        self.assertEqual(api["server"]["host"], "127.0.0.1")
        self.assertEqual(api["server"].getint("port"), 17125)
        self.assertEqual(api["machine"]["provider"], "none")
        self.assertEqual(api["server"]["klippy_uds_address"],
                         str(self.data / "comms/klippy.sock"))
        setup = cfg["indx_setup"]
        sensor = self.read(printer.SENSOR)
        self.assertEqual(setup["tool_offset_sensor_firmware"],
                         str(self.data / printer.FIRMWARE))
        self.assertEqual(setup["prusa_firmware_directories"],
                         "%s, %s" % (self.config, self.data / "gcodes"))
        self.assertEqual(sensor["stock_extension"]["tool_offset_sensor_firmware"],
                         setup["tool_offset_sensor_firmware"])
        self.assertIn("stock_tool_offset_sensor", sensor)
        self.assertIn("include " + printer.SENSOR, cfg)
        self.assertNotIn("tool_offset_sensor", cfg)

    def test_setup_provisions_firmware_once(self):
        printer.initialize(self.data, False)
        firmware = self.data / printer.FIRMWARE
        self.assertEqual(firmware.read_bytes(),
                         printer.extension_sim.ExtensionSim().sensor_firmware)
        firmware.write_bytes(b"already extracted")
        printer.initialize(self.data, False)
        self.assertEqual(firmware.read_bytes(), b"already extracted")

    def test_update_legacy_config(self):
        printer.initialize(self.data, False)
        cfg = self.config / "printer.cfg"
        text = cfg.read_text().replace("[include " + printer.MACHINE + "]",
                                       (self.config / printer.MACHINE).read_text())
        text = text.replace(str(printer.CORE), "/old/coreone")
        text = text.replace("dock0_position:", "#dock0_position:")
        text = text.replace("[include " + printer.SENSOR + "]",
                            "[tool_offset_sensor]\nmcu: mcu")
        text = text.replace("[include /old/coreone/config/filtration.cfg]",
                            "#[include /old/coreone/config/filtration.cfg]")
        text = "\n".join(line for line in text.splitlines() if not line.startswith(
            ("prusa_firmware_directories:", "tool_offset_sensor_firmware:")))
        calibration = ("\n#*# [indx_toolchanger]\n#*# dock0_position = 3, -28\n"
                       "#*# [bed_mesh default]\n#*# version = 1\n")
        cfg.write_text(text + calibration)
        upload = self.data / "gcodes/job.gcode"
        upload.write_text("G28\n")
        printer.initialize(self.data, False)
        updated = cfg.read_text()
        self.assertNotIn("/old/coreone", updated)
        self.assertIn("#[include %s/config/filtration.cfg]" % printer.CORE, updated)
        self.assertIn("[include " + printer.SENSOR + "]", updated.splitlines())
        self.assertNotIn("max_velocity:", updated)
        self.assertIn("polarity:", updated)
        self.assertIn(str(self.data / printer.FIRMWARE), updated)
        self.assertTrue(updated.endswith(calibration))
        printer.initialize(self.data, False)
        self.assertEqual(cfg.read_text(), updated)
        self.assertEqual(upload.read_text(), "G28\n")

    def test_upgrade_and_move(self):
        printer.initialize(self.data, False)
        cfg = self.config / "printer.cfg"
        cfg.write_text(cfg.read_text() + "\n#*# [bed_mesh default]\n#*# version = 1\n")
        model = self.data / "machine.cfg"
        model.write_text(printer.MODEL.read_text().replace("max_velocity: 350",
                                                          "max_velocity: 300"))
        moved = self.data / "moved"
        moved.mkdir()
        for entry in self.data.iterdir():
            if entry != moved:
                entry.rename(moved / entry.name)
        self.config = moved / "config"
        old = printer.MODEL
        self.addCleanup(setattr, printer, "MODEL", old)
        printer.MODEL = moved / model.name
        printer.initialize(moved, True)
        cfg = self.read("printer.cfg")
        self.assertEqual(cfg["printer"].getfloat("max_velocity"), 300.)
        self.assertIn("include " + printer.SENSOR, cfg)
        for section, option, path in (("mcu", "serial", "comms/mcu"),
                                      ("virtual_sdcard", "path", "gcodes"),
                                      ("save_variables", "filename", "config/variables.cfg"),
                                      ("indx_toolchanger", "state_file", "comms/tool.state"),
                                      ("heater_bed", "sensor_path", "comms/bed")):
            self.assertEqual(cfg[section][option], str(moved / path))
        self.assertEqual(self.read("moonraker.conf")["server"]["klippy_uds_address"],
                         str(moved / "comms/klippy.sock"))
        self.assertIn("#*# version = 1", (self.config / "printer.cfg").read_text())

    def test_first_setup_and_restart(self):
        printer.initialize(self.data, True)
        self.assertIn("#[include " + printer.SENSOR + "]",
                      (self.config / "printer.cfg").read_text())
        self.assertNotIn("dock0_position", self.read("printer.cfg")["indx_toolchanger"])
        self.assertNotIn("fil_tool0", self.read("variables.cfg")["Variables"])
        variables = self.config / "variables.cfg"
        variables.write_text("[Variables]\nfil_tool3 = 'PETG'\n")
        printer.initialize(self.data, False)
        self.assertEqual(self.read("variables.cfg")["Variables"]["fil_tool3"], "'PETG'")
        self.assertNotIn("dock0_position", self.read("printer.cfg")["indx_toolchanger"])


class HardwareTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(temp.cleanup)
        data = Path(temp.name)
        printer.initialize(data, False)
        (data / "config/indx_auto_retract.state").write_text(json.dumps(
            dict(retracted=[None, 8.], auto=[False, True])))
        self.sim = run.Machine(data, str(data / "gpio"), .68)
        self.addCleanup(self.sim.close)
        self.m = self.sim.machine
        self.head = self.sim.head

    def test_chamber_response_and_tachs(self):
        self.assertEqual(self.sim.command("chamber 61")["chamber"], 61.)
        self.assertEqual(self.sim.command("chamber auto")["chamber"], 25.)
        self.sim.ext.config = [0, 255, 0]
        self.sim.update()
        self.assertEqual(self.sim.ext.fan_rpm, [5100, 5100, 0])
        self.sim.ext.config = [0, 0, 255]
        self.sim.update()
        self.assertEqual(self.sim.ext.fan_rpm, [0, 0, 3060])

    def test_manual_placement(self):
        with self.assertRaises(ValueError):
            self.sim.command("dock -1")
        with mock.patch.object(self.m, "motors_enabled", return_value=True):
            with self.assertRaises(ValueError):
                self.sim.command("dock 0")
        with mock.patch.object(self.m, "motors_enabled", return_value=False):
            xy = self.sim.command("dock 0")["xy"]
            for got, want in zip(xy, self.m.dock_seat(0)):
                self.assertAlmostEqual(got, want, places=2)
            self.assertEqual(self.sim.command("center")["xy"], (125., 105.))

    def test_firmware_restart(self):
        with mock.patch("hardware.time.monotonic", return_value=20.) as clock:
            self.m.insert_nozzle(0)
            self.head.temp, self.head.target = 210., 220.
            clock.return_value = 21.
            self.head.reset()
            self.assertTrue(205. < self.head.temp < 210.)
            self.assertEqual(self.head.target, 0)
        self.sim.ext.halted = True
        self.sim.ext.bridge.append("stale")
        self.sim.update()
        self.assertTrue(self.sim.ext.halted)
        self.m.mem[run.machine_sim.MCU_STARTS] += 1
        self.sim.update()
        self.assertFalse(self.sim.ext.halted)
        self.assertEqual(self.sim.ext.bridge, [])
        self.assertEqual(self.m.head_nozzle, 0)

    def test_cold_pick_and_passive_cooling(self):
        with mock.patch("hardware.time.monotonic", return_value=100.) as clock:
            self.m.insert_nozzle(0)
            self.head.temp = 215.
            self.m.insert_nozzle(None)
            self.m.insert_nozzle(1)
            self.assertEqual(self.head.temp, 25.)
            self.head.temp = 150.
            clock.return_value = 110.
            self.m.insert_nozzle(0)
            self.assertTrue(175 < self.head.temp < 185)
            self.m.insert_nozzle(None)
            clock.return_value = 610.
            self.m.insert_nozzle(1)
            self.assertAlmostEqual(self.head.temp, 25., places=1)

    def test_reload_and_tip_flow(self):
        self.assertEqual(self.sim.command("insert 1")["retracted"][1], 8.)
        self.m.insert_nozzle(1)
        self.head.temp = 215.
        z = self.m.bed_floor(*self.m.position()) + .2
        self.m.mem[run.machine_sim.STEPS_Z] = round(z * run.machine_sim.Z_STEPS)
        self.m._update_filament(8.)
        self.assertEqual(self.head.flow_mm, 0.)
        self.assertFalse(self.m.printed)
        self.m._update_filament(1.)
        self.assertEqual(self.m.printed[1], 1.)
        self.assertEqual(self.head.flow_mm, 1.)
        self.m._update_filament(-2.)
        self.m._update_filament(2.)
        self.m.tight_need = 1.
        self.m._update_filament(1.)
        self.assertEqual(self.head.flow_mm, 1.)
        self.sim.command("remove 1")
        self.m._update_filament(2.)
        self.assertEqual(self.head.flow_mm, 1.)

    def test_power_under_load(self):
        h = self.head
        self.m.insert_nozzle(0)
        h.mode = "app"
        h.target = 215.
        h.temp = 214.7
        def power(rate):
            before = h.energy_uj
            for i in range(500):
                self.m._update_filament(rate * .01)
                h._update_thermal(h.last_thermal_time + .01)
            return (h.energy_uj - before) / 5e6
        idle, purge, recovery = power(0), power(8), power(0)
        self.assertGreater(purge, idle * 1.8)
        self.assertAlmostEqual(idle, recovery, delta=1.)
        self.assertEqual(h.feedrate, 0)


if __name__ == "__main__":
    unittest.main()
