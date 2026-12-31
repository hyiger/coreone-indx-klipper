#!/usr/bin/env python3
# The target of the nozzle while klippy's main thread is away (#548)
#
# The heater of the INDX head has no target once the main thread has not
# looked after it for 5s (MAX_MAINTHREAD_TIME of heaters.py), and it gets
# none back before that thread is back.  The time of a status report can
# not say that alone: it follows the 32-bit clock of the micro-controller
# from the answers to clock queries, which the main thread asks for, and
# with the 168MHz of the xBuddy it is 2^31 ticks back 12.8s after the
# last answer.
#
# This runs klippy's own ClockSync, the stats() and temperature_callback()
# of its Heater and IndxHeaterControl of indx_head.py against a
# micro-controller of 168MHz that reports every 0.1s, in a time of its own.
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys, threading

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import clocksync
from extras import heaters, indx_head

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# The clock of the xBuddy (CONFIG_CLOCK_FREQ of coreone/.config)
CLOCK_FREQ = 168000000
# How long the micro-controller had run when klippy connected (its clock
# is past 32 bits)
UPTIME = 1000.
# A query of the clock, from the host and back
ROUND_TRIP_TIME = 0.0004
# How often the head reports, and how old a report is when it arrives
REPORT_TIME = 0.1
REPORT_AGE = 0.002
# The main thread asks for the clock and looks after the heaters about
# once a second
MAIN_TIME = 1.
TARGET = 215.
LIMIT = heaters.MAX_MAINTHREAD_TIME

# A reactor whose time is the test's
class Reactor:
    NOW, NEVER = 0., 9999999999999999.
    def __init__(self):
        self.now = 50.
    def monotonic(self):
        return self.now
    def register_timer(self, callback, waketime=NEVER):
        return callback
    def update_timer(self, timer, waketime):
        pass
    def pause(self, waketime):
        self.now = max(self.now, waketime)
        return self.now

# The connection to the micro-controller, as far as ClockSync uses it
class Serial:
    def __init__(self, reactor):
        self.reactor = reactor
        self.msgparser = self
        self.handlers = {}
    def get_constant_float(self, name):
        return {'CLOCK_FREQ': float(CLOCK_FREQ)}[name]
    def get_msgparser(self):
        return self
    def create_command(self, msgformat):
        return msgformat
    def alloc_command_queue(self):
        return None
    def register_response(self, callback, name):
        self.handlers[name] = callback
    def set_clock_est(self, freq, conv_time, conv_clock, last_clock):
        pass
    # The clock of the micro-controller, "age" seconds ago
    def clock(self, age=0.):
        return int((self.reactor.now - age + UPTIME) * CLOCK_FREQ)
    def send_with_response(self, msg, response):
        clock = self.clock()
        return {'high': clock >> 32, 'clock': clock & 0xffffffff,
                '#sent_time': self.reactor.now - .5 * ROUND_TRIP_TIME,
                '#receive_time': self.reactor.now + .5 * ROUND_TRIP_TIME}
    def raw_send(self, cmd, minclock, reqclock, cmd_queue):
        self.handlers['clock'](self.send_with_response(cmd, 'clock'))

# The micro-controller as indx_head.py and heaters.py see it (the
# wrappers of mcu.py)
class Mcu:
    def __init__(self, sync):
        self.clock32_to_clock64 = sync.clock32_to_clock64
        self.clock_to_print_time = sync.clock_to_print_time
        self.estimated_print_time = sync.estimated_print_time

class Printer:
    def is_shutdown(self):
        return False

class Head:
    def __init__(self, reactor, mcu):
        self.reactor, self.mcu = reactor, mcu
        self.target = None
    def note_heater_target(self, target_temp):
        self.target = target_temp
        return 0.

