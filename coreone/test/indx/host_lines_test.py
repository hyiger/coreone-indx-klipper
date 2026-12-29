#!/usr/bin/env python3
# A pause and a stop of a print whose lines a host sends one by one (OctoPrint
# and others): what is on its way by then.  A pause that is no line of the host
# comes after those lines, whoever asks for it, and none of them runs in it
# (klippy/extras/pause_resume.py).  A stop drops them, all of them, before the
# host is told (GCodeIO of klippy/gcode.py).
#
# With klippy's own reactor (in a time of its own), g-code, mutex, reader and
# sections, on the machine of wait_end_test.py, and a host that is as fast or as
# slow as real ones.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import functools, types

import wait_end_test as base
from wait_end_test import HEAT, check
from extras import (estall_detect, filament_switch_sensor,
                    indx_filament_sensors,
                    indx_heatbreak_fan, indx_stuck_filament, indx_toolchanger,
                    indx_waste_bin)
import gcode as klippy_gcode
import waste_bin_pause_test

ALREADY_OVER = "That print is already over, so it wasn't paused"

# A host that waits for the answers: no more than `ahead` lines are out that
# have none, each is sent by itself, `delay` seconds after the host read what
# lets it go out.  It stops for "action:paused" and "action:cancel" once it
# reads them, goes on for "action:resumed", and sends `end` for a cancel.  For
# an error OctoPrint (2.0.3) ends its print, also if it was told of a pause but
# a line still waits for its "ok": those are kept in `errors`
class Host:
    def __init__(self, m, peer, lines, ahead=1, delay=.005, end=(),
                 stops=False):
        self.m, self.peer, self.lines = m, peer, list(lines)
        self.ahead, self.delay, self.end = ahead, delay, list(end)
        self.out = self.answered = 0
        self.runs, self.told, self.text = True, [], ""
        self.errors, self.messages, self.stops = [], [], stops
        m.reactor.register_timer(self.poll, 2.)
    def poll(self, eventtime):
        try:
            self.text += self.peer.sock.recv(65536).decode()
        except BlockingIOError:
            pass
        said = self.text.split("\n")
        self.text = said.pop()
        self.go_on()
        for line in said:
            if line == "ok":
                self.answered += 1
            elif line.startswith("!!"):
                if self.runs or self.out > self.answered:
                    self.errors.append(line)
                    self.runs = self.runs and not self.stops
            elif not line.startswith("// action:"):
                self.messages.append(line)
            elif (line.startswith("// action:")
                  and not line.startswith("// action:prompt_")):
                self.told.append(line.split(":")[1])
                self.runs = line.endswith(("resumed", "cancel"))
                if line.endswith("cancel"):
                    self.lines[self.out:] = self.end
            # (the next line goes out for an "ok" also if what was read with it
            # says to stop)
            self.go_on()
        return eventtime + .0002
    def go_on(self):
        while (self.runs and self.out < len(self.lines)
               and self.out - self.answered < self.ahead):
            self.send(self.lines[self.out])
            self.out += 1
    def send(self, line):
        self.m.at(self.m.reactor.now + self.delay,
                  lambda: self.peer.sock.sendall((line + "\n").encode()))

HOSTS = [(1, .0005), (1, .005), (1, .02), (2, .001), (4, .001), (4, .02)]

# A printer that notes what runs, and whether that is in a pause.  Each line
# takes a while, as one that waits for its place among the moves
class Bench:
    def __init__(self, line_time=.03):
        self.m, self.tc, self.peer = base.host_machine()
        m, tc = self.m, self.tc
        self.ran, self.line_time = [], line_time
        tc.tool, tc.verified, tc.unknown_nozzle = 0, True, False
        tc.change_due = tc.notice = None
        tc.is_print_tool = lambda tool: True
        self.cleaner = m.objects['indx_nozzle_cleaner'] = (
            waste_bin_pause_test.Cleaner(m.printer))
        tc.is_in_bin = self.cleaner.is_inside_bin
        tc.get_bin_problem = lambda was_in_bin: None
        for name, func in (("G1", None), ("G12", self.cleaner.cmd_G12),
                           ("T1", self.pick), ("HOST_PRINT", tc.cmd_HOST_PRINT),
                           ("M400", None), ("M104", None), ("FAIL", self.fail)):
            m.gcode.register_command(name, None)
            m.gcode.register_command(name, self.note(func, name))
        self.shutdown = False
        m.printer.is_shutdown = lambda: self.shutdown
        # What the macro of a client does: it looks at the printer, and then
        # has its steps
        pause = m.gcode.ready_gcode_handlers["PAUSE"]
        self.before = self.after = lambda: None
        def macro(gcmd):
            self.look = (list(self.ran), tc.tool, m.reactor.now)
            self.before()
            pause(gcmd)
            self.ran.append("PAUSE")
            self.after()
        m.gcode.ready_gcode_handlers["PAUSE"] = macro
    def note(self, func, name):
        def run(gcmd):
            if name not in ("M400", "M104"):
                self.ran.append(("(paused) " if self.m.resume.is_paused
                                 else "") + gcmd.get_commandline())
            if func is not None:
                func(gcmd)
            self.m.reactor.pause(self.m.reactor.now + self.line_time)
        return run
    def pick(self, gcmd):
        self.tc.tool = 1
    def fail(self, gcmd):
        # (somewhere else, as a step that has moved the head)
        self.m.objects['toolhead'].get_position = lambda: [9., 0., 0., 0.]
        raise gcmd.error("a line that fails")
    def said(self, text):
        return [s for s in "\n".join(self.m.said).split("\n") if text in s]
    def screen(self, script):
        try:
            self.m.resume.run_sent(script)
        except klippy_gcode.CommandError:
            pass

######################################################################
# Who pauses a print
######################################################################

def section(b, cls, **values):
    m = b.m
    s = object.__new__(cls)
    s.printer, s.reactor, s.gcode = m.printer, m.reactor, m.gcode
    s.name, s.changer = "test", b.tc
    s.__dict__.update(values)
    return s

def by_screen(b):
    return lambda: b.screen("PAUSE JOB=1")
# (typed at a console, or a step of a macro there)
def by_macro(b):
    b.m.gcode.register_command("NEST", lambda gcmd: (
        b.m.gcode.run_script_from_command("PAUSE")))
    return lambda: b.m.gcode.run_script("NEST")
def by_runout(b):
    s = section(b, indx_filament_sensors.IndxFilamentSensors, handled={0},
                runout_gcode=None, runout_pause=True, runout_tool=None,
                sensors=[types.SimpleNamespace(state="no_filament",
                                               enabled=True)])
    return lambda: s._runout(0, 1)
