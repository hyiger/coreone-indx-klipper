#!/usr/bin/env python3
# The fans of a print that are only told of ([indx_fan_watch],
# klippy/extras/indx_fan_watch.py): print, dock, chamber and filter fan,
# with the head, the extension board and the tachometer of the dock fan
# played to it, and the print job of the real tool changer:
#
# - one that is on and stands still for ten seconds, in one piece or in
#   several, gives one message in a print of a file or of a host, and the
#   print goes on; the next print is told again;
# - not for the print fan below full power, where the head can not read it,
#   not for a fan that starts or that turns slowly, not for a single wrong
#   reading, and not by one that is old: of the head, of the board, or from
#   before the fan was switched on;
# - not without a print, in its pause, in the self-tests, and not for a fan
#   that the printer does not have;
# - `stopped` has the fans that stand still now.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import indx_fan_watch
import print_job_test

def check(cond, what):
    if not cond:
        raise AssertionError(what)

# The head (hal_tim.cpp of its firmware): it reads the print fan at full
# power only, and gives it two seconds before it says that it stands
class Head:
    def __init__(self):
        self.mcu = self
        self.state, self.reports, self.frozen = "ready", 100, False
        self.speed, self.stopped, self.full_since = 0., False, None
        self.last = None
        self.report(0.)
    def is_fileoutput(self):
        return False
    def report(self, now):
        if self.frozen:
            return
        full = self.speed > .98
        if not full:
            self.full_since = None
        elif self.full_since is None:
            self.full_since = now
        since = now - self.full_since if full else 0.
        rpm = 8000 if since > 1. and not self.stopped else 0
        self.reports += 1
        self.last = {'print_fan_speed': self.speed, 'print_fan_rpm': rpm,
                     'print_fan_ok': not full or rpm > 0 or since < 2.}
    def get_status(self, eventtime):
        return dict(self.last, state=self.state, status_reports=self.reports)

# The extension board: two chamber fans and the one of the filter, read
# every five seconds
class Board:
    def __init__(self):
        self.rpm, self.last = [1500, 1500, 741], None
        self.state, self.pending, self.busy = "ready", False, False
        self.status_time, self.next = None, 0.
    def report(self, now):
        if now >= self.next and not self.busy:
            self.next, self.status_time = now + 5., now
            self.last = list(self.rpm)
    def get_status(self, eventtime):
        res = {'state': self.state, 'outputs_pending': self.pending}
        if self.last is not None:
            res['fan_rpm'] = list(self.last)
        return res

class Fan:
    def __init__(self, rpm=None):
        self.speed, self.rpm = 0., rpm
    def get_status(self, eventtime):
        return {'speed': self.speed, 'rpm': self.rpm}

ALL = ("fan", "fan_generic dock_fan", "fan_generic chamber_fans",
       "fan_generic filtration_fan", "stock_extension")

class Printer(print_job_test.Machine):
    NOW, NEVER = 0., 9e99
    def __init__(self, parts=ALL):
        self.handlers, self.timer, self.said = {}, None, []
        self.shutdown = False
        print_job_test.Machine.__init__(self)
        self.head, self.board = Head(), Board()
        self.selftest = type("Selftest", (), {'running': False})()
        self.reactor.NOW, self.reactor.NEVER = self.NOW, self.NEVER
        self.reactor.register_timer = self.register_timer
        self.objects.update({
            'gcode': self, 'indx_head': self.head,
            'indx_toolchanger': self.changer, 'indx_selftest': self.selftest})
        found = {name: Fan() for name in ALL[:4]}
        found["fan_generic dock_fan"].rpm = 4000.
        found["stock_extension"] = self.board
        self.objects.update({name: found[name] for name in parts})
        self.module = indx_fan_watch.load_config(self)
        self.handlers["klippy:ready"]()
    # klippy, and the section of the configuration
    def get_printer(self):
        return self
    def get_name(self):
        return "indx_fan_watch"
    def get_reactor(self):
        return self.reactor
    def load_object(self, config, name):
        return self.objects[name]
    def register_event_handler(self, event, callback):
        self.handlers[event] = callback
    def register_timer(self, callback, waketime):
        self.timer, self.waketime = callback, waketime
    def is_shutdown(self):
        return self.shutdown
    def send_event(self, event, *params):
        print_job_test.Machine.send_event(self, event, *params)
        if event in self.handlers:
            self.handlers[event](*params)
    def respond_info(self, msg, log=True):
        check(';' not in msg, msg)
        self.said.append(msg)
    # The fans, their speed and what is said of them
    def fan(self, name, speed):
        if name == "fan":
            self.head.speed = speed
        self.objects[name].speed = speed
    def print_file(self):
        self.objects['print_stats'].start()
        self.look()
    def print_host(self):
        self.host_print('start')
        self.host_streams()
    def set_state(self, state):
        self.objects['pause_resume'].is_paused = state == "paused"
        self.objects['print_stats'].state = state
        self.look()
    def play(self, seconds, each=None):
        start, before, first = self.reactor.now, len(self.said), None
        for i in range(int(seconds * 10. + .5)):
            self.reactor.now += .1
            if each is not None:
                each(self.reactor.now - start)
            self.head.report(self.reactor.now)
            self.board.report(self.reactor.now)
            while self.waketime <= self.reactor.now:
                self.waketime = self.timer(self.reactor.now)
            if first is None and len(self.said) > before:
                first = self.reactor.now - start
        return first
    def took(self):
        said, self.said = self.said, []
        return said
    def stopped(self):
        return self.module.get_status(0.)['stopped']

