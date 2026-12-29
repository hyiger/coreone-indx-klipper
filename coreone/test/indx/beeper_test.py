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
# - a question or an instruction that comes after the printer has worked
#   beeps once, when it is at rest; one that comes at once does not, nor
#   one that is only shown again or that gets the three beeps already.
#   With the real macros: a load, an unload, a change, a cold pull, the
#   calibration, the self-test, the setup and M600
# - BEEPER is let in at any time, and the shipped configuration has it
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, os, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import configfile
from extras import indx_beeper, indx_gate
import calibration_buttons_test as runner
import print_change_test, selftest_macros_test, setup_macros_test
import soft_filament_test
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
    def __init__(self, options="", saved=None, started=False):
        self.now, self.shutdown, self.fails = 50., False, False
        self.handlers, self.said, self.ran = {}, [], []
        # What of a command runs, and until when the head moves
        self.runs, self.moves_end = False, 0.
        self.timer = self.waketime = self.output = None
        self.config_callbacks, self.config_cmds, self.sent = [], [], []
        self.allVariables = saved
        fileconfig = configfile.ConfigFileReader().build_fileconfig(
            "[indx_beeper]\npin: PA0\n" + options, "printer.cfg")
        self.module = indx_beeper.load_config(
            configfile.ConfigWrapper(self, fileconfig, {}, "indx_beeper"))
        for callback in self.config_callbacks:
            callback()
        self.handlers["klippy:connect"]()
        self.handlers["klippy:ready"]()
        if not started:
            self.wait(60.)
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
    NEVER = 9999999999999999.
    def register_timer(self, callback, waketime):
        check(self.timer is None, "two timers")
        self.timer, self.waketime = callback, waketime
    def wait(self, seconds):
        end = self.now + seconds
        while self.waketime <= end:
            self.now = max(self.now, self.waketime)
            self.waketime = self.timer(self.now)
        self.now = max(self.now, end)
    # the g-code and the moves
    def get_mutex(self):
        return self
    def test(self):
        return self.runs
    def register_output_handler(self, callback):
        self.output = callback
    def check_busy(self, eventtime):
        return (self.estimated_print_time(self.moves_end),
                self.estimated_print_time(eventtime),
                self.moves_end - eventtime < 2.)
    # A command that takes so long, with a prompt at its end (lines of it)
    def command_of(self, seconds, *lines):
        self.runs = True
        self.wait(seconds)
        self.prompt(*lines)
        self.runs = False
    def prompt(self, *lines):
        for line in lines:
            self.output("// action:prompt_" + line)
    # How often it asked since the last look, in the seconds from now on
    def questions(self, seconds=5.):
        self.wait(seconds)
        count = self.module.get_status(self.now)['question']
        res, self.asked = count - getattr(self, "asked", 0), count
        return res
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
# (the full volume is a pin that is on for half of each period)
THREE = [(.25, .5), (.45, 0.), (.65, .5), (.85, 0.), (1.05, .5), (1.25, 0.)]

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
    check(tones == [(1.85, .5), (2.65, 0.)], "a beep after it: %s"
          % (tones,))
    p.send_event(NEEDS)
    check(not p.sent, "a pile of beeps: %s" % (p.sent,))
    p.now += 60.
    p.send_event(DONE)
    tones = p.tones()
    check(tones == [(.25, .5), (1.05, 0.)], "one long beep: %s" % (tones,))
    # Another volume
    p = Printer("volume: 0.35\n")
    p.send_event(DONE)
    check(p.tones()[0][1] == .175, "a lower volume")
    print("ok   the beeps, one after the other")

def test_switch():
    p = Printer(saved={})
    p.beeper(ENABLE=0)
    check(p.ran == ["SAVE_VARIABLE VARIABLE=beeper_enabled VALUE=0"]
          and "doesn't beep" in p.said[-1], "off: %s, %s" % (p.ran, p.said))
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
    # What can't be saved is not shown as if it was (#519)
    p = Printer(saved={})
    def refuse(script):
        raise CommandError("Unable to save variable")
    p.run_script_from_command = refuse
    try:
        p.beeper(ENABLE=0)
        check(False, "ENABLE=0 was not saved, and nobody is told")
    except CommandError:
        check(p.module.get_status(0.)['enabled'], "off, and not saved")
    print("ok   ENABLE is kept, TEST and NOW")

