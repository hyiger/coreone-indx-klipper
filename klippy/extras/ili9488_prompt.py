# The prompts of macros on the graphical screen of the ILI9488 xLCD
#
# A macro asks with RESPOND TYPE=command MSG="action:prompt_..." (see
# "Prompts" in Mainsail's and KlipperScreen's documentation), and a web
# interface shows a dialog with a button for each answer.  This is the
# same dialog on the screen of the printer:
#
#   turn the knob   choose a button
#   press it        send the g-code of that button
#   hold it         hide the dialog - the status screen and the menu are
#                   there again - and hold it once more to see it again
#
# Whoever answers, here or in the web interface: the macro ends the
# prompt (prompt_end), and it is gone in both places.
#
# A button of a prompt may move the printer.  So a press counts only for
# what somebody can have read: not in the first moment after a prompt came
# up (it was meant for what was there before), and not once more while the
# g-code of a button runs.  (One that wakes a dark screen does not get
# here: the chip keeps every key that finds the screen dimmed, for the menu
# as well, see _hook_menu_keys in ili9488_display.py.)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging

PREFIX = "action:prompt_"
ARM_TIME = 1.        # seconds that a new prompt takes no press
STYLES = ('primary', 'secondary', 'info', 'warning', 'error')

class Button:
    def __init__(self, args, footer):
        # label|g-code|style, the last two may be left out
        parts = [p.strip() for p in args.split('|')]
        self.label = parts[0]
        self.gcode = parts[1] if len(parts) > 1 and parts[1] else parts[0]
        self.style = parts[2].lower() if len(parts) > 2 else ''
        if self.style not in STYLES:
            self.style = 'secondary'
        self.footer = footer

class Prompt:
    def __init__(self, title):
        self.title = title
        self.texts = []
        self.buttons = []
        self.selected = 0
        # When it came up, and since when it takes a press (but for a moment)
        self.opened_at = self.shown_at = None
        # The button whose g-code runs, None if none does
        self.sent = None
    def add_button(self, button):
        # (the footer is below the others, whatever came first)
        index = len(self.buttons)
        if not button.footer:
            index = len([b for b in self.buttons if not b.footer])
        self.buttons.insert(index, button)
    def choose_main(self):
        # The knob starts on the main button of the question, as the colour
        # says which one that is: what stands above it ("Calibration only",
        # "No, redo docks") is for somebody who turns the knob to it
        for index, button in enumerate(self.buttons):
            if button.style == 'primary':
                self.selected = index
                return

class PromptManager:
    def __init__(self, printer, wake=None, changed=None):
        self.printer = printer
        self.reactor = printer.get_reactor()
        self.gcode = printer.lookup_object('gcode')
        # What turns the light of the screen on
        self.wake = wake
        # What has the screen drawn anew: a prompt that comes or goes is
        # not to wait for the next turn of the screen
        self.changed = changed
        self.building = self.prompt = None
        self.hidden = False
        self.gcode.register_output_handler(self._handle_output)
        printer.register_event_handler("klippy:shutdown", self._handle_end)
    def _handle_end(self):
        was = self.prompt
        self.building = self.prompt = None
        self.hidden = False
        if was is not None:
            self._changed()
    def _changed(self):
        if self.changed is not None:
            self.changed()
    # What the macros say
    def _handle_output(self, msg):
        if PREFIX not in msg:
            return
        for line in msg.split('\n'):
            line = line.strip()
            if not line.startswith("//"):
                continue
            line = line[2:].strip()
            if line.startswith(PREFIX):
                cmd, _, args = line[len(PREFIX):].partition(' ')
                try:
                    self._handle_action(cmd, args.strip())
                except Exception:
                    logging.exception("ili9488: prompt '%s'", line)
    def _handle_action(self, cmd, args):
        if cmd == 'begin':
            self.building = Prompt(args)
        elif cmd == 'end':
            self._handle_end()
        elif self.building is None:
            return
        elif cmd == 'text':
            self.building.texts.append(args)
        elif cmd in ('button', 'footer_button'):
            self.building.add_button(Button(args, cmd == 'footer_button'))
        elif cmd == 'show':
            self.prompt, self.building = self.building, None
            self.prompt.choose_main()
            now = self.reactor.monotonic()
            self.prompt.opened_at = self.prompt.shown_at = now
            self.hidden = False
            if self.wake is not None:
                self.wake(now)
            self._changed()
    # What the screen shows
    def get_visible(self):
        return None if self.hidden else self.prompt
    def is_waiting(self):
        return self.prompt is not None and self.hidden
    # The knob.  Returns False for a key that is not for the prompt.
    def key_event(self, key, eventtime, menu_running, reverse=False):
        prompt = self.prompt
        if prompt is None:
            return False
        if self.hidden:
            if key != 'long_click' or menu_running:
                return False
            self.hidden = False
            prompt.shown_at = eventtime
            return True
        if key in ('long_click', 'back'):
            self.hidden = True
        elif key == 'click':
            self._press(prompt, eventtime)
        elif prompt.sent is None and prompt.buttons:
            step = 1 if key in ('down', 'fast_down') else -1
            if reverse:
                step = -step
            prompt.selected = min(max(prompt.selected + step, 0),
                                  len(prompt.buttons) - 1)
        return True
    def _press(self, prompt, eventtime):
        if prompt.sent is not None or eventtime < prompt.shown_at + ARM_TIME:
            return
        if not prompt.buttons:
            # Only something to read
            self._handle_end()
            return
        prompt.sent = button = prompt.buttons[prompt.selected]
        self.reactor.register_callback(
            lambda e: self._run(prompt, button))
    def _run(self, prompt, button):
        try:
            # (a command that runs may end the prompt - an answer in the
            # web interface: what counts is what is there after it)
            with self.gcode.get_mutex():
                if self.prompt is not prompt:
                    return
                logging.info("ili9488: '%s' of the prompt '%s': %s",
                             button.label, prompt.title, button.gcode)
                self.gcode.run_script_in_mutex(button.gcode)
        except Exception:
            # (the g-code has said what was wrong: it is on the screen)
            logging.exception("ili9488: '%s' of the prompt '%s'",
                              button.label, prompt.title)
        # A prompt that is still there waits for another answer
        prompt.sent = None
        prompt.shown_at = self.reactor.monotonic()
