#!/usr/bin/env python3
# The pace of the samples of the tool offset sensor behind the stock
# extension board (klippy/extras/stock_tool_offset_sensor.py): what the
# sensor says of it, or what the reads of the board's queue say.
#
# The reads tell the pace only as well as they happen to come soon after
# a frame.  With a simulated machine that is luck, and a millisecond can
# tip the choice (run_stock_sensor_test.py): the reads come at set times
# here.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import cyphal_can, stock_tool_offset_sensor

SAID_US = 3277
SAID = SAID_US * 1e-6
FRAME = 28
# How long after a frame the reads come: one of four is a lucky one
DELAYS = (.030, .002, .055, .041)

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# A stream of this many seconds, of a sensor that takes its samples at
# the given pace: the samples, the pace that klippy goes by, and what
# the reads say of it.  The reads in the second half come later by
# 'later' (seconds).  The samples of the first second are closer
# together than the rest, as on the first printer.
def stream(duration, pace, later=0.):
    sensor = object.__new__(stock_tool_offset_sensor.StockToolOffsetSensor)
    sensor.name, sensor.port = "sensor", cyphal_can.TOS_SUBJECT_DATA[1]
    sensor.started = True
    sensor.read_count = sensor.failed_reads = 0
    sensor.last_period = sensor.last_fit = 0.
    sensor.stream_sequence, sensor.stream_reads = None, []
    sensor.stream_samples = sensor.stream_frames = sensor.stream_gaps = 0
    sensor.start_capture()
    for i in range(int(duration / (FRAME * pace))):
        sent = 100. + (i + 1) * FRAME * pace
        if sent < 101.:
            sent += (101. - sent) * .04
        delay = DELAYS[i % len(DELAYS)]
        if sent > 100. + duration / 2.:
            delay += later
        payload = cyphal_can.tos_encode_data(i & 0xff, SAID_US,
                                             [0x400000] * FRAME)
        sensor._handle_read([(sensor.port, payload)], 0, sent + delay)
    samples, period, first_time = sensor.finish_capture()
    check(len(samples) == (i + 1) * FRAME and not sensor.stream_gaps,
          "%d samples of %d frames" % (len(samples), i + 1))
    return period, sensor.last_fit

def near(value, expected, tolerance):
    return abs(value / expected - 1.) < tolerance

# The reads of a short stream can not tell that the sensor is wrong by
# this much, and it is believed
def test_short():
    period, fit = stream(3., SAID * 1.008)
    check(period == SAID and near(fit, SAID * 1.008, .0001),
          "3s: every %.7fs, the reads %.7fs" % (period, fit))

# Those of a longer one can
def test_long():
    period, fit = stream(12., SAID * 1.008)
    check(period == fit and near(fit, SAID * 1.008, .0001),
          "12s: every %.7fs, the reads %.7fs" % (period, fit))

# A sensor that is right, and late reads: it is believed for as long as
# they are not later than the reads may be (FIT_SLACK)
def test_late_reads():
    for later, believed in ((.018, True), (.022, False)):
        period, fit = stream(3., SAID, later)
        check(not near(fit, SAID, .0005),
              "reads %.4fs later say %.7fs" % (later, fit))
        check(period == (SAID if believed else fit),
              "reads %.4fs later: every %.7fs, the reads %.7fs"
              % (later, period, fit))

# Reads that are further off than any sensor are not believed
def test_far_off():
    for pace, believed in ((1.028, False), (1.032, True),
                           (0.972, False), (0.968, True)):
        period, fit = stream(12., SAID * pace)
        check(near(fit, SAID * pace, .0001)
              and period == (SAID if believed else fit),
              "a pace of %.3f: every %.7fs, the reads %.7fs"
              % (pace, period, fit))

def main():
    for test in (test_short, test_long, test_late_reads, test_far_off):
        test()
        print("ok   %s" % (test.__name__,))
    print("PASSED")

if __name__ == "__main__":
    main()