def by_stuck_filament(b):
    s = section(b, indx_stuck_filament.IndxStuckFilament, enabled=True,
                min_pull=1000., limit=12000., stuck_tool=None, scripts={},
                window=[], acting=False)
    return lambda: s._act(0, "stuck", 13000.)
def by_fan(b):
    head = types.SimpleNamespace(get_status=lambda eventtime: {'target': 215.})
    s = section(b, indx_heatbreak_fan.IndxHeatbreakFan, stalled=True,
                told=True, acting=True, paused_job=None, message_job=None,
                script=None, head=head)
    return lambda: s._act(1)
def by_lost_nozzle(b):
    tc = b.tc
    tc.heater = types.SimpleNamespace(set_temp=lambda temp: None)
    tc.head = types.SimpleNamespace(set_heater_inhibit=lambda reason: None)
    tc.counts['lost_nozzles'] = 0
    tc._set_tool = lambda tool: setattr(tc, 'tool', tool)
    return lambda: tc._handle_lost_tool(0.)
# (klippy's own sensor tells the host at once, and then waits)
def by_switch_sensor(b, script="", **values):
    b.m.objects['gcode_macro'].load_template = (
        lambda config, option, default='': types.SimpleNamespace(
            render=lambda: script))
    s = filament_switch_sensor.RunoutHelper(base.FakeConfig(
        b.m.printer, "filament_switch_sensor x", pause_delay=.1,
        event_delay=1., runout_gcode=script, **values))
    return lambda: s._runout_event_handler(b.m.reactor.now)
def by_waste_bin(b):
    indx_waste_bin.load_config(base.FakeConfig(
        b.m.printer, "indx_waste_bin", purged_gcode="PAUSE"))
    return None

SOURCES = (by_screen, by_macro, by_runout, by_stuck_filament, by_fan,
           by_lost_nozzle, by_switch_sensor, by_waste_bin)
PURGE = ["G12 S90", "G12 S30", "G12 S91"]

# Every line of the print runs once and in its order, those that were sent by
# then before the pause, and the print goes on with the next one
def test_pause():
    for source in SOURCES:
        for ahead, delay in HOSTS:
            for line_time in (0., .03):
                what = "%s, %d lines ahead, %.4f s, lines of %.2f s" % (
                    source.__name__, ahead, delay, line_time)
                b = Bench(line_time)
                m, tc = b.m, b.tc
                lines = ["G1 X%d" % (i,) for i in range(200)]
                lines[10:10] = PURGE
                host = Host(m, b.peer, lines, ahead, delay)
                ask = source(b)
                if ask is not None:
                    m.at(2.5 if line_time else 2.05, ask)
                states = []
                def look():
                    states.append((tc.current_job(), len(b.ran), host.out))
                m.at(5., look)
                def resume():
                    tc.tool = 0
                    b.screen("RESUME JOB=1")
                m.at(5.1, resume)
                m.run(20.)
                check(states[0][0] == (1, "host", "paused"),
                      "%s: %s" % (what, states))
                where = b.ran.index("PAUSE")
                check(b.ran == lines[:where] + ["PAUSE"] + lines[where:],
                      "%s: %s..., %s" % (what, b.ran[max(where - 5, 0):
                                                    where + 8], b.look))
                # (the macro of a client looks at the place once it is right)
                check(b.look[0] == lines[:where] and states[0][1:]
                      == (where + 1, where) and 0 < where < len(lines),
                      "%s: %s, after %d" % (what, states, where))
                check(host.told == ["paused", "resumed"] and not host.errors,
                      "%s: told %s, errors %s"
                      % (what, host.told, host.errors))
                if source is by_waste_bin:
                    check(where <= 13 + 2 * ahead + 2, "%s: late, %d"
                          % (what, where))
    print("ok   no line of a host runs in a pause that isn't its own")

# However many lines a host sends ahead: as long as it waits for an answer to
# them at some time, none that it had sent is left for the pause (#517)
def test_many_ahead():
    for source in (by_screen, by_runout, by_switch_sensor):
        for ahead in (99, 100, 101, 128, 500, 998):
            b = Bench(0.)
            lines = ["SLOW SECONDS=1"] + ["G1 X%d" % (i,) for i in range(2000)]
            host = b.host = Host(b.m, b.peer, [], ahead, .001)
            # (all but the last one of them are on their way when the first one
            # runs: not at once, as a socket takes only so many)
            def first(i):
                b.peer.sock.sendall((lines[i] + "\n").encode())
            for i in range(ahead):
                b.m.at(2. + i * .0002, lambda i=i: first(i))
            host.lines, host.out = lines, ahead
            b.m.at(2.5, source(b))
            b.m.run(8.)
            where = b.ran.index("PAUSE")
            check(b.ran == lines[1:where + 1] + ["PAUSE"]
                  and where + 1 == b.host.out == b.host.answered
                  and where + 1 >= ahead and b.host.told == ["paused"]
                  and b.tc.current_job() == (1, "host", "paused"),
                  "%s, %d lines ahead: a pause after %d, %d sent, then %s"
                  % (source.__name__, ahead, where, b.host.out,
                     b.ran[where + 1:][:3]))
    print("ok   however many lines a host sends ahead")

######################################################################
# What those lines may be
######################################################################

# A host whose first line takes a while, and which sends all the others while it
# runs: klippy has read them when something happens
def run_with(lines, ask, before=None, until=8., first="SLOW SECONDS=1"):
    b = Bench(0.)
    b.host = Host(b.m, b.peer, [first], len(lines) + 1, .001)
    b.m.at(2.2, lambda: b.host.lines.extend(lines))
    if before is not None:
        before(b)
    b.m.at(2.5, ask(b))
    b.m.run(until)
    return b

# A script that writes a whole file and waits for no answer.  (Somebody reads
# them: the answers, as they come)
def write(b, lines):
    data, answers = "".join([line + "\n" for line in lines]).encode(), []
    def poll(eventtime):
        try:
            answers.append(b.peer.sock.recv(65536).decode())
        except BlockingIOError:
            pass
        return eventtime + .001
    b.m.reactor.register_timer(poll, 2.)
    b.m.at(2., lambda: b.peer.sock.sendall(data))
    return answers

