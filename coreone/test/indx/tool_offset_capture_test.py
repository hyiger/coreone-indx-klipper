#!/usr/bin/env python3
# A sweep over the tool offset sensor (klippy/extras/tool_offset_sensor.py)
# of which no frame arrived, as on a computer that stood still for longer
# than klippy waits for them: it is an error that the measurement knows,
# and the sweep is made again.  The rate that the sensor told before that
# is still known then.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
# (the sensor imports the code that talks to a micro-controller, and that
# python modules which this test does not need: it runs without them)
for name in ("serial", "cffi", "greenlet"):
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = type(sys)(name)
import gcode
from extras import indx_tool_offset, tool_offset_sensor, tool_offset_sweep

PERIOD = 0.0015
FRAME = 20

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class Printer:
    command_error = gcode.CommandError

class Port:
    bitrate = 1000000

def make_sensor(last_period):
    sensor = object.__new__(tool_offset_sensor.ToolOffsetSensor)
    sensor.printer, sensor.port = Printer(), Port()
    sensor.last_period, sensor.status = last_period, None
    sensor.wanted_config = sensor.acked_config = (False, True)
    sensor.stream_sequence, sensor.stream_frames = None, 0
    sensor.stream_gaps = 0
    return sensor

def finish(sensor):
    try:
        return sensor.finish_capture(), None
    except gcode.CommandError as e:
        return None, str(e)

def test_capture():
    for last_period in (0, PERIOD):
        sensor = make_sensor(last_period)
        sensor.start_capture()
        res, error = finish(sensor)
        check(res is None and "sent no samples" in error,
              "no frame, period %s: %s, %s" % (last_period, res, error))
        check(sensor.capture is None, "the capture goes on")
        # One is enough for the samples and their times
        for frames in (1, 2, 60):
            sensor.start_capture()
            for i in range(frames):
                sensor.capture.add_frame(
                    10. + (i + 1) * FRAME * PERIOD, 45, PERIOD,
                    [i] * FRAME)
            (samples, dt, first), error = finish(sensor)
            check(len(samples) == frames * FRAME and abs(dt - PERIOD) < 1e-9
                  and abs(first - 10.) < 0.001,
                  "%d frames: %d samples every %.6f from %.4f"
                  % (frames, len(samples), dt, first))
        sensor.start_capture()
        sensor.capture.lost = True
        check("were lost" in finish(sensor)[1], "lost samples")

# The sweep makes a failed one of it, which OffsetScan makes again
def test_sweep():
    class Toolhead:
        def get_max_velocity(self):
            return 300., 4000.
        def get_last_move_time(self):
            return 10.
        def nothing(self, *args):
            pass
        manual_move = wait_moves = set_max_velocities = dwell = nothing
    offset = object.__new__(indx_tool_offset.IndxToolOffset)
    offset.printer, offset.name = Printer(), "indx_tool_offset"
    offset.toolhead, offset.sensor = Toolhead(), make_sensor(PERIOD)
    offset.sensor.wait_capture = lambda end_time: None
    offset.speed, offset.sweep_accel = 100., 2000.
    offset.sweep_rest_time = .35
    offset.sweep_speed, offset.sweep_speed2 = 20., 30.
    try:
        offset._sweep(True, 100., 50., 6.)
        check(False, "a position without a sample")
    except tool_offset_sweep.SweepError as e:
        check("sent no samples" in str(e), "the sweep: %s" % (e,))

def main():
    for test in (test_capture, test_sweep):
        test()
        print("ok   %s" % (test.__name__,))
    print("PASSED")

if __name__ == "__main__":
    main()
