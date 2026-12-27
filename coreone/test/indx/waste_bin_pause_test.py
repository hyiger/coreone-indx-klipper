#!/usr/bin/env python3
# The pause of a print for a full waste bin (klippy/extras/indx_waste_bin.py):
# when it comes - the purge of a tool change is over, the nozzle is out of
# the bin, and the next line of the print has not run - and what stops it.
# With the real print job of a file and of a host (print_job_test.py), and
# the real G12.  What the macros do with it: wastebin_macros_test.py.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import contextlib, logging
import print_job_test
from print_job_test import check
from stuck_filament_test import CommandError
import configfile
from extras import indx_nozzle_cleaner, indx_waste_bin

SCRIPT = "_WASTEBIN_PURGED"
END_PROMPT = "// action:prompt_end"

# The nozzle cleaner with the real commands, and a way out that may fail
class Cleaner(indx_nozzle_cleaner.IndxNozzleCleaner):
    def __init__(self, printer):
        self.printer, self.inside, self.fails = printer, False, False
        self.sequence_counts = {'exit_cleaner': 0}
        self.purge_position_callback = None
    def is_inside_bin(self):
        return self.inside
    def get_status(self, eventtime):
        return {'in_cleaner': self.inside}
    def run_sequence(self, name):
        if name != 'exit_cleaner':
            self.inside = True
            return
        if not self.inside:
            return
        self.printer.send_event("indx_nozzle_cleaner:leaves_bin")
        # (what waits for the g-code is already waiting for this command)
        self.printer.running = True
        if self.fails:
            raise CommandError("the way out")
        self.inside = False
        self.sequence_counts[name] += 1

class Printer(print_job_test.Machine):
    config_error = command_error = CommandError
    def __init__(self, full=True):
        self.handlers, self.callbacks = {}, []
        self.said, self.raw, self.beeps = [], [], 0
        # Whether the script of the macros pauses the print, and the error
        # that it ends with before or after that
        self.full, self.fails, self.fails_paused = full, False, False
        self.running = self.shutdown = self.dies = False
        print_job_test.Machine.__init__(self)
        self.reactor.register_callback = self.callbacks.append
        self.cleaner = Cleaner(self)
        self.objects.update({
            'gcode': self, 'gcode_macro': self,
            'indx_toolchanger': self.changer,
            'indx_nozzle_cleaner': self.cleaner})
        self.changer._nozzle_cleaner = lambda: self.cleaner
        self.changer.last_change = {'id': 7}
        pause_resume = self.objects['pause_resume']
        pause_resume.pause_count, pause_resume.sent = 0, False
        pause_resume.is_pause_held = (
            lambda: pause_resume.is_paused or pause_resume.sent)
        # (nobody has canceled the print, see soft_cancel.py)
        pause_resume.is_cancel_asked = lambda: False
        fileconfig = configfile.ConfigFileReader().build_fileconfig(
            "[indx_waste_bin]\npurged_gcode:\n    %s\n" % (SCRIPT,),
            "printer.cfg")
        self.module = indx_waste_bin.load_config(configfile.ConfigWrapper(
            self, fileconfig, {}, "indx_waste_bin"))
    # klippy
    def get_reactor(self):
        return self.reactor
    def load_object(self, config, name):
        return self.objects[name]
    def register_event_handler(self, event, callback):
        self.handlers[event] = callback
    def is_shutdown(self):
        return self.shutdown
    def send_event(self, event, *params):
        print_job_test.Machine.send_event(self, event, *params)
        if event == "indx_beeper:needs_user":
            check(self.look()[2] == "paused", "a beep without a pause")
            self.beeps += 1
        elif event in self.handlers:
            self.handlers[event](*params)
    # the g-code
    def load_template(self, config, option):
        script = config.get(option).strip()
        return type("Template", (), {'render': lambda self: script})()
    @contextlib.contextmanager
    def get_mutex(self):
        check(not self.running, "the mutex while a command runs")
        yield
    def respond_info(self, msg, log=True):
        check(';' not in msg, msg)
        self.said.append(msg)
    def respond_raw(self, msg):
        self.raw.append(msg)
    def run_script_from_command(self, script):
        self.ran.append(script)
        check(script == SCRIPT and not self.cleaner.inside,
              "%s with the nozzle in the bin: %s"
              % (script, self.cleaner.inside))
        if self.dies:
            self.shutdown = True
            raise CommandError("shutdown")
        if self.fails:
            raise CommandError("before the pause")
        if self.full:
            self.pause()
        if self.fails_paused:
            raise CommandError("after the pause")
    # A print of a file, or of a host
    def begin(self, kind):
        if kind == "file":
            self.objects['print_stats'].start()
        else:
            self.host_print('start')
            self.host_streams()
        self.look()
    def pause(self):
        pause_resume = self.objects['pause_resume']
        pause_resume.is_paused = True
        pause_resume.pause_count += 1
        if self.objects['print_stats'].state == "printing":
            self.objects['print_stats'].state = "paused"
        self.look()
    def resume(self):
        self.objects['pause_resume'].is_paused = False
        if self.objects['print_stats'].state == "paused":
            self.objects['print_stats'].state = "printing"
        self.look()
    def end(self, state="complete"):
        self.objects['pause_resume'].is_paused = False
        if self.objects['print_stats'].state != "standby":
            self.objects['print_stats'].state = state
        if self.changer.from_host is not None:
            self.host_print('end')
        self.look()
    # A command of the print, and what waited for it.  (between: what
    # happens before that gets its turn)
    def g12(self, number, between=None):
        self.batch(number, between)
    # The lines that a host has sent ahead: klippy lets nothing else run
    # before the last of them is done.  (The numbers of G12, or functions)
    def batch(self, *lines):
        for line in lines:
            if line is None:
                continue
            if callable(line):
                line()
                continue
            gcmd = type("Gcmd", (), {
                'get_int': lambda self, name, default: line})()
            try:
                self.cleaner.cmd_G12(gcmd)
            except CommandError:
                pass
        self.running = False
        self.turn()
    def turn(self):
        while self.callbacks:
            self.callbacks.pop(0)(self.reactor.now)
    # The purge of a tool change
    def purge(self, between=None):
        self.g12(90)
        self.g12(30)
        check(not self.ran, "in the bin: %s" % (self.ran,))
        self.g12(91, between)
        return self.took()
    def took(self):
        res = self.ran, self.said, self.raw, self.beeps
        self.ran, self.said, self.raw, self.beeps = [], [], [], 0
        return res
    def asking(self):
        return self.module.get_status(0.)['asking']

