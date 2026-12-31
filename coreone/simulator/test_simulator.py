# Run with python3 coreone/simulator/test_simulator.py. GPLv3.
import argparse
import array
import configparser
import ctypes
import io
import json
import math
from pathlib import Path
import re
import runpy
import tempfile
import time
import unittest
from unittest import mock
from urllib.error import HTTPError, URLError

import client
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

    def test_one_address(self):
        text = printer.web_config(self.data, Path("/opt/dockside"))
        # (the address that PrusaSlicer's file is fetched at is put in by
        # the web server itself)
        self.assertEqual(re.findall(r"@[A-Z]*@", text), ["@HOST@"])
        self.assertIn("alias %s;" % (self.data / "comms/web" / printer.SLICER_FILE), text)
        self.assertEqual(text.count("listen 8080"), 2)
        self.assertIn("proxy_pass http://127.0.0.1:17125;", text)
        self.assertIn("alias /opt/dockside/app/;", text)
        self.assertIn("root %s;" % printer.WEB, text)
        self.assertIn("pid %s;" % (self.data / "comms/web/nginx.pid"), text)
        # Moonraker has to see its own loopback, and a redirect must not
        # name the container's port, which the computer maps to another.
        for line in ('proxy_set_header X-Forwarded-For "";', 'proxy_set_header X-Real-IP "";',
                     "absolute_redirect off;", "server_name localhost 127.0.0.1 [::1];",
                     "return 403;"):
            self.assertIn(line, text)
        self.assertTrue((printer.WEB / "index.html").is_file())
        with self.assertRaises(SystemExit):
            printer.web_config(self.data / "my files", Path("/opt/dockside"))
        # The address Moonraker itself listens at stays on the loopback.
        printer.initialize(self.data, False)
        self.assertEqual(self.read("moonraker.conf")["server"]["host"], "127.0.0.1")

    def test_web_server(self):
        printer.initialize(self.data, False)
        dockside = self.data / "dockside"
        args = argparse.Namespace(dockside=dockside)
        with self.assertRaises(SystemExit):
            run.web_server(args, self.data)
        (dockside / "app").mkdir(parents=True)
        (dockside / "app/index.html").write_text("page")
        with mock.patch.object(run.shutil, "which", return_value=None):
            with self.assertRaises(SystemExit):
                run.web_server(args, self.data)
        self.assertFalse((self.data / "comms/web").exists())
        with mock.patch.object(run.shutil, "which", return_value="/usr/sbin/nginx"):
            command = run.web_server(args, self.data)
        conf = self.data / "comms/web/nginx.conf"
        self.assertEqual(command, ["/usr/sbin/nginx", "-e", "stderr", "-c", conf])
        self.assertIn("alias %s/app/;" % dockside.resolve(), conf.read_text())
        # PrusaSlicer's file: the profile of coreone/slicer, whole, and the
        # simulator as the printer that it sends to
        bundle = (self.data / "comms/web" / printer.SLICER_FILE).read_text()
        profile = "Prusa CORE One INDX 8T HF0.4 nozzle (Klipper)"
        source = printer.SLICER.read_text()
        self.assertTrue(bundle.startswith(source.partition("\n[presets]")[0]))
        for line in ("[printer:%s]" % profile, "[physical_printer:INDX simulator]",
                     "host_type = moonraker", "print_host = @HOST@",
                     'preset_names = "%s"' % profile, "printer = " + profile,
                     "physical_printer = INDX simulator"):
            self.assertEqual(bundle.count(line + "\n"), 1, line)
        self.assertEqual(bundle.count("[presets]"), 1)
        demo = self.data / "gcodes/demo-two-tools.gcode"
        self.assertEqual(demo.read_bytes(), printer.DEMO.read_bytes())
        # A list of files that has something in it is left as it is.
        demo.rename(demo.with_name("part.gcode"))
        with mock.patch.object(run.shutil, "which", return_value="/usr/sbin/nginx"):
            run.web_server(args, self.data)
        self.assertEqual([f.name for f in (self.data / "gcodes").iterdir()], ["part.gcode"])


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

    def test_loadcell_backlog_is_bounded(self):
        head = self.head
        head.max_fifo_gap = .078
        status = self.sim.command("status")
        self.assertEqual(status["max_fifo_gap_ms"], 78.)
        self.assertNotIn("clock_lag_ms", status)
        head.loadcell_next_us = 0.
        head._update_loadcell(250000.)
        self.assertEqual(len(head.loadcell_queue), 92)
        self.assertEqual(head.samples_dropped, 0)
        head._update_loadcell(253000.)
        self.assertEqual(len(head.loadcell_queue), 92)
        self.assertEqual(head.samples_dropped, 1)

    def log_steps(self, *steps):
        # As the virtual MCU does (gpio_sim.c): when a step was due, and
        # where Z and the extruder were before it
        ms, mem = run.machine_sim, self.m.mem
        for due, z, e in [(s + (0,))[:3] for s in steps]:
            count = mem[ms.STEP_COUNT]
            at = ms.STEP_LOG + 6 * (count % ms.STEP_LOG_SIZE)
            mem[at] = int(due)
            mem[at + 1] = round(due % 1. * 1e6)
            mem[at + 2:at + 6] = memoryview(array.array(
                "i", (mem[ms.POS_A], mem[ms.POS_B], z, e)))
            mem[ms.STEP_COUNT] = count + 1

    def test_motor_positions_by_schedule(self):
        ms, m = run.machine_sim, self.m
        m.mem[ms.STEPS_Z] = 47
        # Nothing was logged: they always were where they are
        self.assertEqual(m.motor_steps(5.)[2], 47)
        self.log_steps((10., 50), (10.01, 49), (10.02, 48))
        for when, z in ((9.9, 50), (10.005, 49), (10.01, 48),
                        (10.015, 48), (10.02, 47), (4000., 47)):
            self.assertEqual(m.motor_steps(when)[2], z, when)
        # A head that is moved by hand after the last step
        m.push_head(100., 90.)
        self.assertEqual(m.position(11.), m.position())
        self.assertNotEqual(m.position(10.005), m.position())
        # The log goes around. What is older than all of it gets the
        # oldest place there is.
        size = ms.STEP_LOG_SIZE
        self.log_steps(*((20. + i * .001, -i) for i in range(size + 100)))
        self.assertEqual(m.motor_steps(20.5)[2], -501)
        self.assertEqual(m.motor_steps(1.)[2], -101)

    def test_late_reading_has_the_force_of_its_time(self):
        ms, m, head = run.machine_sim, self.m, self.head
        m.insert_nozzle(0)
        m.set_nozzle_pressure(None)
        floor = m.bed_floor(*m.position())
        touch = math.floor(floor * ms.Z_STEPS)
        now = time.monotonic()
        # The bed came up by a step every 10 ms and passed the nozzle
        # 100 ms ago. The MCU has only just made these steps.
        self.log_steps(*((now - .2 + i * .01, touch + 10 - i)
                         for i in range(20)))
        m.mem[ms.STEPS_Z] = touch - 10
        m.mem[ms.STEPS_UNTIL_US] = ctypes.c_int32(
            int((now + 1.) * 1e6) & 0xffffffff).value
        head.loadcell_queue.clear()
        head.loadcell_next_us = head.clock_us(now - .2)
        head._update_loadcell(head.clock_us(now))
        self.assertGreater(len(head.loadcell_queue), 70)
        for stamp, force in head.loadcell_queue:
            # The stamp is the time of the host, in microseconds
            age = ((int(now * 1e6) - stamp) & 0xffffffff) * 1e-6
            if age > .112:
                self.assertLess(abs(force), 200, age)
            elif age < .098:
                self.assertGreater(force, 1000, age)

    def test_readings_wait_for_the_steps(self):
        ms, m, head = run.machine_sim, self.m, self.head
        def until(when):
            m.mem[ms.STEPS_UNTIL_US] = ctypes.c_int32(
                int(when * 1e6) & 0xffffffff).value
        # No MCU has run yet
        self.assertEqual(m.clock_lag(), 0.)
        now = time.monotonic()
        head.loadcell_queue.clear()
        head.loadcell_next_us = head.clock_us(now - .1)
        until(now - .05)
        self.assertGreaterEqual(m.clock_lag(), .05)
        head._update_loadcell(head.clock_us(now))
        made = len(head.loadcell_queue)
        self.assertTrue(17 <= made <= 19, made)
        # The steps are made, the MCU waits for a later one
        until(now + .1)
        self.assertEqual(m.clock_lag(), 0.)
        head._update_loadcell(head.clock_us(now))
        self.assertTrue(35 <= len(head.loadcell_queue) <= 38)
        self.assertEqual(head.samples_dropped, 0)

    def test_pressure_by_schedule(self):
        ms, m = run.machine_sim, self.m
        m.insert_nozzle(0)
        self.head.temp = 215.
        self.sim.command("insert 0")
        m.filaments[0].retracted = 0.
        def until(when):
            m.mem[ms.STEPS_UNTIL_US] = ctypes.c_int32(
                int(when * 1e6) & 0xffffffff).value
        now = time.monotonic()
        # 10 mm/s for .2 s, by the schedule. The machine looks every 2 ms.
        # Then once more, but it looks only once, after a pause.
        forces = []
        for start, looks in ((now + 10., 100), (now + 20., 1)):
            m.pressure, m.pressure_time = 0., None
            m.mem[ms.STEPS_E] = 0
            with mock.patch("hardware.time.monotonic") as clock:
                clock.return_value = start
                until(start + 1.)
                m._update_pressure(0., True)
                self.log_steps(*((start + i * .001, 0, i)
                                 for i in range(200)))
                m.mem[ms.STEPS_E] = 200
                for i in range(looks):
                    clock.return_value = start + .2 * (i + 1) / looks
                    m._update_pressure(0., True)
                self.assertAlmostEqual(m.known_until(), start + .2)
            forces.append([m.pressure_force(start + t)
                           for t in (.02, .05, .1, .19)])
        self.assertLess(forces[0][3], forces[0][0])
        for a, b in zip(*forces):
            self.assertAlmostEqual(a, b, delta=abs(forces[0][3]) * .02)
        # Readings wait for the pressure, and nothing is counted while the
        # MCU has not made its steps
        with mock.patch("hardware.time.monotonic", return_value=start + .3):
            until(start + .2)
            before = m.pressure
            m._update_pressure(5., True)
            # (but for the rounding of the clock: the time of the steps is
            # the clock less the lag, which can end a few microseconds
            # after the time of the last look)
            self.assertAlmostEqual(m.pressure, before, delta=before * 1e-4)
            self.assertAlmostEqual(m.known_until(), start + .2, places=4)
            # The steps are made, their pressure is not known yet
            until(start + .25)
            self.assertAlmostEqual(m.known_until(), start + .2, places=4)
            # The load cell feels it too
            force = m.pressure_force(start + .1)
            self.assertLess(force, -1000.)
            self.assertEqual(self.head.force_at_func(start + .1),
                             m.nozzle_force(start + .1) + force)

    def test_readings_go_on_beside_the_docks(self):
        # G28 feels its way there after a stop in a dock
        m = self.m
        m.insert_nozzle(0)
        m._update()
        self.assertIsNotNone(m.pressure_time)
        m.push_head(20., m.docks[0][1] + 10.)
        for i in range(3):
            m._update()
            self.assertEqual(m.last_depth, "crash")
            self.assertLess(time.monotonic() - m.known_until(), .01)
            time.sleep(.02)

    def test_offset_sensor_by_schedule(self):
        ms, m = run.machine_sim, self.m
        m.insert_nozzle(0)
        m.push_head(*ms.SENSOR_POSITION)
        near = round((m.bed_floor(*ms.SENSOR_POSITION) + .2) * ms.Z_STEPS)
        self.log_steps((10., near))
        m.mem[ms.STEPS_Z] = near + 1000
        self.assertEqual(self.sim.ext.sensor_clock_lag, m.clock_lag)
        for when, seen in ((9.99, True), (10.01, False)):
            self.sim.ext.sensor_sample_time = when
            pull = self.sim.ext.sensor_signal(50., .01) - ms.COIL_BASE
            self.assertEqual(pull > 10. * ms.COIL_NOISE, seen)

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


