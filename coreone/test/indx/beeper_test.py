#!/usr/bin/env python3
# The buzzer (klippy/extras/indx_beeper.py):
#
# - what the board gets for a beep: the tone and its volume, on and off at
#   the right times, each of them early enough, and off at the end
# - ENABLE, which is kept, TEST, NOW, and what is wrong
# - no pile of beeps, none after a shutdown, and an error of it does not
#   get to the print
# - a print of a file (the real klippy/extras/virtual_sdcard.py): its own
#   PAUSE, an error and its end beep, a pause or a cancel of somebody not
# - BEEPER is let in at any time, and the shipped configuration has it
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, os, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import configfile
from extras import indx_beeper, indx_gate
import sd_error_cancel_test as sd_test

FREQ = 168000000.
# How long before its time a command has to be at the board (MCU
# min_schedule_time)
MIN_SCHEDULE_TIME = .1

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class Gcmd:
    error = CommandError
    def __init__(self, printer, params):
        self.printer, self.params = printer, params
    def get_int(self, name, default=None, minval=None, maxval=None):
        value = self.params.get(name, default)
        if name in self.params and not minval <= value <= maxval:
            raise CommandError("%s=%s" % (name, value))
        return value
    def respond_info(self, msg, log=True):
        self.printer.said.append(msg)

# Klippy, the pins, the board and the saved variables in one
class Printer:
    config_error = command_error = CommandError
    def __init__(self, options="", saved=None):
        self.now, self.shutdown, self.fails = 50., False, False
        self.handlers, self.said, self.ran = {}, [], []
        self.config_callbacks, self.config_cmds, self.sent = [], [], []
        self.allVariables = saved
        fileconfig = configfile.ConfigFileReader().build_fileconfig(
            "[indx_beeper]\npin: PA0\n" + options, "printer.cfg")
        self.module = indx_beeper.load_config(
            configfile.ConfigWrapper(self, fileconfig, {}, "indx_beeper"))
        for callback in self.config_callbacks:
            callback()
        self.handlers["klippy:connect"]()
        self.now += 5.
    def get_printer(self):
        return self
    def get_reactor(self):
        return self
    def monotonic(self):
        return self.now
    def lookup_object(self, name, default=None):
        if name == 'save_variables' and self.allVariables is None:
            return default
        return self
    def is_shutdown(self):
        return self.shutdown
    def register_event_handler(self, event, callback):
        self.handlers[event] = callback
    def send_event(self, event):
        self.handlers[event]()
    def register_command(self, name, func, desc=None):
        check(name == "BEEPER", name)
        self.command = func
    def run_script_from_command(self, script):
        self.ran.append(script)
    def beeper(self, **params):
        self.command(Gcmd(self, params))
    # the pins and the board
    def lookup_pin(self, desc, can_invert=False):
        check(desc == "PA0" and can_invert, desc)
        return {'chip': self, 'pin': desc, 'invert': 0}
    def register_config_callback(self, callback):
        self.config_callbacks.append(callback)
    def alloc_command_queue(self):
        return None
    def estimated_print_time(self, eventtime):
        return eventtime - 40.
    def print_time_to_clock(self, print_time):
        return int(print_time * FREQ)
    seconds_to_clock = print_time_to_clock
    def request_move_queue_slot(self):
        pass
    def create_oid(self):
        return 7
    def add_config_cmd(self, cmd, is_init=False):
        self.config_cmds.append(cmd)
    def lookup_command(self, msg, cq=None):
        check(msg.startswith(("queue_digital_out ",
                              "set_digital_out_pwm_cycle ")), msg)
        self.queue_msg = msg
        return Command(self, msg.split()[0])
    # What the pin does: [(time from now, part of the period that it is
    # on)], after a look at the times
    def tones(self):
        now, res, last = self.now - 40., [], 0.
        for name, (oid, clock, on_ticks), minclock, reqclock in self.sent:
            check(name == "queue_digital_out" and oid == 7
                  and reqclock == clock and minclock <= clock, "a command")
            time = clock / FREQ
            check(time - max(now, minclock / FREQ) > MIN_SCHEDULE_TIME,
                  "a command is sent %.3f s before its time"
                  % (time - max(now, minclock / FREQ),))
            check(time > last, "the times go back")
            last = time
            res.append((round(time - now, 3),
                        round(on_ticks / (FREQ / 950.), 3)))
        self.sent = []
        return res

