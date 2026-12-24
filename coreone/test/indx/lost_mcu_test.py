#!/usr/bin/env python3
# A micro-controller that is lost while a script waits for it: the script
# has to end with an error.  It holds the g-code mutex, and
# FIRMWARE_RESTART is a g-code command: on a first printer the USB link
# dropped in a home, and only a restart of the Klipper service helped.
# And once the link is back that one FIRMWARE_RESTART is enough: its reset
# could not be sent, so the klippy that starts then sends it.
# This runs klippy's own reactor, g-code, serial and homing code against
# a made-up link (what serialqueue.c and the micro-controller do).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json, os, queue, socket, sys, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
try:
    import greenlet, serial
except ImportError as e:
    # (klippy's reactor does not run without it)
    print("SKIPPED lost_mcu_test.py: %s" % (e,))
    sys.exit(0)

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

COMMANDS = [
    "emergency_stop", "trsync_start oid=%c report_clock=%u report_ticks=%u"
    " expire_reason=%c", "trsync_set_timeout oid=%c clock=%u",
    "trsync_trigger oid=%c reason=%c",
    "stepper_stop_on_trigger oid=%c trsync_oid=%c",
    "endstop_home oid=%c clock=%u sample_ticks=%u sample_count=%c"
    " rest_ticks=%u pin_value=%c trsync_oid=%c trigger_reason=%c",
    "endstop_query_state oid=%c", "stop_measuring oid=%c",
    "get_config", "reset", "allocate_oids count=%c",
    "finalize_config crc=%u", "config_trsync oid=%c",
    "config_endstop oid=%c pin=%c pull_up=%c"]
RESPONSES = [
    "trsync_state oid=%c can_trigger=%c trigger_reason=%c clock=%u",
    "endstop_state oid=%c homing=%c next_clock=%u pin_value=%c",
    "shutdown clock=%u static_string_id=%hu",
    "is_shutdown static_string_id=%hu", "starting",
    "stats count=%u sum=%u sumsq=%u",
    "config is_config=%c crc=%u is_shutdown=%c move_count=%hu"]
DICTIONARY = {
    'commands': {fmt: i + 2 for i, fmt in enumerate(COMMANDS)},
    'responses': {fmt: i + 40 for i, fmt in enumerate(RESPONSES)},
    'enumerations': {'pin': {'PA1': 1}},
    'config': {'CLOCK_FREQ': 1000000, 'STATS_SUMSQ_BASE': 256}}

# The micro-controller and its link.  It acknowledges what it gets, and
# answers a query unless it is shut down.
class Link:
    def __init__(self, board=None):
        self.up = self.answers_clock = True
        self.shutdown = False
        self.board = board
        self.unacked = []
        self.queue = queue.Queue()
    def receive(self, cmd, notify_id):
        name = COMMANDS[cmd[0] - 2].split()[0]
        if self.up and not self.shutdown and name == "trsync_trigger":
            # (oid, can_trigger, trigger_reason, clock)
            self.queue.put(([0, 0, 40, cmd[1], 0, cmd[2], 0, 0, 0, 0], 0))
        if name == "emergency_stop":
            self.shutdown = True
        if self.up and self.board is not None:
            self.board.receive(self, name)
        if not notify_id:
            return
        if self.up:
            self.queue.put(([], notify_id))
        else:
            self.unacked.append(notify_id)
    # The device is gone (the read ends), or it just says nothing
    def drop(self, eof):
        self.up = False
        if eof:
            self.queue.put(None)

# What the micro-controller keeps while its link is gone
class Board:
    def __init__(self):
        self.is_config = self.is_shutdown = False
        self.resets = 0
        self.takes_reset = True
    def receive(self, link, name):
        if name == "get_config":
            link.queue.put(([0, 0, 40 + len(RESPONSES) - 1, self.is_config,
                             0, self.is_shutdown, 50, 0, 0, 0], 0))
        elif name == "finalize_config":
            self.is_config = True
        elif name == "reset":
            self.resets += 1
            if self.takes_reset:
                self.is_config = self.is_shutdown = False

class Struct:
    pass
class FakeFFI:
    NULL = None
    def new(self, what):
        return [] if '[' in what else Struct()
    def gc(self, obj, free):
        return obj
    def string(self, buf):
        return b""
class FakeLib:
    link = None
    get_monotonic = staticmethod(time.monotonic)
    def __getattr__(self, name):
        # (threads, stats, the trigger dispatch: nothing to do here)
        return lambda *args: 0
    def serialqueue_exit(self, sq):
        self.link.queue.put(None)
    def serialqueue_send(self, sq, cq, cmd, size, minclock, reqclock, nid):
        self.link.receive(cmd, nid)
    def serialqueue_pull(self, sq, response):
        item = self.link.queue.get()
        response.len = -1
        if item is not None:
            response.msg, response.notify_id = item
            response.len = len(response.msg)
            response.sent_time = response.receive_time = 1.