QUESTION = ("begin Load tool 1", "text Did it come out?",
            "footer_button Yes|_DONE LOAD=4|primary", "show")

def test_question():
    p = Printer()
    # A command that took a while, and the pattern of the beep
    p.command_of(20., *QUESTION)
    check(not p.sent, "it beeps before a print could have stopped")
    while not p.sent and p.now < 200.:
        p.wait(p.waketime - p.now)
    tones = p.tones()
    check(tones == [(.25, .5), (.45, 0.)], "one short beep: %s" % (tones,))
    check(p.questions(60.) == 1 and not p.sent, "it beeps again")
    # The same prompt again, also after a move: M600.  Another text of it,
    # at once: a spool that is held to the reader
    p.command_of(20., *QUESTION)
    check(p.questions() == 0, "a prompt that is shown again beeps")
    p.command_of(.1, *(("begin PLA in tool 1",) + QUESTION[1:]))
    check(p.questions() == 0, "a prompt with another text beeps")
    # ... and the same question, once the first one was answered
    p.command_of(.1, "end")
    p.command_of(20., *QUESTION)
    check(p.questions() == 1, "the same question after an answer")
    # Pages that somebody clicks through, and what comes with nothing to
    # wait for
    for seconds in (.05, .2, 1., 2.):
        p.command_of(seconds, "end", *QUESTION)
        check(p.questions() == 0, "a page after %.1f s beeps" % (seconds,))
    p.prompt("end")
    p.prompt(*QUESTION)
    check(p.questions() == 0, "a prompt of a printer at rest beeps")
    # The moves that are left count: it beeps when the head is there
    p.prompt("end")
    p.command_of(.1, *QUESTION)
    p.moves_end = p.now + 6.
    check(p.questions(5.5) == 0, "it beeps while the head moves")
    check(p.questions(3.) == 1, "no beep when the head is there")
    # Answered before it could beep
    p.prompt("end")
    p.command_of(20., *(QUESTION + ("end",)))
    check(p.questions() == 0, "a question that was answered beeps")
    # In a print that goes on, like that of a full waste bin
    p.runs = True
    p.wait(100.)
    p.prompt(*QUESTION)
    check(p.questions(8.) == 0 and p.questions(8.) == 1
          and p.questions(60.) == 0, "a question in a print")
    p.runs = False
    check(p.questions() == 0, "it beeps again after that print")
    check(p.module.get_status(0.)['needs_user'] == 0, "three beeps")
    print("ok   a question beeps once the printer has worked and waits")

def test_question_and_stop():
    # The prompt of a print that stopped by itself: the three beeps, which
    # come right after it (or by NOW, as the plate of a print for later)
    for stop in (lambda p: p.send_event(NEEDS), lambda p: p.beeper(NOW=1)):
        p = Printer()
        p.command_of(60.3, *QUESTION)
        # (a look at the printer comes in between)
        p.wait(.4)
        stop(p)
        check(p.questions() == 0
              and p.module.get_status(0.)['needs_user'] == 1,
              "the prompt of a print that stopped")
    # Off, on, and after a shutdown
    p = Printer()
    p.beeper(ENABLE=0)
    p.command_of(20., *QUESTION)
    check(p.questions() == 0 and not p.sent, "it is off")
    p.beeper(ENABLE=1)
    check(p.questions() == 0, "an old question beeps")
    p.prompt("end")
    p.command_of(20., *QUESTION)
    p.shutdown = True
    check(p.questions() == 0, "a question after a shutdown")
    # The setup and the calibration go on after a restart, some seconds
    # after it: somebody has waited for that
    for seconds, count in ((5.1, 1), (9.1, 1), (30., 0)):
        p = Printer(started=True)
        p.wait(seconds)
        p.command_of(.1, *QUESTION)
        check(p.questions() == count, "%.0f s after a start" % (seconds,))
    print("ok   not with the three beeps, but after a restart")

