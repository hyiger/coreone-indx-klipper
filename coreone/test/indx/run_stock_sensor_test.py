#!/usr/bin/env python3
# Run the INDX tool offset calibration with the tool offset sensor
# behind the extension board on its stock firmware
#
# As run_tool_offset_test.py, but the samples of the coil come the way
# they come in a printer with Prusa's firmware on the extension board:
# the board (extension_sim.py) queues what the sensor streams, klippy
# has the micro-controller fetch it between two requests to the head
# ([stock_tool_offset_sensor]), and the board halts if its queue
# overflows.
#
#   run_stock_sensor_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys, threading, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import extension_sim, run_tool_offset_test, run_toolchanger_test
from run_sim_test import Session, TestFailure, check, wait_for
from run_tool_offset_test import XY_TOLERANCE

OLD_SENSOR = "[tool_offset_sensor]\nmcu: mcu\n"
NEW_SENSOR = """[stock_extension]
tool_offset_sensor_firmware: %s

[stock_tool_offset_sensor]
"""
DIGEST_SALT = 0x5a17c0de
# The file with the firmware of the sensor (set by Tests)
firmware_path = None

def build_config(cfg):
    cfg = run_tool_offset_test.build_config(cfg)
    check(cfg.count(OLD_SENSOR) == 1, "sim_tool_offset.cfg changed")
    return cfg.replace(OLD_SENSOR, NEW_SENSOR % (firmware_path,))

class StockSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

