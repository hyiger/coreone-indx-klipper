# Run with python3 coreone/simulator/test_simulator.py. GPLv3.
import configparser
from pathlib import Path
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