# What a host sends of its own among them does what it does otherwise
def test_lines():
    for source in (by_screen, by_runout, by_switch_sensor):
        def check_ran(what, b, ran, state, told, held):
            job = b.tc.current_job()[2]
            check(b.ran == ran and job == state and b.host.told == told
                  and b.m.resume.is_pause_held() == held
                  and b.host.answered == b.host.out,
                  "%s, %s: %s, %s, told %s, held %s, said %s" % (
                      source.__name__, what, b.ran, job, b.host.told,
                      b.m.resume.is_pause_held(), b.m.said[-6:]))
            # (either a pause, or a word about that)
            check(held or source is not by_screen or b.said(ALREADY_OVER),
                  "%s: said %s" % (what, b.m.said))
        # Its print ends with them (and a host that was told to wait may have
        # another one: test_next_print)
        for end in (["HOST_PRINT STATE=end"], ["CANCEL_PRINT"],
                    ["M84", "CANCEL_PRINT", "HOST_PRINT STATE=end"]):
            b = run_with(["G1 X1"] + end + ["M105"], source)
            check(b.m.moved == ["M105"], "%s: %s" % (end, b.m.moved))
            told = ["paused", "cancel" if "CANCEL_PRINT" in end else "resumed"]
            check_ran(end, b, ["G1 X1"] + [l for l in end if "HOST" in l],
                      "none", told, False)
        # It is paused by them: once.  (What comes behind such a line runs in
        # that pause, as ever)
        b = run_with(["G1 X1", "PAUSE", "G1 X2"], source)
        check_ran("PAUSE", b, ["G1 X1", "PAUSE", "(paused) G1 X2", "PAUSE"],
                  "paused", ["paused"], True)
        check(b.m.resume.pause_count == 1, "paused twice")
        b = run_with(["G1 X1", "HOST_PRINT STATE=pause"], source)
        check_ran("STATE=pause", b, ["G1 X1", "HOST_PRINT STATE=pause",
                                     "PAUSE"], "paused", ["paused"], True)
        # One fails: that stops the print, and there is nothing to pause
        b = run_with(["G1 X1", "FAIL", "G1 X2"], source)
        check_ran("FAIL", b, ["G1 X1", "FAIL"], "none", ["paused", "cancel"],
                  False)
        # Another tool: that is the one that the print goes on with
        b = run_with(["T1", "G1 X2"], source)
        check_ran("T1", b, ["T1", "G1 X2", "PAUSE"], "paused", ["paused"],
                  True)
        check(b.look[1] == 1, "the macro has seen tool %s" % (b.look[1],))
    print("ok   what a host sends for itself before a pause")

# A host that prints one job after the other: a pause that comes as the first
# one ends is none of the next, and the host doesn't wait for a RESUME that
# nobody has a reason to send
def test_next_print():
    first = ["G1 X1", "G1 X2", "G1 X3", "HOST_PRINT STATE=end"]
    second = ["HOST_PRINT STATE=start"] + ["G1 Y%d" % i for i in range(20)]
    for source in (by_screen, by_runout, by_switch_sensor):
        taken_back = 0
        for ahead, delay in HOSTS:
            what = "%s, %d lines ahead, %.4f s" % (source.__name__, ahead,
                                                   delay)
            b = Bench(.5)
            host = Host(b.m, b.peer, first + second, ahead, delay)
            ask, asked = source(b), []
            def watch(eventtime):
                if "G1 X3" in b.ran and not asked:
                    asked.append(b.m.reactor.register_callback(
                        lambda e: ask()))
                return eventtime + .01
            b.m.reactor.register_timer(watch, 2.)
            b.m.run(30.)
            lines, job = first + second, b.tc.current_job(False)
            if b.m.resume.is_paused:
                # (it came before the end was on its way)
                check(b.ran == first[:3] + ["PAUSE"]
                      and host.told == ["paused"] and job[2] == "paused",
                      "%s, paused: ran %s, told %s, %s"
                      % (what, b.ran, host.told, job))
                continue
            check(b.ran == lines and host.told in ([], ["paused", "resumed"])
                  and job == (2, "host", "printing"),
                  "%s: ran %s, told %s, %s" % (what, b.ran, host.told, job))
            taken_back += len(host.told) > 0
        check(taken_back, "%s: never as the print ended" % (source.__name__,))
    print("ok   the next print of a host whose last one ended in a pause")

# The g-code that somebody has for such a pause, as the stock macros: PAUSE, and
# then more.  The PAUSE lets the lines run that the host has sent, among them
# the end of its print, and fails.  The next print is none of its business: it
# goes on, with its nozzle hot (#502).  If the script fails in the same print,
# that one is paused all the same
def test_script_and_next_print():
    def with_script(source, script, set_script):
        def ask(b):
            func = source(b)
            template = types.SimpleNamespace(
                create_template_context=lambda: {},
                render=lambda context=None: script)
            for cell in func.__closure__:
                s = cell.cell_contents
                if hasattr(s, 'changer'):
                    set_script(s, template)
            return func
        return ask
    sources = (
        (by_runout, lambda s, t: setattr(s, 'runout_gcode', t)),
        (by_stuck_filament, lambda s, t: s.scripts.update(stuck=t)),
        (by_fan, lambda s, t: setattr(s, 'script', t)))
    ends, starts = "HOST_PRINT STATE=end", "HOST_PRINT STATE=start"
    for source, set_script in sources:
        for script in (None, "PAUSE\nMARK", "PAUSE\nM400\nFAIL", "FAIL\nPAUSE",
                       "MARK\nPAUSE"):
            for lines in (["G1 X44", ends, starts, "G1 X45"],
                          ["G1 X44", "CANCEL_PRINT", starts, "G1 X45"],
                          ["G1 X44", ends], ["G1 X44", "G1 X45"]):
                what = "%s, script %r, %s" % (source.__name__, script, lines)
                ask = (source if script is None
                       else with_script(source, script, set_script))
                heats = []
                def before(b):
                    b.m.gcode.register_command("M104", None)
                    b.m.gcode.register_command("M104", lambda gcmd: (
                        heats.append((b.tc.current_job(False)[0],
                                      gcmd.get_commandline()))))
                    b.beeps = []
                    b.m.printer.register_event_handler(
                        "indx_beeper:needs_user", lambda: b.beeps.append(1))
                b = run_with(lines, ask, before)
                job, moves = b.tc.current_job(), [
                    line for line in b.ran if line.startswith("G1")]
                what += ": %s, moves %s, told %s, heaters %s, %d beeps" % (
                    job, moves, b.host.told, heats, len(b.beeps))
                if starts in lines:
                    check(job == (2, "host", "printing") and moves == lines[
                        :1] + lines[-1:] and not b.m.resume.is_paused
                          and not b.m.resume.is_pause_held()
                          and b.host.told[-1] in ("resumed", "cancel")
                          and b.host.told.count("paused") == 1
                          and not [h for h in heats if h[0] != 1]
                          and not b.beeps, what)
                elif ends in lines:
                    check(job[2] == "none" and not b.m.resume.is_paused
                          and not b.beeps, what)
                else:
                    check(job == (1, "host", "paused") and moves == lines
                          and b.m.resume.is_paused
                          and b.m.resume.is_pause_held()
                          and b.host.told == ["paused"]
                          and (source is not by_fan or script is not None
                               and "FAIL" not in script or heats)
                          and b.beeps == [1], what)
    print("ok   the g-code of a sensor whose pause ends with the print")