NOTHING = ([], [], [], 0)

def test_pause():
    for kind in ("file", "host"):
        p = Printer(full=False)
        p.begin(kind)
        got = p.purge()
        check(got == ([SCRIPT], [], [], 0) and not p.asking()
              and p.look()[2] == "printing",
              "%s, room in the bin: %s" % (kind, got))
        p.full = True
        got = p.purge()
        check(got == ([SCRIPT], [], [], 1) and p.asking()
              and p.look()[2] == "paused", "%s, a full bin: %s, %s"
              % (kind, got, p.look()))
        # The question goes with the pause, once
        for how in ("resume", "end"):
            getattr(p, how)()
            got = p.took()
            check(got == ([], [], [END_PROMPT], 0) and not p.asking(),
                  "%s, %s: %s" % (kind, how, got))
            p.look()
            check(p.took() == NOTHING, "%s, after %s" % (kind, how))
            if how == "resume":
                check(p.purge()[3] == 1 and p.asking(), "the next purge")
        # ... also when the next print has begun before anybody looked
        p.begin(kind)
        p.took()
        check(p.purge()[3] == 1, "%s, the next print" % (kind,))
        p.end()
        p.begin(kind)
        check(p.took()[2] == [END_PROMPT] and not p.asking(),
              "%s, a new print" % (kind,))
    print("ok   the pause of a file and of a host, and its question")

# Only G12 S91 of the print, out of the bin
def test_which_command():
    p = Printer()
    check(p.purge() == NOTHING, "without a print")
    p.begin("file")
    p.g12(91)
    check(p.took() == NOTHING, "G12 S91 outside of the bin")
    p.g12(90)
    # (INDX_CLEAN_NOZZLE, the cleaning before a measurement, a spool join)
    p.cleaner.run_sequence('exit_cleaner')
    p.running = False
    check(not p.callbacks and p.took() == NOTHING, "another way out")
    p.pause()
    check(p.purge() == NOTHING, "in a pause")
    print("ok   only the way out of a tool change in a print")

