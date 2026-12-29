#!/usr/bin/env python3
# Cancel, Pause and Resume of a screen while the printer heats
# (klippy/extras/pause_resume.py, soft_cancel.py).  Each of them needs
# g-code to itself, which a wait for a temperature has: a cancel ends that
# wait and then has its turn, a pause does so with a line of the file that
# can run again and says otherwise that it comes after this step.
# And each is for the print that there was when it was sent, not for the
# next one.
#
# This runs klippy's own reactor, g-code, heaters, SD card and sections,
# on the machine of wait_end_test.py.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, itertools, logging, os, types

import wait_end_test as base
from wait_end_test import HEAT, WAIT, ROOM, check
import webhooks
from extras import (chamber_cooling, filament_switch_sensor, gt911_touch,
                    indx_filament_sensors, indx_gcode, indx_stuck_filament,
                    indx_toolchanger, soft_cancel)
from extras.display import menu

ALREADY_OVER = "That print is already over, so it wasn't "
OTHER_PRINT = "Another print has started since, so it wasn't "
IS_CANCELED = "The print is being canceled, so it wasn't "
PAUSED_AGAIN = ("The print went on and was paused again since, so it wasn't"
                " resumed. Try again if you mean this pause")
WILL_PAUSE = "The print will pause after this step"

# What a screen asks for
class WebRequest:
    def __init__(self, **params):
        self.params = params
    def get_str(self, name):
        return self.params[name]

class Machine(base.Machine):
    def __init__(self, soft=False, changer=False, **params):
        base.Machine.__init__(self, soft, **params)
        webhooks.GCodeHelper(self.printer)
        self.endpoints = self.objects['webhooks'].endpoints
        self.tc = base.add_changer(self) if changer else None
        self.objects['heater_bed'] = types.SimpleNamespace(heater=self.bed)
        self.add_heating()
        self.macro_params, self.depths = [], []
        self.gcode.register_command("FAIL", self.cmd_FAIL)
        self.gcode.register_command("NEST", lambda gcmd: self.nest(
            "M109 S215\nMARK"))
    def nest(self, script):
        self.gcode.run_script_from_command(script)
    def cmd_FAIL(self, gcmd):
        raise gcmd.error("a command that fails")
    # The commands of the port that heat and wait
    def add_heating(self):
        heat = object.__new__(indx_toolchanger.IndxToolchanger)
        heat.printer, heat.reactor, heat.heater = (
            self.printer, self.reactor, self.nozzle)
        heat.tool = heat.tool_mapping = None
        heat.tool_count, heat.unknown_nozzle = 8, True
        heat.head = types.SimpleNamespace(get_max_target_temp=lambda: 290.)
        self.gcode.register_command("M104", heat.cmd_M104)
        self.gcode.register_command("M109", heat.cmd_M109)
        bed = object.__new__(indx_gcode.IndxGcode)
        bed.printer, bed.reactor = self.printer, self.reactor
        def set_bed(gcmd, wait=False):
            self.heaters.set_temperature(self.bed, gcmd.get_float('S'), wait)
        bed.prev = {'M190': lambda gcmd: set_bed(gcmd, True)}
        bed._run = self.gcode.run_script_from_command
        self.gcode.register_command("M140", set_bed)
        self.gcode.register_command("M190", bed.cmd_M190)
        room = object.__new__(chamber_cooling.ChamberCooling)
        room.printer, room.reactor = self.printer, self.reactor
        room.protection, room.wait_timeout = None, 3600.
        room.wait_tolerance = 1.
        room._check_target = lambda gcmd, target: target
        room._set_target = lambda target: None
        room._read = lambda eventtime: self.room.temp
        self.gcode.register_command("M191", room.cmd_M191)
    # A macro in place of a command: what it runs, and the command itself
    # with %s.  (As [gcode_macro] it doesn't run within itself)
    def add_macro(self, name, script):
        prev, running = self.gcode.ready_gcode_handlers[name], []
        self.gcode.register_command("BASE_" + name, prev)
        def run(gcmd):
            if running:
                raise gcmd.error("Macro %s called recursively" % (name,))
            self.macro_params.append(gcmd.get_command_parameters())
            self.depths.append(self.gcode.script_depth)
            running.append(name)
            try:
                self.nest(script.replace("%s", "BASE_" + name))
            finally:
                running.pop()
        self.gcode.register_command(name, None)
        self.gcode.register_command(name, run)
    # What a screen sends: when its turn came and was over, and the error
    def ask(self, when, path, **params):
        result = {'end': None, 'error': None}
        def run():
            try:
                self.endpoints[path](WebRequest(**params))
            except self.gcode.error as e:
                result['error'] = str(e)
            result['end'] = self.reactor.now
        self.at(when, run)
        return result
    def script(self, when, text):
        return self.ask(when, "gcode/script", script=text)
    def get_job(self):
        return self.resume._find_job()[0]
    def has_said(self, text):
        return [line for said in self.said for line in said.split("\n")
                if text in line]

def all_machines(**params):
    for soft in (False, True):
        for changer in (False, True):
            yield ("%s, %s" % ("soft_cancel" if soft else "heaters",
                               "tool changer" if changer else "no changer"),
                   Machine(soft, changer, **params))

# Each wait for a temperature: what comes before it, and the line
def heat_nozzle(m):
    m.set_temp(m.nozzle, 200.)
def heat_bed(m):
    m.set_temp(m.bed, 90.)
WAITS = (
    (None, ["M190 S100"]), (heat_bed, ["M190 R40"]), (None, ["M191 S45"]),
    (None, ["M109 S215"]), (heat_nozzle, ["M109 R60"]),
    (None, ["M104 S215", "M109 C200"]), (None, [HEAT, WAIT]),
    (None, [ROOM + " MINIMUM=30"]), (None, ["NEST"]))
WAYS = (("pause_resume/cancel", None), ("gcode/script", "CANCEL_PRINT"),
        ("gcode/script", " cancel_print\n"),
        ("gcode/script", "CANCEL_PRINT JOB=1"),
        ("gcode/script", "CANCEL_PRINT ;of the screen"),
        ("gcode/script", "CANCEL_PRINT JOB=1 X=5 ;of the screen"))

# A cancel ends the wait: the print is canceled at once, once, and is no
# print that failed
def test_cancel_ends_waits():
    for i, (before, lines) in enumerate(WAITS):
        for j, (what, m) in enumerate(all_machines(on_error="MARK")):
            path, script = WAYS[(i + j) % len(WAYS)]
            what = "%s, %s, %s %r" % (lines[-1], what, path, script)
            if before is not None:
                before(m)
            m.print_file(*(lines + ["MARK"]))
            m.at(9.99, lambda: check(m.stats.state == "printing"
                                     and m.gcode.mutex.test() and not m.ran,
                                     "%s: no wait: %s" % (what, m.state())))
            asked = m.ask(10., path, **({'script': script} if script else {}))
            m.run(30.)
            check(asked['end'] and asked['end'] < 11.2
                  and asked['error'] is None, "%s: %s" % (what, asked))
            check(m.ran == ["CANCEL_PRINT"] and m.stats.state == "cancelled"
                  and m.sd.current_file is None and not m.sd.is_active()
                  and not m.gcode.mutex.test() and not m.has_said("!!"),
                  "%s: %s" % (what, m.state()))
    # (with [soft_cancel])
    for soak in ("SOAK_WAIT MINUTES=60", WAIT):
        m = Machine(True, True)
        m.print_file(HEAT, soak, "MARK")
        asked = m.ask(10., "pause_resume/cancel")
        m.run(30.)
        check(asked['end'] and asked['end'] < 11.2
              and m.ran == ["CANCEL_PRINT"] and not m.has_said("!!"),
              "%s: %s, %s" % (soak, asked, m.state()))
    # A script that has more in it waits for its turn, as ever
    m = Machine()
    m.print_file(HEAT, WAIT, "MARK")
    asked = m.script(10., "CANCEL_PRINT\nM104 S0")
    m.run(300.)
    check(m.stats.state in ("cancelled", "complete") and asked['end'] > 60.,
          "a longer script: %s, %s" % (asked, m.state()))