# What does this without a pause of its own: a switch sensor that leaves it to
# its script, or the watch for a clog.  Nor does the waste bin tell anybody to
# pause a print that is over
def test_script_without_a_pause():
    ends, starts = "HOST_PRINT STATE=end", "HOST_PRINT STATE=start"
    def by_script_of_a_switch(b):
        return by_switch_sensor(b, "PAUSE\nG1 X99", pause_on_runout=False)
    def by_estall(b):
        s = section(b, estall_detect.EStallDetect, on_stall="pause",
                    stall_template=types.SimpleNamespace(render=lambda: ""))
        for name in ("M117", "M118"):
            b.m.gcode.register_command(name, None)
            b.m.gcode.register_command(name, b.note(None, name))
        return lambda: s._run_action("a clog")
    def by_bin(b):
        w = indx_waste_bin.load_config(base.FakeConfig(
            b.m.printer, "indx_waste_bin", purged_gcode="PAUSE\nG1 X99"))
        w.due_job = 1
        return lambda: w._act(0.)
    for source in (by_script_of_a_switch, by_estall, by_bin):
        for lines in (["G1 X44", ends, starts, "G1 X45", "G1 X46"],
                      ["G1 X44", ends], ["G1 X44", "G1 X45"]):
            b = run_with(lines, source)
            what = "%s, %s: ran %s, %s, told %s, said %s" % (
                source.__name__, lines, b.ran, b.tc.current_job(),
                b.host.told, b.host.messages)
            # (what it says about the clog comes before those lines)
            own = [line for line in b.ran if line in (
                "PAUSE", "G1 X99", "(paused) G1 X99")]
            if starts in lines:
                check(b.tc.current_job() == (2, "host", "printing")
                      and not b.m.resume.is_pause_held() and not own
                      and [l for l in b.ran if l.startswith("G1")]
                      == ["G1 X44", "G1 X45", "G1 X46"]
                      and b.host.told in ([], ["paused", "resumed"])
                      and not b.host.errors
                      and not [s for s in b.host.messages if "bin" in s], what)
            elif ends in lines:
                check(b.tc.current_job()[2] == "none" and not own
                      and not b.m.resume.is_pause_held()
                      and not [s for s in b.host.messages if "bin" in s], what)
            else:
                check(b.tc.current_job() == (1, "host", "paused")
                      and "PAUSE" in own and b.m.resume.is_paused, what)
    print("ok   a script about a print that is over leaves the next one alone")

# A sensor of klippy's own notes its pause, and half a second later its script
# has its turn.  The file has failed by then: that pause is held for nobody,
# and neither the next file nor the runout of a host's print finds it
def test_runout_before_a_file_fails():
    for on_error in (None, "TURN_OFF_HEATERS", "CANCEL_PRINT"):
        for before in (1., .4, .1, .001, -.1):
            m = base.Machine(True, on_error=on_error)
            base.add_changer(m)
            def fails(gcmd):
                m.reactor.pause(m.reactor.now + 5.)
                raise gcmd.error("Move out of range")
            for name, func in (("M400", lambda gcmd: None), ("BAD", fails)):
                m.gcode.register_command(name, None)
                m.gcode.register_command(name, func)
            sensor = filament_switch_sensor.RunoutHelper(base.FakeConfig(
                m.printer, "filament_switch_sensor x", pause_delay=.5))
            m.objects['idle_timeout'] = types.SimpleNamespace(
                get_status=lambda eventtime: {'state': "Printing"})
            m.at(2.1, lambda: sensor.note_filament_present(2.1, True))
            m.print_file("MARK", "BAD", "MARK")
            m.at(7.4 - before, lambda: sensor.note_filament_present(
                m.reactor.now, False))
            held, errors = [], []
            m.at(10., lambda: held.append(m.resume.is_pause_held()))
            def send(script):
                try:
                    m.gcode.run_script(script)
                except klippy_gcode.CommandError as e:
                    errors.append(str(e))
            m.at(11., lambda: send("SDCARD_RESET_FILE"))
            m.at(12., lambda: send("SDCARD_PRINT_FILE FILENAME=a.gcode"))
            m.run(13.)
            check(held == [False] and not errors
                  and m.stats.state == "printing",
                  "a runout %.3f s before the file fails, on_error_gcode %s:"
                  " held %s, %s, %s" % (before, on_error, held, errors,
                                        m.stats.state))
    print("ok   a runout just before the file fails leaves no pause")

# A wait for a temperature among those lines takes minutes.  The pause is due
# until then: a screen shows it, and klippy says so, once
def test_wait_ahead():
    for source in (by_screen, by_runout):
        b = Bench(0.)
        m, states = b.m, []
        host = Host(m, b.peer, [HEAT, "SLOW SECONDS=2", base.WAIT, "G1 X1"])
        m.at(3., source(b))
        def look(eventtime):
            job = m.resume.get_status(eventtime)['pause_job']
            state = (job, m.resume.is_paused)
            if not states or states[-1] != state:
                states.append(state)
            return eventtime + .1
        m.reactor.register_timer(look, 2.)
        m.run(300.)
        check(states == [(None, False), (1, False), (None, True)]
              and b.ran == ["PAUSE"] and host.told == ["paused"]
              and host.out == 3,
              "%s, a wait on its way: %s, ran %s, told %s, %d sent" % (
                  source.__name__, states, b.ran, host.told, host.out))
        said = b.said("The print will pause after this step")
        check(len(said) == 1, "%s: said %s" % (source.__name__, said))
    print("ok   a pause that waits for a temperature is due")