class Command:
    def __init__(self, printer, name):
        self.printer, self.name = printer, name
    def send(self, params, minclock=0, reqclock=0):
        if self.printer.fails:
            raise CommandError("the board is gone")
        self.printer.sent.append((self.name, params, minclock, reqclock))

NEEDS, DONE = indx_beeper.NEEDS_USER_EVENT, indx_beeper.DONE_EVENT
THREE = [(.25, .175), (.45, 0.), (.65, .175), (.85, 0.), (1.05, .175),
         (1.25, 0.)]

def test_beeps():
    p = Printer()
    check("config_digital_out oid=7 pin=PA0 value=0 default_value=0"
          " max_duration=0" in p.config_cmds
          and any([cmd.startswith("set_digital_out_pwm_cycle oid=7"
                                  " cycle_ticks=176842")
                   for cmd in p.config_cmds]),
          "the pin at the start: %s" % (p.config_cmds,))
    p.send_event(NEEDS)
    tones = p.tones()
    check(tones == THREE, "three beeps: %s" % (tones,))
    # The next one comes after it, and what would come too late does not
    p.send_event(DONE)
    tones = p.tones()
    check(tones == [(1.85, .175), (2.65, 0.)], "a beep after it: %s"
          % (tones,))
    p.send_event(NEEDS)
    check(not p.sent, "a pile of beeps: %s" % (p.sent,))
    p.now += 60.
    p.send_event(DONE)
    tones = p.tones()
    check(tones == [(.25, .175), (1.05, 0.)], "one long beep: %s" % (tones,))
    # Another volume
    p = Printer("volume: 1.0\n")
    p.send_event(DONE)
    check(p.tones()[0][1] == .5, "the full volume")
    print("ok   the beeps, one after the other")

def test_switch():
    p = Printer(saved={})
    p.beeper(ENABLE=0)
    check(p.ran == ["SAVE_VARIABLE VARIABLE=beeper_enabled VALUE=0"]
          and "does not beep" in p.said[-1], "off: %s, %s" % (p.ran, p.said))
    p.send_event(NEEDS)
    p.send_event(DONE)
    p.beeper(NOW=1)
    check(not p.sent and not p.module.get_status(0.)['enabled'],
          "it beeps when it is off")
    p.beeper(TEST=1)
    check(p.tones() == THREE, "a test while it is off")
    p.beeper(ENABLE=1)
    p.now += 60.
    p.beeper(NOW=1)
    check(p.tones() == THREE and p.module.get_status(0.)['enabled'], "on")
    p.beeper()
    check("The printer beeps when" in p.said[-1] and len(p.ran) == 2,
          "the report: %s" % (p.said,))
    # Kept over a restart, whatever the configuration says
    for saved, options, enabled in (({}, "", True),
                                    ({}, "enable: False\n", False),
                                    ({'beeper_enabled': 0}, "", False),
                                    ({'beeper_enabled': 1},
                                     "enable: False\n", True),
                                    ({'beeper_enabled': "x"}, "", True)):
        p = Printer(options, saved)
        status = p.module.get_status(0.)
        check(status['enabled'] == enabled and status['kept'],
              "saved %s, '%s': %s" % (saved, options, status))
    p = Printer()
    p.beeper(ENABLE=0)
    check(not p.ran and "forgotten" in p.said[-1]
          and not p.module.get_status(0.)['kept'],
          "without [save_variables]: %s" % (p.said,))
    for params in ({'ENABLE': 2}, {'TEST': -1}):
        try:
            p.beeper(**params)
            check(False, "%s was taken" % (params,))
        except CommandError:
            pass
    print("ok   ENABLE is kept, TEST and NOW")

