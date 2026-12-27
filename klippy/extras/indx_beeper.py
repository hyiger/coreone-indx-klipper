# Beep when the printer needs somebody
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
from . import ili9488_prompt, pwm_cycle_time

# The xBuddy has a buzzer on PA0.  It is a passive one, which makes the
# tone that it is driven with.
#
# Three short beeps: a print stopped and nobody at the printer or at a
# screen stopped it.  A PAUSE or M600 in its file, filament that ran out or
# is stuck, a tool that feeds nothing, a heat break fan that has stopped,
# a nozzle that was lost, a chamber that got too hot, an error.  Who does
# that sends NEEDS_USER_EVENT once it is done, when the printer waits
# (after M600 has unloaded, say).  The macros have BEEPER NOW=1 for it.
# One long beep: a file was printed to its end (DONE_EVENT).
# One short beep: the printer worked by itself for some seconds, and now
# waits for an answer or for a hand - somebody may have looked away.  That
# is seen here, for the prompt of any macro (action:prompt_...): one that
# comes up while the printer works, or right after a start that the setup
# or the calibration goes on after, beeps once the printer is at rest.  So
# the pages that somebody clicks through do not beep, nor does a prompt
# that is only shown again.  What asks without a prompt sends ASKS_EVENT,
# or BEEPER ASK=1 in a macro.  A prompt of a print that stopped by itself
# gets the three beeps, and not this one.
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
ASKS_EVENT = "indx_beeper:asks"

# The patterns (s): on, off, on ...  Those of Prusa's firmware, whose tone
# is the default, too.  Its volume (.35) was not loud enough on the printer
PATTERNS = {'needs_user': (.2, .2, .2, .2, .2), 'done': (.8,),
            'question': (.2,)}
# From now to the first beep, and between two patterns (s)
START_DELAY = .25
PAUSE_TIME = .6
# What would be heard later than this (s) is left out
MAX_DELAY = 3.
# Prusa's volume is twice the part of a period that the pin is on
VOLUME_TO_DUTY = .5
SAVED_AS = "beeper_enabled"
# How often to look whether the printer works (s), and how long it has to
# have worked before a question beeps: who pressed a button is still there
# in a shorter time
LOOK_TIME = .5
MIN_WORK_TIME = 3.
# From a question to its beep at least (s): the event of a print that
# stopped comes right after the prompt.  And at most, for a prompt in a
# print that goes on
MIN_ASK_TIME = .5
MAX_ASK_TIME = 10.
# What asks so soon after a start (s) goes on with what was before it
# (_CAL_RESUME and _SETUP_FIRST_START of the macros)
START_TIME = 12.

class IndxBeeper:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.gcode = printer.lookup_object('gcode')
        self.enabled = config.getboolean('enable', True)
        self.duty = VOLUME_TO_DUTY * config.getfloat('volume', 1., above=0.,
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
        self.save_variables = self.toolhead = None
        # The prompt that is up (as the screen of the printer reads it),
        # and since when and until when a question waits for its beep
        self.prompts = ili9488_prompt.PromptManager(
            printer, changed=self._handle_prompt)
        self.shown = self.ask_time = self.ask_end = None
        # From when to when the printer was seen to work
        self.work_start = self.work_end = None
        self.start_end = 0.
        printer.register_event_handler("klippy:connect",
                                       self._handle_connect)
        printer.register_event_handler("klippy:ready", self._handle_ready)
        printer.register_event_handler(NEEDS_USER_EVENT, self._needs_user)
        printer.register_event_handler(DONE_EVENT,
                                       lambda: self._beep('done'))
        printer.register_event_handler(ASKS_EVENT, self._ask)
        self.gcode.register_command("BEEPER", self.cmd_BEEPER,
                                    desc=self.cmd_BEEPER_help)
    def _handle_connect(self):
        self.save_variables = self.printer.lookup_object('save_variables',
                                                         None)
        if self.save_variables is not None:
            saved = self.save_variables.allVariables.get(SAVED_AS)
            if saved in (0, 1):
                self.enabled = bool(saved)
    def _handle_ready(self):
        self.toolhead = self.printer.lookup_object('toolhead')
        now = self.reactor.monotonic()
        self.start_end = now + START_TIME
        self.reactor.register_timer(self._look, now + LOOK_TIME)
    # What the printer asks
    def _handle_prompt(self):
        prompt, was = self.prompts.prompt, self.shown
        self.shown = None
        if prompt is not None:
            self.shown = (prompt.title, prompt.texts,
                          [(b.label, b.gcode) for b in prompt.buttons])
        if self.shown is None:
            # (answered)
            self.ask_time = None
        elif self.shown != was:
            self._ask(MAX_ASK_TIME)
    # (without a prompt: only once the printer is at rest, as an unload may
    # be a part of something longer)
    def _ask(self, max_time=None):
        now = self.reactor.monotonic()
        self.ask_time = now
        self.ask_end = (self.reactor.NEVER if max_time is None
                        else now + max_time)
        if now < self.start_end:
            self.work_start, self.work_end = now - MIN_WORK_TIME, now
    # A command runs, or there are moves left
    def _is_working(self, eventtime):
        print_time, est_print_time, lookahead_empty = (
            self.toolhead.check_busy(eventtime))
        return (self.gcode.get_mutex().test() or not lookahead_empty
                or print_time > est_print_time)
    def _look(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        working = self._is_working(eventtime)
        if working:
            if self.work_start is None:
                self.work_start = eventtime
            self.work_end = eventtime
        if self.ask_time is not None:
            if eventtime < (self.ask_end if working
                            else self.ask_time + MIN_ASK_TIME):
                return eventtime + LOOK_TIME
            self.ask_time = None
            if (self.work_start is not None
                and self.work_end - self.work_start >= MIN_WORK_TIME):
                self._beep('question')
        if not working:
            self.work_start = None
        return eventtime + LOOK_TIME
    def _needs_user(self):
        # (the prompt of that is not a question of its own)
        self.ask_time = None
        self._beep('needs_user')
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
                'done': self.counts['done'],
                'question': self.counts['question']}
    cmd_BEEPER_help = ("Beep when the printer needs you: ENABLE=<0|1>, TEST=1"
                       " to hear it")
    def cmd_BEEPER(self, gcmd):
        enable = gcmd.get_int('ENABLE', None, minval=0, maxval=1)
        test = gcmd.get_int('TEST', 0, minval=0, maxval=1)
        if gcmd.get_int('NOW', 0, minval=0, maxval=1):
            self._needs_user()
            return
        if gcmd.get_int('ASK', 0, minval=0, maxval=1):
            self._ask()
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
        msg = "The printer %s when it needs you." % (
            "beeps" if self.enabled else "doesn't beep",)
        if enable is not None and self.save_variables is None:
            msg += (" Without [save_variables], this will be forgotten at the"
                    " next restart.")
        gcmd.respond_info(msg)

def load_config(config):
    return IndxBeeper(config)