# What may have happened before it gets its turn
def test_not_safe():
    for kind in ("file", "host"):
        def is_sent(p):
            p.objects['pause_resume'].sent = True
        def another_print(p):
            p.end()
            p.begin(kind)
        for what, change in (
                ("the way out failed", None),
                ("a tool change that runs",
                 lambda p: setattr(p.changer, 'busy', True)),
                ("back in the bin", lambda p: p.cleaner.run_sequence("x")),
                ("X and Y not homed", lambda p: setattr(
                    p.objects['toolhead'], 'homed_axes', "z")),
                ("Z not homed", lambda p: setattr(
                    p.objects['toolhead'], 'homed_axes', "xy")),
                ("a pause", Printer.pause), ("a pause that was sent", is_sent),
                ("the end", Printer.end), ("another print", another_print),
                ("a shutdown", lambda p: setattr(p, 'shutdown', True))):
            p = Printer()
            p.begin(kind)
            p.cleaner.fails = change is None
            got = p.purge(None if change is None else lambda: change(p))
            check(got == NOTHING and not p.asking(), "%s, %s: %s"
                  % (kind, what, got))
        # A tool that fed nothing in this purge pauses the print itself, and
        # the bin does at the next one, if the print went on without a pause
        class Stuck:
            acting = False
        p = Printer()
        p.begin(kind)
        stuck = p.objects['indx_stuck_filament'] = Stuck()
        got = p.purge(lambda: setattr(stuck, 'acting', True))
        check(got == NOTHING and not p.asking(),
              "%s, a tool that feeds nothing: %s" % (kind, got))
        stuck.acting = False
        got = p.purge()
        check(got == ([SCRIPT], [], [], 1) and p.asking(),
              "%s, the purge after that: %s" % (kind, got))
        # ... or as soon as the print goes on after that pause
        p = Printer()
        p.begin(kind)
        stuck = p.objects['indx_stuck_filament'] = Stuck()
        check(p.purge(lambda: setattr(stuck, 'acting', True)) == NOTHING,
              "%s, a tool that feeds nothing" % (kind,))
        p.pause()
        stuck.acting = False
        p.turn()
        check(p.took() == NOTHING, "%s, paused for the tool" % (kind,))
        p.resume()
        p.turn()
        got = p.took()
        check(got == ([SCRIPT], [], [], 1) and p.asking(),
              "%s, the tool feeds again: %s" % (kind, got))
        # (the soft abort of a file)
        p = Printer()
        p.begin(kind)
        real = indx_waste_bin.soft_cancel.is_aborting
        indx_waste_bin.soft_cancel.is_aborting = lambda printer: True
        try:
            check(p.purge() == NOTHING, "%s, an abort" % (kind,))
        finally:
            indx_waste_bin.soft_cancel.is_aborting = real
    print("ok   no pause after anything else has happened")

# (#485) A host that sends more than a line ahead: those lines run first, and
# no look at the bin is lost for one of them.  It comes after them, or as soon
# as it can: with the head out of the bin, in the same print
def test_lines_ahead():
    asked = ([SCRIPT], [], [], 1)
    for kind in ("file", "host"):
        def begin():
            p = Printer()
            p.begin(kind)
            return p
        def is_sent(p, sent):
            p.objects['pause_resume'].sent = sent
        def tool_change(p):
            p.changer.last_change = {'id': p.changer.last_change['id'] + 1}
        for what, lines in (
                ("a move", [lambda: None]),
                ("the next purge begins", [90, 91]),
                ("a tool change", [lambda: tool_change(p)]),
                ("a tool change and its purge",
                 [lambda: tool_change(p), 90, 30, 91]),
                ("two more purges", [90, 30, 91, 90, 30, 91])):
            p = begin()
            p.batch(90, 30, 91, *lines)
            got = p.took()
            check(got == asked and p.asking(), "%s, %s: %s"
                  % (kind, what, got))
            # (once for all of them)
            p.resume()
            p.turn()
            got = p.took()
            check(got == ([], [], [END_PROMPT], 0),
                  "%s, %s, after it: %s" % (kind, what, got))
        # In the bin again: its next way out, whichever command that is
        for what, out in (
                ("G12 S91", lambda: p.batch(91)), ("another way out",
                 lambda: p.batch(lambda: p.cleaner.run_sequence(
                     'exit_cleaner')))):
            p = begin()
            p.batch(90, 30, 91, 90)
            check(p.took() == NOTHING, "%s, in the bin" % (kind,))
            p.batch(30)
            check(p.took() == NOTHING, "%s, still in the bin" % (kind,))
            out()
            got = p.took()
            check(got == asked and p.asking(), "%s, %s: %s"
                  % (kind, what, got))
        # Paused by one of these lines, or for a runout that was seen during
        # the purge (klippy's own sensor asks for its pause at once): when the
        # print goes on.  (With a purge of a filament change in that pause,
        # which is none of the print)
        for what, lines in (
                ("a line", [90, 30, 91, lambda: p.pause()]),
                ("a sensor", [90, 30, lambda: is_sent(p, True), 91,
                              lambda: is_sent(p, False), lambda: p.pause()])):
            p = begin()
            p.batch(*lines)
            p.batch(90, 30, 91)
            check(p.took() == NOTHING, "%s, paused by %s" % (kind, what))
            p.resume()
            p.turn()
            got = p.took()
            check(got == asked and p.asking(), "%s, paused by %s, goes on: %s"
                  % (kind, what, got))
        # A bin with room is looked at, too, and the print goes on
        p = begin()
        p.full = False
        p.batch(90, 30, 91, 90)
        p.batch(30, 91)
        got = p.took()
        check(got == ([SCRIPT], [], [], 0) and p.look()[2] == "printing",
              "%s, room in the bin: %s" % (kind, got))
        # No look is left for the next print, or for the time between
        for how in ("end", "another"):
            p = begin()
            p.batch(90, 30, 91, 90)
            p.end()
            if how == "another":
                p.begin(kind)
            p.batch(lambda: p.cleaner.run_sequence('exit_cleaner'))
            check(p.took() == NOTHING and not p.asking(),
                  "%s, the print is over, %s" % (kind, how))
    print("ok   no look at the bin is lost for the lines sent ahead")