# The user of the host presses Resume there, for a pause that somebody else
# asked for.  All that the host sends is what its script says
def test_host_resumes():
    resume = "HOST_PRINT STATE=resume"
    # Its next lines are these (after a time in which nothing comes)
    def goes_on(host, lines):
        host.lines[host.out:], host.runs = lines, True
    for source in SOURCES:
        what = source.__name__
        b = Bench(0.)
        m, tc = b.m, b.tc
        base_resume, resumed = m.gcode.ready_gcode_handlers["RESUME"], []
        def macro(gcmd):
            resumed.append(len(b.ran))
            base_resume(gcmd)
        m.gcode.ready_gcode_handlers["RESUME"] = macro
        ask = source(b)
        host = Host(m, b.peer, PURGE + ["SLOW SECONDS=1", "G1 X1"])
        if ask is not None:
            m.at(2.5, ask)
        seen = {}
        def look(name):
            seen[name] = (tc.current_job(), m.resume.is_paused, len(b.ran),
                          list(host.told))
        def in_the_host():
            look("paused")
            # (what a lost nozzle needs is done)
            tc.tool = 0
            goes_on(host, [resume, "G1 X50", "G1 X51"])
        m.at(6., in_the_host)
        m.at(8., lambda: look("resumed"))
        # The next pause is one again, and is ended at the printer.  A pause
        # that the host has by then is over with it
        for when, own in ((9., False), (12., True)):
            if own:
                m.at(when - .5, lambda: b.peer.sock.sendall(
                    b"HOST_PRINT STATE=pause\n"))
            m.at(when, lambda: b.screen("PAUSE JOB=1"))
            m.at(when + 1., lambda own=own: look(("paused", own)))
            m.at(when + 1.1, lambda: b.screen("RESUME JOB=1"))
            m.at(when + 2., lambda own=own: look(("resumed", own)))
        m.run(15.)
        paused, prints = (1, "host", "paused"), (1, "host", "printing")
        count = seen["paused"][2]
        check(seen["paused"][:2] == (paused, True), "%s: %s, ran %s"
              % (what, seen, b.ran))
        check(seen["resumed"] == (prints, False, count + 3,
                                  ["paused", "resumed"])
              and b.ran[count:count + 3]
              == ["(paused) " + resume, "G1 X50", "G1 X51"]
              and resumed[0] == count + 1,
              "%s, resumed in the host: %s, ran %s, RESUME after %s"
              % (what, seen, b.ran, resumed))
        for own in (False, True):
            check(seen["paused", own][:2] == (paused, True)
                  and seen["resumed", own][:2] == (prints, False),
                  "%s, the next pause, one of the host too: %s, %s"
                  % (what, own, seen))
    # One that is refused: the host stays paused, and so does the print
    b = Bench(0.)
    m, tc = b.m, b.tc
    host = Host(m, b.peer, ["SLOW SECONDS=1"], 4)
    tc.get_resume_problem = lambda *tool: "Another tool is in the head"
    m.at(2.5, by_screen(b))
    m.at(5., lambda: goes_on(host, [resume] + ["G1 X50"] * 5))
    m.run(8.)
    check(b.ran == ["PAUSE", "(paused) " + resume] and m.resume.is_paused
          and host.told == ["paused", "paused"]
          and tc.current_job() == (1, "host", "paused")
          and b.said("Another tool is in the head"), "refused: %s, told %s, %s"
          % (b.ran, host.told, tc.current_job()))
    # A line of the script that its host has for that fails before (a sensor
    # that this printer doesn't have, say), and the host is told that the print
    # stays paused.  It doesn't: the host is told that as well, once
    for by, script, told in (
            ("host", ["FAIL2", resume], ["paused", "resumed"]),
            ("host", ["FAIL2", "FAIL2", resume], ["paused", "resumed"]),
            ("host", [resume], []),
            # (while klippy still holds the pause of the print before)
            ("host, after a pause", ["FAIL2", resume], ["paused", "resumed"]),
            ("screen", ["FAIL2", resume], ["paused", "paused", "resumed"])):
        for ahead in (1, 4):
            b = Bench(0.)
            m, tc = b.m, b.tc
            def fail(gcmd):
                raise gcmd.error("No such sensor")
            m.gcode.register_command("FAIL2", fail)
            number = 1
            if by == "host, after a pause":
                m.resume.is_paused = m.resume.pause_command_sent = True
                m.resume.host_print, number = 1, 2
                tc._end_host_print()
                tc._start_host_print(True)
            host = Host(m, b.peer, ["SLOW SECONDS=1", "G1 X1"], ahead)
            if by == "screen":
                m.at(2.5, by_screen(b))
            else:
                m.at(3.5, lambda: b.peer.sock.sendall(
                    b"HOST_PRINT STATE=pause\n"))
            # (it sends all of its script, whatever it is told by then)
            def presses_resume():
                b.peer.sock.sendall(("\n".join(script) + "\n").encode())
                host.lines[host.out:] = ["G1 X50", "G1 X51"]
            m.at(6., presses_resume)
            m.run(8.)
            moves = [l.split(") ")[-1] for l in b.ran if "G1 " in l]
            check(tc.current_job() == (number, "host", "printing")
                  and m.resume.is_paused == (number > 1) and host.told == told
                  and moves == ["G1 X1", "G1 X50", "G1 X51"],
                  "paused by the %s, resumed with %s, %d ahead: %s, ran %s,"
                  " told %s" % (by, script, ahead, tc.current_job(), b.ran,
                                host.told))
    print("ok   a print that is resumed in its host")

# A host without the scripts for klippy that is resumed in the host alone, or
# that begins its next print while klippy still holds an old pause: it prints
# on, and a line that changes nothing is no reason to pause it again.  With a
# few moves (a jog) it may be a pause still, and so it is if that line has moved
# the head or is about the pause
def test_host_goes_on_alone():
    def quiet(gcmd):
        raise gcmd.error("No such sensor")
    many = ["G1 X%d" % i for i in range(30)]
    for fails, moves, goes_on in (
            ("FAIL2", many, True), ("FAIL2", many[:5], False),
            ("FAIL", many, False), ("RESUME_BASE", many, False)):
        for ahead in (1, 4):
            for before in (True, False):
                b = Bench(0.)
                m, tc = b.m, b.tc
                m.gcode.register_command("FAIL2", quiet)
                m.gcode.register_command("RESUME_BASE", quiet)
                host = Host(m, b.peer, ["SLOW SECONDS=1"], ahead)
                m.at(2.5, by_screen(b))
                def resumed_there():
                    if before:
                        # (the print of that pause is over, and the next one
                        # is not announced)
                        tc._end_host_print()
                        tc._start_host_print(False)
                        m.resume.host_print = tc.host_prints
                        tc._update_job()
                    host.lines[host.out:] = moves + [fails, "T1", "G1 X90"]
                    host.runs = True
                m.at(4., resumed_there)
                m.run(9.)
                ran = [l.split(") ")[-1] for l in b.ran]
                what = "%s after %d moves, %d ahead, next print %s" % (
                    fails, len(moves), ahead, before)
                check(ran[-2:] == ["T1", "G1 X90"] and host.told == ["paused"]
                      if goes_on else "T1" not in ran
                      and host.told == ["paused", "paused"],
                      "%s: ran %s, told %s, %s" % (
                          what, ran[-3:], host.told, tc.current_job()))
    print("ok   a host that prints on in a pause of klippy")

