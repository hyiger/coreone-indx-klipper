# Graphical status screen and menu for the ILI9488 xLCD
#
# Draws with two MCU primitives of src/stm32/display_dma.c: solid rectangle
# fills (display_dma_fill) and anti-aliased text (display_dma_aa plus run-length
# coded coverage in display_dma_aa_data). The screen is a set of widgets; each
# flush builds the current widgets and queues draws for the ones that changed.
# The queue is drained under a byte budget while printing or probing, so a full
# repaint is spread over several flushes and never floods the DMA ring.
#
# Copyright (C) 2026
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import base64, collections, logging
from .display import font_aa
from . import ili9488_prompt

BACKGROUND_PRIORITY_CLOCK = 0x7fffffff00000000
AA_DATA_MAX = 48     # bytes of run-length data per display_dma_aa_data
FILL_BAND = 8000     # pixels per fill command while the budget applies

def color(rgb):
    # 0xRRGGBB -> the u32 the MCU commands carry; the panel is BGR ordered
    r, g, b = (rgb >> 16) & 0xfc, (rgb >> 8) & 0xfc, rgb & 0xfc
    return (b << 16) | (g << 8) | r

BG = color(0x101418)
PANEL = color(0x232a31)
HEADER = color(0x1a2026)
TRACK = color(0x3a434c)
TEXT = color(0xeef1f4)
DIM = color(0x8d99a6)
ORANGE = color(0xfa6831)
GREEN = color(0x3fbf60)
BLUE = color(0x4a9ff5)
RED = color(0xe5484d)
AMBER = color(0xf5a524)
GREY = color(0x5c6773)

HEADER_H = 44
MENU_ROW_H = 46
SCREEN_W, SCREEN_H = 480, 320
MARGIN = 10          # left and right of the status screen widgets
TILE_PITCH, TILE_W = 156, 148
STRIP_GAP = 4        # between the tools of the tool strip
# Rows of the status screen below the header: name, y, height.  A printer
# with a tool changer has a row of tools between the tiles and the panel.
STATUS_ROWS = [('tiles', 52, 120), ('panel', 180, 80), ('buttons', 268, 44)]
TOOL_STATUS_ROWS = [('tiles', 50, 98), ('strip', 154, 40),
                    ('panel', 200, 62), ('buttons', 268, 44)]
# ... and with [indx_nozzles] that row has three lines: the tool, its
# nozzle, its filament
NOZZLE_STATUS_ROWS = [('tiles', 48, 95), ('strip', 147, 60),
                      ('panel', 211, 62), ('buttons', 277, 37)]
# Seconds between queue drains while a budget applies: until what the last
# one sent is on the wire, and no less and no more than these
DRAIN_TIME = 0.050
DRAIN_MIN_TIME = 0.010
ERROR_SHOW_TIME = 30.     # seconds an error stays on the status screen
MENU_ERROR_TIME = 8.      # seconds an error replaces the menu title
# The prompt of a macro: the rows of buttons, and what is left to its text
PROMPT_ROW_H, PROMPT_GAP, PROMPT_HINT_H = 44, 6, 24
PROMPT_TEXT_PAD = 8
PROMPT_MAX_ROWS = 4
PROMPT_FONTS = [('normal', 28), ('small', 22)]
# The labels of the buttons: in the first of these in which all of them fit
PROMPT_LABEL_FONTS = ['bold', 'small']
PROMPT_LABEL_PAD = 6
PROMPT_COLORS = {'primary': BLUE, 'secondary': GREY, 'info': BLUE,
                 'warning': AMBER, 'error': RED}

def status_gaps(rows):
    # Background between the status screen widgets: x, y, w, h
    gaps = []
    bottom = HEADER_H
    for name, y, h in rows:
        gaps.append((0, bottom, SCREEN_W, y - bottom))
        gaps.append((0, y, MARGIN, h))
        if name == 'tiles':
            for i in (1, 2):
                x = MARGIN + i * TILE_PITCH
                gaps.append((x - (TILE_PITCH - TILE_W), y,
                             TILE_PITCH - TILE_W, h))
        gaps.append((SCREEN_W - MARGIN, y, MARGIN, h))
        bottom = y + h
    gaps.append((0, bottom, SCREEN_W, SCREEN_H - bottom))
    return gaps

######################################################################
# Fonts
######################################################################