# What else asks whether it is to stop: it goes on to its end when somebody
# cancels, and why
OTHERS = {
    'dwell': "it ends by itself, and a macro counts on it",
    'probe': "an error halfway in a G28 turns the motors off",
    'tap test': "as a probe",
    'wait for the Palette 2': "no print is started before that",
    'PHASE_TEST_ROTATE': "no print runs meanwhile"}

def test_other_waits():
    names = set()
    for name, source in list(base.read_extras()) + [("toolhead.py", open(
            os.path.join(base.REPO_DIR, "klippy", "toolhead.py")).read())]:
        for call in base.calls(ast.parse(source), ('check_abort',)):
            names.add(call.args[1].value if len(call.args) > 1
                      else "heat wait")
    check(names == set(OTHERS) | set(soft_cancel.HEAT_WAITS),
          "sort these into OTHERS or HEAT_WAITS: %s"
          % (sorted(names ^ (set(OTHERS) | set(soft_cancel.HEAT_WAITS))),))
    m, asked = Machine(True, True), []
    def look():
        check(soft_cancel.is_aborting(m.printer)
              and soft_cancel.is_canceled(m.printer)
              and soft_cancel.get_stop_reason(m.printer) is None,
              "a cancel that waits")
        for name in OTHERS:
            soft_cancel.check_abort(m.printer, name)
        for name in soft_cancel.HEAT_WAITS:
            try:
                soft_cancel.check_abort(m.printer, name)
            except m.gcode.error as e:
                asked.append(e.is_asked)
    m.print_file("SLOW", "G4 P3000", "MARK")
    m.ask(4., "pause_resume/cancel")
    m.at(5., look)
    m.run(20.)
    check(asked == [True] * 3 and m.ran == ["SLOW", "CANCEL_PRINT"]
          and m.stats.state == "cancelled", "%s, %s" % (asked, m.state()))
    # A dwell takes its time, and the cancel comes then
    m = Machine(True, True)
    m.print_file("G4 P9000", "MARK")
    asked = m.ask(4., "pause_resume/cancel")
    m.run(20.)
    check(asked['end'] > 7. and m.ran == ["CANCEL_PRINT"],
          "a dwell: %s, %s" % (asked, m.state()))

# At any moment around the end of a print and the start of the next one,
# also while the second one waits: each request is for the print that there
# was, and what comes too late leaves the next one alone
def test_other_print():
    told = set()
    for name in ("CANCEL_PRINT", "PAUSE", "RESUME"):
        for changer in (False, True):
            for step in range(32):
                m = Machine(False, changer)
                m.write_file("b.gcode", "M104 S60", "M109 C40",
                             "SLOW SECONDS=1", "MARK")
                # (it ends at 7.4, and the next one begins half a second
                # later, by a script that was sent before that)
                m.print_file("SLOW SECONDS=5")
                m.send("SLOW SECONDS=.5\nSDCARD_PRINT_FILE FILENAME=b.gcode",
                       7.351)
                when = 7. + step * .05
                jobs = []
                m.at(when - .0001, lambda: jobs.append(m.get_job()))
                asked = m.script(when, name)
                m.run(60.)
                job, state = jobs[0], m.stats.state
                what = ("%s at %.2f, changer %s, in print %s: %s, %s"
                        % (name, when, changer, job, asked, m.state()))
                check(asked['end'] is not None, what)
                hit = {"CANCEL_PRINT": "cancelled", "PAUSE": "paused",
                       "RESUME": "complete"}[name]
                if m.stats.job_count == 1:
                    # (the first one was stopped before its end)
                    check(job == 1 and name != "RESUME", what)
                elif job == 2:
                    check(state == hit, what)
                else:
                    check(state == "complete" and "MARK" in m.ran[-1:], what)
                if asked['error'] and "Another print" in asked['error']:
                    check(m.has_said("!! " + OTHER_PRINT), what)
                    told.add((name, changer))
    check(len(told) >= 4, "too late for a print: %s" % (sorted(told),))

# JOB: right, of a print that is over, 0, and with nothing that prints
def test_job_number():
    for changer in (False, True):
        for name, done in (("CANCEL_PRINT", "canceled"), ("PAUSE", "paused"),
                           ("RESUME", "resumed")):
            for job, right in ((1, True), (0, False), (7, False)):
                m = Machine(False, changer)
                m.print_file("SLOW", "MARK")
                asked = m.script(4., "%s JOB=%d" % (name, job))
                m.run(20.)
                what = "%s JOB=%d: %s, %s" % (name, job, asked, m.state())
                if right:
                    check(asked['error'] is None and
                          m.stats.state == {'canceled': "cancelled",
                                            'paused': "paused",
                                            'resumed': "complete"}[done],
                          what)
                    continue
                check(asked['error'] == OTHER_PRINT + done + ". Try again if"
                      " you mean this one" and m.stats.state == "complete"
                      and m.ran == ["SLOW", "MARK"], what)
            # The print is over
            m = Machine(False, changer)
            m.print_file("MARK")
            asked = m.script(8., "%s JOB=1" % (name,))
            m.run(20.)
            check(asked['error'] is None and asked['end']
                  and m.has_said(ALREADY_OVER + done)
                  and not m.has_said("!!") and m.ran == ["MARK"],
                  "%s of a print that is over: %s, %s"
                  % (name, asked, m.state()))
            # No print, and no number: as ever
            m = Machine(False, changer)
            asked = m.script(3., name)
            m.run(9.)
            check(asked['error'] is None and not m.has_said("so it wasn't")
                  and (name == "RESUME" or m.ran == [name]),
                  "%s at idle: %s, %s" % (name, asked, m.state()))
    # What a macro of the client is called with has no JOB in it.  (And
    # what may run now is asked for it: indx_gate.py does for depth 0)
    for line, params in (
            ("PAUSE JOB=1", {}), ("PAUSE ;a note", {}),
            ("PAUSE JOB=1 X=5", {'X': "5"}),
            ('PAUSE MSG="a;b \'c" JOB=1 A= ;d',
             {'MSG': "a;b 'c", 'A': ""}),
            ('PAUSE JOB=1 MSG="a b" Y=-1.5', {'MSG': "a b", 'Y': "-1.5"}),
            ("PAUSE X=5 Y='a b' # a note", {'X': "5", 'Y': "a b"})):
        m = Machine(False, True)
        m.add_macro("PAUSE", "%s")
        m.print_file("SLOW", "MARK")
        m.script(4., line)
        m.run(20.)
        check(m.macro_params == [params] and m.depths == [0]
              and m.stats.state == "paused", "the parameters of %s: %s, %s"
              % (line, m.macro_params, m.state()))