def test_trouble():
    p = Printer()
    p.shutdown = True
    p.send_event(NEEDS)
    p.beeper(TEST=1)
    check(not p.sent, "a beep after a shutdown")
    p.shutdown, p.fails = False, True
    p.send_event(NEEDS)
    p.send_event(DONE)
    check(p.module.get_status(0.)['needs_user'] == 0, "it counts a failure")
    print("ok   nothing after a shutdown, and an error stays here")

def test_prints(sd_dir):
    for name, text in (("good.gcode", "G1 X1\nG1 X2\n"),
                       ("pause.gcode", "G1 X1\nPAUSE\nG1 X2\n"),
                       ("bad.gcode", "G1 X1\nFAIL\nG1 X2\n")):
        with open(os.path.join(sd_dir, name), "w") as f:
            f.write(text)
    def beeps(m):
        res = [e for e in m.printer.events if e.startswith("indx_beeper:")]
        m.printer.events = []
        return res
    def pause(m):
        m.pr.cmd_PAUSE(m.gcmd())
    m = sd_test.Machine(sd_dir)
    m.start("good.gcode")
    check(m.stats.state == "complete" and beeps(m) == [DONE],
          "a print that is done")
    # Its own pause, and its end after that
    m = sd_test.Machine(sd_dir)
    m.gcode.on_line = lambda line: line == "PAUSE" and pause(m)
    m.start("pause.gcode")
    check(m.stats.state == "paused" and beeps(m) == [NEEDS],
          "a pause in the file: %s" % (m.stats.state,))
    m.pr.send_resume_command()
    m.pr.is_paused = False
    m.reactor.run()
    check(m.stats.state == "complete" and beeps(m) == [DONE],
          "the end after that pause: %s" % (m.stats.state,))
    # An error, whatever its on_error_gcode does
    for cancel in (False, True):
        m = sd_test.Machine(sd_dir)
        m.gcode.on_line = lambda line: (cancel and line == "ON_ERROR"
                                        and m.cancel())
        m.start("bad.gcode")
        check(beeps(m) == [NEEDS], "an error, cancel %s" % (cancel,))
    # Somebody pauses or cancels it, between two lines of the file
    for act, state in ((pause, "paused"), (lambda m: m.sd.do_cancel(),
                                           "cancelled")):
        m = sd_test.Machine(sd_dir)
        real, done = m.reactor.pause, []
        def wait(waketime):
            if m.gcode.ran == ["G1 X1"] and not done:
                done.append(1)
                # (do_pause waits for the print, which is on the stack
                # below here)
                timer, m.sd.work_timer = m.sd.work_timer, None
                m.sd.must_pause_work, m.sd.paused_by_file = True, (
                    m.sd.cmd_from_sd)
                act(m)
                m.sd.work_timer = timer
            return real(waketime)
        m.reactor.pause = wait
        m.gcode.mutex.busy = 0
        def busy(line):
            if line == "G1 X1":
                m.gcode.mutex.busy = 3
        m.gcode.on_line = busy
        m.start("good.gcode")
        check(done and m.stats.state == state and not beeps(m),
              "somebody's: '%s', wanted '%s'" % (m.stats.state, state))
    print("ok   a print beeps for its own pause, an error and its end, and"
          " not for what somebody does")

def test_config():
    check(indx_gate.build_rules(8)["BEEPER"][0] == indx_gate.FREE,
          "the rule of BEEPER")
    with open(os.path.join(REPO_DIR, "coreone", "config",
                           "machine-common.cfg")) as f:
        check("\n[indx_beeper]\npin: PA0\n" in f.read(),
              "the configuration has no buzzer")
    print("ok   the rule and the configuration")

def main():
    logging.disable(logging.CRITICAL)
    test_beeps()
    test_switch()
    test_trouble()
    with tempfile.TemporaryDirectory() as sd_dir:
        test_prints(sd_dir)
    test_config()
    print("PASSED")

if __name__ == "__main__":
    main()