# A print that is paused before it had a run of moves (it heats, homes) is not
# known yet, without a HOST_PRINT.  A line about the pause that is refused, as
# of somebody who types it in the terminal of the host, is no end of it
def test_pause_before_the_moves():
    for line in ("RESUME", "PAUSE", "M600", "HOST_PRINT STATE=pause TEMP=-1"):
        for ahead in (1, 4):
            b = Bench(0.)
            m, tc = b.m, b.tc
            tc._end_host_print()
            def refused(gcmd):
                raise gcmd.error("It is refused")
            m.gcode.register_command("M600", refused)
            host = Host(m, b.peer, ["SLOW SECONDS=1"], ahead)
            m.at(2.5, lambda: b.screen("PAUSE"))
            def types():
                m.gcode.ready_gcode_handlers["PAUSE"] = refused
                tc.get_resume_problem = lambda *tool: "It is refused"
                host.send(line)
            m.at(5., types)
            before = []
            def look():
                before.append((tc.current_job()[2], m.resume.is_paused))
                tc.get_resume_problem = lambda *tool: None
                host.lines[host.out:] = ["G1 X50", "G1 X51"]
                b.screen("RESUME")
            m.at(6., look)
            m.run(8.)
            check(before == [("none", True)] and "cancel" not in host.told
                  and host.told[-1] == "resumed" and not m.resume.is_paused
                  and b.ran[-2:] == ["G1 X50", "G1 X51"],
                  "%s in a pause before the moves, %d ahead: %s, told %s, ran"
                  " %s" % (line, ahead, before, host.told, b.ran))
    print("ok   a line about a pause before the first moves")

# What a host reads of an error.  It ends its print for each one that says "!!"
def test_errors():
    host_of = functools.partial(Host, stops=True)
    resume = "HOST_PRINT STATE=resume"
    said = lambda b, text: [s for s in b.said(text) if s.startswith("!!")]
    # A RESUME that is refused, before the macro of the client, by a step of it
    # or by a message of it: the print stays paused in the host as well.  So
    # does one whose nozzle doesn't get back to its temperature
    def refused(b):
        b.tc.get_resume_problem = lambda *tool: "It is refused"
    def by_macro_with(step):
        def prepare(b):
            def macro(gcmd):
                step(b)
                raise gcmd.error("It is refused")
            b.m.resume.prev["RESUME"] = macro
        return prepare
    def by_heating(b):
        def heat(gcmd):
            raise gcmd.error("It is refused")
        b.m.gcode.register_command("M109", None)
        b.m.gcode.register_command("M109", heat)
        b.tc.from_host.pause_temp = 215.
        b.tc.heater = types.SimpleNamespace(get_temp=lambda t: (25., 0.))
    nested = lambda b: b.m.gcode.run_script_from_command("FAIL")
    message = lambda b: b.m.gcode.respond_raw("!! It is refused")
    for name, prepare in (
            ("refused", refused), ("a step", by_macro_with(nested)),
            ("a message", by_macro_with(message)), ("M109", by_heating)):
        for line in ([resume], ["RESUME"], [resume, "RESUME"]):
            if name == "M109" and line == ["RESUME"]:
                continue
            for ahead in (1, 4):
                what = "%s, %s, %d ahead" % (name, line, ahead)
                b = Bench(0.)
                host = host_of(b.m, b.peer, ["SLOW SECONDS=1"], ahead)
                b.m.at(2.5, by_screen(b))
                def goes_on():
                    prepare(b)
                    host.lines[host.out:] = line + ["G1 X50"] * 5
                    host.runs = True
                b.m.at(5., goes_on)
                b.m.run(8.)
                texts = [s for s in host.messages if s.endswith(
                    ("It is refused", "a line that fails"))]
                check(not host.errors and texts and host.told[-1] == "paused"
                      and b.tc.current_job() == (1, "host", "paused")
                      and "G1 X50" not in b.ran, "%s: errors %s, messages %s,"
                      " told %s, ran %s" % (what, host.errors, host.messages,
                                            host.told, b.ran))
                # (everybody else is told of an error)
                check(said(b, texts[0][3:]), "%s: %s" % (what, b.said("")))
    # An error of somebody else while the host prints: a button that is
    # refused, a macro of a timer, a nozzle that is lost
    lines = ["G1 X%d" % (i,) for i in range(60)]
    def button(b):
        return lambda: b.screen("PAUSE JOB=7")
    def script(b):
        def run():
            try:
                b.m.gcode.run_script("FAIL")
            except klippy_gcode.CommandError:
                pass
        return run
    for source, text in ((button, "Another print has started"),
                         (script, "a line that fails")):
        for ahead in (1, 4):
            b = Bench()
            host = host_of(b.m, b.peer, lines, ahead)
            b.m.at(2.5, source(b))
            b.m.run(12.)
            check(not host.errors and not host.told and said(b, text)
                  and [s for s in host.messages if text in s]
                  and [r for r in b.ran if r != "FAIL"] == lines,
                  "%s: errors %s, told %s, messages %s, ran %s"
                  % (text, host.errors, host.told, host.messages, b.ran))
    b = Bench()
    host = host_of(b.m, b.peer, lines)
    b.m.at(2.5, by_lost_nozzle(b))
    b.m.run(5.)
    check(not host.errors and said(b, "lost its nozzle")
          and [s for s in host.messages if "lost its nozzle" in s],
          "a lost nozzle: %s, %s" % (host.errors, host.messages))
    # (also while a host that has said that it prints has nothing to send, and
    # the printer is idle: nothing else would stop it)
    for marked in (True, False):
        b = Bench(0.)
        host = host_of(b.m, b.peer, ["G1 X1"])
        b.tc.from_host.marked = marked
        lose = by_lost_nozzle(b)
        def lost():
            b.m.objects['idle_timeout'].get_status = (
                lambda eventtime: {'state': "Ready"})
            lose()
        b.m.at(3., lost)
        b.m.run(4.)
        check((host.told == ["paused"]) == marked and not host.errors
              and b.m.resume.is_paused == marked, "a nozzle that is lost while"
              " the host waits: told %s, %s" % (host.told, host.errors))
    # One without a print that klippy knows is a message as well: the host may
    # be in the first lines of one, or at its last
    for ask, text in ((script, "a line that fails"),
                      (button, "That print is already over")):
        b = Bench()
        b.tc._close_host_print()
        host = host_of(b.m, b.peer, lines)
        b.m.at(2.5, ask(b))
        b.m.run(4.)
        check(not host.errors and [s for s in host.messages if text in s],
              "%s without a print: %s, %s" % (text, host.errors, host.messages))
    # One of its own lines is an error to it, and so is anything once klippy
    # has shut down
    for known in (True, False):
        b = Bench()
        if not known:
            b.tc._close_host_print()
        host = host_of(b.m, b.peer, ["G1 X1", "FAIL", "G1 X2"])
        b.m.run(4.)
        check(host.errors == ["!! a line that fails"] and "G1 X2" not in b.ran,
              "a line of the host: %s, ran %s" % (host.errors, b.ran))
    b = Bench()
    host = host_of(b.m, b.peer, lines)
    def stop():
        b.shutdown = True
        b.m.gcode.respond_raw("!! this one")
    b.m.at(2.5, stop)
    b.m.run(4.)
    check(host.errors == ["!! this one"], "shutdown: %s" % (host.errors,))
    # A button with a number that is none, while a line of the host waits
    b = Bench(0.)
    host = host_of(b.m, b.peer, ["SLOW SECONDS=1", "G1 X1"])
    b.m.at(2.5, lambda: b.screen("PAUSE JOB=x"))
    b.m.run(5.)
    check(not host.errors and b.ran[-1] == "G1 X1"
          and said(b, "JOB has to be a whole number"),
          "a number that is none: %s, ran %s" % (host.errors, b.ran))
    # A line of the print that runs in the pause of klippy all the same, and
    # fails there: the print can't go on without it.  The host goes on by
    # itself (resumed in one that doesn't say so), or it was slow with it
    for name in ("a screen", "a host that never resumes", "at idle", "slow"):
        b = Bench(0.)
        m = b.m
        begin = ["SLOW SECONDS=1"]
        if name == "at idle":
            b.tc._close_host_print()
            m.at(1.9, lambda: m.gcode.run_script("PAUSE"))
            m.at(1.95, lambda: b.tc._start_host_print(False))
        if name == "slow":
            host = host_of(m, b.peer, begin + ["FAIL", "G1 X1"], 1, .15)
        else:
            host = host_of(m, b.peer, begin)
        if name != "at idle":
            m.at(2.5, by_screen(b))
        if name == "a host that never resumes":
            m.at(4., lambda: b.peer.sock.sendall(b"HOST_PRINT STATE=pause\n"))
        if name != "slow":
            def by_itself():
                host.lines[host.out:] = ["G1 X50", "FAIL", "G1 X51"]
                host.runs = True
            m.at(5., by_itself)
        m.run(8.)
        check([e for e in host.errors if "a line that fails" in e]
              and not [r for r in b.ran if r in ("G1 X51", "G1 X1")],
              "a line in the pause (%s): errors %s, messages %s, told %s,"
              " ran %s" % (name, host.errors, host.messages, host.told, b.ran))
    print("ok   an error that ends no print of a host is a message to it")