# However the one command is written that a script is, it is the command that
# g-code makes of it: a comment, a line number, quotes or another parameter
# do not take the number of the print from it.  And a number that is none is
# an error, and nothing is done (#477)
def test_job_as_written():
    ways = ("%s JOB={} ;a note", "%s JOB={}; JOB=1", "%s job={} # a note",
            ";a note\n\n%s JOB={}\n ; one more\n", "N5 %s JOB={}*33",
            '\t%s \t JOB="{}"\r\n', "%s X=5 JOB={}",
            "%s JOB={} VELOCITY=50 ;a note")
    names = (("CANCEL_PRINT", "canceled", "cancelled"),
             ("PAUSE", "paused", "paused"),
             ("RESUME", "resumed", "complete"))
    for i, way in enumerate(ways):
        for name, done, state in names:
            for job in (1, 7):
                m = Machine(False, bool(i % 2))
                m.print_file("SLOW", "MARK")
                line = (way % (name if i % 3 else name.lower(),)).format(job)
                asked = m.script(4., line)
                m.run(20.)
                what = "%r: %s, %s" % (line, asked, m.state())
                if job == 1:
                    check(asked['error'] is None
                          and m.stats.state == state, what)
                else:
                    check(asked['error'] and m.has_said(
                        "!! " + OTHER_PRINT + done)
                          and m.stats.state == "complete"
                          and m.ran == ["SLOW", "MARK"], what)
    for i, job in enumerate(("JOB=", "JOB= X=5", "JOB=x", "JOB=-1", "JOB=1.0",
                             "JOB==1", 'JOB=""', "JOB=1x ;1", "JOB='1 1'",
                             "JOB", "JOB 1", 'JOB="1', "JOB =1", "JOB= 1")):
        for name, done, state in names:
            m = Machine(False, bool(i % 2))
            m.print_file("SLOW", "MARK")
            asked = m.script(4., "%s %s" % (name, job))
            m.run(20.)
            check(asked['error'] and asked['end'] and m.has_said("!! ")
                  and m.stats.state == "complete"
                  and m.ran == ["SLOW", "MARK"],
                  "%s %s: %s, %s" % (name, job, asked, m.state()))

# A RESUME with FAN=0 heats no nozzle whose heat break fan stopped while it
# waited for its turn: the print stays paused
def test_resume_with_the_fan():
    class Fan:
        stalled = False
    stands = ("!! The heat break fan isn't turning, so the print wasn't"
              " resumed. Check the fan first")
    for changer, line, stops, right in itertools.product(
            (False, True), ("RESUME JOB=1 PAUSE=1 FAN=0", "RESUME FAN=0",
                            "resume fan=0 velocity=5 job=1", "RESUME JOB=1",
                            "RESUME FAN=1", "RESUME JOB=1 FAN="),
            (None, 8., 9.5), (False, True)):
        m, fan = Machine(False, changer), Fan()
        what = "changer %s, %s, stops %s, has a fan %s" % (
            changer, line, stops, right)
        if right:
            m.objects['indx_heatbreak_fan'] = fan
        m.add_macro("RESUME", "%s")
        m.print_file("SLOW", "MARK")
        m.script(4., "PAUSE")
        if stops is not None:
            m.at(stops, lambda: setattr(fan, "stalled", True))
        # (the resume comes while a command runs, until 10.)
        m.script(8.5, "SLOW")
        asked = m.script(9., line)
        m.run(30.)
        what += ": %s, %s" % (asked, m.state())
        if "FAN=" in line.upper() and "FAN=0" not in line.upper():
            check(asked['error'] and "FAN has to be 0" in asked['error']
                  and m.stats.state == "paused" and not m.macro_params, what)
        elif "FAN" in line.upper() and stops is not None and right:
            check(m.has_said(stands) and asked['error'] == stands[3:]
                  and m.stats.state == "paused" and not m.macro_params, what)
        else:
            check(asked['error'] is None and m.stats.state == "complete"
                  and not {"PAUSE", "JOB", "FAN"} & set(m.macro_params[-1]),
                  what)

