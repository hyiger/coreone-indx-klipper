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
        gcmd = type("Gcmd", (), {
            'get_int': lambda self, name, default: number})()
        try:
            self.cleaner.cmd_G12(gcmd)
        except CommandError:
            pass
        self.running = False
        if between is not None:
            between()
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
                ("a tool change",
                 lambda p: p.changer.last_change.update(id=8)),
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
            check(not p.module.acting, "%s: it still acts" % (what,))
        # A tool that fed nothing in this purge pauses the print itself, and
        # the bin does at the next one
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
    test_errors()
    print("PASSED")

if __name__ == "__main__":
    main()