def quiet(p, seconds, what, each=None):
    p.play(seconds, each)
    said = p.took()
    check(not said and not p.stopped(), "%s: %s, %s"
          % (what, said, p.stopped()))

# How each of them stops, and turns again
def stop(p, name, stopped=True):
    if name == "print":
        p.head.stopped = stopped
    elif name == "dock":
        p.objects["fan_generic dock_fan"].rpm = 0. if stopped else 4000.
    else:
        p.board.rpm[{'chamber': 1, 'filter': 2}[name]] = 0 if stopped else 900

SECTIONS = {'print': "fan", 'dock': "fan_generic dock_fan",
            'chamber': "fan_generic chamber_fans",
            'filter': "fan_generic filtration_fan"}
WORDS = {'print': "The print fan isn't", 'dock': "The dock fan isn't",
         'chamber': "A chamber fan isn't", 'filter': "The filter fan isn't"}

def test_stopped():
    for name, section in SECTIONS.items():
        for kind in ("file", "host"):
            what = "the %s fan in a %s's print" % (name, kind)
            p = Printer()
            for each in SECTIONS.values():
                p.fan(each, 1.)
            getattr(p, "print_" + kind)()
            quiet(p, 300., what + ", turning")
            stop(p, name)
            when = p.play(60.)
            said = p.took()
            check(9.9 <= when <= 20. and len(said) == 1
                  and WORDS[name] in said[0]
                  and "The print continues" in said[0]
                  and p.stopped() == [name] and p.look()[2] == "printing"
                  and not p.ran, "%s: after %s s: %s, %s"
                  % (what, when, said, p.stopped()))
            # Once in a print, also when it turned meanwhile
            stop(p, name, False)
            p.play(20.)
            check(not p.stopped(), "%s: turns again" % (what,))
            stop(p, name)
            p.play(60.)
            check(not p.took() and p.stopped() == [name],
                  "%s: told twice" % (what,))
    # A pause keeps it, the way on looks again, and the next print is told
    p.set_state("printing")
    p = Printer()
    p.fan("fan_generic dock_fan", 1.)
    p.print_file()
    stop(p, "dock")
    p.play(30.)
    p.set_state("paused")
    p.play(30.)
    check(len(p.took()) == 1 and p.stopped() == ["dock"], "in the pause")
    p.set_state("printing")
    check(not p.stopped(), "after the pause")
    p.play(30.)
    check(not p.took() and p.stopped() == ["dock"], "still not turning")
    p.set_state("complete")
    check(not p.stopped(), "after the print")
    p.play(60.)
    check(not p.took(), "after the print: a message")
    p.print_file()
    when = p.play(60.)
    check(when and when > 14.9 and len(p.took()) == 1,
          "the next print: after %s s" % (when,))