def test_ask():
    # With no prompt: an unload, also as a part of something longer
    p = Printer()
    p.runs = True
    for i in range(3):
        p.wait(30.)
        p.beeper(ASK=1)
    check(p.questions(30.) == 0, "it beeps before all is done")
    p.runs = False
    check(p.questions() == 1, "ASK=1")
    p.beeper(ASK=1)
    check(p.questions() == 0, "ASK=1 at rest")
    p.runs = True
    p.wait(10.)
    p.send_event(indx_beeper.ASKS_EVENT)
    p.runs = False
    check(p.questions() == 1, "a module that asks")
    print("ok   what asks without a prompt")

# How long the printer needs for what the macros send (s).  G1 is only
# queued: M400 waits for it
TIMES = {'G28': 15., 'INDX_PICK_TOOL': 6., 'P0': 5., 'G12': 4., 'G4': 5.,
         'M109': 30., 'TEMPERATURE_WAIT': 60., 'FORCE_MOVE': 2.,
         'INDX_CLEAN_NOZZLE': 10., 'COREXY_HOME_CALIBRATE': 200.,
         'INDX_DOCK_CALIBRATE': 8., 'INDX_DOCK_ACCEPT': 10.,
         'INDX_SELFTEST': 60., 'INDX_SETUP_DETECT': 6., 'PAUSE': 3.}
MOVE_TIME = 2.
RESPOND = 'RESPOND TYPE=command MSG="action:prompt_'

# The real macros (printer: the stand-in for klippy that runs them), and
# the beeper that listens
class Listener(dict):
    def __init__(self, printer):
        dict.__init__(self, printer.on)
        self.beeper, self.printer = Printer(), printer
        printer.on = self
        printer.status['indx_beeper'] = runner.Status(enabled=True)
    def __contains__(self, name):
        return True
    def __getitem__(self, name):
        return lambda printer: self.ran(name, printer)
    def ran(self, name, printer):
        line, p = printer.ran[-1], self.beeper
        if name in TIMES:
            p.wait(max(p.moves_end - p.now, 0.) + TIMES[name])
        elif name in ("G1", "G750"):
            p.moves_end = max(p.moves_end, p.now) + MOVE_TIME
        elif name == "M400":
            p.wait(max(p.moves_end - p.now, 0.))
        elif name == "BEEPER":
            p.beeper(**{param.split("=")[0]: int(param.split("=")[1])
                        for param in line.split()[1:]})
        elif line.startswith(RESPOND):
            p.prompt(line[len(RESPOND):-1])
        if dict.__contains__(self, name):
            dict.__getitem__(self, name)(printer)
    # Somebody sends that: how often it asks then
    def send(self, command):
        self.beeper.runs = True
        self.printer.run(command)
        self.beeper.runs = False
        return self.beeper.questions(20.)

def walk(printer, *steps):
    listener = Listener(printer)
    for command, count in steps:
        asked = listener.send(command)
        check(asked == count, "%s: %d beeps, not %d; %s"
              % (command, asked, count, printer.ran[-12:]))
    check(listener.beeper.module.get_status(0.)['needs_user'] == 0,
          "three beeps")
    return listener

def make():
    printer = soft_filament_test.make(False)
    printer.status['indx_model']['pause_park'] = [125., 190.]
    printer.status['indx_filament_sensors'] = runner.Status(
        state="ok", filament_detected=[True] * 8, enabled=[True] * 8,
        sensors=["filament"] * 8)
    return printer