# A RESUME of a screen is for the pause that somebody saw: the number of it is
# in the command (PAUSE=), or it is the one that there was when it came.  If
# the print went on and was paused again since, by whatever, it is refused
def test_pause_number():
    def last_pause(m):
        return (m.tc._count_pauses() if m.tc is not None
                else m.stats.get_status(0.)['pause_count'])
    for changer in (False, True):
        # Paused twice: which of them it may be
        for line, right in (
                ("RESUME", True), ("RESUME JOB=1", True),
                ("RESUME JOB=1 PAUSE=2", True), ("RESUME PAUSE=2", True),
                ("resume pause=2 job=1 ;x", True),
                ("RESUME PAUSE=2 VELOCITY=50", True),
                ("RESUME JOB=1 PAUSE=1", False), ("RESUME PAUSE=1", False),
                ("RESUME PAUSE=3", False), ("RESUME PAUSE=0 X=5", False)):
            m = Machine(False, changer)
            m.add_macro("RESUME", "%s")
            m.print_file("SLOW", "SLOW", "MARK")
            m.script(4., "PAUSE")
            m.at(8.5, lambda: check(last_pause(m) == 1, "the first pause: %d"
                                    % (last_pause(m),)))
            first = m.script(9., "RESUME JOB=1 PAUSE=1")
            m.script(11., "PAUSE")
            m.at(18., lambda: check(last_pause(m) == 2 and m.stats.state
                                    == "paused", "the second one: %d, %s"
                                    % (last_pause(m), m.state())))
            asked = m.script(20., line)
            m.run(30.)
            what = "changer %s, %s: %s, %s, %s" % (
                changer, line, first, asked, m.state())
            check(first['error'] is None, what)
            if right:
                # (the macro of a client does not get them)
                check(asked['error'] is None and m.stats.state == "complete"
                      and m.ran[-1] == "MARK" and not {"PAUSE", "JOB"}
                      & set(m.macro_params[-1]), what)
            else:
                check(asked['error'] == PAUSED_AGAIN and m.stats.state
                      == "paused" and m.resume.is_paused
                      and len(m.macro_params) == 1, what)
        # It waits for its turn behind the RESUME and the PAUSE of somebody
        # else: also one that says nothing of its pause.  (With the PAUSE as
        # a line of the file, whose end is still to come)
        for line, step in itertools.product(
                ("RESUME", "RESUME JOB=1 PAUSE=1"),
                ("SLOW\nRESUME\nSLOW SECONDS=1\nPAUSE", "SLOW\nRESUME",
                 "SLOW")):
            m = Machine(False, changer)
            m.print_file("SLOW", "PAUSE", "MARK")
            m.script(4., "PAUSE")
            m.send(step, 9.)
            asked = m.script(9.1, line)
            m.run(40.)
            what = "changer %s, %s after %r: %s, %s" % (
                changer, line, step, asked, m.state())
            if step == "SLOW":
                # (nothing of the kind)
                check(asked['error'] is None and last_pause(m) == 2, what)
            elif step == "SLOW\nRESUME":
                check(asked['error'] in (None, PAUSED_AGAIN)
                      and m.stats.state == "paused" and last_pause(m) == 2
                      and "MARK" not in m.ran, what)
            else:
                check(asked['error'] == PAUSED_AGAIN and m.stats.state
                      == "paused" and "MARK" not in m.ran, what)
        # The file pauses itself, with a macro that takes a while: that pause
        # has its number from the start on
        for line, step in itertools.product(
                ("RESUME", "RESUME JOB=1", "RESUME PAUSE=1"),
                ("SLOW SECONDS=1", "SLOW SECONDS=1\nPAUSE",
                 "RESUME", "RESUME\nSLOW SECONDS=1\nPAUSE")):
            m = Machine(False, changer)
            m.add_macro("PAUSE", "%s\nSLOW SECONDS=5")
            m.print_file("SLOW SECONDS=2", "PAUSE", "SLOW", "MARK")
            m.at(5.9, lambda: check(m.resume.is_paused and m.stats.state
                                    == "printing", "it pauses itself: %s"
                                    % (m.state(),)))
            if step == "RESUME":
                # (as a command of its own, and then the pause of a script)
                m.script(6.1, "RESUME")
                m.send("SLOW SECONDS=1\nPAUSE", 6.2)
            else:
                m.send(step, 6.1)
            asked = m.script(6.3, line)
            m.run(60.)
            what = "changer %s, %s after the file's PAUSE and %r: %s, %s" % (
                changer, line, step, asked, m.state())
            if "RESUME" not in step:
                check(asked['error'] is None and m.stats.state == "complete",
                      what)
            else:
                check(asked['error'] == PAUSED_AGAIN and m.stats.state
                      == "paused" and last_pause(m) == 2
                      and "MARK" not in m.ran, what)
        # Nothing is paused when it comes, and a line of the file that runs
        # then pauses the print: only a number tells the two pauses apart
        for line, goes_on in (("RESUME", True), ("RESUME JOB=1", True),
                              ("RESUME JOB=1 PAUSE=1", False)):
            m = Machine(False, changer)
            m.gcode.register_command(
                "LAYER", lambda g, m=m: m.nest("SLOW SECONDS=4\nPAUSE"))
            m.print_file("SLOW SECONDS=2", "LAYER", "MARK")
            m.script(3., "PAUSE")
            m.script(7., "RESUME")
            m.at(8.9, lambda: check(not m.resume.is_paused and m.stats.state
                                    == "printing", "it went on: %s"
                                    % (m.state(),)))
            asked = m.script(9., line)
            m.run(40.)
            check(asked['error'] == (None if goes_on else PAUSED_AGAIN)
                  and m.stats.state == ("complete" if goes_on else "paused"),
                  "changer %s, %s before a pause of the file: %s, %s"
                  % (changer, line, asked, m.state()))
        # Somebody changes their mind, twice: the last word counts.  (The
        # macro of the first RESUME heats while the others come)
        for line, goes_on in (("RESUME", True), ("RESUME JOB=1", True),
                              ("RESUME JOB=1 PAUSE=1", False)):
            m = Machine(False, changer)
            m.add_macro("RESUME", "SLOW\n%s")
            m.print_file("SLOW", "SLOW", "MARK")
            m.script(4., "PAUSE")
            m.script(9., "RESUME")
            m.script(10., "PAUSE")
            asked = m.script(11., line)
            m.run(60.)
            check(asked['error'] == (None if goes_on else PAUSED_AGAIN)
                  and m.stats.state == ("complete" if goes_on else "paused"),
                  "changer %s, RESUME, PAUSE, %s: %s, %s"
                  % (changer, line, asked, m.state()))
        # A cancel that waits behind it is told as ever
        m = Machine(False, changer)
        m.print_file("SLOW", "MARK")
        m.script(4., "PAUSE")
        m.send("SLOW", 9.)
        asked = m.script(9.1, "RESUME JOB=1 PAUSE=1")
        m.script(9.2, "CANCEL_PRINT")
        m.run(30.)
        check(asked['error'] is None and m.has_said(IS_CANCELED + "resumed")
              and m.stats.state == "cancelled" and "MARK" not in m.ran,
              "changer %s, and a cancel: %s, %s" % (changer, asked, m.state()))
        # Klipper's pause without a print has no number: it is none that
        # somebody can mean with one
        for line, goes_on in (("RESUME", True), ("RESUME PAUSE=1", False),
                              ("RESUME PAUSE=0", False)):
            m = Machine(False, changer)
            m.script(2., "PAUSE")
            asked = m.script(5., line)
            m.run(9.)
            check(asked['error'] == (None if goes_on else PAUSED_AGAIN)
                  and m.resume.is_paused == (not goes_on),
                  "changer %s, no print, %s: %s, %s"
                  % (changer, line, asked, m.resume.is_paused))
        # Not paused (any more): as ever
        for when in (4., 12.):
            m = Machine(False, changer)
            m.print_file("SLOW", "MARK")
            asked = m.script(when, "RESUME PAUSE=1")
            m.run(20.)
            check(asked['error'] is None and not m.has_said("went on")
                  and m.has_said("not paused"), "changer %s, %s: %s, %s"
                  % (changer, when, asked, m.state()))
    # A print that a host streams
    for line, goes_on in (("RESUME JOB=1 PAUSE=2", True), ("RESUME", True),
                          ("RESUME JOB=1 PAUSE=1", False)):
        m, tc, peer = base.host_machine()
        webhooks.GCodeHelper(m.printer)
        endpoints, errors = m.objects['webhooks'].endpoints, []
        def send(script):
            try:
                endpoints["gcode/script"](WebRequest(script=script))
            except m.gcode.error as e:
                errors.append(str(e))
        peer.send(2.4, "HOST_PRINT STATE=start", "G1 X80")
        for when, script in ((4., "PAUSE"), (6., "RESUME"), (8., "PAUSE"),
                             (10., line)):
            m.at(when, lambda script=script: send(script))
        m.at(9., lambda: check(tc.current_pause() == 2, "a host's print, the"
                               " second pause: %s" % (tc.current_pause(),)))
        m.at(11., lambda: check(
            errors == ([] if goes_on else [PAUSED_AGAIN])
            and m.resume.is_paused == (not goes_on),
            "a host's print, %s: %s, %s" % (line, errors, m.state())))
        m.run(12.)
    # No number: an error, and nothing is resumed
    for i, value in enumerate(("PAUSE=", "PAUSE=x", "PAUSE=-1", "PAUSE=1.0",
                               "PAUSE=nan", "PAUSE", 'PAUSE="1',
                               "PAUSE= 1")):
        m = Machine(False, bool(i % 2))
        m.print_file("SLOW", "MARK")
        m.script(4., "PAUSE")
        asked = m.script(9., "RESUME JOB=1 " + value)
        m.run(20.)
        check(asked['error'] and m.has_said("!! ") and m.stats.state
              == "paused" and "MARK" not in m.ran,
              "RESUME %s: %s, %s" % (value, asked, m.state()))
        if value in ("PAUSE=x", "PAUSE=-1"):
            check(asked['error'] == "RESUME: PAUSE has to be a whole number."
                  " No print was resumed.", "RESUME %s: %s" % (value, asked))
    # That is of RESUME alone: the others have it as any parameter
    m = Machine(False, True)
    m.add_macro("PAUSE", "%s")
    m.print_file("SLOW", "MARK")
    asked = m.script(4., "PAUSE JOB=1 PAUSE=x")
    m.run(20.)
    check(m.macro_params == [{'PAUSE': "x"}] and m.stats.state == "paused",
          "PAUSE PAUSE=x: %s, %s" % (m.macro_params, m.state()))

# A second cancel: that of the first one goes on, also with a wait of its
# macro, and the second has nothing left to do
def test_second_cancel():
    for what, m in all_machines():
        m.add_macro("CANCEL_PRINT", "TEMPERATURE_WAIT SENSOR=extruder"
                    " MINIMUM=100\nMARK\n%s\nM104 S0")
        m.print_file(HEAT, WAIT)
        first = m.ask(10., "pause_resume/cancel")
        others = [m.ask(when, "pause_resume/cancel")
                  for when in (10.2, 12., 20.)]
        m.run(100.)
        check(m.ran == ["MARK", "CANCEL_PRINT"] and m.macro_params == [{}]
              and first['end'] > 30. and first['error'] is None
              and m.stats.state == "cancelled" and not m.nozzle.target_temp
              and not [o for o in others if not o['end'] or o['error']]
              and len(m.has_said(ALREADY_OVER + "canceled")) == 3
              and not m.has_said("!!"),
              "%s: %s, %s, %s" % (what, first, others, m.state()))

# A macro that fails, wherever it does: the print is over all the same, it is
# canceled once, and the heaters are off, also what the macro heated (#479)
def count_cancels(m):
    events = []
    m.printer.register_event_handler("virtual_sdcard:cancel_file",
                                     lambda: events.append("canceled"))
    m.printer.register_event_handler("pause_resume:cancel_host_print",
                                     lambda: events.append("told"))
    return events
FAILS = (("FAIL\n%s", "cancelled"), ("%s\nFAIL\nTURN_OFF_HEATERS",
                                     "cancelled"),
         ("M104 S150\n%s\nM140 S60\nFAIL", "cancelled"),
         ("SDCARD_RESET_FILE\nFAIL\n%s", "standby"))
FAILED = "a command that fails"
def failing_host(script):
    m, tc, peer = base.host_machine()
    webhooks.GCodeHelper(m.printer)
    m.gcode.register_command("FAIL", lambda gcmd: Machine.cmd_FAIL(m, gcmd))
    m.macro_params, m.depths = [], []
    m.nest = m.gcode.run_script_from_command
    Machine.add_macro(m, "CANCEL_PRINT", script)
    return m, tc, peer