class Tests(run_tool_offset_test.Tests):
    def __init__(self, args, workdir):
        global firmware_path
        firmware_path = os.path.join(workdir, "sensor_firmware.bin")
        run_tool_offset_test.Tests.__init__(self, args, workdir,
                                            session_class=StockSession)
        # (the sensor of the base class is on a port that nothing opens)
        self.ext = ext = extension_sim.ExtensionSim()
        with open(firmware_path, "wb") as f:
            f.write(ext.sensor_firmware)
        # The board has found the sensor, and wants to know that its
        # firmware is the right one
        ext.nodes = {1: (3, 1)}
        ext.digest_request = (3, DIGEST_SALT)
        ext.sensor_signal = self.machine.coil_signal
        ext.sensor_clock_lag = self.machine.clock_lag
        self.sim.extension = ext
        self.period = (extension_sim.SENSOR_PERIOD_US * 1e-6
                       * ext.sensor_clock_scale)
    def sensor_status(self):
        return self.session.api.query("stock_tool_offset_sensor")
    def head(self):
        return self.session.api.query("indx_head")
    def check_board(self):
        ext = self.ext
        check(not ext.halted and ext.bridge_peak <= 330,
              "the queue of the board held %d bytes, board halted: %s"
              % (ext.bridge_peak, ext.halted))
    # A stream of some seconds: returns (samples, reads, the pace that
    # klippy goes by, what the sensor says of it, what the reads say)
    def run_test_command(self, duration=3.):
        err, out = self.run_script(
            "STOCK_TOOL_OFFSET_SENSOR_TEST DURATION=%.1f" % (duration,), 30.)
        check(err is None, "the test of the sensor failed: %s" % (err,))
        m = re.search(r"(\d+) samples in (\d+) reads, one every ([0-9.]+)us"
                      r" \(the sensor says (\d+)us, the reads ([0-9.]+)us\)",
                      out)
        check(m is not None, "output of the test: %s" % (out,))
        return (int(m.group(1)), int(m.group(2)), float(m.group(3)) * 1e-6,
                int(m.group(4)), float(m.group(5)) * 1e-6)

    # The sensor streams for a moment: nothing moves
    def test_stream(self):
        api, ext = self.session.api, self.ext
        self.session.wait_state("ready")
        self.wait_checked()
        # (klippy answered the request for the digest as it started)
        check(ext.nodes[1] == (3, 3) and ext.digest_writes == 1,
              "the digest was not answered: sensor %s after %d answers"
              % (ext.nodes, ext.digest_writes))
        err, out = self.run_script("STOCK_TOOL_OFFSET_SENSOR_STATUS")
        check(err is None and "Tool offset sensor: ready" in out
              and "measuring: no" in out, "status: %s %s" % (err, out))
        timeouts = self.head()['bus_timeouts']
        # A short stream: the pace is what the sensor says, or what the
        # reads say if they are too far from that.  (Its clock is off
        # here, by more than that of a real one.)  Which of the two it is
        # depends on how soon after a frame the reads happen to come, and
        # a millisecond can tip it: stock_sensor_pace_test.py checks that.
        samples, reads, period, said, fit = self.run_test_command()
        check(800 < samples < 1000 and 30 <= reads <= 60
              and said == extension_sim.SENSOR_PERIOD_US
              and (abs(period * 1e6 - said) < 0.2 or period == fit)
              and abs(period * 1e6 / said - 1.) < 0.031,
              "%d samples in %d reads, one every %.1fus, the sensor says"
              " %dus, the reads %.1fus" % (samples, reads, period * 1e6,
                                           said, fit * 1e6))
        # A longer one: the reads tell that the sensor is wrong (by
        # calculation, one of nine seconds in two thousand would not)
        samples, reads, period, said, fit = self.run_test_command(12.)
        check(3400 < samples < 3750
              and abs(period / self.period - 1.) < 0.005
              and said == extension_sim.SENSOR_PERIOD_US,
              "%d samples in %d reads, one every %.1fus (really %.1fus),"
              " the sensor says %dus" % (samples, reads, period * 1e6,
                                         self.period * 1e6, said))
        # The right coil, and it is off again; nothing is left in the
        # queue, which never was near full
        check(ext.sensor_config_log == [(False, True), (False, False)] * 2
              and not ext.bridge and ext.sensor_next is None,
              "sensor configurations %s, %d messages left"
              % (ext.sensor_config_log, len(ext.bridge)))
        self.check_board()
        status = self.sensor_status()
        check(status['state'] == "ready" and not status['started']
              and status['frames'] >= samples // 28 and not status['gaps'],
              "status %s" % (status,))
        # A sensor with the later firmware tells its pace as a frequency
        ext.sensor_frequency_field = True
        samples, reads, period, said, fit = self.run_test_command(12.)
        ext.sensor_frequency_field = False
        check(abs(period / self.period - 1.) < 0.005
              and said == extension_sim.SENSOR_PERIOD_US,
              "with a frequency: one every %.1fus, the sensor says %dus"
              % (period * 1e6, said))
        # A frame that the board loses is noticed
        def lose_frame():
            wait_for(lambda: ext.sensor_config_log[-1] == (False, True), 10.,
                     "the start of the sensor")
            time.sleep(1.)
            ext.drop_sensor_frames = 1
        thread = threading.Thread(target=lose_frame)
        thread.start()
        err, out = self.run_script("STOCK_TOOL_OFFSET_SENSOR_TEST", 30.)
        thread.join()
        check(err is not None and "were lost" in err
              and "1 frames out of order" in err,
              "a lost frame: %s" % (err,))
        check(ext.sensor_config_log[-1] == (False, False),
              "the sensor streams on: %s" % (ext.sensor_config_log[-2:],))
        # A board that hands nothing out
        ext.silent_bridge = True
        err, out = self.run_script("STOCK_TOOL_OFFSET_SENSOR_TEST", 30.)
        ext.silent_bridge = False
        check(err is not None and "can't be read" in err,
              "a board that does not hand out its queue: %s" % (err,))
        # A sensor that starts, with the answer lost on the way: it is
        # stopped, by klippy
        ext.sensor_config_log = []
        ext.drop_sensor_acks = 1
        err, out = self.run_script("STOCK_TOOL_OFFSET_SENSOR_TEST", 30.)
        check(err is not None and "doesn't start" in err
              and ext.sensor_config_log == [(False, True), (False, False)]
              and not self.sensor_status()['stopping'],
              "a start that was not acknowledged: %s, configurations %s,"
              " status %s" % (err, ext.sensor_config_log,
                              self.sensor_status()))
        # ... also when it does not take the request to stop for a
        # moment: what the board says of its coils is old by then, and
        # "no coil measures" is not taken for the sensor having stopped
        ext.sensor_config_log = []
        ext.drop_sensor_acks = 1
        ext.sensor_deaf_after_start = 0.6
        err, out = self.run_script("STOCK_TOOL_OFFSET_SENSOR_TEST", 30.)
        ext.sensor_deaf_after_start = 0.
        check(err is not None and "doesn't start" in err,
              "a start that was not acknowledged, with a sensor that does"
              " not listen: %s" % (err,))
        wait_for(lambda: not self.sensor_status()['stopping'], 3.,
                 "the sensor to be stopped")
        check(ext.sensor_config_log == [(False, True), (False, False)]
              and ext.sensor_next is None and not ext.halted
              and not ext.bridge,
              "configurations %s, board halted: %s, %d messages left"
              % (ext.sensor_config_log, ext.halted, len(ext.bridge)))
        # A sensor that can not be told to stop: the queue of the board
        # is read on until it can
        ext.sensor_config_log = []
        def go_silent():
            wait_for(lambda: ext.sensor_config_log[-1:] == [(False, True)],
                     10., "the start of the sensor")
            time.sleep(1.)
            ext.silent_sensor = True
        thread = threading.Thread(target=go_silent)
        thread.start()
        err, out = self.run_script("STOCK_TOOL_OFFSET_SENSOR_TEST", 30.)
        thread.join()
        check(err is None and self.sensor_status()['stopping']
              and ext.sensor_next is not None,
              "a sensor that does not answer: %s, status %s"
              % (err, self.sensor_status()))
        reads = ext.bridge_reads
        time.sleep(2.)
        check(ext.bridge_reads - reads >= 20 and not ext.halted
              and self.sensor_status()['stopping'],
              "%d reads of the queue in two seconds, board halted: %s"
              % (ext.bridge_reads - reads, ext.halted))
        # ... and no other stream starts meanwhile
        err, out = self.run_script("STOCK_TOOL_OFFSET_SENSOR_TEST", 30.)
        check(err is not None and "doesn't confirm that it stopped" in err,
              "a start while the sensor does not stop: %s" % (err,))
        err, out = self.run_script("STOCK_TOOL_OFFSET_SENSOR_STATUS")
        check(err is None and "hasn't confirmed" in out,
              "status while the sensor does not stop: %s %s" % (err, out))
        ext.silent_sensor = False
        wait_for(lambda: not self.sensor_status()['stopping'], 3.,
                 "the sensor to be stopped")
        check(ext.sensor_config_log[-1] == (False, False)
              and ext.sensor_next is None,
              "configurations %s" % (ext.sensor_config_log,))
        time.sleep(0.3)
        reads = ext.bridge_reads
        time.sleep(0.5)
        check(ext.bridge_reads == reads and not ext.bridge,
              "%d reads after the stop, %d messages left"
              % (ext.bridge_reads - reads, len(ext.bridge)))
        # A board that says nothing for a moment in the middle of a
        # stream: the stream is given up, and when the board is back
        # (before its queue is full) the queue is read again and the
        # sensor is stopped
        ext.sensor_config_log = []
        def go_dark():
            wait_for(lambda: ext.sensor_config_log[-1:] == [(False, True)],
                     10., "the start of the sensor")
            time.sleep(1.)
            ext.silent_bridge = ext.silent_sensor = True
            time.sleep(0.45)
            ext.silent_bridge = ext.silent_sensor = False
        thread = threading.Thread(target=go_dark)
        thread.start()
        err, out = self.run_script("STOCK_TOOL_OFFSET_SENSOR_TEST", 30.)
        thread.join()
        check(err is not None and "isn't handing over" in err,
              "a board that goes silent: %s" % (err,))
        wait_for(lambda: not self.sensor_status()['stopping'], 3.,
                 "the sensor to be stopped")
        check(ext.sensor_config_log[-1] == (False, False)
              and ext.sensor_next is None and not ext.halted
              and not ext.bridge,
              "configurations %s, board halted: %s, %d messages left"
              % (ext.sensor_config_log, ext.halted, len(ext.bridge)))
        ext.bridge_peak = 0
        # None of it was an error of the head
        check(self.head()['bus_timeouts'] == timeouts
              and self.head()['state'] == "ready",
              "the head: %s" % (self.head(),))
        self.check_board()

    def test_measure(self):
        api, ext = self.session.api, self.ext
        ext.sensor_config_log = []
        self.take_log()
        api.gcode_ok("M104 S50")
        err, out = self.run_probing(
            lambda: self.run_script("INDX_TOOL_OFFSET_MEASURE"))
        check(err is None, "measuring failed: %s" % (err,))
        measured = self.parse_measured(out)
        expected = self.expected_measured(0)
        self.note_error("nozzle from sensor", measured, expected)
        check(run_toolchanger_test.near(measured, expected, XY_TOLERANCE),
              "measured %.3f, %.3f - the nozzle is at %.3f, %.3f"
              % (measured + tuple(expected)))
        # The sensor measured, with the right coil, and is off again
        check((False, True) in ext.sensor_config_log
              and (True, False) not in ext.sensor_config_log
              and ext.sensor_config_log[-1] == (False, False)
              and not self.sensor_status()['started'],
              "sensor configurations %s" % (ext.sensor_config_log[-4:],))
        check(api.query("extruder")['target'] == 50.,
              "target %s" % (api.query("extruder")['target'],))
        api.gcode_ok("M104 S0")
        # The sweeps were compared with the motion as it was planned,
        # and the sample period is the real one, not what the sensor
        # believes.  (That of the last sweep, which has the longest stream
        # behind it: the first ones may have been made again for a wrong
        # period.)
        log = self.take_log()
        sweeps = re.findall(r"sweep \d+ along (\w) at .*samples every"
                            r" ([0-9.]+)s, (\w+) motion", log)
        check(len(sweeps) >= 2 and all([s[2] == "planned" for s in sweeps]),
              "sweeps %s" % (sweeps,))
        fitted = float(sweeps[-1][1])
        check(abs(fitted / self.period - 1.) < 0.002,
              "sample periods %s, really %.6f" % (sweeps, self.period))
        x, y, height = self.nozzle()
        check(height > 3., "the nozzle is %.2f above the sensor" % (height,))
        self.check_board()
        # Lost samples: the sweep is made again
        done = threading.Event()
        def lose_frames():
            wait_for(lambda: ext.sensor_config_log[-1] == (False, True), 30.,
                     "the start of the sensor")
            time.sleep(1.5)
            ext.drop_sensor_frames = 2
            done.set()
        def measure_losing_frames():
            done.clear()
            thread = threading.Thread(target=lose_frames)
            thread.start()
            res = self.run_script("INDX_TOOL_OFFSET_MEASURE")
            thread.join()
            return res
        err, out = self.run_probing(measure_losing_frames)
        check(err is None and done.is_set(),
              "measuring with lost samples failed: %s" % (err,))
        measured = self.parse_measured(out)
        check(run_toolchanger_test.near(measured, expected, XY_TOLERANCE),
              "measured %.3f, %.3f after lost samples" % measured)
        check("were lost" in self.take_log(), "no lost samples noticed")
        self.check_board()
        self.check_clean()

    # A sensor that streams as klippy starts (slowly here: the queue of
    # the board must last until klippy is back) is stopped, and a restart
    # in the middle of a stream stops it first
    def test_restart(self):
        api, ext = self.session.api, self.ext
        scale = ext.sensor_clock_scale
        with ext.lock:
            ext.sensor_clock_scale = 30.
            ext.sensor_config_log = []
            ext.sensor_channels = (False, True)
            ext.sensor_channel_log.append((0., (False, True)))
            ext.sensor_samples = 0
            ext.sensor_next = time.monotonic() - self.machine.clock_lag()
        self.restart_klippy()
        wait_for(lambda: ext.sensor_config_log[-1:] == [(False, False)], 5.,
                 "the sensor to be stopped")
        wait_for(lambda: not self.sensor_status()['stopping'], 3.,
                 "the stop to be confirmed")
        check(ext.sensor_next is None and not ext.halted and not ext.bridge,
              "after the start: board halted: %s, %d messages left"
              % (ext.halted, len(ext.bridge)))
        # (klippy is a new one: its machine is not homed)
        api = self.session.api
        self.home()
        self.home_z()
        # A restart of klippy with a sensor that could not be told to
        # stop: it is told once more as klippy goes, and klippy takes the
        # samples again as soon as it is back - until the sensor answers
        with ext.lock:
            ext.sensor_clock_scale = 16.
            ext.sensor_config_log = []
        def go_silent():
            wait_for(lambda: ext.sensor_config_log[-1:] == [(False, True)],
                     10., "the start of the sensor")
            ext.silent_sensor = True
        thread = threading.Thread(target=go_silent)
        thread.start()
        self.run_script("STOCK_TOOL_OFFSET_SENSOR_TEST DURATION=2", 30.)
        thread.join()
        check(self.sensor_status()['stopping'], "status %s"
              % (self.sensor_status(),))
        # A probing move meanwhile has the bus for the head: the queue
        # is not read while it lasts
        api.gcode_ok("G1 X100 Y100 Z5 F6000")
        api.gcode_ok("M400")
        reads = ext.bridge_reads
        time.sleep(1.)
        idle_reads = ext.bridge_reads - reads
        reads = ext.bridge_reads
        start = time.monotonic()
        err, out = self.run_probing(lambda: self.run_script("PROBE"))
        duration = time.monotonic() - start
        probe_reads = ext.bridge_reads - reads
        # (the nozzle is on its way to the bed for two and a half of
        # those seconds)
        check(err is None and idle_reads >= 10 and duration > 2.5
              and probe_reads <= idle_reads * (duration - 2.),
              "probing while the sensor does not stop: %s; %d reads of the"
              " queue in the %.1fs of the probe, %d in a second before"
              % (err, probe_reads, duration, idle_reads))
        api.gcode_ok("G1 Z5 F600")
        check(self.sensor_status()['stopping'] and not ext.halted,
              "after the probe: status %s, board halted: %s"
              % (self.sensor_status(), ext.halted))
        self.take_log()
        self.session.firmware_restart()
        self.session.wait_state("ready")
        self.wait_checked()
        check("klippy restarts: the stream is stopped" in self.take_log(),
              "the sensor was not told to stop as klippy went")
        wait_for(lambda: self.sensor_status()['stopping'], 5.,
                 "klippy to take the samples again")
        reads = ext.bridge_reads
        time.sleep(1.)
        check(ext.bridge_reads - reads >= 10 and not ext.halted,
              "%d reads of the queue in a second, board halted: %s"
              % (ext.bridge_reads - reads, ext.halted))
        ext.silent_sensor = False
        wait_for(lambda: not self.sensor_status()['stopping'], 3.,
                 "the sensor to be stopped")
        check(ext.sensor_config_log[-1] == (False, False)
              and ext.sensor_next is None and not ext.halted,
              "configurations %s, board halted: %s"
              % (ext.sensor_config_log, ext.halted))
        with ext.lock:
            ext.sensor_clock_scale = scale
        ext.bridge_peak = 0

    # An emergency stop while the sensor streams: klippy no longer
    # fetches the samples, and the micro-controller stops the sensor
    # before the queue of the board overflows
    def test_shutdown(self):
        api, ext = self.session.api, self.ext
        ext.sensor_config_log = []
        result = []
        thread = threading.Thread(target=lambda: result.append(
            self.run_script("STOCK_TOOL_OFFSET_SENSOR_TEST DURATION=20",
                            40.)))
        thread.start()
        wait_for(lambda: ext.sensor_config_log[-1:] == [(False, True)], 10.,
                 "the start of the sensor")
        time.sleep(1.)
        reads = ext.bridge_reads
        api.send("emergency_stop")
        thread.join()
        time.sleep(1.5)
        check(ext.sensor_config_log[-1] == (False, False)
              and ext.sensor_next is None and not ext.halted,
              "after the stop: configurations %s, board halted: %s"
              % (ext.sensor_config_log, ext.halted))
        check(ext.bridge_reads - reads <= 2 and result
              and result[0][0] is not None,
              "%d reads after the stop, the command: %s"
              % (ext.bridge_reads - reads, result))
        self.check_board()
        # The same for a sensor that klippy did not start and can not
        # stop: one that streams (slowly here) as klippy starts.  Klippy
        # takes its samples, and the micro-controller has the request
        # that stops it - it makes it when klippy shuts down.
        self.session.firmware_restart()
        self.session.wait_state("ready")
        self.wait_checked()
        with ext.lock:
            ext.sensor_clock_scale = 16.
            ext.silent_sensor = True
            ext.sensor_channels = (False, True)
            ext.sensor_channel_log.append((0., (False, True)))
            ext.sensor_samples = 0
            ext.sensor_next = time.monotonic() - self.machine.clock_lag()
        self.restart_klippy()
        wait_for(lambda: self.sensor_status()['stopping'], 15.,
                 "klippy to take the samples")
        time.sleep(1.)
        stopped = time.monotonic()
        self.session.api.send("emergency_stop")
        time.sleep(1.)
        late = [t for t in ext.sensor_request_times if t > stopped]
        check(len(late) >= 2 and max(late) < stopped + 0.5
              and not ext.halted,
              "%d requests to the sensor after the stop (%s), board halted:"
              " %s" % (len(late), ["%.3f" % (t - stopped,) for t in late],
                       ext.halted))

    def get_tests(self):
        return [self.test_stream, self.test_homing, self.test_measure,
                self.test_calibrate, self.test_restart, self.test_shutdown]

if __name__ == "__main__":
    if sys.argv[1:] == ["--print-config"]:
        # (for klippy's batch mode, see run_tests.sh)
        firmware_path = "/dev/null"
        with open(os.path.join(TEST_DIR, "sim_toolchanger.cfg")) as f:
            sys.stdout.write(build_config(f.read()))
        sys.exit(0)
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_stock_sensor_")