class Machine:
    def __init__(self):
        self.reactor = Reactor()
        self.serial = Serial(self.reactor)
        self.sync = clocksync.ClockSync(self.reactor)
        self.sync.connect(self.serial)
        self.mcu = Mcu(self.sync)
        self.head = Head(self.reactor, self.mcu)
        # The heater of the nozzle, with a target
        self.heater = heater = object.__new__(heaters.Heater)
        heater.printer, heater.short_name = Printer(), "nozzle"
        heater.mcu_pwm = indx_head.IndxHeaterPin(self.head)
        heater.control = indx_head.IndxHeaterControl(self.head, heater)
        heater.lock = threading.Lock()
        heater.verify_mainthread_time = -999.
        heater.target_temp = TARGET
        heater.last_temp = heater.smoothed_temp = 200.
        heater.last_temp_time = heater.next_pwm_time = 0.
        heater.last_pwm_value, heater.min_pwm_change = 0., 0.05
        heater.pwm_delay, heater.inv_smooth_time = 0.3, 1.
        heater.min_extrude_temp, heater.can_extrude = 170., True
        # (from here on the time goes in steps of one report)
        self.start, self.steps = self.reactor.now, 0
    # What the timers of the main thread do when it has its turn
    def main_thread(self):
        eventtime = self.reactor.monotonic()
        self.sync._get_clock_event(eventtime)
        self.heater.stats(eventtime)
    # A status report of the head arrives, as in _handle_status() of
    # indx_head.py.  Returns the target that the head is given with it.
    def report(self):
        clock = self.serial.clock(REPORT_AGE) & 0xffffffff
        mcu_clock = self.mcu.clock32_to_clock64(clock)
        read_time = self.mcu.clock_to_print_time(mcu_clock)
        self.heater.temperature_callback(read_time, 200.)
        return self.head.target
    # The time goes on, with a main thread that is there or not.  Returns
    # the target of each report, with the time since this began
    def run(self, seconds, main_thread):
        targets = []
        per_main = int(round(MAIN_TIME / REPORT_TIME))
        for i in range(1, int(round(seconds / REPORT_TIME)) + 1):
            self.steps += 1
            self.reactor.now = self.start + self.steps * REPORT_TIME
            if main_thread and not i % per_main:
                self.main_thread()
            targets.append((i * REPORT_TIME, self.report()))
        return targets

def describe(targets):
    out, last = [], None
    for since, target in targets:
        if target != last:
            out.append("%.0f from %.1fs" % (target, since))
            last = target
    return ", ".join(out)

# A machine whose main thread was there until now, with a nozzle that has
# its target
def heating():
    m = Machine()
    m.main_thread()
    targets = m.run(3., True)
    check(all(target == TARGET for since, target in targets),
          "a main thread that is there: the targets of the nozzle are %s"
          % (describe(targets),))
    return m

# What the head is given while the main thread is away: its target for 5s
# (half a report around that is either), and none from then on
def check_away(what, targets):
    check(all(target == (TARGET if since < LIMIT else 0.)
              for since, target in targets
              if abs(since - LIMIT) > .5 * REPORT_TIME),
          "%s: the targets of the nozzle are %s" % (what, describe(targets)))

# The main thread stays away for a minute: the clock of a report wraps
# twice in that time, and the nozzle must not heat in any of it
def test_away():
    m = heating()
    check_away("a main thread that is away for 60s", m.run(60., False))

# The main thread comes back, before and after the first wrap: the
# nozzle has its target again with the next report
def test_back():
    for stall in (8., 20.):
        m = heating()
        check_away("a main thread that is away for %.0fs" % (stall,),
                   m.run(stall, False))
        targets = m.run(3., True)
        # (the timers of the main thread have their turn after a second)
        check(all(target == (TARGET if since >= MAIN_TIME else 0.)
                  for since, target in targets),
              "a main thread that is back after %.0fs: the targets of the"
              " nozzle are %s" % (stall, describe(targets)))

# The time of a report alone is enough, as it was: in klippy's batch
# mode the micro-controller has no estimate (mcu.py gives 0 there)
def test_report_time():
    m = heating()
    m.mcu.estimated_print_time = lambda eventtime: 0.
    main_time = m.heater.verify_mainthread_time
    m.heater.temperature_callback(main_time - 1., 200.)
    check(m.head.target == TARGET, "a report from before the limit: %s"
          % (m.head.target,))
    m.heater.temperature_callback(main_time + 1., 200.)
    check(m.head.target == 0., "a report from after the limit: %s"
          % (m.head.target,))

def main():
    for test in (test_away, test_back, test_report_time):
        test()
        print("ok   %s" % (test.__name__,))

if __name__ == "__main__":
    main()