def test_cancel_that_fails():
    for script, state in FAILS:
        for lines in ((HEAT, WAIT, "MARK"), (HEAT, "PAUSE", "MARK")):
            for what, m in all_machines(on_error="MARK"):
                what = "%s, %r, %s" % (what, script, lines[1])
                m.add_macro("CANCEL_PRINT", script)
                events = count_cancels(m)
                m.print_file(*lines)
                asked = m.ask(10., "pause_resume/cancel")
                m.run(30.)
                check(asked['error'] == "a command that fails"
                      and m.has_said("!! a command that fails")
                      and "MARK" not in m.ran and m.is_over(state)
                      and not m.resume.is_pause_held()
                      and events.count("canceled") == (state == "cancelled")
                      and len(events) <= 1,
                      "%s: %s, %s, %s" % (what, asked, events, m.state()))
    # One that has no number: of a print that failed, whose file is still
    # loaded, and without a print of a file (without the tool changer nobody
    # knows of a host's: the host is told)
    for script in ("FAIL\n%s", "%s\nFAIL"):
        for changer in (False, True):
            m = Machine(False, changer, on_error="MARK")
            m.add_macro("CANCEL_PRINT", script)
            m.print_file(HEAT, "FAIL")
            asked = m.ask(10., "pause_resume/cancel")
            m.run(30.)
            check(asked['error'] and m.is_over("standby")
                  and m.sd.current_file is None,
                  "a print that failed: %s, %s" % (asked, m.state()))
            m = Machine(False, changer)
            m.add_macro("CANCEL_PRINT", script)
            events = count_cancels(m)
            m.send(HEAT)
            asked = m.ask(10., "pause_resume/cancel")
            m.run(30.)
            check(asked['error'] and m.is_over("standby")
                  and events == ["told"], "a cancel without a print: %s,"
                  " %s, %s" % (asked, events, m.state()))
    # One of a host's print
    for script in ("FAIL\n%s", "%s\nFAIL"):
        m, tc, peer = failing_host(script)
        events = count_cancels(m)
        peer.send(2.4, HEAT, WAIT)
        def cancel():
            try:
                m.resume.run_sent("CANCEL_PRINT")
            except m.gcode.error as e:
                events.append(str(e))
        m.at(8., cancel)
        m.run(20.)
        check(events == ["told", "a command that fails"]
              and not m.nozzle.target_temp,
              "a host's print, %r: %s, %s" % (script, events, m.state()))
    # The next print, which the macro has begun, keeps its heaters
    for what, m in all_machines(on_error="MARK"):
        m.add_macro("CANCEL_PRINT", "%s\nM104 S60\nSDCARD_PRINT_FILE"
                    " FILENAME=b.gcode\nFAIL")
        events = count_cancels(m)
        m.write_file("b.gcode", "SLOW SECONDS=1", "M104 S60", "MARK")
        m.print_file(HEAT, WAIT)
        asked = m.ask(10., "pause_resume/cancel")
        m.at(10.9, lambda: check(m.nozzle.target_temp == 60.,
                                 "the next print is cold: %s" % (m.state(),)))
        m.run(30.)
        check(asked['error'] and events == ["canceled"]
              and m.ran == ["CANCEL_PRINT", "SLOW", "MARK"]
              and m.nozzle.target_temp == 60. and m.stats.job_count == 2
              and m.stats.state == "complete",
              "%s, the next print: %s, %s" % (what, asked, m.state()))
    # (nothing more is run by a printer that is shut down)
    for script in ("STOP\n%s", "%s\nSTOP"):
        m = Machine()
        m.add_macro("CANCEL_PRINT", script)
        def stop(gcmd):
            m.printer.is_shutdown = lambda: True
            raise gcmd.error("shut down")
        m.gcode.register_command("STOP", stop)
        events = count_cancels(m)
        m.print_file(HEAT, WAIT, "MARK")
        asked = m.ask(10., "pause_resume/cancel")
        m.run(40.)
        check(asked['error'] == "shut down" and m.nozzle.target_temp
              and events == ["canceled"] * script.startswith("%"),
              "a shutdown: %s, %s" % (asked, m.state()))

# The next print starts, and runs to its end
def check_next(m, when, what):
    m.write_file("b.gcode", "MARK")
    m.at(when - .001, m.ran.clear)
    asked = m.send("SDCARD_PRINT_FILE FILENAME=b.gcode", when)
    m.run(when + 5.)
    check(asked['error'] is None and m.ran == ["MARK"]
          and m.stats.state == "complete",
          "%s, the next print: %s, %s" % (what, asked, m.state()))

# Whoever sends the cancel: a terminal, a longer script, a button of the
# printer whose macro cancels (_TOOL_CHANGE_CANCEL), a line of the file
def test_any_cancel_that_fails():
    ways = (("typed", lambda m: m.send("CANCEL_PRINT", 10.)),
            ("a longer script", lambda m: m.script(10., "CANCEL_PRINT\nMARK")),
            ("a button", lambda m: m.script(10., "BUTTON")),
            ("a line of the file", None))
    for script, state in FAILS:
        for lines in ((HEAT, "SLOW SECONDS=9"), (HEAT, "PAUSE")):
            for way, send in ways:
                for what, m in all_machines(on_error="G4 P1"):
                    what = "%s, %r, %s, %s" % (way, script, lines[1], what)
                    m.gcode.register_command(
                        "BUTTON", lambda gcmd: m.nest("CANCEL_PRINT\nMARK"))
                    m.add_macro("CANCEL_PRINT", script)
                    events, end = count_cancels(m), state
                    if send is None:
                        # (which can not unload its own file)
                        if lines[1] == "PAUSE":
                            continue
                        end, asked = "cancelled", {'error': FAILED}
                        m.print_file(*(lines + ("CANCEL_PRINT", "MARK")))
                    else:
                        m.print_file(*(lines + ("MARK",)))
                        asked = send(m)
                    def look():
                        check(asked['error'] == FAILED
                              and m.has_said("!! ") and "MARK" not in m.ran
                              and m.is_over(end)
                              and not m.resume.is_pause_held()
                              and events.count("canceled") == (
                                  end == "cancelled") and len(events) <= 1,
                              "%s: %s, %s, %s" % (what, asked, events,
                                                  m.state()))
                    m.at(20., look)
                    check_next(m, 21., what)
    # A line of a host's print
    for script in ("FAIL\n%s", "%s\nFAIL"):
        m, tc, peer = failing_host(script)
        events = count_cancels(m)
        peer.send(2.4, HEAT, "CANCEL_PRINT")
        m.run(9.)
        check(events == ["told"] and not m.nozzle.target_temp,
              "a host's cancel, %r: %s, %s" % (script, events, m.state()))

# A cancel in a cancel is a step of it that fails: the print is canceled once,
# and its host is told once
def test_cancel_in_a_cancel():
    for script in ("CANCEL_PRINT\n%s", "%s\nCANCEL_PRINT"):
        for what, m in all_machines():
            what = "%s, %r" % (what, script)
            m.add_macro("CANCEL_PRINT", script)
            events = count_cancels(m)
            m.print_file(HEAT, WAIT, "MARK")
            asked = m.ask(10., "pause_resume/cancel")
            m.at(20., lambda: check(
                "called recursively" in str(asked['error'])
                and events == ["canceled"] and m.is_over("cancelled"),
                "%s: %s, %s, %s" % (what, asked, events, m.state())))
            check_next(m, 21., what)
        m, tc, peer = failing_host(script)
        events = count_cancels(m)
        peer.send(2.4, HEAT, "CANCEL_PRINT")
        m.run(9.)
        check(events == ["told"] and not m.nozzle.target_temp,
              "a host's print, %r: %s, %s" % (script, events, m.state()))

