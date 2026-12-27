# The fans of a print, watched: print, dock, chamber and filter fan
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# A fan that has stood still for ten seconds in a print, though it is
# switched on, is told of once in that print.  The print goes on.  (The fan
# of the heat break, without which the nozzle clogs, pauses it:
# indx_heatbreak_fan.py.)  The head tells of the print fan at full power
# only: below that its speed can not be read.
import logging

POLL_TIME = .25
# How old a report of the head and of the extension board may be (s; the
# board is asked every five seconds, and not while the bed is probed)
HEAD_STALE_TIME = 1.
BOARD_STALE_TIME = 10.
# A fan that was switched on gets this long before a reading counts (s)
SPIN_TIME = 5.
# How long it has to stand still (s)
STOPPED_TIME = 10.
# The head only tells whether the print fan turns at full power (of 255)
PRINT_FAN_PWM = 250
# Slower than this is no fan that turns (rpm)
MIN_RPM = 150.

GOES_ON = " Keep your hands out until the print is paused or done."
# name: section, the least speed it is judged at, its places in the fan_rpm
# of the board (None: it has its own tachometer), message
FANS = {
    'print': ('fan', None, None,
              "The print fan isn't turning. The print continues, but the"
              " plastic isn't cooled. Check the fan on the tool head for"
              " debris, then check its wiring." + GOES_ON),
    'dock': ('fan_generic dock_fan', .3, None,
             "The dock fan isn't turning. The print continues, but the tools"
             " in the docks aren't cooled. Check the fan behind the docks for"
             " debris, then check its wiring." + GOES_ON),
    'chamber': ('fan_generic chamber_fans', .15, (0, 1),
                "A chamber fan isn't turning. The print continues, but the"
                " chamber may get too warm. Check both chamber fans for"
                " debris, then check their wiring." + GOES_ON),
    'filter': ('fan_generic filtration_fan', .15, (2,),
               "The filter fan isn't turning. The print continues, but the"
               " chamber air isn't filtered. Check the fan of the filter for"
               " debris, then check its wiring." + GOES_ON),
}

class IndxFanWatch:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.gcode = printer.lookup_object('gcode')
        self.head = printer.load_object(config, 'indx_head')
        self.changer = printer.load_object(config, 'indx_toolchanger')
        self.board = None
        # The fans that this printer has: {name: object}
        self.fans = {}
        # The reports of the head: how many, and when the last was seen
        self.reports, self.report_time = None, 0.
        # The print that all of this is about, and what was said in it
        self.job = None
        self.told = set()
        # The fans that stand still now
        self.stopped = []
        # Since when each has been on, its last reading if that said that
        # it stands, and for how long it has stood so far
        self.since, self.last, self.stood = {}, {}, {}
        # An error is in the log once, and not four times a second
        self.failed = False
        printer.register_event_handler("klippy:ready", self._handle_ready)
        printer.register_event_handler("indx_toolchanger:job",
                                       self._handle_job)
    def _handle_ready(self):
        if self.head.mcu.is_fileoutput():
            return
        self.board = self.printer.lookup_object('stock_extension', None)
        for name, (section, speed, places, msg) in FANS.items():
            fan = self.printer.lookup_object(section, None)
            if fan is not None and (places is None or self.board is not None):
                self.fans[name] = fan
        self.reactor.register_timer(self._poll, self.reactor.NOW)
    def _handle_job(self, number, source, state, prev_state):
        if number != self.job:
            self.job = number
            self.told.clear()
        if state != "paused":
            # A print that starts or goes on (somebody may have seen to the
            # fan), or that is over
            self.stopped = []
            self.last.clear()
            self.stood.clear()
    def _poll(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            self._look(eventtime)
            self.failed = False
        except Exception:
            # (a fan that can not be watched stops nothing)
            if not self.failed:
                logging.exception("%s: poll", self.name)
            self.failed = True
        return self.reactor.monotonic() + POLL_TIME
    # The self-tests run the fans themselves, and say what they find
    def _is_tested(self):
        return any([getattr(self.printer.lookup_object(name, None),
                            'running', False)
                    for name in ('indx_selftest', 'indx_heater_selftest')])
    # When a fan was read last, and whether it turned; None: not known
    def _read_print_fan(self, eventtime):
        status = self.head.get_status(eventtime)
        if status['status_reports'] != self.reports:
            self.reports = status['status_reports']
            self.report_time = eventtime
        if (status['state'] != "ready"
            or eventtime - self.report_time > HEAD_STALE_TIME
            or round((status['print_fan_speed'] or 0.) * 255.)
            < PRINT_FAN_PWM):
            return None
        if status['print_fan_ok'] is False:
            return self.report_time, False
        # (0 rpm and "ok": it was switched on less than 2 seconds ago)
        return (self.report_time, True) if status['print_fan_rpm'] else None
    def _read_fan(self, name, eventtime):
        if name == 'print':
            return self._read_print_fan(eventtime)
        section, min_speed, places, msg = FANS[name]
        fan = self.fans[name].get_status(eventtime)
        if fan['speed'] < min_speed:
            self.since.pop(name, None)
            return None
        since = self.since.setdefault(name, eventtime)
        if places is None:
            when, rpms = eventtime, [fan['rpm']]
        else:
            status = self.board.get_status(eventtime)
            when = self.board.status_time
            if (status['state'] != "ready" or status['outputs_pending']
                or when is None or eventtime - when > BOARD_STALE_TIME):
                return None
            rpms = [status['fan_rpm'][place] for place in places]
        if when < since + SPIN_TIME or None in rpms:
            return None
        return when, min(rpms) >= MIN_RPM
    def _look(self, eventtime):
        if (self.changer.current_job(False)[2] != "printing"
            or self._is_tested()):
            self.last.clear()
            self.since.clear()
            return
        for name in self.fans:
            reading = self._read_fan(name, eventtime)
            if reading is None:
                self.last.pop(name, None)
                continue
            when, turns = reading
            if turns:
                self.last.pop(name, None)
                self.stood.pop(name, None)
                if name in self.stopped:
                    self.stopped.remove(name)
                continue
            # (the time between two readings that both say so: the fan of a
            # print goes on and off, and its pieces add up)
            self.stood[name] = (self.stood.get(name, 0.) + when
                                - self.last.get(name, when))
            self.last[name] = when
            if self.stood[name] >= STOPPED_TIME and name not in self.stopped:
                self.stopped.append(name)
                if name not in self.told:
                    self.told.add(name)
                    self.gcode.respond_info(FANS[name][3])
    def get_status(self, eventtime):
        # (copies: who subscribed is told of what is another list)
        return {'fans': list(self.fans), 'stopped': list(self.stopped)}

def load_config(config):
    return IndxFanWatch(config)