# A pause that waits for the lines of a host does not hold up what is urgent,
# and one without a host waits for nothing
def test_around():
    # M112, before those lines and among them, also behind more than klippy
    # reads otherwise
    for lines, when, more in (
            (["SLOW SECONDS=2", "G1 X1"], 3.7, b""), (["G1 X1"], 3.02, b""),
            (["G1 X1"], 3.02, b"G1 X1\n" * 30)):
        stops = []
        def before(b):
            b.m.gcode.cmd_M112 = lambda gcmd: stops.append(b.m.reactor.now)
            b.m.gcode.register_command("M112", None)
            b.m.at(when, lambda: b.peer.sock.sendall(more + b"M112\n"))
        run_with(lines, by_screen, before)
        check(len(stops) and stops[0] < when + .01, "M112 at %.2f: %s"
              % (when, stops))
    # A stop, or the cancel of a screen, while they run
    for stop in (lambda b: b.m.cancel._do_abort("test"),
                 lambda b: b.screen("CANCEL_PRINT")):
        b = run_with(["SLOW SECONDS=2", "G1 X1"], by_screen,
                     lambda b: b.m.at(4., lambda: stop(b)))
        check(b.ran == ["PAUSE"]
              and b.m.ran == ["SLOW", "SLOW", "PAUSE", "CANCEL_PRINT"]
              and b.tc.current_job()[2] == "none"
              and not b.m.resume.is_pause_held()
              and b.host.told == ["paused", "cancel"],
              "stopped meanwhile: %s, %s, told %s, %s" % (
                  b.ran, b.tc.current_job(), b.host.told, b.m.state()))
    # A shutdown while they run: no pause is made of it
    def shut_down(b):
        def run(gcmd):
            b.shutdown = True
            raise gcmd.error("shutdown")
        b.m.gcode.register_command("T1", None)
        b.m.gcode.register_command("T1", run)
        b.before = lambda: b.m.gcode.run_script_from_command("FAIL")
    b = run_with(["G1 X1", "T1"], by_screen, shut_down)
    check("PAUSE" not in b.ran and not b.m.resume.is_paused,
          "a shutdown: %s" % (b.ran,))
    # The macro of a client fails before it gets to the pause, or after it:
    # the host was told that its print is paused, and it is
    for name in ("before", "after"):
        def fails(b):
            def fail():
                raise klippy_gcode.CommandError("a step that fails")
            setattr(b, name, fail)
        b = run_with(["G1 X1"], by_screen, fails)
        check(b.tc.current_job() == (1, "host", "paused")
              and b.m.resume.is_paused and b.m.resume.pause_count == 1
              and b.said("!! a step that fails") and b.host.told == ["paused"],
              "a macro that fails %s: %s, %s, %s" % (
                  name, b.tc.current_job(), b.host.told, b.m.said))
    # The nozzle is in the waste bin or in a dock, where a step of the printer
    # itself has failed: none of these lines may start from there
    for place in ("the bin", "a dock"):
        def put(b):
            def step(gcmd):
                if place == "the bin":
                    b.cleaner.inside = True
                else:
                    b.tc.head_in_dock = 1
                b.m.gcode.run_script_from_command("PAUSE")
            b.m.gcode.register_command("NEST", step)
            def out():
                b.cleaner.inside, b.tc.head_in_dock = False, None
            b.after = out
        b = run_with(["G1 X1"], lambda b: lambda: b.m.gcode.run_script("NEST"),
                     put, first="SLOW SECONDS=0.4")
        # (they had the mutex first: a line that comes during the step)
        check(b.ran == ["G1 X1", "PAUSE"], "%s: %s" % (place, b.ran))
        b = Bench(0.)
        put(b)
        by = lambda: b.m.gcode.run_script("NEST")
        b.m.at(2.5, by)
        b.m.at(2.5001, lambda: b.peer.sock.sendall(b"G1 X1\n"))
        b.before = lambda: b.m.reactor.pause(b.m.reactor.now + .2)
        b.m.run(4.)
        check(b.ran == ["PAUSE", "(paused) G1 X1"], "%s, a line that comes"
              " then: %s" % (place, b.ran))
    # In the bin with a line of the print: that goes on in there
    b = run_with(["G12 S90", "G12 S30", "G12 S91", "G1 X1"], by_screen)
    check(b.ran == PURGE + ["G1 X1", "PAUSE"], "in the bin: %s" % (b.ran,))
    # At idle, for a file and for a host that is paused: no wait
    for what in ("idle", "file", "paused"):
        b = Bench(0.)
        m, tc = b.m, b.tc
        if what != "paused":
            tc._end_host_print()
        if what == "file":
            m.print_file(*(["SLOW SECONDS=.01"] * 200))
        if what == "paused":
            m.at(2.2, lambda: b.screen("PAUSE"))
        times = []
        def pause():
            times.append(m.reactor.now)
            b.screen("PAUSE")
        m.at(3., pause)
        m.run(4.)
        check(b.look[2] - times[0] < .02 and b.ran[-1:] == ["PAUSE"],
              "%s: a pause after %.3f s" % (what, b.look[2] - times[0]))
    # A script that writes a whole file and waits for nothing is paused too,
    # and not only at its end
    b = Bench(.01)
    write(b, ["G1 X%d" % (i,) for i in range(3000)])
    b.m.at(2.1, by_screen(b))
    b.m.run(20.)
    check(b.tc.current_job()[2] == "paused" and b.ran.index("PAUSE") < 1500,
          "a file that is written: %s after %d lines"
          % (b.tc.current_job(), b.ran.index("PAUSE")))
    print("ok   what does not wait for a host's lines")