class Font:
    def __init__(self, height, ascent, chars, widths, blob):
        self.height = height
        self.ascent = ascent
        data = base64.b64decode(blob)
        self.glyphs = {}
        pos = 0
        for ch, w in zip(chars, bytearray(widths)):
            size = ((w + 1) // 2) * height
            raw = data[pos:pos + size]
            pos += size
            rows = []
            stride = (w + 1) // 2
            for y in range(height):
                row = bytearray()
                for b in raw[y * stride:(y + 1) * stride]:
                    row.append(b >> 4)
                    row.append(b & 0x0f)
                rows.append(bytes(row[:w]))
            self.glyphs[ch] = (w, rows)
        self.fallback = self.glyphs.get('?', self.glyphs[' '])
    def glyph(self, ch):
        return self.glyphs.get(ch, self.fallback)
    def width(self, text):
        return sum(self.glyph(ch)[0] for ch in text)
    def fit(self, text, width):
        # Shorten text to fit width, marking the cut with ".."
        if self.width(text) <= width:
            return text
        while text and self.width(text + "..") > width:
            text = text[:-1]
        return text.rstrip() + ".."

_fonts = {}
def get_font(name):
    if name not in _fonts:
        _fonts[name] = Font(*font_aa.FONTS[name])
    return _fonts[name]

def wrap_text(font, text, width):
    # The lines of a text that is as wide as width at the most
    lines = []
    line = ""
    for word in text.split():
        longer = line + " " + word if line else word
        if line and font.width(longer) > width:
            lines.append(line)
            longer = word
        line = longer
    return lines + [line]

def render_coverage(font, text, width, height, align='left', pad=0):
    # Coverage levels (0-15) of a width x height band holding the text
    rows = [bytearray(width) for _ in range(height)]
    text = font.fit(text, width - 2 * pad)
    tw = font.width(text)
    if align == 'center':
        x = (width - tw) // 2
    elif align == 'right':
        x = width - pad - tw
    else:
        x = pad
    top = (height - font.height) // 2
    for ch in text:
        w, grows = font.glyph(ch)
        x0, x1 = max(x, 0), min(x + w, width)
        if x1 > x0:
            for gy, grow in enumerate(grows):
                y = top + gy
                if 0 <= y < height:
                    rows[y][x0:x1] = grow[x0 - x:x1 - x]
        x += w
    return rows

def rle_encode(rows):
    # Run-length code coverage: (level << 4) | (count - 1), up to 16 a run
    out = bytearray()
    level, count = -1, 0
    for row in rows:
        for v in row:
            if v == level and count < 16:
                count += 1
                continue
            if count:
                out.append((level << 4) | (count - 1))
            level, count = v, 1
    if count:
        out.append((level << 4) | (count - 1))
    return bytes(out)

######################################################################
# Drawing
######################################################################

class Painter:
    def __init__(self, lcd):
        self.lcd = lcd
        self.fill_cmd = self.aa_cmd = self.aa_data_cmd = None
    def build(self, mcu):
        # Returns False on an MCU without the graphical primitives
        try:
            self.fill_cmd = mcu.lookup_command(
                "display_dma_fill oid=%c x=%u y=%u w=%u h=%u color=%u")
            self.aa_cmd = mcu.lookup_command(
                "display_dma_aa oid=%c x=%u y=%u w=%u h=%u fg=%u bg=%u")
            self.aa_data_cmd = mcu.lookup_command(
                "display_dma_aa_data oid=%c data=%*s")
        except Exception as e:
            logging.info("ili9488: MCU has no graphical primitives (%s);"
                         " using the text UI", e)
            return False
        return True
    # Each op is (cost in panel bytes, callable)
    def fill_ops(self, x, y, w, h, col):
        ops = []
        band = max(1, FILL_BAND // max(w, 1))
        for by in range(y, y + h, band):
            bh = min(band, y + h - by)
            ops.append((w * bh * 3, (self._fill, (x, by, w, bh, col))))
        return ops
    def text_ops(self, x, y, w, h, text, font, fg, bg, align='left', pad=0):
        rows = render_coverage(get_font(font), text, w, h, align, pad)
        data = rle_encode(rows)
        return [(w * h * 3, (self._aa, (x, y, w, h, fg, bg, data)))]
    def _fill(self, x, y, w, h, col):
        self.fill_cmd.send([self.lcd._dma_oid, x, y, w, h, col],
                           reqclock=BACKGROUND_PRIORITY_CLOCK)
    def _aa(self, x, y, w, h, fg, bg, data):
        oid = self.lcd._dma_oid
        self.aa_cmd.send([oid, x, y, w, h, fg, bg],
                         reqclock=BACKGROUND_PRIORITY_CLOCK)
        for i in range(0, len(data), AA_DATA_MAX):
            self.aa_data_cmd.send([oid, list(data[i:i + AA_DATA_MAX])],
                                  reqclock=BACKGROUND_PRIORITY_CLOCK)

class Widgets:
    """Collects the widgets of one frame: key -> (signature, ops builder)"""
    def __init__(self, painter):
        self.p = painter
        self.items = collections.OrderedDict()
    def fill(self, key, x, y, w, h, col):
        self.items[key] = ((x, y, w, h, col),
                           lambda: self.p.fill_ops(x, y, w, h, col))
    def text(self, key, x, y, w, h, text, font='normal', fg=TEXT, bg=BG,
             align='left', pad=0):
        self.items[key] = ((x, y, w, h, text, font, fg, bg, align, pad),
                           lambda: self.p.text_ops(x, y, w, h, text, font,
                                                   fg, bg, align, pad))

######################################################################
# Screens
######################################################################

def fmt_temp(t):
    return "%d\xb0" % (int(round(t)),)

def fmt_nozzle(nozzle, width=None, font='small'):
    # The nozzle of a tool (printer.indx_nozzles): "0.4 HF", "0.25" -
    # or, where that is too wide, "0.4HF" or ".4H"
    text = "%g" % (nozzle['diameter'],)
    hf = nozzle['high_flow']
    forms = [text + (" HF" if hf else ""), text + ("HF" if hf else ""),
             (text[1:] if text.startswith("0.") else text)
             + ("H" if hf else "")]
    if width is not None:
        for form in forms:
            if get_font(font).width(form) <= width:
                return form
    return forms[0] if width is None else forms[-1]

def fmt_time(secs):
    secs = int(max(secs, 0.))
    h, m = secs // 3600, (secs // 60) % 60
    if h:
        return "%dh %02dm" % (h, m)
    return "%dm %02ds" % (m, secs % 60)

class GraphicUI:
    def __init__(self, lcd, config):
        self.lcd = lcd
        self.printer = lcd.printer
        self.reactor = self.printer.get_reactor()
        self.painter = Painter(lcd)
        self.enabled = False
        self.chamber_name = config.get('chamber_sensor', None)
        self.title = config.get('status_title', 'CORE One L')
        # The last error the printer reported: [text, time, time first shown]
        self.last_error = None
        gcode = self.printer.lookup_object('gcode')
        gcode.register_output_handler(self._handle_response)
        # The prompts of macros, which take the knob while they are there
        self.prompts = ili9488_prompt.PromptManager(
            self.printer, self._wake, self._prompt_changed)
        self.printer.register_event_handler("klippy:ready",
                                            self._handle_ready)
        self.width, self.height = lcd.width, lcd.height
        self.shown = {}                            # key -> drawn signature
        self.pending = collections.OrderedDict()   # key -> [ops]
        self.layout = None
        self.buttons = []                          # (x, y, w, h, action)
        self.menu_rows = 0
        self.budget = None
        self.drain_timer = None
    def build(self, mcu):
        self.enabled = self.painter.build(mcu)
        return self.enabled
    def _handle_ready(self):
        menu = self._lookup('menu')
        if menu is not None and self.enabled:
            menu.key_filter = self._filter_key
    def _filter_key(self, key, eventtime):
        menu = self._lookup('menu')
        return self.prompts.key_event(
            key, eventtime, menu.is_running(),
            reverse=menu._reverse_navigation)
    def _wake(self, eventtime):
        self.lcd._note_activity(eventtime)
    # A prompt has come or gone: the screen is drawn now, and not at its
    # next turn, which can be half a second away.  (Not before the panel
    # is set up: the display does that when Klipper is ready.)
    def _prompt_changed(self):
        display = self._lookup('display')
        if display is not None and getattr(self.lcd, '_init_pt', 1.):
            display.request_redraw()
    def invalidate(self):
        # Repaint everything on the next flush
        self.shown = {}
    # Printer state
    def _handle_response(self, msg):
        if msg.startswith("!!"):
            lines = msg[2:].strip().split('\n')
            self.last_error = [lines[0].strip(), self.reactor.monotonic(),
                               None]
    def _lookup(self, name):
        return self.printer.lookup_object(name, None)
    def _heater(self, name, eventtime):
        pheaters = self._lookup('heaters')
        obj = None
        if pheaters is not None:
            try:
                obj = pheaters.lookup_heater(name)
            except self.printer.config_error:
                obj = None
            except Exception:
                obj = None
        if obj is None:
            obj = self._lookup(name)
        if obj is None:
            return None
        st = obj.get_status(eventtime)
        return st.get('temperature', 0.), st.get('target', None)
    def _chamber(self, eventtime):
        names = [self.chamber_name] if self.chamber_name else [
            'heater_generic chamber', 'temperature_sensor chamber',
            'temperature_fan chamber']
        for name in names:
            obj = self._lookup(name)
            if obj is not None:
                st = obj.get_status(eventtime)
                return st.get('temperature', 0.), st.get('target', None)
        return None
    def _job(self, eventtime):
        ps = self._lookup('print_stats')
        st = ps.get_status(eventtime) if ps is not None else {}
        ds = self._lookup('display_status')
        dst = ds.get_status(eventtime) if ds is not None else {}
        state = st.get('state', 'standby')
        if self.printer.is_shutdown():
            state = 'shutdown'
        return state, st, dst
    def _tools(self, eventtime):
        # The state of a tool changer, None on a printer without one
        changer = self._lookup('indx_toolchanger')
        if changer is None:
            return None
        ts = dict(changer.get_status(eventtime))
        count = ts['tool_count']
        filaments = self._lookup('filaments')
        loaded = []
        if filaments is not None:
            loaded = filaments.get_status(eventtime).get('loaded', [])
        ts['filaments'] = [
            loaded[i] if i < len(loaded) and loaded[i] != '---' else None
            for i in range(count)]
        ts['held'] = ts['tool'] if ts['state'] == 'ready' else -1
        # The nozzle of each tool, and whether its offsets are those of
        # another nozzle (None without [indx_nozzles])
        ts['nozzles'] = None
        nozzles = self._lookup('indx_nozzles')
        if nozzles is not None:
            ns = nozzles.get_status(eventtime)
            ts['nozzles'] = list(zip(ns['nozzles'],
                                     ns['stale_offsets']))[:count]
        return ts
    def _notice(self, state, ts, eventtime):
        # What the user has to know before anything else: text, color
        if state == 'shutdown':
            msg = self.printer.get_state_message()[0]
            return msg.strip().split('\n')[0], RED
        err = self.last_error
        if err is not None:
            if err[2] is None:
                err[2] = eventtime
            if eventtime < err[2] + ERROR_SHOW_TIME:
                return err[0], RED
            self.last_error = None
        if self.prompts.is_waiting():
            return "Hold the knob to answer the question", AMBER
        if ts is None:
            return None
        if ts['notice']:
            return ts['notice'], RED
        if ts['calibrating'] is not None:
            return ("Push the head into dock %d, then pick Accept dock %d"
                    % (ts['calibrating'], ts['calibrating']), AMBER)
        if ts.get('head_in_dock') is not None:
            return ("Push head to the middle, then pick Head out of dock",
                    AMBER)
        if ts['state'] == 'unknown_nozzle':
            return "Unknown nozzle: set it in Tools > Nozzle in head", AMBER
        return None
    # Frame building
    def _status_frame(self, w, eventtime):
        state, st, dst = self._job(eventtime)
        ts = self._tools(eventtime)
        notice = self._notice(state, ts, eventtime)
        active = state in ('printing', 'paused')
        names = {'printing': ("Printing", ORANGE), 'paused': ("Paused", AMBER),
                 'complete': ("Finished", GREEN),
                 'cancelled': ("Canceled", GREY), 'error': ("Error", RED),
                 'shutdown': ("Shutdown", RED)}
        label, dot = names.get(state, ("Ready", GREEN))
        if ts is not None and not active and state != 'shutdown':
            if ts['job_source'] == "host":
                # (a print that a host streams: print_stats knows nothing
                # of it, and says what the last file left there)
                label, dot = names.get(ts['job_state'], (label, dot))
            elif ts['calibrating'] is not None:
                label, dot = "Dock calibration", AMBER
            elif ts['busy']:
                label, dot = "Changing tool", BLUE
        # The widgets tile the whole screen, so nothing needs a background
        # fill underneath; these are the gaps between them
        rows = STATUS_ROWS if ts is None else TOOL_STATUS_ROWS
        if ts is not None and ts['nozzles']:
            rows = NOZZLE_STATUS_ROWS
        for i, (x, y, gw, gh) in enumerate(status_gaps(rows)):
            w.fill('gap%d' % (i,), x, y, gw, gh, BG)
        rows = {name: (y, h) for name, y, h in rows}
        # Header
        w.fill('hdr.lead', 0, 0, 32, HEADER_H, HEADER)
        w.fill('hdr.dot', 14, 17, 10, 10, dot)
        w.text('hdr.state', 32, 0, 200, HEADER_H, label, 'bold', TEXT, HEADER)
        fan = self._lookup('fan')
        right = self.title
        if fan is not None:
            speed = fan.get_status(eventtime).get('speed', 0.)
            right = "Fan %d%%" % (int(round(speed * 100.)),)
        w.text('hdr.right', 232, 0, 248, HEADER_H, right, 'small', DIM,
               HEADER, 'right', 14)
        # Temperature tiles
        nozzle = ("NOZZLE", self._heater('extruder', eventtime), "No sensor")
        if ts is not None:
            nozzle = self._nozzle_tile(ts, nozzle[1])
        tiles = [nozzle,
                 ("BED", self._heater('heater_bed', eventtime), "No sensor"),
                 ("CHAMBER", self._chamber(eventtime), "No sensor")]
        ty, th = rows['tiles']
        for i, (name, val, missing) in enumerate(tiles):
            self._tile(w, i, MARGIN + i * TILE_PITCH, ty, th, name, val,
                       missing)
        if ts is not None:
            self._tool_strip(w, rows['strip'], ts)
        # Job / position panel
        px, pw = MARGIN, SCREEN_W - 2 * MARGIN
        py, ph = rows['panel']
        if active:
            fname = st.get('filename', '') or "Printing"
            fname = fname.split('/')[-1]
            if fname.lower().endswith('.gcode'):
                fname = fname[:-6]
            info_h = 26 if ph >= 80 else 20
            name_h = ph - 16 - info_h
            w.text('job.name', px, py, pw, name_h, fname, 'normal', TEXT,
                   PANEL, 'left', 12)
            prog = min(max(dst.get('progress', 0.) or 0., 0.), 1.)
            bx, by, bar_w = px + 12, py + name_h + 3, pw - 24
            done = int(bar_w * prog)
            barcol = AMBER if state == 'paused' else ORANGE
            w.fill('job.l', px, py + name_h, 12, 16, PANEL)
            w.fill('job.r', bx + bar_w, py + name_h, 12, 16, PANEL)
            w.fill('job.t', bx, py + name_h, bar_w, 3, PANEL)
            w.fill('job.b', bx, py + name_h + 13, bar_w, 3, PANEL)
            if done:
                w.fill('job.bar', bx, by, done, 10, barcol)
            if bar_w - done:
                w.fill('job.track', bx + done, by, bar_w - done, 10, TRACK)
            elapsed = st.get('print_duration', 0.)
            left = ""
            if prog > 0.01 and elapsed > 0.:
                left = "  \xb7  %s left" % (
                    fmt_time(elapsed / prog - elapsed),)
            info = "%d%%  \xb7  %s%s" % (int(prog * 100.), fmt_time(elapsed),
                                         left)
            infocol = DIM
            if notice is not None:
                info, infocol = notice
            w.text('job.info', px, py + name_h + 16, pw, info_h, info,
                   'small', infocol, PANEL, 'left', 12)
        else:
            th = self._lookup('toolhead')
            pos = homed = None
            if th is not None:
                tst = th.get_status(eventtime)
                pos, homed = tst.get('position'), tst.get('homed_axes', '')
            if pos is not None:
                txt = "X %.1f   Y %.1f   Z %.2f" % (pos[0], pos[1], pos[2])
            else:
                txt = ""
            w.text('pos.xyz', px, py, pw, ph // 2, txt, 'normal', TEXT, PANEL,
                   'left', 12)
            msg = dst.get('message') or (
                "Homed" if homed == 'xyz' else "Not homed")
            msgcol = DIM
            if notice is not None:
                msg, msgcol = notice
            w.text('pos.msg', px, py + ph // 2, pw, ph - ph // 2, msg,
                   'small', msgcol, PANEL, 'left', 12)
        # Buttons
        self.buttons = []
        by, bh = rows['buttons']
        if active:
            act = 'resume' if state == 'paused' else 'pause'
            self._button(w, 'btn.menu', 10, by, 226, bh, "Menu", 'menu',
                         PANEL)
            w.fill('btn.gap', 236, by, 8, bh, BG)
            self._button(w, 'btn.job', 244, by, 226, bh,
                         act.capitalize(), act,
                         GREEN if act == 'resume' else AMBER)
        else:
            self._button(w, 'btn.menu', 10, by, 460, bh, "Menu", 'menu',
                         PANEL)
    def _nozzle_tile(self, ts, val):
        # The nozzle tile of a tool changer: name, temperatures, what to
        # show without them
        if ts['state'] == 'unchecked':
            return "NOZZLE", val, "No sensor"
        if ts['state'] == 'unknown_nozzle':
            return "NOZZLE ?", val, "No sensor"
        tool = ts['held']
        if tool < 0:
            return "NOZZLE", None, "No nozzle"
        name = "T%d" % (tool,)
        if ts['filaments'][tool]:
            name = "%s  %s" % (name, ts['filaments'][tool])
        if ts['nozzles']:
            name = "%s  %s" % (name, fmt_nozzle(ts['nozzles'][tool][0]))
        return name, val, "No sensor"
    def _tool_strip(self, w, row, ts):
        # One cell a tool: its name, and its filament or its target.  If
        # the printer knows the nozzles, the nozzle of the tool is on a
        # line of its own between the two - in amber while the offsets
        # of the tool are those of another nozzle.
        y, h = row
        count = ts['tool_count']
        pitch = (SCREEN_W - 2 * MARGIN + STRIP_GAP) // count
        cw = pitch - STRIP_GAP
        lines = 3 if ts['nozzles'] else 2
        lh = h // lines
        for i in range(count):
            x = MARGIN + i * pitch
            held = i == ts['held']
            sub = ts['filaments'][i]
            if ts['docks'][i] is None:
                sub = "unset"
            elif not sub:
                sub = ""
                if ts['targets'][i] > 0.:
                    sub = fmt_temp(ts['targets'][i])
            bg = ORANGE if held else PANEL
            fg = GREY if ts['docks'][i] is None else TEXT
            k = 'tool%d.' % (i,)
            w.text(k + 'name', x, y, cw, lh, "T%d" % (i,), 'small', fg, bg,
                   'center')
            if ts['nozzles']:
                nozzle, stale = ts['nozzles'][i]
                ncol = DIM
                if ts['docks'][i] is None:
                    ncol = GREY
                elif held:
                    ncol = TEXT
                elif stale:
                    ncol = AMBER
                w.text(k + 'noz', x, y + lh, cw, lh,
                       fmt_nozzle(nozzle, cw), 'small', ncol, bg, 'center')
            w.text(k + 'sub', x, y + (lines - 1) * lh, cw,
                   h - (lines - 1) * lh, sub, 'small',
                   TEXT if held else DIM, bg, 'center')
            gap = STRIP_GAP
            if i == count - 1:
                gap = SCREEN_W - MARGIN - (x + cw)
            if gap:
                w.fill(k + 'gap', x + cw, y, gap, h, BG)
    def _tile(self, w, i, x, y, th, name, val, missing):
        tw = TILE_W
        name_h = 26 if th >= 120 else 22
        if val is None:
            cur, target, col = "--", missing, GREY
        else:
            t, tgt = val
            cur = fmt_temp(t)
            if tgt is None:
                target, col = "", BLUE if t < 50. else ORANGE
            elif tgt > 0.:
                target = "Target %s" % (fmt_temp(tgt),)
                col = GREEN if abs(t - tgt) < 3. else ORANGE
            else:
                target = "Off"
                col = RED if t >= 50. else BLUE
        k = 'tile%d.' % (i,)
        w.fill(k + 'accent', x, y, tw, 4, col)
        w.text(k + 'name', x, y + 4, tw, name_h, name, 'small', DIM, PANEL,
               'center')
        w.text(k + 'temp', x, y + 4 + name_h, tw, 50, cur, 'large', TEXT,
               PANEL, 'center')
        w.text(k + 'target', x, y + 54 + name_h, tw, th - 54 - name_h,
               target, 'small', col, PANEL, 'center')
    def _button(self, w, key, x, y, bw, bh, label, action, col):
        w.text(key, x, y, bw, bh, label, 'bold', TEXT, col, 'center')
        self.buttons.append((x, y, bw, bh, action))
    def _menu_frame(self, w, eventtime):
        lcd = self.lcd
        menu = lcd._display.menu
        title = "Menu"
        try:
            container = menu.stack_peek()
            title = str(container.render_name()) or title
            depth = menu.stack_size()
        except Exception:
            depth = 1
        back = "<  " if depth > 1 else ""
        err = self.last_error
        if err is not None and eventtime < err[1] + MENU_ERROR_TIME:
            # What a menu entry ran did not work - say so where it was asked
            w.text('menu.title', 0, 0, self.width, HEADER_H, err[0], 'small',
                   TEXT, RED, 'left', 14)
        else:
            w.text('menu.title', 0, 0, self.width, HEADER_H, back + title,
                   'bold', TEXT, HEADER, 'left', 14)
        self.menu_rows = lcd.rows
        for row in range(lcd.rows):
            chars = lcd.chars[row]
            prefix = chr(chars[0]) if chars[0] else ' '
            sub = chars[-1] == ord('>')
            body = bytes(c or 0x20 for c in chars[1:-1 if sub else None])
            text = body.decode('utf-8', 'replace').replace('\xf8', '\xb0')
            text = text.replace('\x1a', '>').strip()
            y = HEADER_H + row * MENU_ROW_H
            if prefix == '*':
                bg, fg = BLUE, TEXT
            elif prefix != ' ' and text:
                bg, fg = ORANGE, TEXT
            else:
                bg, fg = BG, TEXT
            k = 'menu.row%d' % (row,)
            w.text(k, 0, y, self.width - 40, MENU_ROW_H - 2, text, 'normal',
                   fg, bg, 'left', 16)
            w.text(k + '.sub', self.width - 40, y, 40, MENU_ROW_H - 2,
                   ">" if sub else "", 'bold', fg if bg != BG else DIM, bg,
                   'center')
            w.fill(k + '.sep', 0, y + MENU_ROW_H - 2, self.width, 2, PANEL)
    def _prompt_rows(self, prompt):
        # The buttons, row by row: (index, button).  Those of the text go
        # side by side, the footer has a row of its own.
        body = [(i, b) for i, b in enumerate(prompt.buttons) if not b.footer]
        foot = [(i, b) for i, b in enumerate(prompt.buttons) if b.footer]
        body, foot = [self._prompt_columns(part) for part in (body, foot)]
        # More than there is room for: the footer stays, and of the others
        # the ones around the chosen one
        if len(foot) > PROMPT_MAX_ROWS - 2:
            body, foot = body + foot, []
        room = PROMPT_MAX_ROWS - len(foot)
        sel = [n for n, row in enumerate(body)
               if prompt.selected in [i for i, b in row]] or [len(body)]
        first = min(max(sel[0] - 1, 0), max(len(body) - room, 0))
        return body[first:first + room] + foot
    # A part of the buttons in rows of as many as their labels have room
    # for: the names of filaments are longer than most
    def _prompt_columns(self, part):
        # (four in a row are 98 pixels each: room for a number, not for a
        # word.  Nine are the steps of the calibration.)
        cols = 3 if len(part) <= 9 else 4
        if not part:
            return []
        font = get_font(PROMPT_LABEL_FONTS[-1])
        widest = max([font.width(b.label) for i, b in part])
        while (cols > 1 and widest > self._prompt_button_width(part[:cols])
               - 2 * PROMPT_LABEL_PAD):
            cols -= 1
        return [part[i:i + cols] for i in range(0, len(part), cols)]
    # (the last button of a row is some pixels wider: what the division
    # leaves)
    def _prompt_button_width(self, row):
        return ((self.width - 2 * MARGIN - (len(row) - 1) * PROMPT_GAP)
                // len(row))
    def _prompt_frame(self, w, prompt, eventtime):
        width = self.width
        parts = [(text, TEXT) for text in prompt.texts]
        header = HEADER
        err = self.last_error
        if (err is not None and err[1] >= prompt.opened_at
            and eventtime < err[1] + ERROR_SHOW_TIME):
            # What a button ran did not work: why not, before the text
            parts.insert(0, (err[0], AMBER))
            header = RED
        w.text('prompt.title', 0, 0, width, HEADER_H, prompt.title, 'bold',
               TEXT, header, 'left', 14)
        rows = self._prompt_rows(prompt)
        buttons_y = (self.height - PROMPT_HINT_H
                     - len(rows) * (PROMPT_ROW_H + PROMPT_GAP))
        # The text, in the larger font if it has room
        space = buttons_y - HEADER_H - 2 * PROMPT_TEXT_PAD
        for font, line_h in PROMPT_FONTS:
            lines = []
            for text, col in parts:
                lines += [(line, col) for line
                          in wrap_text(get_font(font), text, width - 28)]
            if len(lines) * line_h <= space:
                break
        room = max(space // line_h, 1)
        if len(lines) > room:
            # (the rest goes into the last line, which is cut with "..")
            rest = lines[room - 1:]
            lines[room - 1:] = [(" ".join([line for line, col in rest]),
                                 rest[0][1])]
        y = HEADER_H
        w.fill('prompt.top', 0, y, width, PROMPT_TEXT_PAD, BG)
        y += PROMPT_TEXT_PAD
        for i, (line, col) in enumerate(lines):
            w.text('prompt.text%d' % (i,), 0, y, width, line_h, line, font,
                   col, BG, 'left', 14)
            y += line_h
        if buttons_y > y:
            w.fill('prompt.space', 0, y, width, buttons_y - y, BG)
        # The buttons: the chosen one is filled with its colour.  If one
        # of their labels is too wide for its button, all of them are in
        # the small font: a label that is cut says nothing ("The nozzles
        # are..", on the first printer).
        label_font = PROMPT_LABEL_FONTS[-1]
        for font in PROMPT_LABEL_FONTS:
            if all([get_font(font).width(b.label)
                    <= self._prompt_button_width(row) - 2 * PROMPT_LABEL_PAD
                    for row in rows for i, b in row]):
                label_font = font
                break
        y = buttons_y
        for n, row in enumerate(rows):
            k = 'prompt.row%d.' % (n,)
            bw = self._prompt_button_width(row)
            w.fill(k + 'left', 0, y, MARGIN, PROMPT_ROW_H, BG)
            x = MARGIN
            for c, (i, button) in enumerate(row):
                last = c == len(row) - 1
                if last:
                    bw = width - MARGIN - x
                col = PROMPT_COLORS[button.style]
                fg, bg, label = DIM, PANEL, button.label
                if i == prompt.selected:
                    fg, bg = TEXT, col
                    if prompt.sent is not None:
                        bg, label = TRACK, "Please wait"
                w.text(k + 'b%d' % (c,), x, y, bw, PROMPT_ROW_H, label,
                       label_font, fg, bg, 'center', PROMPT_LABEL_PAD)
                x += bw
                w.fill(k + 'gap%d' % (c,), x, y,
                       MARGIN if last else PROMPT_GAP, PROMPT_ROW_H, BG)
                x += PROMPT_GAP
            y += PROMPT_ROW_H
            w.fill(k + 'below', 0, y, width, PROMPT_GAP, BG)
            y += PROMPT_GAP
        hint = "Turn and press the knob  \xb7  hold it to hide this"
        if sum([len(row) for row in rows]) < len(prompt.buttons):
            # (some are not on the screen: say that there are more)
            hint = "%d of %d  \xb7  turn and press the knob" % (
                prompt.selected + 1, len(prompt.buttons))
        if not rows:
            hint = "Press the knob to close this"
        w.text('prompt.hint', 0, y, width, self.height - y, hint, 'small',
               DIM, BG, 'center')
    # Touch
    def touch_target(self, x, y):
        if self.layout == 'prompt':
            return None
        if self.layout == 'menu':
            if y < HEADER_H:
                return ('back', None)
            return ('row', (y - HEADER_H) // MENU_ROW_H)
        if self.layout is None:
            return None
        for bx, by, bw, bh, action in self.buttons:
            if bx <= x < bx + bw and by <= y < by + bh:
                return ('button', action)
        return ('button', 'menu')
    # Flushing
    def flush(self, budget, menu_running, eventtime):
        layout = 'menu' if menu_running else 'status'
        prompt = self.prompts.get_visible()
        if prompt is not None and not self.printer.is_shutdown():
            layout = 'prompt'
        w = Widgets(self.painter)
        try:
            if layout == 'prompt':
                self._prompt_frame(w, prompt, eventtime)
            elif layout == 'menu':
                self._menu_frame(w, eventtime)
            else:
                self._status_frame(w, eventtime)
        except Exception:
            logging.exception("ili9488: building the screen failed")
            return
        self.layout = layout
        # Widgets no longer on screen are forgotten, so they are drawn again
        # when they come back
        for key in list(self.shown):
            if key not in w.items:
                del self.shown[key]
                self.pending.pop(key, None)
        for key, (sig, build) in w.items.items():
            if self.shown.get(key) != sig:
                self.shown[key] = sig
                self.pending[key] = build()
        self.budget = budget
        spent = self._drain(budget)
        if self.pending and budget is not None:
            # Keep drawing between display updates, a budget at a time
            if self.drain_timer is None:
                self.drain_timer = self.reactor.register_timer(
                    self._drain_event)
            self.reactor.update_timer(self.drain_timer,
                                      eventtime + self._drain_delay(spent))
    def _drain_event(self, eventtime):
        if self.lcd._probing or not self.pending:
            return self.reactor.NEVER
        spent = self._drain(self.budget)
        if not self.pending:
            return self.reactor.NEVER
        return eventtime + self._drain_delay(spent)
    # The next budget goes out when the last one has left for the panel:
    # the ring of the micro-controller is empty again then, and more would
    # only wait in it.  The clock of the panel is the speed that is asked
    # for or the next one below that the board can make, which is more
    # than half of it: half is what this counts with.
    def _drain_delay(self, spent):
        speed = getattr(self.lcd, 'spi_speed', 0)
        if not speed:
            return DRAIN_TIME
        on_the_wire = spent * 8. / (.5 * speed)
        return min(DRAIN_TIME, max(DRAIN_MIN_TIME, 1.25 * on_the_wire))
    # Returns the bytes that it sent to the panel
    def _drain(self, budget):
        spent = 0
        while self.pending:
            key, ops = next(iter(self.pending.items()))
            while ops:
                cost, (fn, args) = ops[0]
                if budget is not None and spent and spent + cost > budget:
                    return spent
                fn(*args)
                spent += cost
                ops.pop(0)
            del self.pending[key]
        return spent