# The print fan at full power, in pieces: they add up
def test_pieces():
    p = Printer()
    p.print_file()
    stop(p, "print")
    def pieces(t):
        p.fan("fan", 1. if t % 10. < 6. else .3)
    when = p.play(60., pieces)
    said = p.took()
    check(when and 20. < when < 40. and len(said) == 1,
          "in pieces: after %s s, %s" % (when, said))
    # (one that turns in between is no fan that stands)
    p = Printer()
    p.print_file()
    p.fan("fan", 1.)
    def now_and_then(t):
        p.head.stopped = t % 9. < 7.
    quiet(p, 300., "a fan that turns now and then", now_and_then)

def test_no_alarm():
    p = Printer()
    p.print_file()
    stop(p, "print")
    p.fan("fan", .5)
    quiet(p, 60., "the print fan at half power")
    def short(t):
        p.fan("fan", 1. if t % 5. < 1.9 else 0.)
    quiet(p, 60., "less than two seconds", short)
    p.fan("fan", 0.)
    for name in ("dock", "chamber", "filter"):
        stop(p, name)
    quiet(p, 60., "fans that are off")
    # A slow one turns (741 rpm: the filter at 16 %)
    p = Printer()
    p.print_file()
    p.fan("fan_generic filtration_fan", .16)
    quiet(p, 60., "a slow fan")
    # What the board told before the fan was on, and one that is still
    # starting
    p = Printer()
    p.print_file()
    p.board.rpm = [0, 0, 0]
    p.play(4.9)
    p.board.rpm = [1500, 1500, 741]
    p.fan("fan_generic chamber_fans", 1.)
    quiet(p, 60., "a reading from before")
    # A single wrong reading, also one that stays for a minute because the
    # bed is probed
    def wrong(t):
        p.board.rpm[0] = 0 if 20. < t < 25. else 1500
    quiet(p, 60., "a wrong reading", wrong)
    p.board.rpm[0] = 0
    p.play(5.)
    p.board.busy = True
    quiet(p, 60., "a reading that is old")
    p.board.rpm[0], p.board.busy = 1500, False
    quiet(p, 60., "read again")
    # A head or a board that does not answer
    p = Printer()
    p.print_file()
    p.fan("fan", 1.)
    stop(p, "print")
    p.play(5.)
    p.head.frozen = True
    quiet(p, 60., "no report of the head")
    p.head.frozen, p.head.state = False, "error"
    quiet(p, 60., "a head that isn't ready")
    p.fan("fan", 0.)
    p.fan("fan_generic chamber_fans", 1.)
    stop(p, "chamber")
    p.board.state = "error"
    quiet(p, 60., "a board that isn't ready")
    p.board.state, p.board.pending = "ready", True
    quiet(p, 60., "a board that doesn't have the speed yet")
    # Without a print, and in the self-test
    p = Printer()
    for name, section in SECTIONS.items():
        p.fan(section, 1.)
        stop(p, name)
    quiet(p, 60., "no print")
    p.print_file()
    p.selftest.running = True
    quiet(p, 60., "the self-test")
    p.shutdown = True
    p.selftest.running = False
    p.play(10.)
    check(not p.took() and p.waketime == p.NEVER, "a shutdown")

def test_parts():
    p = Printer(("fan", "fan_generic chamber_fans"))
    check(p.module.get_status(0.) == {'fans': ["print"], 'stopped': []},
          "no board: %s" % (p.module.get_status(0.),))
    p.print_file()
    p.fan("fan_generic chamber_fans", 1.)
    quiet(p, 60., "no board")
    p = Printer(ALL[:3] + ("stock_extension",))
    status = p.module.get_status(0.)
    check(status['fans'] == ["print", "dock", "chamber"], "no filter")
    # (what a client has seen must not change under it)
    status['stopped'].append("print")
    check(not p.stopped(), "get_status gives its own list away")

# A fan that can not be read stops nothing
def test_error():
    p = Printer()
    p.print_file()
    p.fan("fan_generic dock_fan", 1.)
    stop(p, "dock")
    get_status, p.head.get_status = p.head.get_status, None
    p.play(5.)
    p.head.get_status = get_status
    check(p.play(60.) and len(p.took()) == 1, "after an error")

def main():
    for test, what in (
            (test_stopped, "a fan that stopped: one message in a print"),
            (test_pieces, "the print fan at full power, in pieces"),
            (test_no_alarm, "what is no fan that stands"),
            (test_parts, "the fans that a printer has"),
            (test_error, "an error while they are read")):
        test()
        print("ok   %s" % (what,))
    print("PASSED")

if __name__ == '__main__':
    main()