FFI = FakeFFI()
LIB = FakeLib()
sys.modules['chelper'] = chelper = type(sys)('chelper')
chelper.get_ffi = lambda: (FFI, LIB)

import collections, logging, threading
import gcode, klippy, mcu, pins, reactor
from extras import canbus_stats, gt911_touch, homing

class FakeConfig:
    def __init__(self, printer):
        self.printer = printer
    def get_printer(self):
        return self.printer
    def get_name(self):
        return 'mcu'
    def get(self, name, default=None):
        return {'serial': "/dev/none"}.get(name, default)
    def getint(self, name, default=None, minval=None):
        return default
    def getchoice(self, name, choices, default=None):
        return {'restart_method': 'command'}.get(name, default)
    def getsection(self, name):
        return self

class FakeClockSync:
    def __init__(self, link):
        self.link = link
    def is_active(self):
        # (klippy takes 5 seconds to notice)
        return self.link.up and self.link.answers_clock
    def print_time_to_clock(self, print_time):
        return int(print_time * 1000000.)
    def dump_debug(self):
        return ""

class FakeStepper:
    def __init__(self, main_mcu):
        self.mcu = main_mcu
    def get_mcu(self):
        return self.mcu
    def get_name(self):
        return "stepper_x"
    def get_oid(self):
        return 9
    def get_step_dist(self):
        return .01
    def get_mcu_position(self, cmd_pos=None):
        return 0
    get_past_mcu_position = get_commanded_position = get_mcu_position
    mcu_to_commanded_position = calc_position_from_coord = get_mcu_position
    def note_homing_end(self):
        pass

RailInfo = collections.namedtuple('RailInfo', ['speed', 'retract_dist'])

# The toolhead, its kinematics and its one rail
class FakeToolhead:
    def __init__(self, printer, main_mcu):
        self.reactor = printer.get_reactor()
        self.settle_time = 0.
        self.homing = False
        self.stepper = FakeStepper(main_mcu)
        self.endstop = main_mcu.setup_pin('endstop', {
            'pin': 'PA1', 'pullup': 0, 'invert': 0})
        self.endstop.add_stepper(self.stepper)
    def get_kinematics(self):
        return self
    def get_steppers(self):
        return [self.stepper]
    def get_endstops(self):
        return [(self.endstop, "stepper_x")]
    def get_homing_info(self):
        return RailInfo(10., 0.)
    def home(self, homing_state):
        self.homing = True
        if self.settle_time:
            self.reactor.pause(self.reactor.monotonic() + self.settle_time)
        homing_state.home_rails([self], [0., None, None, None],
                                [100., None, None, None])
    def get_position(self):
        return [0., 0., 0., 0.]
    def set_position(self, pos, homing_axes=""):
        pass
    def get_last_move_time(self):
        return 1.
    def dwell(self, delay):
        pass
    def flush_step_generation(self):
        pass
    def drip_move(self, pos, speed, completion):
        completion.wait(self.reactor.monotonic() + 60.)

# klippy with one micro-controller that is connected already
class Printer(klippy.Printer):
    def __init__(self, link, start_args=None):
        LIB.link = self.link = link
        self.console = socket.socketpair()
        start_args = {} if start_args is None else start_args
        start_args['gcode_fd'] = self.console[0].fileno()
        klippy.Printer.__init__(self, reactor.Reactor(), None, start_args)
        self.hung = False
        self.errors = {}
    def _connect(self, eventtime):
        self.reactor.register_timer(self._timeout, eventtime + 5.)
        config = FakeConfig(self)
        self.add_object('pins', pins.PrinterPins())
        self.mcu = mcu.MCU(config, FakeClockSync(self.link))
        conn = self.mcu._conn_helper
        self.serial = conn.get_serial()
        self.serial.msgparser.process_identify(
            json.dumps(DICTIONARY).encode(), decompress=False)
        self.serial.serialqueue = Struct()
        self.serial.background_thread = threading.Thread(
            target=self.serial._bg_thread, daemon=True)
        self.serial.background_thread.start()
        conn._attach = lambda: None
        self.toolhead = FakeToolhead(self, self.mcu)
        self.add_object('toolhead', self.toolhead)
        self.add_object('homing', homing.PrinterHoming(config))
        gc = self.lookup_object('gcode')
        gc.register_command('WAIT_ACK', self.cmd_WAIT_ACK)
        self.send_event("klippy:mcu_identify")
        self.connect_mcu()
        self._set_state(klippy.message_ready)
        gc._handle_ready()
        self.reactor.register_timer(self._stats, self.reactor.NOW)
        self.scenario()
    def connect_mcu(self):
        self.mcu._config_helper._finalize_config()
    def _stats(self, eventtime):
        self.mcu._conn_helper.check_timeout(eventtime)
        return eventtime + .01
    def _timeout(self, eventtime):
        self.hung = True
        self.request_exit('exit')
        return self.reactor.NEVER
    def cmd_WAIT_ACK(self, gcmd):
        self.mcu.lookup_command("stop_measuring oid=%c").send_wait_ack([1])
    # Scripts of others, each for itself, that note how they end
    def script(self, script, delay=0.):
        def run(eventtime):
            try:
                self.lookup_object('gcode').run_script(script)
                self.errors[script] = None
            except self.command_error as e:
                self.errors[script] = str(e)
        self.reactor.register_callback(run, self.reactor.monotonic() + delay)
    def after(self, delay, func):
        self.reactor.register_callback(lambda e: func(),
                                       self.reactor.monotonic() + delay)