# Whether the print is over that a pause was for is asked for that pause only.
# The command of [pause_resume] by itself, as after a tool change that failed
# (indx_toolchanger.py), is for the print that there is
def test_base_command():
    for first in ("PAUSE", "CANCEL_PRINT"):
        for what, m in all_machines():
            m.add_macro(first, "%s\nFAIL")
            m.print_file("SLOW", "MARK")
            m.send(first, 4.)
            m.write_file("b.gcode", "SLOW SECONDS=5", "MARK")
            if first == "PAUSE":
                m.send("CANCEL_PRINT", 9.)
            m.send("SDCARD_PRINT_FILE FILENAME=b.gcode", 10.)
            m.at(12., lambda: m.resume.cmd_PAUSE(m.gcode.create_gcode_command(
                "T1", "T1", {})))
            m.run(30.)
            check(m.stats.job_count == 2 and m.stats.state == "paused"
                  and m.resume.is_paused and "MARK" not in m.ran,
                  "%s, a pause after %s: %s" % (what, first, m.state()))

# A host's print has no end that klippy could see while the macro waits: with
# all heaters off and nothing that moves it is taken for one that is over, and
# would go on with its next line without the pause
def test_pause_of_a_quiet_host():
    m, tc, peer = failing_host("%s")
    tc._start_host_print(False)
    m.nest = m.gcode.run_script_from_command
    m.gcode.register_command("DWELL", lambda gcmd: m.reactor.pause(
        m.reactor.now + 5.))
    Machine.add_macro(m, "PAUSE", "DWELL\n%s\nMARK")
    peer.send(2.4, "PAUSE")
    def quiet():
        check(m.resume._find_job()[1] == "host", "the host's print")
        m.objects['idle_timeout'] = types.SimpleNamespace(
            get_status=lambda eventtime: {'state': "Ready"})
        tc._check_stream()
        check(m.resume._find_job()[1] is None, "a print that is quiet")
    m.at(5., quiet)
    m.run(12.)
    told = [s for s in m.said if "action:paused" in s]
    check(m.resume.is_paused and m.ran == ["PAUSE", "MARK"]
          and len(told) == 1, "a pause of a quiet host: %s" % (m.state(),))

# What else runs the macro when it stops a print, or the g-code of a print
# that failed: the same
def test_cleanup_that_fails():
    for script, state in FAILS:
        for name, stop in sorted(base.STOPS.items()):
            for lines in ((HEAT, WAIT, "MARK"), (HEAT, "PAUSE", "MARK")):
                for changer in (False, True):
                    m = Machine(True, changer)
                    m.add_macro("CANCEL_PRINT", script)
                    m.print_file(*lines)
                    stop(m, 5.)
                    what = "%s, %r, %s, changer %s" % (name, script, lines[1],
                                                       changer)
                    m.at(20., lambda: check(
                        "MARK" not in m.ran
                        and m.is_over("cancelled", "standby")
                        and not m.resume.is_pause_held(),
                        "%s: %s" % (what, m.state())))
                    m.heat_chamber(21., 40.)
                    check_next(m, 25., what)
        for what, m in all_machines(on_error="CANCEL_PRINT"):
            events = count_cancels(m)
            m.add_macro("CANCEL_PRINT", script)
            m.print_file(HEAT, "SLOW", "FAIL", "MARK")
            m.run(20.)
            check("MARK" not in m.ran and m.is_over("cancelled")
                  and events == ["canceled"],
                  "on_error_gcode, %s, %r: %s" % (what, script, m.state()))
    for what, m in all_machines(on_error="M104 S150\nFAIL"):
        m.print_file(HEAT, "FAIL", "MARK")
        m.run(20.)
        check("MARK" not in m.ran and not m.nozzle.target_temp
              and m.stats.state == "error",
              "an on_error_gcode that fails, %s: %s" % (what, m.state()))
    # A macro that does something else and cancels nothing, and a printer
    # without the command: a stop ends the print all the same, with its pause
    for script in ("G4 P1", None):
        for name, stop in sorted(base.STOPS.items()):
            for changer in (False, True):
                m = Machine(True, changer)
                m.add_macro("CANCEL_PRINT", script or "")
                if script is None:
                    m.gcode.register_command("CANCEL_PRINT", None)
                m.print_file(HEAT, "PAUSE", "MARK")
                stop(m, 5.)
                what = "%s, CANCEL_PRINT %s" % (name, script)
                m.at(20., lambda: check(
                    m.ran == ["PAUSE"] and m.is_over("cancelled")
                    and not m.resume.is_pause_held(),
                    "%s: %s" % (what, m.state())))
                m.heat_chamber(21., 40.)
                check_next(m, 25., what)
    # Without [pause_resume] a macro of that name is all that there is
    for script in ("FAIL", "M104 S150\nFAIL"):
        for name, stop in sorted(base.STOPS.items()):
            m = Machine(True)
            m.add_macro("CANCEL_PRINT", script)
            m.printer.handlers["klippy:ready"].remove(m.resume.handle_ready)
            m.objects.pop('pause_resume')
            m.print_file(HEAT, WAIT, "MARK")
            stop(m, 5.)
            m.run(20.)
            check("MARK" not in m.ran and m.is_over("standby"),
                  "%s, no [pause_resume], %r: %s" % (name, script, m.state()))
    # (the next print, as above)
    m = Machine(True, True)
    m.add_macro("CANCEL_PRINT", "%s\nM104 S60\nSDCARD_PRINT_FILE"
                " FILENAME=b.gcode\nFAIL")
    m.write_file("b.gcode", "SLOW SECONDS=1", "M104 S60", "MARK")
    m.print_file(HEAT, WAIT)
    m.abort(5.)
    m.at(5.9, lambda: check(m.nozzle.target_temp == 60.,
                            "the next print is cold: %s" % (m.state(),)))
    m.run(20.)
    check(m.ran == ["CANCEL_PRINT", "SLOW", "MARK"]
          and m.stats.state == "complete", "the next print after an abort: %s"
          % (m.state(),))

# What ends a print by itself runs: a cancel does not end its waits
def test_cleanup_goes_on():
    wait = ROOM + " MINIMUM=30\nMARK"
    # The g-code after an error
    for what, m in all_machines(on_error=wait):
        m.print_file("FAIL")
        asked = m.ask(6., "pause_resume/cancel")
        m.at(12., lambda: setattr(m.room, 'temp', 35.))
        m.run(20.)
        check(m.ran == ["MARK"] and asked['end'] > 12.
              and asked['error'] is None and m.stats.state == "error",
              "on_error_gcode, %s: %s, %s" % (what, asked, m.state()))
    # A soft abort, and a chamber that is too hot
    for name, stop in sorted(base.STOPS.items()):
        for changer in (False, True):
            m = Machine(True, changer)
            m.add_macro("CANCEL_PRINT", wait + "\n%s")
            m.print_file(HEAT, WAIT)
            stop(m, 5.)
            asked = m.ask(9., "pause_resume/cancel")
            m.at(12., lambda: setattr(m.room, 'temp', 35.))
            m.run(20.)
            # (the print has ended with an error by then, so that this is
            # a cancel without a print: as ever it runs, once more)
            check(m.ran == ["MARK", "CANCEL_PRINT"] * 2
                  and asked['end'] > 12. and asked['error'] is None
                  and m.is_over("standby", "cancelled"),
                  "%s: %s, %s" % (name, asked, m.state()))