######################################################################
# A stop
######################################################################

# Whoever stops the print of a host: nothing that it had sent by then runs,
# however many lines that are, also what klippy has yet to read.  What the
# host sends for the cancel does
def test_stop():
    def refused(b):
        # (at once, before the lines behind it were read)
        b.m.gcode.register_command("SLOW", None)
        b.m.gcode.register_command("SLOW", b.fail)
        return lambda: None
    def by_cancel(b):
        # (as the macro of a client)
        cancel = b.m.gcode.ready_gcode_handlers["CANCEL_PRINT"]
        def macro(gcmd):
            b.m.gcode.run_script_from_command("TURN_OFF_HEATERS")
            cancel(gcmd)
        b.m.gcode.ready_gcode_handlers["CANCEL_PRINT"] = macro
        return lambda: b.screen("CANCEL_PRINT JOB=1")
    stops = (
        ("a screen", by_cancel),
        ("SOFT_ABORT", lambda b: lambda: b.m.cancel._do_abort("test")),
        ("the chamber", lambda b: lambda: setattr(b.m.chamber, 'temp', 67.)),
        ("a line that fails", refused))
    end = ["G1 X9", "HOST_PRINT STATE=end"]
    for what, stop in stops:
        for ahead, delay in HOSTS:
            name = "%s, %d lines ahead, %.4f s" % (what, ahead, delay)
            b = Bench(0.)
            m = b.m
            host = Host(m, b.peer, [HEAT, "SLOW SECONDS=2"]
                        + ["G1 X1", HEAT] * 20, ahead, delay, end)
            m.at(2.5, stop(b))
            m.run(9.)
            check(b.ran == end and host.told == ["cancel"]
                  and host.answered == host.out == len(host.lines)
                  and not m.nozzle.target_temp
                  and b.tc.current_job()[2] == "none",
                  "%s: %s, told %s, %s" % (name, b.ran, host.told, m.state()))
        # A script that writes a file and waits for nothing
        for count in (10, 100, 1000, 4000):
            b = Bench(0.)
            m = b.m
            lines = ["SLOW SECONDS=2"] + [
                "G1 X%.3f Y80 E.03" % (i * .01,) for i in range(count)]
            answers = write(b, lines)
            m.at(2.5, stop(b))
            m.run(9.)
            # (more answers than a pipe can hold are lost, as ever)
            oks = "".join(answers).split("\n").count("ok")
            check(not b.ran and b.tc.current_job() == (1, None, "none")
                  and (oks == count + 1 or count > 100)
                  and len(b.said("action:cancel")) == 1,
                  "%s, a file of %d lines: %d ran, %s, %d ok" % (
                      what, count, len(b.ran), b.tc.current_job(), oks))
    print("ok   no line of a host runs after a stop")

# What a host sent for its own cancel before a line of its print failed:
# it runs, as after any CANCEL_PRINT of the host.  And the heaters are off when
# klippy stops the print, as nobody else may do that
def heat(b):
    b.m.at(1.9, lambda: b.m.gcode.run_script(HEAT))
def test_own_cancel():
    cancels = ["CANCEL_PRINT", "N7 cancel_print ;", "  CANCEL_PRINT X=1"]
    for cancel in cancels:
        b = run_with(["G1 X1", "FAIL", "G1 X2", cancel, "G1 X3", "M105",
                      "FAIL", "G1 X4"], lambda b: lambda: None, heat)
        check(b.ran == ["G1 X1", "FAIL", "G1 X3", "FAIL", "G1 X4"]
              and b.m.ran == ["SLOW", "CANCEL_PRINT"]
              and not b.m.nozzle.target_temp
              and b.host.answered == b.host.out,
              "%s: %s, %s" % (cancel, b.ran, b.m.state()))
    # (no CANCEL_PRINT)
    for line in ("CANCEL_PRINT_BASE", "RESPOND MSG=CANCEL_PRINT", "G1 X4"):
        b = run_with(["FAIL", line, "M104 S0", "G1 X3"], lambda b: lambda: None,
                     heat)
        check(b.ran == ["FAIL"] and not b.m.nozzle.target_temp
              and b.host.told == ["cancel"], "%s: %s, %s"
              % (line, b.ran, b.m.state()))
    # A CANCEL_PRINT that fails itself drops nothing
    def fails(b):
        cancel = b.note(b.fail, "CANCEL_PRINT")
        b.m.gcode.ready_gcode_handlers["CANCEL_PRINT"] = cancel
        heat(b)
    b = run_with(["CANCEL_PRINT", "G1 X3", "M105"], lambda b: lambda: None,
                 fails)
    check(b.ran == ["CANCEL_PRINT", "G1 X3"] and b.m.moved == ["M105"]
          and not b.m.nozzle.target_temp and b.tc.current_job()[2] == "none"
          and b.host.told == ["cancel"], "a CANCEL_PRINT that fails: %s, %s"
          % (b.ran, b.m.state()))
    # A line that fails and leaves the head alone stops nothing, and heats on
    def stays(b):
        def run(gcmd):
            raise gcmd.error("refused")
        b.m.gcode.ready_gcode_handlers["FAIL"] = run
        heat(b)
    b = run_with(["FAIL", "G1 X3"], lambda b: lambda: None, stays)
    check(b.ran == ["G1 X3"] and b.m.nozzle.target_temp == 215.
          and not b.host.told, "a line that is refused: %s, %s"
          % (b.ran, b.m.state()))
    print("ok   a host's own cancel behind a line that fails")

def main():
    test_pause()
    test_many_ahead()
    test_lines()
    test_next_print()
    test_script_and_next_print()
    test_script_without_a_pause()
    test_runout_before_a_file_fails()
    test_wait_ahead()
    test_host_resumes()
    test_host_goes_on_alone()
    test_pause_before_the_moves()
    test_errors()
    test_around()
    test_stop()
    test_own_cancel()
    print("PASSED")

if __name__ == "__main__":
    main()
