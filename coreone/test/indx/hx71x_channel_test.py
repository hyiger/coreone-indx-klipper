#!/usr/bin/env python3
# Which samples of an HX711 or HX717 a [load_cell] gets: those of the
# channel that its "gain" option names (klippy/extras/hx71x.py, load_cell.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
# load_cell imports the code that talks to a micro-controller and, with
# it, python modules that klippy needs and this test does not: it runs
# without them, as the other tests that run_tests.sh always runs
for name in ("serial", "cffi", "greenlet"):
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = type(sys)(name)
from extras import hx71x, load_cell

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class FakeMcu:
    def create_oid(self):
        return 0
    def add_config_cmd(self, cmd, is_init=False, on_restart=False):
        pass
    def register_config_callback(self, callback):
        pass

class FakePins:
    def __init__(self):
        self.mcu = FakeMcu()
    def lookup_pin(self, name):
        return {'chip': self.mcu, 'pin': name}

class FakePrinter:
    def __init__(self):
        self.pins = FakePins()
        self.events = []
    def lookup_object(self, name, default=None):
        return {'pins': self.pins}.get(name, default)
    def send_event(self, event, *params):
        self.events.append(event)

class FakeConfig:
    def __init__(self, printer, **options):
        self.printer, self.options = printer, options
    def get_printer(self):
        return self.printer
    def get_name(self):
        return "load_cell"
    def get(self, name, default=None):
        return self.options.get(name, default)
    def getboolean(self, name, default=None):
        return self.options.get(name, default)
    def getchoice(self, name, choices, default=None):
        return choices[self.options.get(name, default)]

# What takes the place of the batch helper: the clients, and a batch for them
class FakeBatchBulk:
    def __init__(self):
        self.client_cbs = []
    def add_client(self, callback):
        self.client_cbs.append(callback)

class FakeClients:
    def __init__(self):
        self.callbacks = []
    def add_client(self, callback):
        self.callbacks.append(callback)
    def send(self, msg):
        for callback in self.callbacks:
            callback(msg)

# A chip of that type and gain, and a [load_cell] on it as load_cell.py
# subscribes one; got: the raw counts that the load cell was given
class Machine:
    def __init__(self, chip, gain=None):
        self.printer = FakePrinter()
        options = {'dout_pin': 'PA1', 'sclk_pin': 'PA2'}
        if gain is not None:
            options['gain'] = gain
        self.sensor = hx71x.HX71X_SENSOR_TYPES[chip](
            FakeConfig(self.printer, **options))
        self.sensor.batch_bulk = FakeBatchBulk()
        lc = load_cell.LoadCell.__new__(load_cell.LoadCell)
        lc.printer, lc.sensor = self.printer, self.sensor
        lc.clients = FakeClients()
        lc.counts_per_gram = lc.reference_tare_counts = lc.tare_counts = None
        lc.invert = 1.
        self.got = []
        lc.add_client(lambda msg: self.got.extend(r[2] for r in msg['data']))
        lc._handle_do_ready(0.)
        self.load_cell = lc
    def deliver(self, values):
        # (as HX71xBase._process_batch() does with what the MCU sent)
        samples = [(.01 * i, val) for i, val in enumerate(values)]
        self.sensor._convert_samples(samples)
        msg = {'data': samples, 'errors': 0, 'overflows': 0}
        for callback in self.sensor.batch_bulk.client_cbs:
            callback(dict(msg))

def test_standalone_b():
    # A chip on channel B alone (the report: no sample got to the load cell)
    for chip, gain in (("hx711", "B-32"), ("hx717", "B-64"),
                       ("hx717", "B-8")):
        m = Machine(chip, gain)
        m.deliver([1000, 1001, -1002])
        check(m.got == [1000, 1001, -1002],
              "%s with %s: the load cell got %s" % (chip, gain, m.got))

def test_standalone_a():
    for chip, gain in (("hx711", None), ("hx711", "A-64"),
                       ("hx717", "A-128"), ("hx717", "A-64")):
        m = Machine(chip, gain)
        m.deliver([2000, 2001])
        check(m.got == [2000, 2001],
              "%s with %s: the load cell got %s" % (chip, gain, m.got))

def test_shared():
    # A load cell on A and a filament sensor on B of one chip
    m = Machine("hx717", "A-128")
    filament = []
    m.sensor.add_client(lambda msg: filament.extend(r[1] for r in msg['data']),
                        channel='B')
    # Interleaved: the MCU says which channel a sample is of
    m.sensor.enable_interleave()
    chb, stale = hx71x.HX_TAG_CHB, hx71x.HX_TAG_STALE
    m.deliver([3000, 3001, chb | 77, stale | 5, 3002,
               chb | (-78 & hx71x.HX_VALUE_MASK)])
    check(m.got == [3000, 3001, 3002], "interleaved, load cell: %s" % (m.got,))
    check(filament == [77, -78], "interleaved, filament: %s" % (filament,))
    # One channel at a time: while the filament sensor has the chip on B,
    # nothing of it is a force
    del m.got[:], filament[:]
    m.sensor.disable_interleave()
    m.sensor.gain_channel = 4
    m.deliver([88, 89])
    check(m.got == [] and filament == [88, 89],
          "the chip on B: load cell %s, filament %s" % (m.got, filament))
    m.sensor.gain_channel = 1
    m.deliver([3003])
    check(m.got == [3003] and filament == [88, 89],
          "the chip on A again: load cell %s, filament %s" % (m.got, filament))

def test_explicit_a():
    # The clients that name A (stall detection) get A, whatever the config
    m = Machine("hx717", "B-64")
    seen = []
    m.sensor.add_client(lambda msg: seen.extend(r[1] for r in msg['data']),
                        channel='A')
    m.deliver([10, 11])
    check(seen == [] and m.got == [10, 11], "a client of A on a chip on B")

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == '__main__':
    main()