# A pause says that it comes after this step (each once), and does.  Canceled
# meanwhile, it steps aside, and so does a resume
def test_pause():
    for what, m in all_machines():
        m.print_file("M104 S100", "M109 C90", "MARK")
        asked = [m.ask(10., "pause_resume/pause"), m.script(12., "PAUSE")]
        m.at(9.9, lambda: check(not m.has_said("pause"), "too early"))
        m.at(15., lambda: check(m.resume.get_status(0.)['pause_job'] == 1,
                                "pause_job"))
        m.ask(80., "pause_resume/resume")
        m.at(79.9, lambda: check(
            m.stats.state == "paused" and m.ran == ["PAUSE", "PAUSE"]
            and len(m.has_said(WILL_PAUSE)) == 2
            and m.nozzle.target_temp == 100.,
            "%s: a pause: %s, %s" % (what, asked, m.state())))
        m.run(90.)
        check(m.ran == ["PAUSE", "PAUSE", "MARK"]
              and m.stats.state == "complete" and not m.has_said("!!"),
              "%s: a pause and its end: %s" % (what, m.state()))
        check(m.resume.get_status(0.)['pause_job'] is None, "pause_job stays")
    for name, done in (("PAUSE", "paused"), ("RESUME", "resumed")):
        for what, m in all_machines():
            m.print_file("M109 S215", "MARK")
            m.script(8., name)
            m.script(10., "CANCEL_PRINT")
            m.run(30.)
            check(m.ran == ["CANCEL_PRINT"] and m.stats.state == "cancelled"
                  and m.has_said(IS_CANCELED + done)
                  and not m.has_said("!!"),
                  "%s, %s and then a cancel: %s" % (what, name, m.state()))
    # A print that is paused, and a heater that somebody waits for in it
    for what, m in all_machines():
        m.print_file("SLOW", "MARK")
        m.script(4., "PAUSE")
        wait = m.send("M109 S215", 10.)
        m.script(14., "CANCEL_PRINT")
        m.run(30.)
        check(m.ran == ["SLOW", "PAUSE", "CANCEL_PRINT"]
              and "Print canceled during" in wait['error']
              and m.stats.state == "cancelled",
              "%s: a wait in a pause: %s, %s" % (what, wait, m.state()))

# A line of the file that waits for the bed or the chamber: the print is
# paused at once, what was set stays set, and the line runs again - and
# waits - when the print goes on
def test_pause_of_a_wait_line():
    for lines, warm in (("M190 S60", None), ("m190 S60 ; the bed", None),
                        ("N7 M190 S60", None), ("M190 R60", heat_bed),
                        ("M191 S45", None)):
        for what, m in all_machines(on_error="MARK"):
            what = "%s, %s" % (lines, what)
            if warm is not None:
                warm(m)
            m.print_file("SLOW SECONDS=1", lines, "MARK")
            target = 0. if "191" in lines else 60.
            asked = m.ask(10., "pause_resume/pause")
            m.at(11.2, lambda: check(
                m.stats.state == "paused" and m.resume.is_paused
                and m.ran == ["SLOW", "PAUSE"] and asked['error'] is None
                and m.bed.target_temp == target and not m.gcode.mutex.test()
                and not m.has_said(WILL_PAUSE) and not m.has_said("!!"),
                "%s: a pause: %s, %s" % (what, asked, m.state())))
            m.ask(12., "pause_resume/resume")
            # (it waits again, and no more than once)
            m.at(13., lambda: check(m.stats.state == "printing"
                                    and m.gcode.mutex.test()
                                    and m.ran == ["SLOW", "PAUSE"],
                                    "%s: no wait: %s" % (what, m.state())))
            m.at(20., lambda: setattr(m.room, 'temp', 46.))
            m.run(1500.)
            check(m.ran == ["SLOW", "PAUSE", "MARK"]
                  and m.stats.state == "complete" and not m.has_said("!!"),
                  "%s: %s" % (what, m.state()))
    # A pause that fails: the line waits again, and to its end
    for what, m in all_machines(on_error="MARK"):
        m.add_macro("PAUSE", "FAIL\n%s")
        m.print_file("M190 S60", "MARK")
        asked = m.ask(10., "pause_resume/pause")
        m.at(15., lambda: check(asked['error'] == "a command that fails"
                                and m.stats.state == "printing",
                                "%s: %s" % (what, asked)))
        m.run(600.)
        check(m.ran == ["MARK"] and m.stats.state == "complete",
              "%s: a pause that fails: %s" % (what, m.state()))
    # A cancel in that pause, and one that comes right after the pause
    for when in (10.01, 14.):
        for what, m in all_machines():
            m.print_file("M190 S100", "MARK")
            m.ask(10., "pause_resume/pause")
            asked = m.ask(when, "pause_resume/cancel")
            m.run(20.)
            check(m.ran[-1:] == ["CANCEL_PRINT"] and "MARK" not in m.ran
                  and m.stats.state == "cancelled" and not asked['error'],
                  "%s: a cancel at %.2f: %s" % (what, when, m.state()))
    # What else a line may be is not run twice: a macro in place of the
    # command, another command that waits for the bed, and a line that
    # somebody typed
    for name, line in (("M190", "M190 S60"), ("NEST", "NEST")):
        for what, m in all_machines():
            m.add_macro(name, "MARK\nTEMPERATURE_WAIT SENSOR=extruder"
                        " MINIMUM=60")
            m.print_file("M104 S60", line, "SLOW SECONDS=1")
            m.ask(8., "pause_resume/pause")
            m.ask(200., "pause_resume/resume")
            m.at(199., lambda: check(m.ran == ["MARK", "PAUSE"]
                                     and m.stats.state == "paused",
                                     "%s: %s" % (what, m.state())))
            m.run(300.)
            check(m.ran == ["MARK", "PAUSE", "SLOW"] and m.has_said(WILL_PAUSE)
                  and m.stats.state == "complete",
                  "%s, a macro as %s: %s" % (what, name, m.state()))
    for first in ("SLOW", "M190 S30"):
        m = Machine()
        m.print_file(first, "MARK")
        typed = m.script(2.5, "M190 S60")
        m.ask(20., "pause_resume/pause")
        m.at(22., lambda: check(m.stats.state == "printing"
                                and m.gcode.mutex.test(), "a typed line"))
        m.run(300.)
        check(m.stats.state == "paused" and m.ran[-1:] == ["PAUSE"]
              and "MARK" not in m.ran and typed['error'] is None,
              "a typed M190 after %s: %s, %s" % (first, typed, m.state()))

# The steps of a command are its own: a PAUSE in it pauses, also with a
# cancel that waits
def test_nested_pause():
    for what, m in all_machines():
        paused = []
        def change(gcmd):
            m.nest("SLOW\nPAUSE")
            paused.append(m.resume.is_paused)
        m.gcode.register_command("CHANGE", change)
        m.print_file("CHANGE", "MARK")
        m.ask(4., "pause_resume/cancel")
        m.run(20.)
        check(paused == [True] and m.ran == ["SLOW", "PAUSE", "CANCEL_PRINT"]
              and m.stats.state == "cancelled",
              "%s: a PAUSE in a command: %s, %s" % (what, paused, m.state()))

# A filament that ran out or is stuck: what is run for that waits for a
# temperature.  A cancel is no step that failed
def test_filament():
    script = types.SimpleNamespace(create_template_context=lambda: {},
                                   render=lambda context: "M109 S100\nMARK")
    def run_out(m):
        s = object.__new__(indx_filament_sensors.IndxFilamentSensors)
        s.sensors = [types.SimpleNamespace(state="no_filament", enabled=True)]
        s._tool_in_head = lambda: 0
        s._print_state = lambda: m.stats.state
        s.handled, s.runout_gcode, s.runout_pause = {0}, script, True
        def found():
            if m.tc is not None:
                m.tc.tool = 0
                m.tc.note_print_tool()
            s._runout(0, s._job_number())
        return s, found
    def stuck(m):
        s = object.__new__(indx_stuck_filament.IndxStuckFilament)
        s.changer = types.SimpleNamespace(
            tool=0, is_printing=lambda: m.stats.state == "printing",
            current_job=lambda fresh=True: (1, "file", m.stats.state))
        s.enabled, s.acting, s.window = True, True, []
        s.min_pull = s.limit = 1000.
        s.stuck_tool, s.scripts = None, {'stuck': script}
        return s, lambda: s._found(1, 0, "stuck", 5000.)
    for make in (run_out, stuck):
        for changer in (False, True):
            for cancel in (True, False):
                m = Machine(False, changer)
                m.gcode.register_command("M400", lambda gcmd: None)
                s, found = make(m)
                s.printer, s.reactor, s.gcode = m.printer, m.reactor, m.gcode
                s.name = "filament"
                m.print_file("SLOW", "SLOW")
                m.at(4., found)
                if cancel:
                    m.ask(12., "pause_resume/cancel")
                m.run(200.)
                what = "%s, canceled %s: %s" % (make.__name__, cancel,
                                                m.state())
                if cancel:
                    check(m.ran == ["SLOW", "CANCEL_PRINT"]
                          and m.stats.state == "cancelled", what)
                else:
                    check(m.ran == ["SLOW", "MARK", "SLOW"]
                          and m.stats.state == "complete", what)
                check(not m.has_said("The next step failed"), what)