# What klippy logs while it runs: nothing may end the reactor
class LogCatcher(logging.Handler):
    def __init__(self):
        logging.Handler.__init__(self)
        self.msgs = []
    def emit(self, record):
        self.msgs.append(record.getMessage())

def catch_log():
    log = LogCatcher()
    root = logging.getLogger()
    root.handlers = [log]
    root.setLevel(logging.INFO)
    return log

def run(scenario):
    log = catch_log()
    printer = Printer(Link())
    printer.scenario = lambda: scenario(printer)
    result = printer.run()
    check(not [m for m in log.msgs if "Unhandled" in m],
          "klippy logged %s" % (log.msgs,))
    check(not printer.hung, "%s: FIRMWARE_RESTART did not run (scripts that"
          " ended: %s)" % (scenario.__name__, printer.errors))
    check(result == 'firmware_restart', "klippy ended with %s" % (result,))
    return printer

HOME_FAILED = "Homing failed due to printer shutdown"

# The link is lost in the middle of a home
def test_lost_in_home():
    for eof in (True, False):
        def lost_in_home(printer):
            printer.script("G28 X")
            printer.after(.05, lambda: printer.link.drop(eof))
            printer.script("FIRMWARE_RESTART", .2)
        printer = run(lost_in_home)
        check(printer.errors["G28 X"] == HOME_FAILED,
              "the home ended with %s" % (printer.errors,))
        check(printer.get_state_message()[0].startswith(
            "Lost communication with MCU 'mcu'"),
              "the state is %s" % (printer.get_state_message(),))

# ... while something waits for an answer or an acknowledge, as a timer
# that asks a driver and the end of a measurement do
def test_lost_in_query():
    def lost_in_query(printer):
        def drop():
            printer.link.drop(False)
            printer.script("WAIT_ACK")
            printer.after(0., query)
        def query():
            try:
                printer.toolhead.endstop.query_endstop(1.)
            except printer.command_error as e:
                printer.errors["query"] = str(e)
            # (and one that is made after it was lost)
            check(printer.is_shutdown(), "the query ended early")
            try:
                printer.toolhead.endstop.query_endstop(1.)
            except printer.command_error as e:
                printer.errors["query 2"] = str(e)
        # The micro-controller was only busy, and answers after all
        def answer():
            check(printer.link.unacked, "nothing waited for an answer")
            for notify_id in printer.link.unacked:
                printer.link.queue.put(([], notify_id))
        printer.after(.05, drop)
        printer.after(.15, answer)
        printer.script("FIRMWARE_RESTART", .2)
    printer = run(lost_in_query)
    for name in ("WAIT_ACK", "query", "query 2"):
        check("connection closed" in str(printer.errors.get(name)),
              "%s ended with %s" % (name, printer.errors))

# A shutdown between two moves of a home, and the home goes on: the
# event that ends the wait for a trigger was before that wait
def test_home_after_shutdown():
    def home_after_shutdown(printer):
        printer.toolhead.settle_time = .1
        printer.script("G28 X")
        def stop():
            check(printer.toolhead.homing, "the home did not start")
            printer.invoke_shutdown("Shutdown due to a test")
        printer.after(.05, stop)
        printer.script("FIRMWARE_RESTART", .2)
    printer = run(home_after_shutdown)
    check(printer.errors["G28 X"] == HOME_FAILED,
          "the home ended with %s" % (printer.errors,))

# Timers that ask the micro-controller as it is lost: they end, and do
# not take the reactor with them
class LostQuery:
    def __init__(self, printer):
        self.cmd = printer.mcu.lookup_query_command(
            "endstop_query_state oid=%c", "endstop_state oid=%c homing=%c"
            " next_clock=%u pin_value=%c", oid=1)
    def send(self, data=()):
        return self.cmd.send([1])
    def get_oid(self):
        return 1
