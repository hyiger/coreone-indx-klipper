# Beep when the printer needs somebody
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
from . import pwm_cycle_time

# The xBuddy has a buzzer on PA0.  It is a passive one, which makes the
# tone that it is driven with.
#
# Three short beeps: a print stopped and nobody at the printer or at a
# screen stopped it.  A PAUSE or M600 in its file, filament that ran out or
# is stuck, a tool that feeds nothing, a nozzle that was lost, a chamber
# that got too hot, an error.  Who does that sends NEEDS_USER_EVENT once
# it is done, when the printer waits (after M600 has unloaded, say).  The
# macros have BEEPER NOW=1 for it.
# One long beep: a file was printed to its end (DONE_EVENT).
#
# What somebody has just done does not beep, and neither does what a print
# of a host does by its own g-code: a pause that a person pressed there
# looks the same.
#
# The beeps go to the board all at once, with their times, and not through
# the queue of moves or the g-code: they never hold up a print, and no
# command that takes long can leave the buzzer on.  When klippy or the
# board shuts down, the buzzer is off, and stays silent.
NEEDS_USER_EVENT = "indx_beeper:needs_user"
DONE_EVENT = "indx_beeper:print_done"

# The patterns (s): on, off, on ...  Those of Prusa's firmware, whose tone
# and volume are the defaults, too
PATTERNS = {'needs_user': (.2, .2, .2, .2, .2), 'done': (.8,)}
# From now to the first beep, and between two patterns (s)
START_DELAY = .25
PAUSE_TIME = .6
# What would be heard later than this (s) is left out
MAX_DELAY = 3.
# Prusa's volume is twice the part of a period that the pin is on
VOLUME_TO_DUTY = .5
SAVED_AS = "beeper_enabled"

class IndxBeeper:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.gcode = printer.lookup_object('gcode')
        self.enabled = config.getboolean('enable', True)
        self.duty = VOLUME_TO_DUTY * config.getfloat('volume', .35, above=0.,
                                                     maxval=1.)
        self.period = 1. / config.getfloat('frequency', 950., minval=100.,
                                           maxval=5000.)
        pin_params = printer.lookup_object('pins').lookup_pin(
            config.get('pin'), can_invert=True)
        self.mcu = pin_params['chip']
        # (off at the start and after a shutdown)
        self.pin = pwm_cycle_time.MCU_pwm_cycle(pin_params, self.period,
                                                0., 0.)
        self.next_time = 0.
        self.counts = {name: 0 for name in PATTERNS}
        self.save_variables = None
        printer.register_event_handler("klippy:connect",
                                       self._handle_connect)
        printer.register_event_handler(NEEDS_USER_EVENT,
                                       lambda: self._beep('needs_user'))
        printer.register_event_handler(DONE_EVENT,
                                       lambda: self._beep('done'))
        self.gcode.register_command("BEEPER", self.cmd_BEEPER,
                                    desc=self.cmd_BEEPER_help)
    def _handle_connect(self):
        self.save_variables = self.printer.lookup_object('save_variables',
                                                         None)
        if self.save_variables is not None:
            saved = self.save_variables.allVariables.get(SAVED_AS)
            if saved in (0, 1):
                self.enabled = bool(saved)
    def _beep(self, name, always=False):
        if not (self.enabled or always) or self.printer.is_shutdown():
            return
        # (who sends the event has a print to end or to pause)
        try:
            self._play(PATTERNS[name])
            self.counts[name] += 1
        except Exception:
            logging.exception("indx_beeper: %s", name)
    def _play(self, pattern):
        now = self.mcu.estimated_print_time(self.reactor.monotonic())
        print_time = max(now + START_DELAY, self.next_time)
        if print_time > now + MAX_DELAY:
            return
        for i, duration in enumerate(pattern):
            self.pin.set_pwm_cycle(print_time, 0. if i & 1 else self.duty,
                                   self.period)
            print_time += duration
        self.pin.set_pwm_cycle(print_time, 0., self.period)
        self.next_time = print_time + PAUSE_TIME
    def get_status(self, eventtime):
        return {'enabled': self.enabled,
                'kept': self.save_variables is not None,
                'needs_user': self.counts['needs_user'],
                'done': self.counts['done']}
    cmd_BEEPER_help = ("Beep when the printer needs somebody: ENABLE=<0|1>,"
                       " TEST=1 to hear it")
    def cmd_BEEPER(self, gcmd):
        enable = gcmd.get_int('ENABLE', None, minval=0, maxval=1)
        test = gcmd.get_int('TEST', 0, minval=0, maxval=1)
        if gcmd.get_int('NOW', 0, minval=0, maxval=1):
            self._beep('needs_user')
            return
        if enable is not None:
            self.enabled = bool(enable)
            if self.save_variables is not None:
                self.gcode.run_script_from_command(
                    "SAVE_VARIABLE VARIABLE=%s VALUE=%d" % (SAVED_AS, enable))
        if test:
            self._beep('needs_user', always=True)
            if enable is None:
                return
        msg = "The printer %s when it needs somebody." % (
            "beeps" if self.enabled else "does not beep",)
        if enable is not None and self.save_variables is None:
            msg += (" Without [save_variables] that is forgotten at the next"
                    " restart.")
        gcmd.respond_info(msg)

def load_config(config):
    return IndxBeeper(config)
