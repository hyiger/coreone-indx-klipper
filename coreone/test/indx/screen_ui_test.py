#!/usr/bin/env python3
# Tests of the screen of a printer with an INDX tool changer
#
# The status screen (klippy/extras/ili9488_ui.py) draws into a frame
# buffer that takes the place of the MCU and the panel. The menu
# (klippy/extras/display/menu_indx.cfg) is run by klippy's own menu code
# and "clicked" entry by entry; the g-code it sends goes to a model of
# the tool changer. Needs the python modules klippy needs.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, optparse, os, re, struct, sys, tempfile, zlib

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import configfile, gcode as gcode_module
from extras import ili9488_ui as ui, ili9488_display
from extras import filaments as filaments_module
from extras import indx_toolchanger, gcode_macro
from extras.display import menu as menu_module

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))


######################################################################
# The panel
######################################################################

def rgb(col):
    # The u32 of a MCU command -> (r, g, b)
    return (col & 0xff, (col >> 8) & 0xff, (col >> 16) & 0xff)

class FakeCommand:
    def __init__(self, callback):
        self.callback = callback
    def send(self, data=(), minclock=0, reqclock=0):
        self.callback(*data)

# What display_dma.c does with the drawing commands
class Panel:
    def __init__(self):
        self.pixels = [[None] * ui.SCREEN_W for _ in range(ui.SCREEN_H)]
        self.writes = [[0] * ui.SCREEN_W for _ in range(ui.SCREEN_H)]
        self.sent_bytes = 0
        self.aa = None
    def commands(self):
        return (FakeCommand(self.fill), FakeCommand(self.aa_start),
                FakeCommand(self.aa_data))
    def _put(self, x, y, col):
        check(0 <= x < ui.SCREEN_W and 0 <= y < ui.SCREEN_H,
              "nothing is drawn outside the panel (%d, %d)" % (x, y))
        self.pixels[y][x] = col
        self.writes[y][x] += 1
        self.sent_bytes += 3
    def fill(self, oid, x, y, w, h, col):
        check(self.aa is None, "a fill does not interrupt a text")
        check(w > 0 and h > 0, "no empty fill is sent")
        for py in range(y, y + h):
            for px in range(x, x + w):
                self._put(px, py, rgb(col))
    def aa_start(self, oid, x, y, w, h, fg, bg):
        check(self.aa is None, "a text is finished before the next starts")
        check(w > 0 and h > 0, "no empty text is sent")
        self.aa = [x, y, w, h, rgb(fg), rgb(bg), 0]
    def aa_data(self, oid, data):
        check(len(data) <= ui.AA_DATA_MAX, "size of a text data command")
        x, y, w, h, fg, bg, pos = self.aa
        for b in data:
            level, count = b >> 4, (b & 0x0f) + 1
            col = tuple([(f * level + g * (15 - level)) // 15
                         for f, g in zip(fg, bg)])
            for i in range(count):
                check(pos < w * h, "a text stays in its box")
                self._put(x + pos % w, y + pos // w, col)
                pos += 1
        self.aa[6] = pos
        if pos == w * h:
            self.aa = None
    def clear_writes(self):
        self.writes = [[0] * ui.SCREEN_W for _ in range(ui.SCREEN_H)]
    def count_writes(self, box=None):
        # How often each pixel was written: {times: pixels}
        x0, y0, w, h = box or (0, 0, ui.SCREEN_W, ui.SCREEN_H)
        counts = {}
        for row in self.writes[y0:y0 + h]:
            for n in row[x0:x0 + w]:
                counts[n] = counts.get(n, 0) + 1
        return counts
    def count_colors(self, box):
        x0, y0, w, h = box
        counts = {}
        for row in self.pixels[y0:y0 + h]:
            for col in row[x0:x0 + w]:
                counts[col] = counts.get(col, 0) + 1
        return counts
    def write_png(self, filename):
        raw = b"".join([b"\0" + bytes([c for px in row
                                        for c in (px or (255, 0, 255))])
                        for row in self.pixels])
        def chunk(tag, data):
            body = tag + data
            return (struct.pack(">I", len(data)) + body
                    + struct.pack(">I", zlib.crc32(body) & 0xffffffff))
        with open(filename, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n"
                    + chunk(b"IHDR", struct.pack(
                        ">IIBBBBB", ui.SCREEN_W, ui.SCREEN_H, 8, 2, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(raw, 9))
                    + chunk(b"IEND", b""))


######################################################################
# The printer
######################################################################

class FakeReactor:
    NEVER = 9999999999999999.
    NOW = 0.
    def __init__(self):
        self.now = 100.
    def monotonic(self):
        return self.now
    def register_timer(self, callback, waketime=NEVER):
        return callback
    def update_timer(self, timer, waketime):
        pass
    def register_callback(self, callback, waketime=NOW):
        pass
    class assert_no_pause:
        def __enter__(self):
            pass
        def __exit__(self, type, value, tb):
            pass

class StatusObject:
    def __init__(self, **status):
        self.status = status
    def get_status(self, eventtime):
        return dict(self.status)

class FakeHeaters(StatusObject):
    def __init__(self, printer):
        StatusObject.__init__(self, available_heaters=["extruder",
                                                       "heater_bed"])
        self.printer = printer
    def lookup_heater(self, name):
        return self.printer.objects[name]

class FakeButtons:
    def register_rotary_encoder(self, *args):
        pass
    def register_buttons(self, pins, callback):
        pass
    def register_button_push(self, pin, callback):
        pass

class FakeConfigfile:
    def __init__(self, printer):
        self.pconfig = configfile.PrinterConfig(printer)
        self.status = {'config': {'extruder': {'max_temp': "290"},
                                  'heater_bed': {'max_temp': "120"}},
                       'save_config_pending': False}
    def read_config(self, filename):
        return self.pconfig.read_config(filename)
    def get_status(self, eventtime):
        return dict(self.status)

class GCodeCommand:
    error = gcode_module.CommandError
    def __init__(self, gcode, line):
        self.gcode = gcode
        self.line = line
        parts = line.split()
        self.name = parts[0].upper()
        self.params = {}
        for part in parts[1:]:
            if '=' in part:
                key, value = part.split('=', 1)
            else:
                key, value = part[0], part[1:]
            self.params[key.upper()] = value
    def get_commandline(self):
        return self.line
    def get(self, name, default=None):
        return self.params.get(name, default)
    def get_int(self, name, default=None, minval=None, maxval=None):
        value = self.params.get(name)
        return default if value is None else int(value)
    def get_float(self, name, default=None, minval=None):
        value = self.params.get(name)
        return default if value is None else float(value)
    def respond_info(self, msg):
        self.gcode.responses.append(msg)

# The commands the menu may send, and what they do to the tool changer -
# as much of klippy/extras/indx_toolchanger.py as a screen can see
class FakeGCode:
    error = gcode_module.CommandError
    def __init__(self, printer):
        self.printer = printer
        self.output_handlers = []
        self.scripts = []
        self.responses = []
    commands_run = set()
    def register_output_handler(self, callback):
        self.output_handlers.append(callback)
    def register_command(self, cmd, func, when_not_ready=False, desc=None):
        pass
    def respond_raw(self, msg):
        for callback in self.output_handlers:
            callback(msg)
    def run_script_from_command(self, script):
        check(script.startswith("SAVE_VARIABLE "), "filaments are stored")
    def run_script(self, script):
        self.scripts.append(script)
        for line in script.split('\n'):
            line = line.strip()
            if not line:
                continue
            gcmd = GCodeCommand(self, line)
            self.commands_run.add(gcmd.name)
            try:
                self._run(gcmd)
            except self.error as e:
                self.respond_raw("!! %s" % (str(e),))
                raise
    def _run(self, gcmd):
        printer = self.printer
        changer = printer.objects['indx_toolchanger']
        name = gcmd.name
        if name in ("INDX_PICK_TOOL", "P0"):
            # Not T<n>: the menu names the tools of the printer, and T<n>
            # is the tool of a g-code file (M863)
            tool = None
            if name == "INDX_PICK_TOOL":
                check(list(gcmd.params) == ['TOOL'],
                      "INDX_PICK_TOOL parameters")
                tool = gcmd.get_int('TOOL')
                check(0 <= tool < changer.tool_count,
                      "no tool is picked that the printer does not have")
            if changer.calibrating is not None:
                raise gcmd.error("Dock %d is being calibrated"
                                 % (changer.calibrating,))
            if changer.unknown_nozzle:
                raise gcmd.error("The INDX head is holding a nozzle, but the"
                                 " printer doesn't know which one.")
            for t in (changer.tool, tool):
                if t is not None and changer.docks[t] is None:
                    raise gcmd.error("Dock %d has not been calibrated"
                                     % (t,))
            printer.set_tool(tool)
        elif name in ("M104", "SET_INDX_TOOL_TEMPERATURE"):
            if name == "M104":
                # The stock menus: the nozzle in the head. A tool is never
                # named with M104, which is for the tools of a g-code file
                check(list(gcmd.params) == ['S'], "M104 parameters")
                temp = gcmd.get_float('S')
                tool = changer.tool
            else:
                check(sorted(gcmd.params) == ['TARGET', 'TOOL'],
                      "SET_INDX_TOOL_TEMPERATURE parameters")
                temp = gcmd.get_float('TARGET')
                tool = gcmd.get_int('TOOL')
                check(0 <= tool < changer.tool_count,
                      "a temperature is for a tool there is")
            if tool is None:
                if temp:
                    raise gcmd.error("There is no nozzle in the INDX head")
                return
            changer.targets[tool] = temp
            if tool == changer.tool:
                printer.objects['extruder'].status['target'] = temp
        elif name == "INDX_SET_TOOL":
            check(list(gcmd.params) == ['TOOL'], "INDX_SET_TOOL parameters")
            tool = gcmd.get_int('TOOL')
            check(-1 <= tool < changer.tool_count, "INDX_SET_TOOL tool")
            if (tool >= 0) != printer.nozzle_in_head:
                raise gcmd.error("There is %s nozzle in the INDX head"
                                 % ("a" if printer.nozzle_in_head else "no",))
            printer.set_tool(tool if tool >= 0 else None)
        elif name == "INDX_PARK_NOZZLE":
            check(list(gcmd.params) == ['DOCK'], "INDX_PARK_NOZZLE"
                  " parameters")
            dock = gcmd.get_int('DOCK')
            check(0 <= dock < changer.tool_count, "INDX_PARK_NOZZLE dock")
            if not printer.nozzle_in_head:
                raise gcmd.error("There is no nozzle in the INDX head")
            if changer.docks[dock] is None:
                raise gcmd.error("Dock %d has not been calibrated" % (dock,))
            printer.set_tool(None)
        elif name == "INDX_DOCK_CALIBRATE":
            check(list(gcmd.params) == ['DOCK'], "INDX_DOCK_CALIBRATE"
                  " parameters")
            dock = gcmd.get_int('DOCK')
            check(0 <= dock < changer.tool_count, "the dock exists")
            check(changer.calibrating is None, "one calibration at a time")
            printer.set_tool(None)
            changer.calibrating = changer.head_in_dock = dock
        elif name in ("INDX_DOCK_ACCEPT", "INDX_DOCK_ABORT"):
            check(not gcmd.params, "%s parameters" % (name,))
            check(changer.calibrating is not None, "a dock is calibrated")
            if name == "INDX_DOCK_ACCEPT":
                changer.docks[changer.calibrating] = (
                    changer.nominal_docks[changer.calibrating])
                printer.objects['configfile'].status[
                    'save_config_pending'] = True
                changer.head_in_dock = None
            changer.calibrating = None
        elif name == "INDX_DOCK_ASIDE":
            check(changer.calibrating is None, "no dock is calibrated")
            changer.head_in_dock = None
        elif name == "SET_FILAMENT":
            printer.objects['filaments'].cmd_SET_FILAMENT(gcmd)
        elif name == "SAVE_CONFIG":
            printer.objects['configfile'].status[
                'save_config_pending'] = False
            printer.restarts += 1
        else:
            check(False, "the screen sends no command like %r"
                  % (gcmd.line,))

class FakeDisplay:
    # The part of PrinterLCD and of the ILI9488 chip the menu draws with
    def __init__(self, cols=20, rows=6):
        self.cols, self.rows = cols, rows
        self.chars = [bytearray(cols) for _ in range(rows)]
        self.lcd_chip = self
        self.menu = None
    def get_dimensions(self):
        return (self.cols, self.rows)
    def draw_text(self, row, col, mixed_text, eventtime):
        data = bytearray(mixed_text.encode())
        for i, c in enumerate(data):
            if row < self.rows and col + i < self.cols:
                self.chars[row][col + i] = c
        return col + len(mixed_text)
    def _note_activity(self, eventtime):
        pass
    redraws = 0
    def request_redraw(self):
        self.redraws += 1

class FakeLcd:
    def _note_activity(self, eventtime):
        # (a screen that is not dark: Backlight has one that is)
        self.activity = eventtime
    # What the graphical UI uses of the ILI9488 chip
    def __init__(self, printer, display):
        self.printer = printer
        self.width, self.height = ui.SCREEN_W, ui.SCREEN_H
        self._dma_oid = 0
        self._display = display
        self._probing = False
        self.cols, self.rows = display.cols, display.rows
        self.chars = display.chars

MAIN_CONFIG = """
[display]
lcd_type: ili9488
%s
"""

class FakePrinter:
    config_error = configfile.error
    command_error = gcode_module.CommandError
    def __init__(self, tools=8, filaments=True, changer=True, loaded=(),
                 nozzles=None):
        self.reactor = FakeReactor()
        self.objects = {}
        self.restarts = 0
        self.shutdown_msg = None
        self.nozzle_in_head = False
        objects = self.objects
        objects['gcode'] = self.gcode = FakeGCode(self)
        objects['configfile'] = FakeConfigfile(self)
        objects['gcode_macro'] = gcode_macro.PrinterGCodeMacro(self)
        objects['buttons'] = FakeButtons()
        objects['heaters'] = FakeHeaters(self)
        objects['extruder'] = StatusObject(temperature=24.6, target=0.)
        objects['heater_bed'] = StatusObject(temperature=23.8, target=0.)
        objects['heater_generic chamber'] = StatusObject(temperature=26.2,
                                                         target=None)
        objects['fan'] = StatusObject(speed=0.)
        objects['toolhead'] = StatusObject(position=[125., 110., 20., 0.],
                                           homed_axes="xyz")
        objects['print_stats'] = StatusObject(state="standby", filename="",
                                              print_duration=0.)
        objects['display_status'] = StatusObject(progress=0., message=None)
        objects['idle_timeout'] = StatusObject(state="Ready")
        objects['webhooks'] = StatusObject(state="ready")
        self.changer = None
        if changer:
            # (the real thing, for what it reports - without its setup)
            self.changer = c = object.__new__(
                indx_toolchanger.IndxToolchanger)
            c.tool_count = tools
            c.tool = None
            # (where the head is, is nothing that the screen shows)
            c.toolhead = None
            c.verified = True
            c.unknown_nozzle = c.busy = False
            c.finish_lock = 0.
            c.head_open = True
            c.notice = c.calibrating = None
            c.counts = {'changes': 0, 'failed_changes': 0,
                        'park_retries': 0, 'pickup_retries': 0,
                        'lost_nozzles': 0}
            c.last_change = {'id': 0, 'from_tool': -1, 'to_tool': -1,
                             'completed': False, 'duration': 0.,
                             'park_time': 0., 'pickup_time': 0.}
            c.targets = [0.] * tools
            c.nominal_docks = [(x, indx_toolchanger.DEFAULT_DOCK_Y) for x
                               in indx_toolchanger.DEFAULT_DOCK_X[:tools]]
            c.docks = list(c.nominal_docks)
            c.offsets = [(0., 0., 0.)] * tools
            c.extruded = [0.] * tools
            c.extruded_id = "0000abcd"
            # (for print_active: a print of a file or of a host)
            c.printer, c.reactor = self, self.reactor
            c._init_stream()
            objects['indx_toolchanger'] = c
        # What printer.indx_nozzles reports: (diameter, high flow, stale)
        # for each tool
        if nozzles is not None:
            objects['indx_nozzles'] = StatusObject(
                nozzles=[{'diameter': d, 'high_flow': hf, 'hardened': False}
                         for d, hf, stale in nozzles],
                told=[True] * len(nozzles),
                stale_offsets=[stale for d, hf, stale in nozzles], kept=True)
        self.filaments = None
        if filaments:
            self.filaments = f = object.__new__(filaments_module.Filaments)
            f.printer = self
            f.gcode = self.gcode
            f.tools = max(tools, 1)
            f.overrides, f.old_names = {}, {}
            f.out, f._gone = [False] * f.tools, [False] * f.tools
            f._out_unsaved = set()
            f._adopted = {}
            f.loaded = [filaments_module.NONE] * f.tools
            f.swapped = [False] * f.tools
            f.prev_material = [filaments_module.NONE] * f.tools
            f.mvs = [None] * f.tools
            f.spool = [None] * f.tools
            f.changes = [0] * f.tools
            for i, name in enumerate(loaded):
                f.loaded[i] = name or filaments_module.NONE
            objects['filaments'] = f
        # The menu, as klippy sets it up
        fd, self.config_file = tempfile.mkstemp(suffix=".cfg")
        os.write(fd, (MAIN_CONFIG % ("[indx_toolchanger]" if changer else "",)
                      ).encode())
        os.close(fd)
        try:
            config = objects['configfile'].read_config(self.config_file)
            self.display = FakeDisplay()
            self.menu = menu_module.MenuManager(
                config.getsection('display'), self.display)
        finally:
            os.unlink(self.config_file)
        self.display.menu = self.menu
        # The graphical UI
        self.lcd = FakeLcd(self, self.display)
        self.ui = ui.GraphicUI(self.lcd, FakeUiConfig())
        self.panel = Panel()
        painter = self.ui.painter
        (painter.fill_cmd, painter.aa_cmd,
         painter.aa_data_cmd) = self.panel.commands()
        self.ui.enabled = True
    # klippy's printer object
    def get_printer(self):
        return self
    def get_reactor(self):
        return self.reactor
    def get_start_args(self):
        return {}
    def lookup_object(self, name, default=configfile.sentinel):
        if name in self.objects:
            return self.objects[name]
        check(default is not configfile.sentinel,
              "printer object %s exists" % (name,))
        return default
    def lookup_objects(self, module=None):
        return list(self.objects.items())
    def load_object(self, config, name, default=None):
        return self.objects[name]
    def add_object(self, name, obj):
        self.objects[name] = obj
    def register_event_handler(self, event, callback):
        pass
    def send_event(self, event, *params):
        return []
    def is_shutdown(self):
        return self.shutdown_msg is not None
    def get_state_message(self):
        return (self.shutdown_msg + "\nOnce the underlying issue is"
                " corrected, use the\n\"FIRMWARE_RESTART\" command",
                "shutdown")
    # The machine
    def set_tool(self, tool):
        c = self.changer
        c.tool = tool
        c.verified = True
        c.unknown_nozzle = False
        c.notice = None
        self.nozzle_in_head = tool is not None
        extruder = self.objects['extruder']
        extruder.status['target'] = 0. if tool is None else c.targets[tool]
    # The screen
    def flush(self, advance=0.5):
        self.reactor.now += advance
        now = self.reactor.now
        if self.menu.is_running():
            for row in self.display.chars:
                row[:] = bytes(self.display.cols)
            self.menu.screen_update_event(now)
        self.ui.flush(None, self.menu.is_running(), now)
        check(not self.ui.pending, "an idle screen is drawn at once")
        check(self.panel.aa is None, "texts are sent whole")
    def texts(self):
        # What the screen says: {widget: text}
        return {key: sig[4] for key, sig in self.ui.shown.items()
                if len(sig) == 10}
    def widget(self, key):
        sig = self.ui.shown[key]
        if len(sig) == 10:
            x, y, w, h, text, font, fg, bg, align, pad = sig
            return {'box': (x, y, w, h), 'text': text, 'fg': fg, 'bg': bg}
        x, y, w, h, col = sig
        return {'box': (x, y, w, h), 'bg': col}
    def run_menu_gcode(self):
        # (klippy does this from a reactor callback)
        logging.disable(logging.CRITICAL)
        try:
            self.menu.dispatch_gcode(self.reactor.now)
        finally:
            logging.disable(logging.NOTSET)
    def menu_rows(self):
        # The lines of the list that is open, as klippy would draw them.
        # (Which lines there are is decided when a list is opened.)
        container = self.menu.stack_peek()
        self.menu.update_context(self.reactor.now)
        return [str(container[i].render_name()).strip()
                for i in range(len(container))]
    def menu_reopen(self):
        # Leave the list that is open and come back to it
        self.menu.back()
        self.menu.press()
    def menu_open(self, *path):
        # Open the menu, and its lists one after the other
        self.menu.begin(self.reactor.now)
        for name in path:
            self.menu_click(name)
    def menu_select(self, name):
        rows = self.menu_rows()
        check(name in rows, "the menu has the entry %r (it has %r)"
              % (name, rows))
        self.menu.stack_peek().select_at(rows.index(name))
        return self.menu.stack_peek().selected_item()
    def menu_click(self, name):
        del self.gcode.scripts[:]
        self.menu_select(name)
        self.menu.press()
        self.run_menu_gcode()
        return list(self.gcode.scripts)
    def menu_edit(self, name, steps):
        # Click an input, turn the knob and click again
        del self.gcode.scripts[:]
        item = self.menu_select(name)
        self.menu.press()
        check(item.is_editing(), "the entry %r is edited" % (name,))
        for i in range(abs(steps)):
            # (klippy's "down" is the way up for a number)
            if steps > 0:
                self.menu.down()
            else:
                self.menu.up()
        self.menu.press()
        check(not item.is_editing(), "the edit of %r is finished" % (name,))
        self.run_menu_gcode()
        return list(self.gcode.scripts)

class FakeUiConfig:
    def get(self, name, default=None):
        return default

# The light of the screen (backlight_timeout) on the printer of a test: the
# chip's own timer and wake, and its hook in klippy's menu that every key of
# the knob comes through.  (The hook is in the class of the menu: it is taken
# out again.)
class Backlight:
    def __init__(self, printer, timeout=120.):
        self.printer = printer
        self.light = []
        self.lcd = lcd = object.__new__(ili9488_display.ILI9488)
        lcd.__dict__.update(printer.lcd.__dict__)
        lcd.reactor, lcd.ui, lcd.shown = printer.reactor, printer.ui, []
        lcd.bl_timeout, lcd.idle_brightness = timeout, 0
        lcd.backlight, lcd.brightness = True, 255
        lcd._bl_dimmed, lcd._idle_timeout = False, None
        lcd._last_activity = printer.reactor.now
        lcd._apply_backlight = lambda on, br: self.light.append((on, br))
    def __enter__(self):
        printer = self.printer
        self.before = (menu_module.MenuManager.key_event,
                       printer.display.lcd_chip, printer.ui.lcd)
        self.lcd._hook_menu_keys()
        printer.display.lcd_chip = printer.ui.lcd = self.lcd
        return self
    def __exit__(self, *args):
        printer = self.printer
        (menu_module.MenuManager.key_event, printer.display.lcd_chip,
         printer.ui.lcd) = self.before
        del menu_module.MenuManager._ili9488_wake_hooked
    # Longer than backlight_timeout without a key, as the chip's timer
    # sees it
    def goes_dark(self):
        self.printer.reactor.now += self.lcd.bl_timeout + 10.
        self.lcd._bl_check(self.printer.reactor.now)
        check(self.lcd._bl_dimmed and self.light[-1] == (False, 0),
              "the screen is dark after backlight_timeout (%r)"
              % (self.light,))
    def is_on(self):
        return not self.lcd._bl_dimmed and self.light[-1] == (True, 255)


######################################################################
# The status screen
######################################################################

TILE0 = 'tile0.'

# Every pixel has to be drawn - and, but for the dot in the header,
# only once
def check_tiling(printer, what):
    panel = printer.panel
    printer.ui.invalidate()
    panel.clear_writes()
    printer.flush()
    counts = panel.count_writes()
    check(0 not in counts, "%s: the whole screen is drawn" % (what,))
    if printer.ui.layout == 'status':
        twice = counts.pop(2, 0)
        check(twice == 100, "%s: the header dot is drawn over" % (what,))
    check(list(counts) == [1], "%s: nothing is drawn twice (%r)"
          % (what, counts))

# A screen that is updated bit by bit has to look like one that is
# drawn from nothing
def check_repaint(printer, what):
    printer.flush()
    before = [list(row) for row in printer.panel.pixels]
    check(all([px is not None for row in before for px in row]),
          "%s: no pixel is left out" % (what,))
    printer.ui.invalidate()
    printer.flush(advance=0.)
    check(before == printer.panel.pixels,
          "%s: the updated screen is the same as a new one" % (what,))

def save(printer, options, name):
    if options.preview:
        printer.flush(advance=0.)
        printer.panel.write_png(os.path.join(options.preview,
                                             name + ".png"))

def test_plain_screen(options):
    # A printer without a tool changer keeps the screen it had
    printer = FakePrinter(changer=False, filaments=False)
    check(ui.status_gaps(ui.STATUS_ROWS) == [
        (0, 44, 480, 8), (0, 52, 10, 120), (158, 52, 8, 120),
        (314, 52, 8, 120), (470, 52, 10, 120), (0, 172, 480, 8),
        (0, 180, 10, 80), (470, 180, 10, 80), (0, 260, 480, 8),
        (0, 268, 10, 44), (470, 268, 10, 44), (0, 312, 480, 8)],
          "the gaps of the screen without tools")
    check_tiling(printer, "plain screen")
    texts = printer.texts()
    check(texts[TILE0 + 'name'] == "NOZZLE" and texts[TILE0 + 'temp']
          == "25\xb0" and texts[TILE0 + 'target'] == "Off",
          "the nozzle tile of a printer without tools")
    check(printer.widget(TILE0 + 'name')['box'] == (10, 56, 148, 26)
          and printer.widget(TILE0 + 'temp')['box'] == (10, 82, 148, 50)
          and printer.widget(TILE0 + 'target')['box'] == (10, 132, 148, 40),
          "the tiles of a printer without tools are where they were")
    check(printer.widget('pos.xyz')['box'] == (10, 180, 460, 40)
          and printer.widget('pos.msg')['box'] == (10, 220, 460, 40)
          and texts['pos.msg'] == "Homed", "the position panel")
    check(not [k for k in texts if k.startswith('tool')],
          "no tools are shown without a tool changer")
    save(printer, options, "plain_idle")
    # A print
    stats = printer.objects['print_stats'].status
    stats.update(state="printing", filename="parts/benchy.gcode",
                 print_duration=600.)
    printer.objects['display_status'].status['progress'] = 0.
    check_repaint(printer, "plain print start")
    check('job.bar' not in printer.ui.shown, "no bar without progress")
    printer.objects['display_status'].status['progress'] = 0.25
    check_repaint(printer, "plain print")
    check_tiling(printer, "plain print")
    texts = printer.texts()
    check(texts['job.name'] == "benchy" and texts['hdr.state'] == "Printing"
          and texts['job.info'].startswith("25%"), "the job panel")
    check(printer.widget('job.name')['box'] == (10, 180, 460, 38)
          and printer.widget('job.bar')['box'] == (22, 221, 109, 10)
          and printer.widget('job.info')['box'] == (10, 234, 460, 26),
          "the job panel is where it was")
    save(printer, options, "plain_print")
    printer.objects['display_status'].status['progress'] = 1.
    check_repaint(printer, "plain print end")
    check('job.track' not in printer.ui.shown, "a full bar has no track")
    # An error of a command is shown, for a while
    stats['state'] = "standby"
    printer.gcode.respond_raw("!! Must home axis first: 1.0 2.0 3.0")
    printer.gcode.respond_raw("// not an error")
    check_repaint(printer, "plain error")
    msg = printer.widget('pos.msg')
    check(msg['text'] == "Must home axis first: 1.0 2.0 3.0"
          and msg['fg'] == ui.RED, "an error is shown on the status screen")
    printer.flush(advance=ui.ERROR_SHOW_TIME - 1.)
    check(printer.texts()['pos.msg'].startswith("Must home"),
          "the error stays for a while")
    printer.flush(advance=1.)
    check_repaint(printer, "plain error gone")
    check(printer.texts()['pos.msg'] == "Homed", "the error goes away")
    # A shutdown says why
    printer.shutdown_msg = "INDX head communication lost"
    check_repaint(printer, "plain shutdown")
    msg = printer.widget('pos.msg')
    check(msg['text'] == "INDX head communication lost"
          and msg['fg'] == ui.RED
          and printer.texts()['hdr.state'] == "Shutdown",
          "the reason of a shutdown is shown")

def strip_cell(printer, tool):
    name = printer.widget('tool%d.name' % (tool,))
    sub = printer.widget('tool%d.sub' % (tool,))
    check(name['bg'] == sub['bg'], "a tool has one color")
    return name['text'], sub['text'], name['bg'] == ui.ORANGE

def test_tool_screen(options):
    printer = FakePrinter(loaded=["PLA", "PETG", None, "ASA", "PLA", "FLEX"])
    changer = printer.changer
    check_tiling(printer, "tool screen")
    texts = printer.texts()
    # An empty head
    check(texts[TILE0 + 'name'] == "NOZZLE" and texts[TILE0 + 'temp'] == "--"
          and texts[TILE0 + 'target'] == "No nozzle",
          "the nozzle tile of an empty head")
    check(texts['tile1.name'] == "BED" and texts['tile1.temp'] == "24\xb0"
          and texts['tile2.name'] == "CHAMBER", "the other tiles")
    check([strip_cell(printer, i) for i in range(8)] == [
        ("T0", "PLA", False), ("T1", "PETG", False), ("T2", "", False),
        ("T3", "ASA", False), ("T4", "PLA", False), ("T5", "FLEX", False),
        ("T6", "", False), ("T7", "", False)], "the tools of an empty head")
    check(printer.widget('tool0.name')['box'] == (10, 154, 54, 20)
          and printer.widget('tool7.sub')['box'] == (416, 174, 54, 20),
          "the tools take the width of the screen")
    check(texts['hdr.state'] == "Ready" and texts['pos.msg'] == "Homed",
          "an idle printer")
    save(printer, options, "tools_empty_head")
    # No text is cut
    for key, text in texts.items():
        w = printer.widget(key)['box'][2]
        font = printer.ui.shown[key][5]
        check(ui.get_font(font).width(text) <= w - 2 * printer.ui.shown[
            key][9], "the text %r fits its box" % (text,))
        check(ui.get_font(font).height <= printer.widget(key)['box'][3],
              "the text %r is not cut at the top" % (text,))
    # A tool in the head, heating
    changer.targets[3] = 260.
    changer.targets[6] = 215.
    printer.set_tool(3)
    printer.objects['extruder'].status['temperature'] = 180.4
    check_repaint(printer, "tool in the head")
    check_tiling(printer, "tool in the head")
    texts = printer.texts()
    check(texts[TILE0 + 'name'] == "T3  ASA" and texts[TILE0 + 'temp']
          == "180\xb0" and texts[TILE0 + 'target'] == "Target 260\xb0",
          "the nozzle tile of a tool")
    check(strip_cell(printer, 3) == ("T3", "ASA", True)
          and strip_cell(printer, 0) == ("T0", "PLA", False)
          and strip_cell(printer, 6) == ("T6", "215\xb0", False),
          "the tool in the head is marked, a target is shown")
    save(printer, options, "tools_t3_heating")
    # A tool without a known filament
    printer.set_tool(2)
    check_repaint(printer, "tool without filament")
    check(printer.texts()[TILE0 + 'name'] == "T2"
          and strip_cell(printer, 2) == ("T2", "", True)
          and strip_cell(printer, 3) == ("T3", "ASA", False),
          "a tool without a filament")
    # A change of tools
    changer.busy = True
    check_repaint(printer, "tool change")
    check(printer.texts()['hdr.state'] == "Changing tool",
          "a tool change is shown")
    changer.busy = False
    # A dock that is not calibrated
    changer.docks[5] = None
    check_repaint(printer, "no dock")
    check(strip_cell(printer, 5) == ("T5", "unset", False)
          and printer.widget('tool5.name')['fg'] == ui.GREY,
          "a tool without a dock")
    font = ui.get_font('small')
    check(font.width("unset") <= 54 and font.width("PETG") <= 54
          and font.width("260\xb0") <= 54, "the tool texts fit")
    changer.docks[5] = changer.nominal_docks[5]
    # A print
    printer.set_tool(1)
    printer.objects['extruder'].status.update(temperature=230.2, target=230.)
    printer.objects['heater_bed'].status.update(temperature=84.9, target=85.)
    printer.objects['fan'].status['speed'] = 0.6
    printer.objects['print_stats'].status.update(
        state="printing", filename="eight colors.gcode", print_duration=5400.)
    printer.objects['display_status'].status['progress'] = 0.4
    printer.objects['idle_timeout'].status['state'] = "Printing"
    check_repaint(printer, "tool print")
    check_tiling(printer, "tool print")
    texts = printer.texts()
    check(texts['hdr.state'] == "Printing" and texts['job.name']
          == "eight colors" and texts['job.info'].startswith("40%")
          and texts['hdr.right'] == "Fan 60%", "a print with tools")
    name = printer.widget('job.name')['box']
    info = printer.widget('job.info')['box']
    check(name[3] >= ui.get_font('normal').height
          and info[3] >= ui.get_font('small').height
          and info[1] + info[3] == 262, "the job panel has room for its"
          " texts")
    changer.busy = True
    check_repaint(printer, "tool change in a print")
    check(printer.texts()['hdr.state'] == "Printing",
          "a print stays a print while it changes tools")
    changer.busy = False
    save(printer, options, "tools_print")
    # The nozzle is lost: klippy pauses
    printer.set_tool(None)
    changer.notice = "The head lost the nozzle of T1"
    printer.objects['print_stats'].status['state'] = "paused"
    printer.objects['idle_timeout'].status['state'] = "Ready"
    check_repaint(printer, "lost nozzle")
    info = printer.widget('job.info')
    check(info['text'] == "The head lost the nozzle of T1"
          and info['fg'] == ui.RED and printer.texts()['hdr.state']
          == "Paused" and printer.texts()[TILE0 + 'target'] == "No nozzle",
          "a lost nozzle is shown")
    save(printer, options, "tools_lost_nozzle")
    # ... also when the print is over
    printer.objects['print_stats'].status['state'] = "cancelled"
    check_repaint(printer, "lost nozzle after the print")
    check(printer.texts()['pos.msg'] == "The head lost the nozzle of T1",
          "the lost nozzle stays on the screen")
    printer.set_tool(1)
    check_repaint(printer, "nozzle back")
    check(printer.texts()['pos.msg'] == "Homed", "until the tool is back")
    # A nozzle that is not known
    printer.objects['print_stats'].status['state'] = "standby"
    changer.tool = None
    changer.unknown_nozzle = True
    check_repaint(printer, "unknown nozzle")
    texts = printer.texts()
    check(texts[TILE0 + 'name'] == "NOZZLE ?" and "Unknown nozzle"
          in texts['pos.msg'] and printer.widget('pos.msg')['fg'] == ui.AMBER
          and not [i for i in range(8) if strip_cell(printer, i)[2]],
          "a nozzle that is not known")
    save(printer, options, "tools_unknown_nozzle")
    # A head that was not checked yet
    changer.unknown_nozzle = changer.verified = False
    check_repaint(printer, "unchecked head")
    check(printer.texts()[TILE0 + 'name'] == "NOZZLE"
          and printer.texts()[TILE0 + 'temp'] == "230\xb0",
          "a head that was not checked")
    # A shutdown by the temperature check
    printer.shutdown_msg = ("INDX hotend thermal runaway: the nozzle should"
                            " be at 291C, the head reads 215C")
    check_repaint(printer, "runaway")
    msg = printer.widget('pos.msg')
    check(msg['text'].startswith("INDX hotend thermal runaway")
          and msg['fg'] == ui.RED, "the reason of the shutdown")
    save(printer, options, "tools_runaway")

# A print that a host streams line by line is a print in the header too.
# print_stats knows nothing of it, and still says what the last file left
# there; the tool changer knows of it (HOST_PRINT, or a run of its moves)
def test_host_print(options):
    for left, idle in (("standby", "Ready"), ("complete", "Finished"),
                       ("cancelled", "Canceled"), ("error", "Error")):
        printer = FakePrinter(loaded=["PLA", "PETG"])
        changer = printer.changer
        printer.set_tool(1)
        printer.objects['print_stats'].status['state'] = left
        def host(state):
            changer.cmd_HOST_PRINT(GCodeCommand(
                printer.gcode, "HOST_PRINT STATE=%s" % (state,)))
        def header():
            printer.flush()
            return (printer.texts()['hdr.state'],
                    printer.widget('hdr.dot')['bg'])
        check(header()[0] == idle, "no print, after %s: %s"
              % (left, header()))
        for state, want in (("start", ("Printing", ui.ORANGE)),
                            ("pause", ("Paused", ui.AMBER)),
                            ("resume", ("Printing", ui.ORANGE))):
            host(state)
            got = header()
            status = changer.get_status(printer.reactor.now)
            check(got == want, "HOST_PRINT STATE=%s after a file that left"
                  " '%s': the tool changer reports a print of a %s that is"
                  " %s, and the header of the screen reads '%s'"
                  % (state, left, status['job_source'], status['job_state'],
                     got[0]))
            check_repaint(printer, "a host's print")
            check_tiling(printer, "a host's print")
        # ... also while it changes tools, as a file's
        changer.busy = True
        check(header()[0] == "Printing", "a host's print that changes tools:"
              " %s" % (header(),))
        changer.busy = False
        if left == "standby":
            save(printer, options, "tools_host_print")
        # A shutdown is what the header says, whoever printed
        printer.shutdown_msg = "Lost communication with MCU 'mcu'"
        check(header()[0] == "Shutdown", "a shutdown in a host's print: %s"
              % (header(),))
        printer.shutdown_msg = None
        host("end")
        check(header()[0] == idle, "after the host's print: %s" % (header(),))

def test_nozzles(options):
    # With [indx_nozzles] a tool has its nozzle beside its name
    nozzles = [(0.4, True, False)] * 8
    nozzles[3] = (0.25, False, True)
    nozzles[4] = (0.4, False, True)
    nozzles[6] = (0.6, True, False)
    printer = FakePrinter(loaded=["PLA", "PETG", None, "PLA", "PLA", "FLEX"],
                          nozzles=nozzles)
    check_tiling(printer, "nozzles")
    texts = printer.texts()
    check([texts['tool%d.noz' % (i,)] for i in range(8)]
          == ["0.4 HF", "0.4 HF", "0.4 HF", "0.25", "0.4", "0.4 HF",
              "0.6 HF", "0.4 HF"],
          "the nozzles of the tools: %s"
          % ([texts['tool%d.noz' % (i,)] for i in range(8)],))
    check([strip_cell(printer, i)[:2] for i in (0, 3)]
          == [("T0", "PLA"), ("T3", "PLA")], "names and filaments stay")
    # Three lines a tool: its name, its nozzle, its filament
    boxes = [printer.widget('tool0.' + key)['box']
             for key in ('name', 'noz', 'sub')]
    check(boxes == [(10, 147, 54, 20), (10, 167, 54, 20), (10, 187, 54, 20)],
          "the three lines of a tool: %s" % (boxes,))
    check(ui.fmt_nozzle({'diameter': 0.25, 'high_flow': True}, 54) == ".25H"
          and ui.fmt_nozzle({'diameter': 0.25, 'high_flow': True})
          == "0.25 HF" and ui.fmt_nozzle({'diameter': 1., 'high_flow': False},
                                        54) == "1",
          "a nozzle whose name is too wide for a cell is shortened")
    # A tool whose offsets are those of another nozzle is in amber
    check(printer.widget('tool3.noz')['fg'] == ui.AMBER
          and printer.widget('tool4.noz')['fg'] == ui.AMBER
          and printer.widget('tool0.noz')['fg'] == ui.DIM,
          "a tool that is not measured stands out")
    for key, text in texts.items():
        box = printer.widget(key)['box']
        font = ui.get_font(printer.ui.shown[key][5])
        check(font.width(text) <= box[2] - 2 * printer.ui.shown[key][9]
              and font.height <= box[3],
              "the text %r fits its box %s" % (text, box))
    check(ui.status_gaps(ui.NOZZLE_STATUS_ROWS)[0] == (0, 44, 480, 4)
          and ui.NOZZLE_STATUS_ROWS[-1][1] + ui.NOZZLE_STATUS_ROWS[-1][2]
          <= ui.SCREEN_H, "the rows of the screen with nozzles")
    save(printer, options, "nozzles_empty_head")
    # The tool in the head: its nozzle in full on the tile
    printer.set_tool(3)
    check_repaint(printer, "nozzle of the tool in the head")
    check_tiling(printer, "nozzle of the tool in the head")
    texts = printer.texts()
    check(texts[TILE0 + 'name'] == "T3  PLA  0.25", "the tile of a tool with"
          " a nozzle of 0.25: %r" % (texts[TILE0 + 'name'],))
    check(printer.widget('tool3.noz')['fg'] == ui.TEXT
          and printer.widget('tool3.noz')['bg'] == ui.ORANGE
          and printer.widget('tool3.name')['bg'] == ui.ORANGE,
          "the tool in the head is marked as a whole")
    save(printer, options, "nozzles_t3")
    printer.set_tool(0)
    check_repaint(printer, "high flow nozzle in the head")
    check(printer.texts()[TILE0 + 'name'] == "T0  PLA  0.4 HF",
          "the tile of a tool with a high flow nozzle: %r"
          % (printer.texts()[TILE0 + 'name'],))
    # A print: the job panel has the room it had, and no text is cut
    stats = printer.objects['print_stats'].status
    stats.update(state="printing", filename="parts/checker8_clean.gcode",
                 print_duration=600.)
    printer.objects['display_status'].status['progress'] = 0.42
    printer.changer.targets[0] = 215.
    printer.objects['extruder'].status.update(temperature=214.6, target=215.)
    check_repaint(printer, "print with nozzles")
    check_tiling(printer, "print with nozzles")
    texts = printer.texts()
    check(texts['job.name'] == "checker8_clean"
          and texts['job.info'].startswith("42%")
          and texts['hdr.state'] == "Printing", "the job panel: %s"
          % ({k: v for k, v in texts.items() if k.startswith('job')},))
    for key, text in texts.items():
        box = printer.widget(key)['box']
        font = ui.get_font(printer.ui.shown[key][5])
        check(font.width(text) <= box[2] - 2 * printer.ui.shown[key][9]
              and font.height <= box[3],
              "the text %r fits its box %s while printing" % (text, box))
    save(printer, options, "nozzles_print")
    stats.update(state="standby", filename="", print_duration=0.)
    printer.objects['display_status'].status['progress'] = 0.
    check_repaint(printer, "after the print")
    # A dock that is not calibrated: its nozzle is as grey as its name
    printer.changer.docks[5] = None
    check_repaint(printer, "nozzle of a tool without a dock")
    check(printer.widget('tool5.noz')['fg'] == ui.GREY,
          "the nozzle of a tool without a dock")
    # Fewer tools: wider cells
    printer = FakePrinter(tools=4, nozzles=nozzles[:4])
    check_tiling(printer, "nozzles of four tools")
    check(printer.texts()['tool3.noz'] == "0.25", "four tools")

def test_tool_counts(options):
    # Fewer tools, and fewer filaments than tools
    for tools in range(1, 9):
        printer = FakePrinter(tools=tools, loaded=["PLA"])
        printer.filaments.tools = 1
        del printer.filaments.loaded[1:]
        printer.set_tool(tools - 1)
        check_tiling(printer, "%d tools" % (tools,))
        check(strip_cell(printer, 0) == ("T0", "PLA", tools == 1)
              and strip_cell(printer, tools - 1)[2]
              and 'tool%d.name' % (tools,) not in printer.ui.shown,
              "the strip of %d tools" % (tools,))
    # No [filaments]
    printer = FakePrinter(filaments=False)
    printer.changer.targets[2] = 240.
    printer.set_tool(2)
    check_tiling(printer, "no filaments")
    check(printer.texts()[TILE0 + 'name'] == "T2"
          and strip_cell(printer, 2) == ("T2", "240\xb0", True)
          and strip_cell(printer, 1) == ("T1", "", False),
          "tools without [filaments]")


######################################################################
# The filament of the tool in the head
######################################################################

def test_active_tool():
    printer = FakePrinter(loaded=["PLA", "PETG"])
    filaments, changer = printer.filaments, printer.changer
    now = printer.reactor.now
    status = filaments.get_status(now)
    check(filaments.active_tool() == filaments_module.NO_TOOL
          and status['active_tool'] == -1 and status['name'] == "---"
          and status['material_unknown'], "no filament in an empty head")
    printer.set_tool(1)
    status = filaments.get_status(now)
    check(status['active_tool'] == 1 and status['name'] == "PETG"
          and status['nozzle'] == filaments.params("PETG")['nozzle'],
          "the filament of the tool in the head")
    # SET_FILAMENT without a tool is for the tool in the head
    printer.gcode.run_script("SET_FILAMENT TYPE=ASA")
    check(filaments.loaded == ["PLA", "ASA"] + ["---"] * 6,
          "SET_FILAMENT follows the head")
    printer.set_tool(None)
    try:
        printer.gcode.run_script("SET_FILAMENT TYPE=PLA")
    except printer.command_error as e:
        check("No tool is selected" in str(e), "SET_FILAMENT without a tool"
              " says what to do")
    else:
        check(False, "SET_FILAMENT needs a tool with an empty head")
    printer.gcode.run_script("SET_FILAMENT TYPE=PC TOOL=5")
    check(filaments.loaded[5] == "PC", "SET_FILAMENT TOOL= with an empty"
          " head")
    # A nozzle that is not known
    changer.unknown_nozzle = True
    check(filaments.active_tool() == filaments_module.NO_TOOL,
          "no filament for a nozzle that is not known")
    # Fewer filaments than tools
    changer.unknown_nozzle = False
    filaments.tools = 4
    printer.set_tool(6)
    check(filaments.active_tool() == filaments_module.NO_TOOL,
          "a tool [filaments] does not know")
    # Without a tool changer nothing changes
    printer = FakePrinter(changer=False, loaded=["PLA"])
    printer.filaments.tools = 1
    check(printer.filaments.active_tool() == 0, "one tool, no tool changer")


######################################################################
# The menu
######################################################################

TOOLS_MENU = "Tools"

def test_menu_structure():
    # The menu is there with a tool changer only
    printer = FakePrinter(changer=False, filaments=False)
    printer.menu.begin(printer.reactor.now)
    rows = printer.menu_rows()
    check(TOOLS_MENU not in rows and "Temperature" in rows,
          "no tools in the menu of a printer without them (%r)" % (rows,))
    check(printer.menu.lookup_menuitem("__main __indx", None) is None,
          "the tool menu is not loaded")
    printer.menu_click("Temperature")
    check("Ex0:  0 (  25)" in printer.menu_rows(),
          "the hotend of menu.cfg is as it was")
    # With eight tools
    printer = FakePrinter(loaded=["PLA", "PETG-CF"])
    printer.menu.begin(printer.reactor.now)
    check(TOOLS_MENU in printer.menu_rows(), "the tools are in the menu")
    printer.menu_click(TOOLS_MENU)
    rows = printer.menu_rows()
    check(rows == ["..", "Pick T0 PLA", "Pick T1 PETG-CF"]
          + ["Pick T%d" % (i,) for i in range(2, 8)]
          + ["Park tool", "Tool temps", "Tool filaments", "Nozzle in head",
             "Dock calibration"], "the tool menu (%r)" % (rows,))
    cols = printer.display.cols
    # Every entry of every list fits a line
    def walk(depth):
        names = printer.menu_rows()
        for name in names[1:]:
            check(len(name) <= cols - 2, "the entry %r fits a line"
                  % (name,))
            item = printer.menu_select(name)
            if isinstance(item, menu_module.MenuContainer):
                printer.menu.press()
                walk(depth + 1)
                printer.menu.back()
    walk(0)
    # Fewer tools
    printer = FakePrinter(tools=3)
    printer.menu_open(TOOLS_MENU)
    rows = printer.menu_rows()
    check([r for r in rows if r.startswith("Pick")]
          == ["Pick T0", "Pick T1", "Pick T2"], "three tools to pick")
    for name, count in (("Tool temps", 3 + 1), ("Tool filaments", 3),
                        ("Nozzle in head", 3 + 2),
                        ("Dock calibration", 3 + 2)):
        printer.menu_click(name)
        check(len(printer.menu_rows()) == count + 1,
              "%s of three tools" % (name,))
        printer.menu.back()
    # Without [filaments]
    printer = FakePrinter(filaments=False)
    printer.menu_open(TOOLS_MENU)
    rows = printer.menu_rows()
    check("Tool filaments" not in rows and "Pick T0" in rows,
          "the menu without [filaments]")

def test_menu_tools(options):
    printer = FakePrinter(loaded=["PLA", "PETG"])
    changer = printer.changer
    printer.menu_open(TOOLS_MENU)
    check(printer.menu_click("Park tool") == ["P0"] and changer.tool is None,
          "nothing to park")
    check(printer.menu_click("Pick T1 PETG") == ["INDX_PICK_TOOL TOOL=1"]
          and changer.tool == 1,
          "a tool is picked from the menu")
    rows = printer.menu_rows()
    check(rows[1:3] == ["Pick T0 PLA", "T1 PETG in head"]
          and rows[9] == "Park T1" and rows[10] == "Tool temps",
          "the menu follows the tool (%r)" % (rows,))
    printer.flush()
    check_tiling(printer, "tool menu")
    texts = printer.texts()
    check(texts['menu.title'] == "<  Tools"
          and texts['menu.row1'] == "Pick T0 PLA"
          and texts['menu.row2'] == "T1 PETG in head"
          and texts['menu.row3'] == "Pick T2",
          "the menu on the screen (%r)" % (texts,))
    check(printer.widget('menu.row2')['bg'] == ui.ORANGE,
          "the selected line is marked")
    save(printer, options, "menu_tools")
    check(printer.menu_click("Park T1") == ["P0"] and changer.tool is None
          and printer.menu_rows()[1:3] == ["Pick T0 PLA", "Pick T1 PETG"]
          and printer.menu_rows()[9] == "Park tool", "the tool is parked")
    # Temperatures
    printer.menu_click("Tool temps")
    rows = printer.menu_rows()
    check(rows == [".."] + ["T%d:  0" % (i,) for i in range(8)]
          + ["All tools off"], "the temperatures (%r)" % (rows,))
    check(printer.menu_edit("T2:  0", 215)
          == ["SET_INDX_TOOL_TEMPERATURE TOOL=2 TARGET=215"]
          and changer.targets[2] == 215.
          and printer.objects['extruder'].status['target'] == 0.,
          "the target of a tool in its dock")
    check("T2:215" in printer.menu_rows(), "the target is in the menu")
    printer.set_tool(2)
    printer.objects['extruder'].status['temperature'] = 150.
    check("T2:215 (150)" in printer.menu_rows(),
          "the temperature of the tool in the head")
    check(printer.menu_edit("T2:215 (150)", -5)
          == ["SET_INDX_TOOL_TEMPERATURE TOOL=2 TARGET=210"]
          and printer.objects['extruder'].status['target'] == 210.,
          "the target of the tool in the head")
    item = printer.menu_select("T2:210 (150)")
    printer.menu.press()
    for i in range(40):
        printer.menu.down(fast_rate=True)
    printer.flush()
    check(printer.texts()['menu.row3'] == "T2:290 (150)"
          and printer.widget('menu.row3')['bg'] == ui.BLUE,
          "a target stops at the limit of the heater, the edit is marked")
    printer.menu.press()
    printer.run_menu_gcode()
    check(changer.targets[2] == 290., "the limit is set")
    changer.targets[5] = 240.
    scripts = printer.menu_click("All tools off")
    check(len(scripts) == 1 and scripts[0].split()
          == [w for i in range(8)
              for w in ("SET_INDX_TOOL_TEMPERATURE", "TOOL=%d" % (i,),
                        "TARGET=0")]
          and changer.targets == [0.] * 8
          and printer.objects['extruder'].status['target'] == 0.,
          "all tools off")
    # The hotend of the stock menus is the tool in the head
    printer.menu.exit()
    for name in ("Temperature", "Filament"):
        changer.targets[2] = 0.
        printer.set_tool(2)
        printer.menu_open(name)
        check(printer.menu_edit("T2:  0 ( 150)", 200) == ["M104 S200"]
              and changer.targets[2] == 200., "the hotend of %s" % (name,))
        printer.set_tool(None)
        check("--:  0 ( 150)" in printer.menu_rows(),
              "the hotend of %s with an empty head" % (name,))
        try:
            printer.menu_edit("--:  0 ( 150)", 200)
        except printer.command_error:
            check(False, "klippy's menu takes the error of a command")
        check(printer.objects['extruder'].status['target'] == 0.
              and printer.ui.last_error[0]
              == "There is no nozzle in the INDX head",
              "an empty head is not heated from %s" % (name,))
        printer.menu.exit()
    # Filaments
    printer.menu_open(TOOLS_MENU, "Tool filaments")
    rows = printer.menu_rows()
    check(rows == ["..", "T0: PLA", "T1: PETG"]
          + ["T%d: ---" % (i,) for i in range(2, 8)],
          "the filaments (%r)" % (rows,))
    available = printer.filaments.get_status(0.)['available']
    choices = ["---"] + available
    steps = choices.index("ASA") - choices.index("---")
    check(printer.menu_edit("T4: ---", steps)
          == ["SET_FILAMENT TOOL=4 TYPE=ASA"]
          and printer.filaments.loaded[4] == "ASA"
          and "T4: ASA" in printer.menu_rows(), "a filament is set")
    steps = choices.index("---") - choices.index("PLA")
    check(printer.menu_edit("T0: PLA", steps)
          == ["SET_FILAMENT TOOL=0 TYPE=---"]
          and printer.filaments.loaded[0] == "---", "a filament is cleared")
    item = printer.menu_select("T1: PETG")
    printer.menu.press()
    seen = []
    for i in range(len(choices) + 3):
        printer.menu.down()
        seen.append(str(item.render_name()).strip())
    printer.menu.press()
    printer.run_menu_gcode()
    check(seen[-1] == "T1: " + choices[-1]
          and printer.filaments.loaded[1] == choices[-1]
          and set(seen) == set(["T1: " + c for c in choices[
              choices.index("PETG") + 1:]]), "the list of filaments ends")
    # A filament the list does not have stays what it is
    printer.filaments.loaded[3] = "PETG-CF"
    check("T3: PETG-CF" in printer.menu_rows(),
          "a filament that is not in the list is shown")
    check(printer.menu_edit("T3: PETG-CF", 0) == []
          and printer.filaments.loaded[3] == "PETG-CF",
          "... and kept, with nothing sent (%s)" % (printer.gcode.scripts,))
    check(printer.menu_edit("T3: PETG-CF", -1) == [
        "SET_FILAMENT TOOL=3 TYPE=%s" % (available[-1],)],
          "... and left for the last of the list")
    printer.menu.exit()

# A line that is opened and left as it is sends nothing.  (klippy's menu
# runs the g-code of an input when it is pressed again, turned or not, and
# there is no other way out of one.)  A SET_FILAMENT without a spool forgets
# the spool that the tool has
def test_menu_unchanged():
    printer = FakePrinter(loaded=["PLA"] * 8)
    changer, filaments = printer.changer, printer.filaments
    saved = {}
    class SaveVariables:
        def save(self, values):
            saved.update(values)
    printer.objects['save_variables'] = SaveVariables()
    # (as LOAD_FILAMENT SPOOL=<id> notes them)
    spools = [{'vendor': "Examplevendor", 'name': "PLA Ocean Blue",
               'color': "#1f5fa8", 'filament_id': "filament-a",
               'spool_id': "spool-%d" % (i,)} for i in range(8)]
    for i, spool in enumerate(spools):
        filaments._set(i, "PLA", spool=dict(spool))
    changes = list(filaments.changes)
    printer.menu_open(TOOLS_MENU, "Tool filaments")
    for i in range(8):
        sent = printer.menu_edit("T%d: PLA" % (i,), 0)
        check(sent == [] and filaments.spool[i] == spools[i]
              and saved['fil_spool%d' % (i,)] == spools[i]
              and filaments.changes[i] == changes[i],
              "'T%d: PLA' was opened and left as it was: the menu sent %s,"
              " and the spool of the tool is %s (saved: %s)"
              % (i, sent, filaments.spool[i], saved['fil_spool%d' % (i,)]))
    # Another material is a change, and that one forgets the spool
    choices = ["---"] + filaments.get_status(0.)['available']
    other = choices[choices.index("PLA") + 1]
    check(printer.menu_edit("T5: PLA", 1)
          == ["SET_FILAMENT TOOL=5 TYPE=%s" % (other,)]
          and filaments.loaded[5] == other and filaments.spool[5] is None
          and saved['fil_spool5'] is None, "another material in tool 5")
    printer.menu.exit()
    # The targets of the tools
    for i in range(8):
        changer.targets[i] = 200. + i
    printer.menu_open(TOOLS_MENU, "Tool temps")
    for i in range(8):
        row = "T%d:%d" % (i, 200 + i)
        sent = printer.menu_edit(row, 0)
        check(sent == [], "'%s' was opened and left as it was: the menu"
              " sent %s" % (row, sent))
        check(printer.menu_edit(row, 1) == [
            "SET_INDX_TOOL_TEMPERATURE TOOL=%d TARGET=%d" % (i, 201 + i)]
              and changer.targets[i] == 201. + i,
              "another target for tool %d" % (i,))
    printer.menu.exit()
    # ... and that of the nozzle in the head, in the lists of menu.cfg
    target = 210
    changer.targets[2] = float(target)
    printer.set_tool(2)
    for name in ("Temperature", "Filament"):
        printer.menu_open(name)
        row = "T2:%d (  25)" % (target,)
        sent = printer.menu_edit(row, 0)
        check(sent == [], "%s, '%s' was opened and left as it was: the menu"
              " sent %s" % (name, row, sent))
        target -= 5
        check(printer.menu_edit(row, -5) == ["M104 S%d" % (target,)]
              and changer.targets[2] == target,
              "another target from %s" % (name,))
        printer.menu.exit()

def test_menu_errors(options):
    # What does not work is said on the screen
    printer = FakePrinter()
    changer = printer.changer
    changer.docks[4] = None
    printer.menu_open(TOOLS_MENU)
    try:
        printer.menu_click("Pick T4")
    except printer.command_error:
        check(False, "klippy's menu takes the error of a command")
    check(changer.tool is None, "no tool without a dock")
    printer.flush(advance=0.2)
    title = printer.widget('menu.title')
    check(title['text'] == "Dock 4 has not been calibrated"
          and title['bg'] == ui.RED, "the error is shown in the menu")
    check_tiling(printer, "menu error")
    save(printer, options, "menu_error")
    printer.flush(advance=ui.MENU_ERROR_TIME)
    check(printer.texts()['menu.title'] == "<  Tools",
          "the title of the menu comes back")
    # ... and on the status screen after the menu
    printer.menu.exit()
    check_repaint(printer, "error after the menu")
    check(printer.texts()['pos.msg'] == "Dock 4 has not been calibrated",
          "the error is still there after the menu")
    printer.flush(advance=ui.ERROR_SHOW_TIME)
    check(printer.texts()['pos.msg'] == "Homed", "the error goes away")
    # Nothing moves from the menu while the printer prints
    printer.set_tool(0)
    printer.objects['idle_timeout'].status['state'] = "Printing"
    printer.menu_open(TOOLS_MENU)
    rows = printer.menu_rows()
    check(rows == ["..", "Tool temps", "Tool filaments"],
          "the tool menu of a printing printer (%r)" % (rows,))
    printer.menu.exit()

def test_menu_nozzle():
    # A nozzle that is not known is told from the menu
    printer = FakePrinter()
    changer = printer.changer
    changer.unknown_nozzle = True
    printer.nozzle_in_head = True
    printer.menu_open(TOOLS_MENU)
    printer.menu_click("Pick T2")
    check(changer.tool is None and changer.unknown_nozzle,
          "no tool change with a nozzle that is not known")
    printer.menu_click("Nozzle in head")
    rows = printer.menu_rows()
    check(rows == ["..", "Head is empty"]
          + ["It's T%d" % (i,) for i in range(8)] + ["Park in dock 0"],
          "the nozzle menu (%r)" % (rows,))
    printer.menu_click("Head is empty")
    check(changer.unknown_nozzle, "a nozzle can not be told away")
    check(printer.menu_click("It's T5") == ["INDX_SET_TOOL TOOL=5"]
          and changer.tool == 5 and not changer.unknown_nozzle,
          "the nozzle is told")
    printer.menu.back()
    check("T5 in head" in printer.menu_rows(), "the menu knows the tool")
    printer.nozzle_in_head = False
    printer.menu_click("Nozzle in head")
    check(printer.menu_click("Head is empty") == ["INDX_SET_TOOL TOOL=-1"]
          and changer.tool is None, "the head is told to be empty")
    # ... or parked into its dock, which the tool changer checks first
    changer.unknown_nozzle = printer.nozzle_in_head = True
    check(printer.menu_edit("Park in dock 0", 3)
          == ["INDX_PARK_NOZZLE DOCK=3"]
          and changer.tool is None and not changer.unknown_nozzle
          and not printer.nozzle_in_head, "the nozzle is parked")
    printer.menu.back()
    printer.set_tool(6)
    printer.menu_click("Nozzle in head")
    check("Park in dock 6" in printer.menu_rows(),
          "the dock of a tool that is known is offered")
    # (this line is a command with its dock: pressed again as it is, it
    # parks in the dock that it offers)
    check(printer.menu_edit("Park in dock 6", 0)
          == ["INDX_PARK_NOZZLE DOCK=6"] and changer.tool is None,
          "the nozzle is parked in the dock that is offered")
    printer.menu.exit()

def test_menu_docks(options):
    printer = FakePrinter(loaded=["PLA"])
    changer = printer.changer
    changer.docks = [None] * 8
    printer.set_tool(None)
    printer.flush()
    check(strip_cell(printer, 0) == ("T0", "unset", False),
          "a new printer has no docks")
    printer.menu_open(TOOLS_MENU, "Dock calibration")
    idle_rows = ([".."] + ["Calibrate dock %d" % (i,) for i in range(8)]
                 + ["Not calibrating", "Nothing to save"])
    check(printer.menu_rows() == idle_rows,
          "the docks of a new printer (%r)" % (printer.menu_rows(),))
    check(printer.menu_click("Not calibrating") == []
          and printer.menu_click("Nothing to save") == [],
          "lines that have nothing to do")
    check(printer.menu_click("Calibrate dock 2")
          == ["INDX_DOCK_CALIBRATE DOCK=2"] and changer.calibrating == 2,
          "a dock calibration is started")
    # The list that is open says how to go on
    rows = printer.menu_rows()
    check(rows[3] == "Accept dock 2" and rows[2] == "Calibrate dock 1"
          and rows[9] == "Cancel calibration",
          "the menu of a calibration (%r)" % (rows,))
    printer.flush()
    save(printer, options, "menu_docks")
    # ... and so does the status screen
    printer.menu.exit()
    check_repaint(printer, "dock calibration")
    msg = printer.widget('pos.msg')
    check(msg['text'] == "Push the head into dock 2, then pick Accept dock 2"
          and msg['fg'] == ui.AMBER
          and printer.texts()['hdr.state'] == "Dock calibration",
          "the status screen of a calibration")
    font = ui.get_font('small')
    check(font.width(msg['text']) <= msg['box'][2] - 24,
          "the instruction fits the screen")
    save(printer, options, "dock_calibration")
    # No tool change and no other dock meanwhile
    printer.menu_open(TOOLS_MENU)
    printer.menu_click("Pick T0 PLA")
    check(changer.tool is None, "no tool change in a calibration")
    printer.menu_click("Dock calibration")
    check(printer.menu_rows() == rows, "the menu of a calibration that is"
          " opened again")
    check(printer.menu_click("Cancel calibration") == ["INDX_DOCK_ABORT"]
          and changer.calibrating is None and changer.docks[2] is None
          and printer.menu_rows() == [
              "Head out of dock" if row == "Not calibrating" else row
              for row in idle_rows],
          "the calibration is given up")
    # The head is still in the dock, until somebody says that it is not
    # (after the error of the pick above, which is shown for its time)
    printer.menu.exit()
    printer.flush()
    printer.flush(advance=ui.ERROR_SHOW_TIME)
    check_repaint(printer, "a head in a dock")
    msg = printer.widget('pos.msg')
    check(msg['text'] == "Push head to the middle, then pick Head out of"
          " dock" and msg['fg'] == ui.AMBER
          and font.width(msg['text']) <= msg['box'][2] - 24,
          "the status screen of a head in a dock: %r" % (msg['text'],))
    save(printer, options, "head_in_dock")
    printer.menu_open(TOOLS_MENU, "Dock calibration")
    check(printer.menu_click("Head out of dock") == ["INDX_DOCK_ASIDE"]
          and changer.head_in_dock is None
          and printer.menu_rows() == idle_rows,
          "the head is out of the dock")
    # Pressed again before the screen shows what the line is now: it does
    # what it said, and nobody has told that the head is out of the dock
    printer.menu_click("Calibrate dock 2")
    printer.menu_select("Cancel calibration")
    for i in range(2):
        printer.menu.press()
        check(printer.menu.gcode_queue == ["INDX_DOCK_ABORT"],
              "press %d: %s" % (i + 1, printer.menu.gcode_queue))
        if not i:
            printer.run_menu_gcode()
    del printer.menu.gcode_queue[:]
    printer.flush()
    check(changer.head_in_dock == 2, "the head is noted in its dock")
    check(printer.menu_click("Head out of dock") == ["INDX_DOCK_ASIDE"]
          and changer.head_in_dock is None, "and is out of it")
    printer.menu_click("Calibrate dock 2")
    check(printer.menu_click("Accept dock 2") == ["INDX_DOCK_ACCEPT"]
          and changer.docks[2] is not None and changer.calibrating is None,
          "the dock is accepted")
    rows = printer.menu_rows()
    check(rows[3] == "Recalibrate dock 2" and rows[2] == "Calibrate dock 1"
          and rows[9:] == ["Not calibrating", "Save & restart"],
          "the menu after a calibration (%r)" % (rows,))
    # The longest labels fit a line of the menu: in characters (a row
    # of the text grid less the cursor) and on the screen
    normal = ui.get_font('normal')
    for text in ["Recalibrate dock 7", "Calibrate dock 7", "Accept dock 7",
                 "Cancel calibration", "Not calibrating",
                 "Head out of dock"]:
        check(len(text) < printer.menu.cols
              and normal.width(text) <= ui.SCREEN_W - 40 - 2 * 16,
              "%r fits a line of the menu" % (text,))
    # Not saved in a print or a pause of one (SAVE_CONFIG restarts
    # klippy): what the line runs is looked at when it is pressed
    stats = printer.objects['print_stats'].status
    for state in ("printing", "paused"):
        stats['state'] = state
        check(printer.menu_rows()[10] == "Save after print"
              and printer.menu_click("Save after print") == []
              and printer.restarts == 0,
              "a save in a print that is %s" % (state,))
    stats['state'] = "standby"
    check(printer.menu_click("Save & restart") == ["SAVE_CONFIG"]
          and printer.restarts == 1
          and printer.menu_rows()[10] == "Nothing to save",
          "the dock is saved")

def test_menu_commands():
    # Every command that the menu ran is one klippy has, and the menu
    # ran them all
    known = set()
    for name, pattern in (
            ("extras/indx_toolchanger.py", r'"((?:SET_)?INDX_[A-Z_]+|P0|M104)"'),
            ("extras/filaments.py", r'"(SET_FILAMENT)"'),
            ("configfile.py", r'"(SAVE_CONFIG)"')):
        with open(os.path.join(REPO_DIR, "klippy", name)) as f:
            source = f.read()
        known.update(re.findall(pattern, source))
    run = FakeGCode.commands_run
    check(run <= known, "the menu uses commands there are (%r)"
          % (sorted(run - known),))
    want = set(["INDX_PICK_TOOL", "P0", "M104", "SET_INDX_TOOL_TEMPERATURE",
                "INDX_SET_TOOL", "INDX_PARK_NOZZLE", "INDX_DOCK_CALIBRATE",
                "INDX_DOCK_ACCEPT", "INDX_DOCK_ABORT", "SET_FILAMENT",
                "SAVE_CONFIG"])
    check(want <= run, "the tests run the commands of the menu (%r)"
          % (sorted(want - run),))


######################################################################
# The prompts of macros
######################################################################

def say(printer, *actions):
    # As RESPOND TYPE=command MSG="action:prompt_..." does
    for action in actions:
        printer.gcode.respond_raw("// action:prompt_" + action)

LOAD = ("begin Load PLA into tool 2",
        "text Push the filament into the tool until it reaches the drive"
        " gears. Do not force it.",
        "footer_button Continue|_LOAD_FILAMENT_RUN|primary",
        "footer_button Abort|_LOAD_FILAMENT_ABORT|error", "show")
# (the footer comes before the buttons of the text here: it is still
# the last row)
AUTOLOAD = ("begin Filament in tool 3",
            "text Filament was pushed into tool 3. Load it?",
            "footer_button Not now|_AUTOLOAD_DISMISS|secondary",
            "button_group_start") + tuple(
                ["button %s|_AUTOLOAD_LOAD TOOL=3 FILAMENT=%s|primary"
                 % (f, f) for f in ("PLA", "PETG", "ASA", "ABS", "PC", "TPU")]
            ) + ("button_group_end", "show")

class PromptPrinter:
    # A printer whose g-code is only noted, and whose callbacks wait
    def __init__(self, **kwargs):
        self.printer = p = FakePrinter(**kwargs)
        self.ran = []
        self.callbacks = []
        self.during = self.before = None
        self.locked = False
        def run_script(script):
            check(self.locked, "the g-code has its turn")
            self.ran.append(script)
            if self.during is not None:
                self.during()
        p.gcode.run_script_in_mutex = run_script
        p.gcode.get_mutex = lambda: self
        p.reactor.register_callback = self.callbacks.append
        p.ui._handle_ready()
    # The mutex of the g-code: what another command does before it is free
    def __enter__(self):
        if self.before is not None:
            self.before()
        self.locked = True
    def __exit__(self, *args):
        self.locked = False
    def key(self, key, wait=2.):
        self.printer.reactor.now += wait
        self.printer.menu.key_event(key, self.printer.reactor.now)
    def run(self):
        logging.disable(logging.CRITICAL)
        try:
            while self.callbacks:
                self.callbacks.pop(0)(self.printer.reactor.now)
        finally:
            logging.disable(logging.NOTSET)
        ran, self.ran = self.ran, []
        return ran
    def layout(self):
        self.printer.flush()
        return self.printer.ui.layout
    def chosen(self):
        # The label of the button that is filled with a colour
        self.printer.flush()
        labels = [sig[4] for key, sig in self.printer.ui.shown.items()
                  if re.match(r'prompt\.row\d+\.b\d', key) and sig[6] == ui.TEXT]
        check(len(labels) == 1, "one button is chosen (%r)" % (labels,))
        return labels[0]

def test_prompt(options):
    pp = PromptPrinter(loaded=["PLA"] * 8)
    printer = pp.printer
    menu = printer.menu
    check(pp.layout() == 'status', "no prompt, no dialog")
    # Nothing is shown before the macro says so
    say(printer, *LOAD[:-1])
    check(pp.layout() == 'status', "a prompt that is not complete")
    say(printer, "show")
    check(pp.layout() == 'prompt', "the prompt is there")
    check_tiling(printer, "a prompt")
    check_repaint(printer, "a prompt")
    texts = printer.texts()
    check(texts['prompt.title'] == "Load PLA into tool 2"
          and " ".join([texts[k] for k in sorted(texts)
                        if k.startswith('prompt.text')]) == LOAD[1][5:],
          "what the prompt says (%r)" % (texts,))
    save(printer, options, "prompt_load")
    # The knob chooses - not past the ends - and a press sends
    check(pp.chosen() == "Continue", "the first button is chosen")
    pp.key('up')
    check(pp.chosen() == "Continue", "there is nothing before the first")
    pp.key('down')
    check(pp.chosen() == "Abort", "the next one is chosen")
    check(printer.widget('prompt.row0.b1')['bg'] == ui.RED,
          "... in its own colour")
    check_repaint(printer, "a prompt with another button")
    pp.key('fast_down')
    check(pp.chosen() == "Abort", "there is nothing after the last")
    pp.key('click')
    check(not menu.is_running(), "the press does not open the menu")
    check(pp.chosen() == "Please wait", "the button was pressed")
    # The macro ends the prompt
    pp.during = lambda: say(printer, "end")
    check(pp.run() == ["_LOAD_FILAMENT_ABORT"], "its g-code is sent")
    pp.during = None
    check(pp.layout() == 'status', "the prompt is gone")
    check_repaint(printer, "after a prompt")
    pp.key('click')
    check(menu.is_running() and pp.layout() == 'menu',
          "the knob is the menu's again")
    # One that comes up while the menu is open is in front of it
    say(printer, *AUTOLOAD)
    check(pp.layout() == 'prompt', "a prompt in front of the menu")
    check_tiling(printer, "a prompt with many buttons")
    save(printer, options, "prompt_autoload")
    order = []
    for i in range(7):
        order.append(pp.chosen())
        pp.key('down')
    check(order == ["PLA", "PETG", "ASA", "ABS", "PC", "TPU", "Not now"],
          "the buttons in their order, the footer last (%r)" % (order,))
    pp.key('up')
    pp.key('click')
    check(pp.run() == ["_AUTOLOAD_LOAD TOOL=3 FILAMENT=TPU"],
          "the g-code of a button with parameters")
    # Answered in the web interface
    say(printer, "end")
    check(pp.layout() == 'menu', "the menu is there again")
    # A button without g-code of its own sends its label, and a prompt
    # without buttons is closed by a press
    menu.exit()
    say(printer, "begin Done", "button M400", "show")
    pp.key('click')
    check(pp.run() == ["M400"], "a button with a label only")
    say(printer, "begin To read", "text Nothing to choose here.", "show")
    check(pp.layout() == 'prompt', "a prompt without buttons")
    check_tiling(printer, "a prompt without buttons")
    pp.key('click')
    check(pp.layout() == 'status' and pp.run() == [],
          "a prompt without buttons is closed")
    # What is no prompt is nobody's business
    printer.gcode.respond_raw("// action:pause")
    printer.gcode.respond_raw("echo: action:prompt_begin no")
    say(printer, "show", "text x", "nonsense")
    check(pp.layout() == 'status', "other messages")

# The knob starts on the main button, wherever it is: a press of somebody who
# reads no further than the title is not to redo the docks
def test_prompt_main_button(options):
    pp = PromptPrinter(loaded=["PLA"] * 8)
    printer = pp.printer
    for what, buttons, main in (
            ("a footer below others",
             ["button No, redo docks|G4 P1|secondary",
              "footer_button Yes, continue|G4 P2|primary",
              "footer_button Skip|G4 P3|secondary",
              "footer_button Stop|G4 P4|error"], "Yes, continue"),
            ("the footer named first",
             ["footer_button Start|G4 P1|primary",
              "button One step|G4 P2|secondary"], "Start"),
            ("the second of a row",
             ["footer_button Back|G4 P1|secondary",
              "footer_button Go|G4 P2|primary"], "Go"),
            ("two main ones", ["button Find file|G4 P1|primary",
                               "footer_button Continue|G4 P2|primary"],
             "Find file"),
            ("no main one", ["button A|G4 P1|secondary",
                             "footer_button B|G4 P2|error"], "A"),
            ("no styles", ["button A|G4 P1", "button B|G4 P2"], "A")):
        say(printer, "begin A question", *(buttons + ["show"]))
        check(pp.chosen() == main, "%s: the knob starts on %r, not on %r"
              % (what, main, pp.chosen()))
        check_tiling(printer, what)
    # A prompt that was hidden and comes back keeps what was chosen
    say(printer, "begin A question", "button One step|G4 P1|secondary",
        "footer_button Start|G4 P2|primary", "show")
    pp.key('up')
    check(pp.chosen() == "One step", "the knob still gets to the others")
    pp.key('long_click')
    pp.key('long_click')
    check(pp.chosen() == "One step", "the choice stays while it is hidden")
    # With more buttons than there is room for, the main one is in view
    names = ["Step %d of a long name" % (i,) for i in range(1, 27)]
    say(printer, "begin Which step?",
        *(["button %s|G4|secondary" % (name,) for name in names]
          + ["footer_button Start|G4|primary", "show"]))
    check(pp.chosen() == "Start", "the footer of a long list")
    check_tiling(printer, "a long list with the footer chosen")

# More buttons than there is room for: the footer stays in view, the others
# scroll, and the hint says how many there are.  Long labels get as many
# buttons in a row as they have room for
def test_prompt_many(options):
    pp = PromptPrinter(loaded=["PLA"] * 8)
    printer = pp.printer
    def rows():
        printer.flush()
        found = {}
        for key, sig in printer.ui.shown.items():
            m = re.match(r'prompt\.row(\d+)\.b(\d+)$', key)
            if m:
                found.setdefault(int(m.group(1)), {})[int(m.group(2))] = sig[4]
        return [[found[r][b] for b in sorted(found[r])]
                for r in sorted(found)]
    names = ["Color %d of a long name" % (i,) for i in range(1, 27)]
    say(printer, "begin PLA in tool 3", "text Which PLA is it?",
        *(["button %s|G4 P%d" % (name, i) for i, name in enumerate(names)]
          + ["footer_button %s|G4" % (name,)
             for name in ("Not listed", "Back", "Not now")] + ["show"]))
    check_tiling(printer, "a prompt with 26 long labels")
    save(printer, options, "prompt_many")
    seen = []
    for i in range(29):
        shown, chosen = rows(), pp.chosen()
        check(shown[-1] == ["Not listed", "Back", "Not now"],
              "the footer is in view at button %d: %r" % (i, shown))
        check(chosen in [label for row in shown for label in row]
              and max([len(row) for row in shown[:-1]]) == 2,
              "two in a row, with the chosen one: %r" % (shown,))
        check(printer.texts()['prompt.hint'].startswith("%d of 29 "
                                                        % (i + 1,)),
              "the hint at button %d: %r" % (i, printer.texts()))
        seen.append(chosen)
        pp.key('down')
    check(seen == names + ["Not listed", "Back", "Not now"],
          "all of them, in their order: %r" % (seen,))
    # (a prompt that has room for all of its buttons does not count them)
    say(printer, *AUTOLOAD)
    check([len(row) for row in rows()] == [3, 3, 1]
          and " of " not in printer.texts()['prompt.hint'],
          "a prompt with room: %r" % (rows(),))

# What keeps a press from doing what nobody wanted
def test_prompt_safety(options):
    pp = PromptPrinter(loaded=["PLA"] * 8)
    printer = pp.printer
    prompts = printer.ui.prompts
    # A press that was meant for what was there before
    say(printer, *LOAD)
    pp.key('click', 0.5)
    check(pp.run() == [] and pp.layout() == 'prompt',
          "a press right after the prompt came up")
    # ... and one that wakes a dark screen, or a turn of the knob there
    with Backlight(printer) as light:
        for key in ('click', 'down'):
            light.goes_dark()
            pp.key(key)
            check(pp.run() == [] and light.is_on()
                  and pp.chosen() == "Continue",
                  "a %s on a dark screen" % (key,))
    # Twice is once, also if the other buttons are tried meanwhile
    pp.key('click')
    pp.key('click', 0.1)
    pp.key('down')
    pp.key('click')
    # ... and an error leaves the prompt, with what was wrong
    def fail():
        pp.key('click')
        printer.gcode.respond_raw("!! The filament sensor of tool 2 sees no"
                                  " filament: push it in, then Continue again")
        raise gcode_module.CommandError("no filament")
    pp.during = fail
    check(pp.run() == ["_LOAD_FILAMENT_RUN"], "a button is sent once")
    pp.during = None
    pp.key('click', 0.1)
    check(pp.run() == [], "a press right after the error")
    check(pp.layout() == 'prompt' and pp.chosen() == "Continue",
          "the prompt is still there after an error")
    error = printer.widget('prompt.text0')
    said = " ".join([text for key, text in sorted(printer.texts().items())
                     if key.startswith('prompt.text')])
    check(printer.widget('prompt.title')['bg'] == ui.RED
          and error['fg'] == ui.AMBER
          and said.startswith("The filament sensor of tool 2 sees no filament:"
                              " push it in, then Continue again")
          and said.endswith("Do not force it."),
          "... and says what was wrong (%r)" % (said,))
    check_tiling(printer, "a prompt with an error")
    save(printer, options, "prompt_error")
    pp.key('click')
    # Answered in the web interface before the g-code got its turn
    say(printer, "end")
    check(pp.run() == [], "the g-code of a prompt that is gone")
    # ... or while another command ran that the button had to wait for:
    # an answer in the web interface, and a macro that asks something else
    for other in (("end",), ("end",) + AUTOLOAD):
        say(printer, *LOAD)
        pp.key('click')
        pp.before = lambda: say(printer, *other)
        check(pp.run() == [], "an answer that came too late")
        pp.before = None
        check(pp.layout() == ('status' if len(other) == 1 else 'prompt'),
              "what is there after it")
        say(printer, "end")
    # (an error from before a prompt is not shown in it)
    say(printer, *LOAD)
    pp.layout()
    check(printer.widget('prompt.title')['bg'] == ui.HEADER,
          "an old error in a new prompt")
    # Hidden: the menu can be used, the status screen says that there is
    # something, and the same button is chosen when it is back
    pp.key('down')
    pp.key('long_click')
    check(pp.layout() == 'status' and pp.run() == [], "the prompt is hidden")
    printer.ui.last_error = None
    printer.flush()
    msg = printer.widget('pos.msg')
    check("Hold the knob" in msg['text'] and msg['fg'] == ui.AMBER
          and ui.get_font('small').width(msg['text']) <= msg['box'][2] - 24,
          "the status screen says that a prompt waits (%r)" % (msg,))
    save(printer, options, "prompt_hidden")
    pp.key('click')
    check(printer.menu.is_running() and pp.layout() == 'menu',
          "the menu with a hidden prompt")
    printer.menu.exit()
    pp.key('long_click')
    pp.key('click', 0.2)
    check(pp.run() == [], "a press right after it is back")
    check(pp.layout() == 'prompt' and not printer.menu.is_running()
          and pp.chosen() == "Abort", "the prompt is back")
    pp.key('back')
    check(pp.layout() == 'status', "the back button hides it as well")
    # The next one is not hidden, and a shutdown ends them all
    say(printer, *AUTOLOAD)
    check(pp.layout() == 'prompt', "the next prompt")
    printer.shutdown_msg = "Lost communication with MCU 'mcu'"
    check(pp.layout() == 'status', "a shutdown is what the screen shows")
    prompts._handle_end()
    printer.shutdown_msg = None
    check(pp.layout() == 'status', "no prompt after it")
    pp.key('click')
    check(printer.menu.is_running(), "the menu after a shutdown")

# More than there is room for
def test_prompt_sizes(options):
    pp = PromptPrinter()
    printer = pp.printer
    word = "filament " * 12
    for texts in (0, 1, 3, 8):
        for count in (0, 1, 2, 3, 4, 7, 12, 20, 40):
            for footer in (0, 1, 2, 4):
                say(printer, "begin " + "A title that is too long for it " * 3,
                    *["text " + word] * texts)
                say(printer, *["button B%d|G4 P%d" % (i, i)
                               for i in range(count)])
                say(printer, *["footer_button A long label %d|G4" % (i,)
                               for i in range(footer)])
                say(printer, "show")
                total = count + footer
                # (the first, the last and one in between)
                for steps in (0, total // 2, total):
                    for i in range(steps):
                        pp.key('down', 0.01)
                    what = "%d texts, %d and %d buttons" % (texts, count,
                                                            footer)
                    if steps == 0 or total > 8:
                        check_tiling(printer, what)
                    if total:
                        pp.chosen()
    save(printer, options, "prompt_full")
    lines = ui.wrap_text(ui.get_font('normal'), "a " + "x" * 200 + " b", 400)
    check(lines == ["a", "x" * 200, "b"], "a word that is too long")
    check(ui.wrap_text(ui.get_font('normal'), "", 400) == [""],
          "an empty text is an empty line")


# A question is for somebody who waits in front of the printer: it is drawn
# when it comes and not at the next turn of the screen, with the budget of a
# menu, and a budget follows the one before as soon as that is on the wire
def test_prompt_speed(options):
    pp = PromptPrinter(loaded=["PLA"] * 8)
    printer = pp.printer
    display = printer.objects['display'] = printer.display
    check(pp.layout() == 'status' and display.redraws == 0, "nothing yet")
    say(printer, *LOAD[:-1])
    check(display.redraws == 0, "a prompt that is not complete draws nothing")
    say(printer, "show")
    check(display.redraws == 1, "a prompt that comes is drawn at once (%d)"
          % (display.redraws,))
    say(printer, "end")
    check(display.redraws == 2, "... and one that goes (%d)"
          % (display.redraws,))
    say(printer, "end")
    check(display.redraws == 2, "no prompt, nothing to draw (%d)"
          % (display.redraws,))
    # (not before the panel is set up)
    printer.lcd._init_pt = 0.
    say(printer, *LOAD)
    check(display.redraws == 2, "a panel that is not set up yet")
    del printer.lcd._init_pt
    # The whole prompt, drawn at once ...
    printer.flush()
    whole = [list(row) for row in printer.panel.pixels]
    # ... and under a budget: the same picture, in turns that follow each
    # other by the time that a budget is on the wire
    budget = 16 * 24 * 48 * 3
    took = {}
    for speed in (20000000, 42000000, 0):
        printer.lcd.spi_speed = speed
        waits = []
        printer.reactor.update_timer = lambda timer, waketime: waits.append(
            waketime - printer.reactor.now)
        printer.ui.invalidate()
        printer.reactor.now += 0.5
        printer.ui.flush(budget, False, printer.reactor.now)
        check(printer.ui.pending and len(waits) == 1,
              "a prompt is more than one budget (%s)" % (waits,))
        while printer.ui.pending:
            wake = printer.ui._drain_event(printer.reactor.now)
            check(len(waits) < 100, "a screen that is never done")
            if printer.ui.pending:
                waits.append(wake - printer.reactor.now)
        check(all([ui.DRAIN_MIN_TIME - 1e-9 <= w <= ui.DRAIN_TIME + 1e-9
                   for w in waits]), "the waits at %d Hz: %s" % (speed, waits))
        check(len(waits) >= 3 and whole == printer.panel.pixels,
              "the picture of %d budgets is the one that is drawn at once"
              % (len(waits) + 1,))
        took[speed] = sum(waits)
    # (a chip that does not tell its speed: as it was, 50 ms a budget)
    check(abs(took[0] - 0.050 * len(waits)) < 1e-6
          and took[20000000] < 0.95 * took[0]
          and took[42000000] < 0.65 * took[20000000],
          "a prompt takes %.3f s at 20 MHz, %.3f s at 42 MHz, %.3f s"
          " without a speed" % (took[20000000], took[42000000], took[0]))
    print("     a whole prompt under the budget of a menu: %.2f s as it was,"
          " %.2f s at the clock of today, %.2f s at 42 MHz"
          % (took[0], took[20000000], took[42000000]))
    # A budget that is small is on the wire sooner, and none is sent faster
    # than every 10 ms
    printer.lcd.spi_speed = 20000000
    check(abs(printer.ui._drain_delay(6 * 24 * 48 * 3) - 0.0207) < 0.0002
          and printer.ui._drain_delay(100) == ui.DRAIN_MIN_TIME,
          "the wait after a budget: %s, %s"
          % (printer.ui._drain_delay(6 * 24 * 48 * 3),
             printer.ui._drain_delay(100)))
    # While the load cell probes nothing is sent between the turns
    printer.ui.invalidate()
    printer.ui.flush(budget, False, printer.reactor.now)
    printer.lcd._probing = True
    check(printer.ui.pending
          and printer.ui._drain_event(0.) == printer.reactor.NEVER,
          "a probe stops the turns")
    printer.lcd._probing = False
    del printer.reactor.update_timer
    printer.flush()
    # The budget that the chip gives: that of a menu for a prompt, and the
    # small one while the load cell probes
    lcd = object.__new__(ili9488_display.ILI9488)
    lcd.scale, lcd.dma_cells, lcd.menu_cells = 3, 6, 16
    lcd._init_pt = 0.
    got = []
    class Ui:
        prompts = printer.ui.prompts
        def flush(self, budget, menu_running, eventtime):
            got.append(budget)
    lcd.ui = Ui()
    lcd.reactor = printer.reactor
    state = {}
    lcd._printing = lambda: state['printing']
    lcd._menu_running = lambda: state['menu']
    cell = 24 * 48 * 3
    for printing, probing, menu, prompt, want in (
            (False, False, False, False, None), (False, False, False, True, None),
            (True, False, False, False, 6 * cell),
            (True, False, False, True, 16 * cell),
            (True, False, True, False, 16 * cell),
            (True, True, False, True, 6 * cell),
            (False, True, True, True, 6 * cell)):
        state.update(printing=printing, menu=menu)
        lcd._probing = probing
        say(printer, "end")
        if prompt:
            say(printer, *LOAD)
        del got[:]
        lcd.flush()
        check(got == [want], "printing %s, probing %s, menu %s, prompt %s:"
              " the budget is %s, not %s" % (printing, probing, menu, prompt,
                                             got, want))
    say(printer, "end")

def main():
    opts = optparse.OptionParser("%prog [options]")
    opts.add_option("--preview", help="write pictures of the screens to"
                    " this directory")
    options, args = opts.parse_args()
    if options.preview and not os.path.isdir(options.preview):
        os.makedirs(options.preview)
    test_plain_screen(options)
    test_tool_screen(options)
    test_host_print(options)
    test_nozzles(options)
    test_tool_counts(options)
    test_active_tool()
    test_menu_structure()
    test_menu_tools(options)
    test_menu_unchanged()
    test_menu_errors(options)
    test_menu_nozzle()
    test_menu_docks(options)
    test_menu_commands()
    test_prompt(options)
    test_prompt_main_button(options)
    test_prompt_many(options)
    test_prompt_safety(options)
    test_prompt_sizes(options)
    test_prompt_speed(options)
    print("screen_ui_test: all tests passed")

if __name__ == '__main__':
    main()