def test_lost_in_timer():
    def lost_in_timer(printer):
        query = LostQuery(printer)
        stats = canbus_stats.PrinterCANBusStats(FakeConfig(printer))
        stats.get_canbus_status_cmd = query
        touch = gt911_touch.GT911Touch.__new__(gt911_touch.GT911Touch)
        touch.printer, touch.mcu = printer, printer.mcu
        touch.transfer_cmds = touch.devs = [query]
        def poll_touch(eventtime):
            printer.errors["touch"] = touch._xfer(0, [], 1)
            return printer.reactor.NEVER
        printer.link.drop(True)
        for callback in (stats.query_event, poll_touch):
            printer.reactor.register_timer(callback, printer.reactor.NOW)
        printer.script("FIRMWARE_RESTART", .2)
    printer = run(lost_in_timer)
    check(printer.errors.get("touch", 0) is None,
          "the touch controller was read: %s" % (printer.errors,))

# klippy as it asks the micro-controller for its configuration
class MoveQueue:
    def setup_mcu_movequeue(self, *args):
        pass
class ConnectingPrinter(Printer):
    def connect_mcu(self):
        self.add_object('motion_queuing', MoveQueue())
        self.connect_error = None
        try:
            self.mcu._config_helper._connect()
        except mcu.error as e:
            self.connect_error = str(e)

# The starts of klippy as its main() makes them, a scenario for each
def starts(board, *scenarios):
    start_args, printers = {}, []
    for scenario in scenarios:
        catch_log()
        printer = ConnectingPrinter(Link(board), start_args)
        # (what it does once it is connected, if it does not start again)
        printer.scenario = lambda: scenario(printer)
        printers.append(printer)
        result = printer.run()
        check(not printer.hung, "start %d hung" % (len(printers),))
        start_args['start_reason'] = result
        if result != 'firmware_restart':
            break
    return printers

def lose_link(printer):
    printer.link.drop(True)
    printer.script("FIRMWARE_RESTART", .2)
def finish(printer):
    printer.after(0., lambda: printer.request_exit('exit'))

# The link was lost and is back: the micro-controller is as it was (or
# shut itself down), and one FIRMWARE_RESTART resets it
def test_missed_reset():
    for is_shutdown in (False, True):
        board = Board()
        def lose(printer):
            board.is_shutdown = is_shutdown
            lose_link(printer)
        printers = starts(board, lose, finish, finish, finish)
        errors = [p.connect_error for p in printers]
        check(len(printers) == 3 and board.resets == 1,
              "%d starts, %d resets, %s" % (len(printers), board.resets,
                                            errors))
        check(printers[-1].connect_error is None and board.is_config,
              "after the reset: %s" % (errors,))
        # Nothing is left of it for a later start
        check(printers[-1].get_start_args()['missed_resets'] == {},
              "a missed reset is still noted")

# It lost its power with the link: there is nothing to reset
def test_missed_reset_of_fresh_board():
    board = Board()
    def lose(printer):
        lose_link(printer)
        board.is_config = False
    printers = starts(board, lose, finish, finish)
    check(len(printers) == 2 and board.resets == 0
          and printers[-1].connect_error is None,
          "%d starts, %d resets, %s" % (len(printers), board.resets,
                                        printers[-1].connect_error))

# It can not be sent then either, or does nothing: klippy says so, and
# does not start again and again
def test_missed_reset_ends():
    for answers_clock, takes_reset, resets in ((False, True, 0),
                                               (True, False, 1)):
        board = Board()
        board.takes_reset = takes_reset
        real_init = Link.__init__
        def link_init(self, *args):
            real_init(self, *args)
            self.answers_clock = answers_clock
        Link.__init__ = link_init
        try:
            printers = starts(board, lose_link, *[finish] * 5)
        finally:
            Link.__init__ = real_init
        check(len(printers) == 3 and board.resets == resets,
              "%d starts, %d resets" % (len(printers), board.resets))
        check(printers[-1].connect_error
              == "Failed automated reset of MCU 'mcu'",
              "it ended with %s" % (printers[-1].connect_error,))

def main():
    test_lost_in_home()
    test_lost_in_query()
    test_home_after_shutdown()
    test_lost_in_timer()
    print("PASS a lost micro-controller ends what waits for it")
    test_missed_reset()
    test_missed_reset_of_fresh_board()
    test_missed_reset_ends()
    print("PASS one FIRMWARE_RESTART resets it once the link is back")

if __name__ == "__main__":
    main()