# The same with the real mutex of g-code, for which the look waits, and with the
# real reader of what a host sends (wait_end_test.py): what runs before the
# pause, for lines that come together, for a host that waits for each "ok" and
# for a file.  (More hosts: host_lines_test.py)
def test_with_the_real_mutex():
    import wait_end_test
    purge = ["G12 S90", "G12 S30", "G12 S91"]
    def machine():
        m, tc, peer = wait_end_test.host_machine()
        cleaner = m.objects['indx_nozzle_cleaner'] = Cleaner(m.printer)
        tc.is_in_bin, tc.busy = cleaner.is_inside_bin, False
        indx_waste_bin.load_config(wait_end_test.FakeConfig(
            m.printer, "indx_waste_bin", purged_gcode="PAUSE"))
        pause = m.gcode.ready_gcode_handlers["PAUSE"]
        for name, func in (("G12", cleaner.cmd_G12), ("PAUSE", pause)):
            def run(gcmd, func=func):
                m.moved.append(gcmd.get_commandline())
                func(gcmd)
                # (each sequence waits for its moves)
                m.reactor.pause(m.reactor.monotonic() + .05)
            m.gcode.register_command(name, None)
            m.gcode.register_command(name, run)
        return m, tc, peer
    for what, reads, before in (
            ("one read", [purge + ["G1 X1", "G1 X2"]], 5),
            ("the next purge begins", [purge + ["G1 X1", "G12 S90"],
                                       ["G12 S30"], ["G12 S91", "G1 X2"]], 8),
            ("two purges", [purge + ["G1 X1"] + purge + ["G1 X2"]], 8),
            ("two reads", [purge[:2], purge[2:] + ["G1 X1"]], 4)):
        m, tc, peer = machine()
        for i, lines in enumerate(reads):
            peer.send(2. + i, *lines)
        lines = [line for lines in reads for line in lines]
        m.run(3. + len(reads))
        check(m.moved == lines[:before] + ["PAUSE"] + lines[before:]
              and tc.current_job()[1:] == ("host", "paused"),
              "a host, %s: %s, %s" % (what, m.moved, tc.current_job()))
    # Each line for the "ok" of the last one, at once
    m, tc, peer = machine()
    lines, answers = purge + ["G1 X1"], []
    def answer(eventtime):
        try:
            answers.extend(peer.sock.recv(4096).decode().split("\n"))
        except BlockingIOError:
            pass
        sent = answers.count("ok")
        if sent < len(lines) and sent == len(answer.sent):
            answer.sent.append(lines[sent])
            peer.sock.sendall((lines[sent] + "\n").encode())
        return eventtime + .001
    answer.sent = []
    m.reactor.register_timer(answer, 2.)
    m.run(4.)
    check(m.moved == lines + ["PAUSE"] and answers.count("ok") == 4,
          "a host that waits for each ok: %s" % (m.moved,))
    # A file
    m, tc, peer = machine()
    tc._end_host_print()
    m.print_file(*(purge + ["G1 X1"]))
    m.run(6.)
    check(m.moved == purge + ["PAUSE"] and m.stats.state == "paused",
          "a file: %s, %s" % (m.moved, m.stats.state))
    print("ok   what runs before the pause")

# An error of the macros is no error of the print
def test_errors():
    logging.disable(logging.CRITICAL)
    for kind in ("file", "host"):
        p = Printer()
        p.begin(kind)
        p.fails = True
        got = p.purge()
        check(got == ([SCRIPT], [indx_waste_bin.FAILED], [], 0)
              and not p.asking() and p.look()[2] == "printing",
              "%s, an error before the pause: %s" % (kind, got))
        p.fails, p.fails_paused = False, True
        got = p.purge()
        check(got == ([SCRIPT], [indx_waste_bin.STEP_FAILED], [], 1)
              and p.asking() and p.look()[2] == "paused",
              "%s, an error after it: %s" % (kind, got))
        p.resume()
        p.took()
        p.dies = True
        got = p.purge()
        check(got == ([SCRIPT], [], [], 0) and not p.asking(),
              "%s, a shutdown: %s" % (kind, got))
    logging.disable(logging.NOTSET)
    print("ok   an error in the macros")

def main():
    test_pause()
    test_which_command()
    test_not_safe()
    test_lines_ahead()
    test_with_the_real_mutex()
    test_errors()
    print("PASSED")

if __name__ == "__main__":
    main()