def test_macros():
    walk(make(),
         ("LOAD_FILAMENT TOOL=1 FILAMENT=PLA", 1), ("_LOAD_FILAMENT_RUN", 1),
         ("_LOAD_FILAMENT_AGAIN", 1), ("_LOAD_FILAMENT_DONE", 0),
         ("UNLOAD_FILAMENT TOOL=1", 1), ("UNLOAD_ALL", 1),
         ("PURGE_FILAMENT TOOL=1", 0))
    walk(make(),
         ("CHANGE_FILAMENT TOOL=1", 1), ("_CHANGE_FILAMENT_LOAD", 1),
         ("_LOAD_FILAMENT_ABORT", 0), ("CHANGE_ALL", 1),
         ("_CHANGE_ALL_LOAD", 1))
    # (the offer comes right after the hand, at rest)
    printer = make()
    printer.status['filaments'].loaded[1] = "---"
    walk(printer,
         ("_AUTOLOAD_OFFER TOOL=1", 0),
         ("_AUTOLOAD_LOAD TOOL=1 FILAMENT=PLA", 1))
    walk(make(),
         ("COLD_PULL TOOL=1", 0), ("_COLD_PULL_PICK", 1),
         ("_COLD_PULL_FILAMENT", 0), ("_COLD_PULL_FLUSH", 1),
         ("_COLD_PULL_PURGE", 1), ("_COLD_PULL_PACK", 1),
         ("_COLD_PULL_PULL", 1), ("_COLD_PULL_DOCK", 1),
         ("_COLD_PULL_FINISH", 0))
    print("ok   a load, an unload, a change and a cold pull")

def test_setup_macros():
    printer = runner.dock_printer()
    walk(printer,
         ("CALIBRATE_PRINTER", 0), ("_CAL_LIST", 0),
         ("_CAL_GO STEP=home", 0), ("_CAL_HOME_FIND", 1),
         ("_CAL_HOME_MEASURE", 1), ("_CAL_DOCKS_START MISSING=0", 1),
         ("_CAL_DOCK_MEASURE", 1), ("_CAL_DOCK_SKIP", 0),
         ("CALIBRATE_PRINTER", 0), ("_CAL_STOP", 0))
    # A step that ends with an error: what tells it comes right after it
    # and is short itself
    def fails(printer):
        printer._refuse("no corner")
    printer = runner.Printer(on={'COREXY_HOME_CALIBRATE': fails})
    listener = walk(printer, ("_CAL_GO STEP=home", 0))
    beeper = listener.beeper
    beeper.runs = True
    try:
        printer.run("_CAL_HOME_MEASURE")
        check(False, "no error")
    except runner.Refused:
        pass
    printer.run(printer.macros["DELAYED _CAL_WATCH"])
    beeper.runs = False
    check(beeper.questions() == 1, "a step that did not work")
    # The self-test and the setup: nothing moves there
    walk(selftest_macros_test.make(), ("SELFTEST_PRINTER", 0),
         ("_ST_RUN", 1), ("_ST_HEAT_ASK", 0), ("_ST_RESULT", 0))
    walk(setup_macros_test.make(), ("SETUP_PRINTER", 0),
         ("_SETUP_START", 1), ("_SETUP_PARTS", 1), ("_SETUP_CALIBRATE", 0))
    print("ok   the calibration, the self-test and the setup")

def test_filament_change():
    # M600 of somebody: the unload, and what came out.  Shown again with
    # the nozzle back in the bin: not
    machine = print_change_test.Machine("printing")
    printer = print_change_test.Printer(machine)
    listener = walk(printer, ("M600", 1), ("M600", 0))
    printer.status['indx_nozzle_cleaner']['in_cleaner'] = False
    check(listener.send("M600") == 0, "the same prompt after a move")
    check(listener.send(printer.buttons()["_PRINT_CHANGE_LOAD"]) == 1,
          "the load of a change")
    # ... of its file: the three beeps, which its end sends
    machine = print_change_test.Machine("printing")
    printer = print_change_test.Printer(machine)
    listener = Listener(printer)
    listener.beeper.runs = True
    printer.run("M600")
    listener.beeper.runs = False
    listener.beeper.send_event(NEEDS)
    check(listener.beeper.questions(20.) == 0
          and listener.beeper.module.get_status(0.)['needs_user'] == 1,
          "M600 in a file")
    print("ok   the filament change of a print")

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
    test_question()
    test_question_and_stop()
    test_ask()
    test_macros()
    test_setup_macros()
    test_filament_change()
    test_trouble()
    with tempfile.TemporaryDirectory() as sd_dir:
        test_prints(sd_dir)
    test_config()
    print("PASSED")

if __name__ == "__main__":
    main()