def idle():
    return dict(print_stats=dict(state="standby"),
                webhooks=dict(state="ready"), idle_timeout=dict(state="Ready"),
                **{"gcode_macro PRINT_AFTER": {"file": ""}},
                indx_toolchanger=dict(print_active=False, host_print=False),
                pause_resume=dict(is_paused=False), virtual_sdcard=dict(is_active=False))


class ControlTest(unittest.TestCase):
    def test_idle_guard(self):
        client.require_idle(idle())
        for key, name, value in (("print_stats", "state", "printing"),
                                 ("print_stats", "state", "paused"),
                                 ("indx_toolchanger", "print_active", True),
                                 ("indx_toolchanger", "host_print", True),
                                 ("idle_timeout", "state", "Printing"),
                                 ("gcode_macro PRINT_AFTER", "file", "tile.gcode"),
                                 ("pause_resume", "is_paused", True),
                                 ("virtual_sdcard", "is_active", True)):
            objects = idle()
            objects[key][name] = value
            with mock.patch.object(client, "request", return_value={"status": objects}):
                for offline in (True, False):
                    with self.assertRaises(SystemExit):
                        client.check_outgoing("example", offline)
                    with self.assertRaises(SystemExit):
                        client.switch(None, "install", offline)

    def test_partial_status_and_shutdown(self):
        objects = {"webhooks": {"state": "error"}, "print_stats": {},
                   "pause_resume": None, "indx_toolchanger": None}
        with mock.patch.object(client, "request", return_value={"status": objects}):
            client.check_outgoing(client.ADDRESS, False)
            with self.assertRaises(SystemExit):
                client.require_idle(objects)
            objects["webhooks"]["state"] = "ready"
            with self.assertRaises(SystemExit):
                client.check_outgoing("other", False)
            client.check_outgoing("other", True)
            objects["print_stats"]["state"] = "paused"
            with self.assertRaises(SystemExit):
                client.check_outgoing("other", True)
            objects["webhooks"]["state"] = "shutdown"
            client.check_outgoing(client.ADDRESS, False)
            with self.assertRaises(SystemExit):
                client.check_outgoing("other", True)
        with mock.patch.object(client, "request", side_effect=HTTPError(
                "example", 502, "gateway", {}, None)):
            client.check_outgoing("example", True)
            with self.assertRaises(SystemExit):
                client.check_outgoing("example", False)

    def test_offline_requires_explicit_choice(self):
        with mock.patch.object(client, "request", side_effect=URLError("offline")):
            with self.assertRaises(SystemExit):
                client.check_outgoing("example", False)
            client.check_outgoing("example", True)
        with mock.patch.object(client, "request", return_value={"status": {}}):
            with self.assertRaises(SystemExit):
                client.check_outgoing("example", True)

    def test_kiosk_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "dockside.conf"
            original = "[dockside]\nprinter: 127.0.0.1:7125\nturn: 270\ncontrol: no\n"
            config.write_text(original)
            restored = io.StringIO()
            with mock.patch("sys.stdout", restored):
                client.switch(config, "restore", False)
            self.assertEqual(restored.getvalue().strip(), "already-restored")
            output = io.StringIO()
            with mock.patch.object(client, "request", return_value={"status": idle()}) as query:
                with mock.patch("sys.stdout", output):
                    client.switch(config, "use", False)
                query.assert_called_once_with(client.ACTIVITY, "http://127.0.0.1:7125")
                self.assertEqual(config.read_text(), original)
                self.assertIn("turn = 270", output.getvalue())
                self.assertIn("control = yes", output.getvalue())
                self.assertIn(client.ADDRESS, output.getvalue())
                config.write_text(output.getvalue())
                client.switch(config, "restore", False)
                query.assert_called_with(client.ACTIVITY, client.URL)

    def test_diagnostics_and_identity(self):
        ctl = runpy.run_path(str(Path(__file__).with_name("simctl")))
        status_fn = ctl["printer_status"]
        for state in ("shutdown", "error", "unavailable", "ready"):
            info = dict(config_file="/custom/config/printer.cfg", state=state,
                        state_message="reason")
            result = dict(nozzle=37.)
            responses = [OSError("offline")] if state == "unavailable" else [
                info, {"status": idle()}]
            with mock.patch.dict(status_fn.__globals__, {"request": mock.Mock(
                    side_effect=responses)}):
                status_fn(Path("/custom"), result, "status")
            self.assertEqual(result["nozzle"], 37.)
            self.assertEqual(result["state"], state)
            self.assertEqual(result["job"] is None, state != "ready")
            with mock.patch.dict(status_fn.__globals__, {"request": mock.Mock(
                    return_value=info)}):
                if state in ("shutdown", "error"):
                    status_fn(Path("/custom"), {}, "can-stop")
                    with self.assertRaises(SystemExit):
                        status_fn(Path("/custom"), {}, "idle")
                with self.assertRaises(SystemExit):
                    status_fn(Path("/other"), {}, "ready")
                if state != "ready":
                    with self.assertRaises(SystemExit):
                        status_fn(Path("/custom"), {}, "demo")


if __name__ == "__main__":
    unittest.main()