# A plain filament sensor goes by whether anything moves (idle_timeout), which
# it still does when a print has just ended.  With the tool changer it is
# known that there is no print: nothing is paused then, and the next one
# starts.  What it does in a print is as ever, also in the first lines that a
# host streams, which the tool changer counts only every five seconds
def add_switch(m):
    m.gcode.register_command("M400", lambda gcmd: None)
    m.objects['gcode_macro'].load_template = (
        lambda config, option, default='': types.SimpleNamespace(
            render=lambda: "MARK"))
    sensor = filament_switch_sensor.RunoutHelper(base.FakeConfig(
        m.printer, "filament_switch_sensor x", pause_delay=.5, event_delay=1.))
    sensor.min_event_systime = 0.
    sensor.filament_present = True
    m.objects['idle_timeout'] = base.FakeIdleTimeout()
    return lambda: sensor.note_filament_present(m.reactor.now, False), sensor

def test_switch_sensor():
    for what, m in all_machines():
        run_out, sensor = add_switch(m)
        m.print_file("SLOW SECONDS=5", "SLOW")
        m.at(5., run_out)
        m.run(20.)
        check(m.ran == ["SLOW", "PAUSE", "MARK"] and m.resume.is_paused
              and m.stats.state == "paused",
              "%s, a runout in a print: %s" % (what, m.state()))
    for soft in (False, True):
        m = Machine(soft, True)
        run_out, sensor = add_switch(m)
        m.print_file("SLOW SECONDS=1")
        m.at(5., run_out)
        m.at(9., lambda: check(
            m.ran == ["SLOW"] and not m.resume.is_pause_held()
            and m.stats.state == "complete" and not m.has_said("action:")
            and sensor.min_event_systime < 9.,
            "a runout after a print: %s" % (m.state(),)))
        check_next(m, 10., "a runout after a print")
    m = Machine(True, True)
    peer = base.Peer(m)
    m.objects['gcode_io'] = peer.io
    m.gcode.register_command("G1", None)
    m.gcode.register_command("G1", lambda gcmd: None)
    run_out, sensor = add_switch(m)
    peer.send(2.4, *(["G1 X%d" % (i,) for i in range(40)]
                     + ["SLOW SECONDS=2"] * 2))
    m.at(3., run_out)
    m.run(9.)
    check(m.resume.is_paused and m.has_said("action:paused")
          and "MARK" in m.ran and m.tc.host_prints == 1,
          "a runout in the first lines of a host: %s" % (m.state(),))

# The print of a host: the wait is answered, no further line of it runs,
# and the host is told once
def test_host_print():
    more = [HEAT, "G1 X80", "M105", "MARK", "PAUSE"]
    for wait in ([HEAT, WAIT], [ROOM + " MINIMUM=30"]):
        m, tc, peer = base.host_machine()
        webhooks.GCodeHelper(m.printer)
        endpoints, asked = m.objects['webhooks'].endpoints, []
        peer.send(2.4, *(wait + more))
        def cancel():
            endpoints["gcode/script"](WebRequest(script="CANCEL_PRINT JOB=1"))
            asked.append(m.reactor.now)
        m.at(8., lambda: check(m.resume._find_job() == (1, "host"),
                               "the host's print"))
        m.at(8.1, cancel)
        m.run(20.)
        said = "\n".join(m.said).split("\n")
        check(asked and asked[0] < 9.3 and m.ran == ["CANCEL_PRINT"]
              and "G1 X80" not in m.moved
              and said.count("ok") == len(wait + more)
              and len([s for s in said if "action:cancel" in s]) == 1
              and not [s for s in said if s.startswith("!!")],
              "a host's print: %s, moved %s, %s, told %s"
              % (asked, m.moved, m.state(), said))

# The printer's own screens: a Cancel does not stand in line behind a Pause
# that waits, and what is refused is shown
def knob(m):
    screen = object.__new__(menu.MenuManager)
    screen.printer, screen.gcode = m.printer, m.gcode
    screen.gcode_queue = []
    return screen.queue_gcode

def test_own_screens():
    def touch(m):
        screen = object.__new__(gt911_touch.GT911Touch)
        screen.printer, screen.reactor = m.printer, m.reactor
        return screen._run_gcode
    for make in (knob, touch):
        for what, m in all_machines():
            what = "%s, %s" % (make.__name__, what)
            send = make(m)
            m.print_file("M109 S215", "MARK")
            m.at(8., lambda: send("\nPAUSE\n"))
            m.at(10., lambda: send("\nCANCEL_PRINT\n"))
            m.at(11.2, lambda: check(m.stats.state == "cancelled",
                                     "%s: %s" % (what, m.state())))
            m.run(20.)
            check(m.ran == ["CANCEL_PRINT"], "%s: %s" % (what, m.state()))
            for line, said in (("PAUSE JOB=9", OTHER_PRINT + "paused"),
                               ("\nPAUSE JOB=9 ;x", OTHER_PRINT + "paused"),
                               ("CANCEL_PRINT JOB=", "CANCEL_PRINT: JOB has"
                                " to be a whole number. No print was"
                                " canceled.")):
                m = Machine()
                send = make(m)
                m.print_file("SLOW", "MARK")
                m.at(4., lambda: send(line))
                m.at(4.1, lambda: send("MARK"))
                m.run(20.)
                check(m.has_said("!! " + said) and m.stats.state == "complete"
                      and sorted(m.ran) == ["MARK", "MARK", "SLOW"],
                      "%s: %r is refused: %s" % (what, line, m.state()))

# A SOFT_ABORT of the menu goes around the wait that has g-code, however it
# is written there
def test_menu_abort():
    manager = menu.MenuManager
    try:
        for script in ("SOFT_ABORT", "\nSOFT_ABORT ;stop\n", "SOFT_ABORT;stop",
                       "; stop it\nsoft_abort", "N3 SOFT_ABORT*12"):
            manager._soft_cancel_hooked = False
            queue_gcode = manager.queue_gcode
            m = Machine(True, True)
            send = knob(m)
            manager.queue_gcode = queue_gcode
            m.print_file("M109 S215", "MARK")
            m.at(8., lambda: send(script))
            m.run(10.)
            check(m.ran == ["CANCEL_PRINT"] and m.is_over("standby"),
                  "%r in the menu: %s" % (script, m.state()))
    finally:
        manager._soft_cancel_hooked = True

# What a screen can see while its request waits
def test_status():
    for what, m in all_machines():
        def status():
            state = m.resume.get_status(0.)
            return state['cancel_job'], state['pause_job']
        seen = []
        for when in (3., 5., 6.5, 12.):
            m.at(when, lambda: seen.append(status()))
        m.print_file("SLOW SECONDS=9", "MARK")
        m.script(4., "PAUSE")
        m.script(6., "CANCEL_PRINT")
        m.run(20.)
        check(seen == [(None, None), (None, 1), (1, 1), (None, None)],
              "%s: %s" % (what, seen))

def main():
    # (each error of a file that is printed is logged)
    logging.disable(logging.CRITICAL)
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
