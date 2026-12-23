#!/usr/bin/env python3
# The garbage collection of klippy (klippy/klippy.py): a full one is to
# leave out what the configuration has made.  With all of that it holds the
# host for nearly as long as a homing move has steps for, and with a bit more
# the micro-controller stops with "Timer too close".  A restart is to free it
# all the same.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import gc, os, sys, weakref

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import klippy

NULL_FD = os.open(os.devnull, os.O_RDWR)

class Part:
    # Something that only a garbage collection can free
    def __init__(self):
        self.me = self

class FakeReactor:
    NOW = 0.
    def __init__(self, gc_checking=False):
        self.connect = None
    def register_callback(self, callback, waketime=NOW):
        self.connect = callback
    def assert_no_pause(self):
        return self
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def monotonic(self):
        return 0.
    def run(self):
        self.connect(0.)
    def end(self):
        pass
    def finalize(self):
        pass
    # (what the g-code and the webhooks ask for)
    def mutex(self):
        return None
    def register_fd(self, fd, read_callback, write_callback=None):
        return None
    def register_timer(self, callback, waketime=NOW):
        return None

def count_tracked(obj):
    return sum(1 for o in gc.get_objects() if o is obj)

def make_printer(ready=None, config_error=False):
    printer = klippy.Printer(FakeReactor(), None, {'gcode_fd': NULL_FD})
    def read_config():
        if config_error:
            raise printer.config_error("broken")
        printer.objects['part'] = Part()
        if ready is not None:
            printer.register_event_handler("klippy:ready", ready)
    printer._read_config = read_config
    return printer

def test_ready():
    gc.unfreeze()
    printer = make_printer()
    printer.run()
    assert printer.get_state_message()[1] == 'ready', printer.state_message
    part = printer.objects['part']
    # A full collection does not look at it ...
    assert gc.get_freeze_count() > 0
    assert count_tracked(part) == 0
    # ... but at what is made after it, and frees that
    late = weakref.ref(Part())
    assert late() is not None
    gc.collect()
    assert late() is None
    gc.unfreeze()

def test_not_ready():
    # Without a printer that runs there is nothing to leave out
    def broken():
        raise ValueError("broken")
    for args in ({'ready': broken}, {'config_error': True}):
        gc.unfreeze()
        gc.collect()
        printer = make_printer(**args)
        printer.run()
        assert printer.get_state_message()[1] != 'ready'
        assert gc.get_freeze_count() == 0, args

def test_restart():
    # The printer before a restart is freed, with all of its parts
    parts, alive = [], []
    real = klippy.Printer
    class Printer(real):
        def __init__(self, reactor, bglogger, start_args):
            alive.append([ref() is not None for ref in parts])
            real.__init__(self, reactor, bglogger, start_args)
        def _read_config(self):
            self.objects['part'] = part = Part()
            parts.append(weakref.ref(part))
            self.run_result = 'exit' if len(parts) == 3 else 'restart'
    saved = (real, klippy.reactor.Reactor, klippy.time.sleep, sys.argv,
             gc.isenabled(), klippy.util.get_git_version)
    klippy.Printer, klippy.reactor.Reactor = Printer, FakeReactor
    klippy.time.sleep = lambda delay: None
    # (the real one fails in a checkout without a single other file)
    klippy.util.get_git_version = lambda from_file=True: {
        'version': '?', 'file_status': [], 'branch': '?', 'remote': '?',
        'url': '?'}
    sys.argv = ['klippy.py', '-i', os.devnull, os.devnull]
    try:
        klippy.main()
    finally:
        klippy.Printer, klippy.reactor.Reactor = saved[:2]
        klippy.time.sleep, sys.argv = saved[2:4]
        klippy.util.get_git_version = saved[5]
        if saved[4]:
            gc.enable()
        gc.unfreeze()
    assert alive == [[], [False], [False, False]], alive

def main():
    if not hasattr(gc, 'freeze'):
        print("skipped: this Python has no gc.freeze()")
        return
    test_ready()
    test_not_ready()
    test_restart()
    print("ok")

if __name__ == '__main__':
    main()
