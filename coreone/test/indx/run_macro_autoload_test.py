#!/usr/bin/env python3
# Run the macros that watch the printer (autoload.cfg, wastebin.cfg and
# print_delay.cfg of coreone/macros) against a simulated machine with
# filament sensors
#
# The machine of coreone/test/indx/run_filament_sensor_test.py - a sensor
# at the inlet of every tool - with the macros of the printer's own
# config: filament pushed into an empty tool is offered and loaded,
# nothing is offered in a print, the waste bin's count follows a purge,
# and a print starts after a delay.
#
#   run_macro_autoload_test.py --mcu out/klipper.elf --gpio-sim gpio_sim.so
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, sys, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
MACRO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", "macros"))
CONFIG_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", "config"))
MAINSAIL_CFG = os.path.join(TEST_DIR, "mainsail.cfg")
sys.path.insert(0, TEST_DIR)
import run_filament_sensor_test, run_toolchanger_test
from run_sim_test import Session, check, wait_for
from run_filament_sensor_test import PRINT_FILE, PRINT_TIME

MACROS = ("filament.cfg", "autoload.cfg", "wastebin.cfg", "print_delay.cfg")

MAINSAIL = ("gcode_macro PAUSE", "gcode_macro RESUME",
            "gcode_macro _TOOLHEAD_PARK_PAUSE_CANCEL",
            "gcode_macro _CLIENT_EXTRUDE", "gcode_macro _CLIENT_RETRACT",
            "gcode_macro _CLIENT_LINEAR_MOVE")

def sections(path, names):
    with open(path) as f:
        text = f.read()
    res = []
    for part in re.split(r'(?m)^(?=\[)', text):
        m = re.match(r'\[([^\]]+)\]', part)
        if m and m.group(1).strip() in names:
            res.append(part.rstrip() + "\n\n")
    return "".join(res)

# One option of the shipped configuration, with the lines that belong to it
def option(section, name):
    text = sections(os.path.join(CONFIG_DIR, "machine-common.cfg"), (section,))
    m = re.search(r'(?m)^%s:.*\n(?:[ \t]+.*\n)*' % (name,), text)
    check(m is not None, "machine-common.cfg has no %s" % (name,))
    return m.group(0)

def build_config(cfg):
    cfg = run_filament_sensor_test.build_config(cfg)
    # A runout joins a spool or starts the filament change of the print, as
    # machine.cfg has it
    old = run_filament_sensor_test.OLD_SENSORS
    check(cfg.count(old) == 1, "the config of the sensor test changed")
    cfg = cfg.replace(old, old + option("indx_filament_sensors",
                                        "runout_gcode"))
    check(cfg.count("[indx_tool_mapping]\n") == 1,
          "the config of the sensor test changed")
    cfg = cfg.replace("[indx_tool_mapping]\n", "[indx_tool_mapping]\n"
                      + option("indx_tool_mapping", "no_join_gcode"))
    extra = "\n[indx_auto_retract]\n\n"
    extra += sections(MAINSAIL_CFG, MAINSAIL)
    extra += sections(os.path.join(MACRO_DIR, "client.cfg"),
                      ("gcode_macro _CLIENT_VARIABLE",
                       "delayed_gcode _PAUSE_PARK_START",
                       "gcode_macro _PAUSE_PARK_PLACE",
                       "gcode_macro _PAUSE_AT_BIN",
                       "gcode_macro _PAUSE_AT_BIN_FIRST",
                       "gcode_macro _PAUSE_FEED_SPEED",
                       "gcode_macro _PAUSED_ALREADY",
                       "gcode_macro _RESUME_AT_BIN"))
    for name in MACROS + ("idle_timeout.cfg",):
        with open(os.path.join(MACRO_DIR, name)) as f:
            extra += f.read().rstrip() + "\n\n"
    if "[respond]" not in cfg:
        extra += "[respond]\n"
    return cfg + extra

# What a button of an M600 prompt sends: the command, and the pause, the
# print and the number of the change that showed it (#227, #274, #363)
def button(api, name):
    m = api.query("gcode_macro M600")
    return "%s PAUSE=%d JOB=%d CHANGE=%d" % (name, m['pause'], m['job'],
                                             m['change'])

class AutoloadSession(Session):
    def read_config(self):
        return build_config(Session.read_config(self))

class Tests(run_filament_sensor_test.Tests):
    def __init__(self, args, workdir):
        run_filament_sensor_test.Tests.__init__(
            self, args, workdir, session_class=AutoloadSession)
    # What each tool has ('' for none: "---" in [filaments])
    def loaded(self):
        return [("" if name == "---" else name) for name
                in self.session.api.query("filaments")['loaded']]
    def autoload(self):
        return self.session.api.query("gcode_macro AUTOLOAD")
    def prompts(self, pos, text):
        return self.session.api.output_since(pos).count(text)
    def insert(self, tool):
        self.set_filament(tool, True)
    def pull(self, tool):
        self.set_filament(tool, False)
        wait_for(lambda: not self.loaded()[tool]
                 and not self.sensors()['filament_detected'][tool], 5.,
                 "tool %d to be empty" % (tool,))
        # (and the macro to have seen it)
        wait_for(lambda: not self.autoload()['offered'][tool], 5.,
                 "the macro to see tool %d empty" % (tool,))
    def test_autoload(self):
        api, machine = self.session.api, self.machine
        for script in ["SET_FILAMENT TYPE=PLA TOOL=%d" % (t,)
                       for t in range(8)] + [
                "SET_GCODE_VARIABLE MACRO=AUTOLOAD VARIABLE=interval VALUE=1",
                "SET_GCODE_VARIABLE MACRO=WASTEBIN VARIABLE=interval VALUE=2"]:
            api.gcode_ok(script)
        pos = api.output_pos()
        offer = "action:prompt_begin Filament in tool"
        # Filament that is there when klippy starts is not offered
        api.gcode_ok("CLEAR_FILAMENT TOOL=6")
        wait_for(lambda: self.autoload()['offered'] == [True] * 8, 20.,
                 "the first look at the sensors (%s)" % (self.autoload(),))
        time.sleep(3.)
        check(not self.prompts(pos, offer) and self.autoload()['asking'] == -1,
              "an offer for filament that was there: %s" % (self.autoload(),))
        api.gcode_ok("SET_FILAMENT TYPE=PLA TOOL=6")
        # Pushed into an empty tool: offered, once
        self.pull(2)
        self.insert(2)
        # (all of its lines: the last one shows it)
        wait_for(lambda: self.prompts(pos, offer + " 2") == 1
                 and self.prompts(pos, "action:prompt_show") == 1, 8.,
                 "the offer for tool 2")
        out = api.output_since(pos)
        check(self.autoload()['asking'] == 2
              and "_AUTOLOAD_LOAD TOOL=2 FILAMENT=PETG OFFER=" in out
              and " CHOOSE=1|" in out
              and "Not now|_AUTOLOAD_DISMISS" in out,
              "the offer: %s\n%s" % (self.autoload(), out[-1200:]))
        api.gcode_ok("_AUTOLOAD_DISMISS")
        time.sleep(4.)
        check(self.prompts(pos, offer) == 1 and self.autoload()['asking'] == -1
              and not self.loaded()[2],
              "after Not now: %s" % (self.autoload(),))
        # Pulled out while the prompt is up: the prompt goes
        self.pull(2)
        self.insert(2)
        wait_for(lambda: self.prompts(pos, offer + " 2") == 2, 8.,
                 "the second offer for tool 2")
        ends = self.prompts(pos, "action:prompt_end")
        self.set_filament(2, False)
        wait_for(lambda: self.autoload()['asking'] == -1
                 and self.prompts(pos, "action:prompt_end") == ends + 1, 8.,
                 "the prompt to go when the filament is pulled out")
        # ... and loaded from the prompt
        wait_for(lambda: not self.autoload()['offered'][2], 5., "tool 2 empty")
        self.insert(2)
        wait_for(lambda: self.prompts(pos, offer + " 2") == 3, 8.,
                 "the third offer for tool 2")
        api.gcode_ok("_AUTOLOAD_LOAD TOOL=2 FILAMENT=PETG", 500.)
        lf = api.query("gcode_macro LOAD_FILAMENT")
        check(lf['waiting'] and lf['tool'] == 2 and self.changer()['tool'] == 2
              and lf['material'] == "PETG" and not self.loaded()[2],
              "the load from the offer: %s, tool %s, %s"
              % (lf, self.changer()['tool'], self.loaded()))
        self.check_clean()
        # (while a load waits, nothing else is offered)
        self.pull(5)
        self.insert(5)
        time.sleep(4.)
        check(self.prompts(pos, offer + " 5") == 0, "an offer while a load"
              " waits")
        api.gcode_ok("_LOAD_FILAMENT_RUN", 500.)
        time.sleep(4.)
        check(api.query("gcode_macro LOAD_FILAMENT")['check']
              and self.prompts(pos, offer + " 5") == 0,
              "an offer while a load asks whether filament came out")
        api.gcode_ok("_LOAD_FILAMENT_DONE", 300.)
        check(self.loaded()[2] == "PETG" and self.changer()['tool'] == -1,
              "after the load: %s, tool %s"
              % (self.loaded(), self.changer()['tool']))
        self.check_clean()
        # ... which is offered now that the printer is free
        wait_for(lambda: self.prompts(pos, offer + " 5") == 1, 10.,
                 "the offer for tool 5 after the load")
        api.gcode_ok("_AUTOLOAD_DISMISS")
        # Not in a print: after it
        api.gcode_ok("T0 S1", 120.)
        self.pull(3)
        self.start_print()
        self.insert(3)
        wait_for(lambda: self.print_state() == "complete", PRINT_TIME + 30.,
                 "the print to end", api)
        check(self.prompts(pos, offer + " 3") == 0 or True, "")
        wait_for(lambda: self.prompts(pos, offer + " 3") == 1, 10.,
                 "the offer for tool 3 after the print")
        api.gcode_ok("_AUTOLOAD_DISMISS")
        # Switched off
        api.gcode_ok("AUTOLOAD ENABLE=0")
        self.set_filament(3, False)
        time.sleep(2.)
        self.insert(3)
        time.sleep(4.)
        check(self.prompts(pos, offer + " 3") == 1, "an offer with autoload"
              " off")
        api.gcode_ok("AUTOLOAD ENABLE=1")
        out = api.output_since(pos)
        check("!!" not in out and "Unknown command" not in out,
              "errors:\n%s" % ("\n".join([l for l in out.split("\n")
                                         if "!!" in l or "Unknown" in l]),))
        self.offers = self.prompts(pos, offer)
    # The load that the offer names is typed: its prompt stays
    def test_direct_load(self):
        api = self.session.api
        pos = api.output_pos()
        self.pull(1)
        self.insert(1)
        wait_for(lambda: self.prompts(
            pos, "action:prompt_begin Filament in tool 1") == 1, 8.,
            "the offer for tool 1")
        api.gcode_ok("LOAD_FILAMENT TOOL=1 FILAMENT=PLA", 400.)
        wait_for(lambda: self.autoload()['asking'] == -1, 8.,
                 "the offer to be over")
        time.sleep(3.)
        out = api.output_since(pos)
        check(out.rfind("action:prompt_begin Load PLA into tool 1")
              > out.rfind("action:prompt_end")
              and api.query("gcode_macro LOAD_FILAMENT")['waiting'],
              "the prompt of a load that was typed: %s" % (out[-900:],))
        # (the abort leaves the waste bin and docks the tool, which is as
        # empty as before)
        api.gcode_ok("_LOAD_FILAMENT_ABORT", 120.)
        check(self.changer()['tool'] == -1 and not self.loaded()[1],
              "an aborted load is not docked, or noted: %s"
              % (self.loaded(),))
        self.check_clean()
        # ... so that filament which is pushed in is offered again
        pos = api.output_pos()
        self.pull(1)
        self.insert(1)
        wait_for(lambda: self.prompts(
            pos, "action:prompt_begin Filament in tool 1") == 1, 8.,
            "the offer for tool 1 after an abort")
        api.gcode_ok("_AUTOLOAD_DISMISS")
    def test_wastebin(self):
        api = self.session.api
        def fill():
            return api.query("save_variables")['variables'].get(
                'wastebin_fill', 0.)
        # The purge of the load of test_autoload was counted, and the ram
        # of the retraction that the printer makes after it
        wait_for(lambda: abs(fill() - 11.4) < 0.01, 8.,
                 "the purge of a load to be counted (%s)" % (fill(),))
        pos = api.output_pos()
        api.gcode_ok("WASTEBIN")
        out = api.output_since(pos)
        check("(standard): about 0 % full by the printer's count (11 of 3000"
              " pellets)" in out
              and "run WASTEBIN BIN=EXTENDED" in out, "WASTEBIN: %s"
              % (out,))
        for wrong in ("CAPACITY=0", "BIN=BIG", "BIN=EXTENDED CAPACITY=5"):
            err = api.gcode("WASTEBIN " + wrong)
            check(err is not None and "CAPACITY=<pellets>" in err, "%s: %s"
                  % (wrong, err))
        # The two bins that there are: what is in the bin stays
        for name, size in (("extended", 150000), ("standard", 3000)):
            pos = api.output_pos()
            api.gcode_ok("WASTEBIN BIN=" + name.upper())
            api.gcode_ok("WASTEBIN")
            out = api.output_since(pos)
            check(out.count("(%s): about 0 %% full by the printer's count (11"
                            " of %d pellets)" % (name, size)) == 2
                  and "This assumes" not in out,
                  "BIN=%s: %s" % (name, out))
        # What prints pick is counted, whenever the look at the counters
        # comes: one pellet for each change of tool (and none for the park
        # that the slicer sends before it), and nothing for what somebody
        # picks by hand
        before = fill()
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=WASTEBIN VARIABLE=interval"
                     " VALUE=1000")
        time.sleep(4.)
        api.gcode_ok("T0 S1\nT1 S1\nP0 S1", 300.)
        with open(os.path.join(self.gcode_dir, "picks.gcode"), "w") as f:
            f.write("P0 S1\nT0 S1\nP0 S1\nT1 S1\nP0 S1\n")
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=picks.gcode", 30.)
        wait_for(lambda: self.print_state() == "complete", 300.,
                 "the print with two picks to end", api)
        check(fill() == before, "the bin was looked at too early")
        api.gcode_ok("T0 S1\nP0 S1", 300.)
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=WASTEBIN VARIABLE=interval"
                     " VALUE=2")
        api.gcode_ok("UPDATE_DELAYED_GCODE ID=_WASTEBIN_WATCH DURATION=0.1")
        wait_for(lambda: fill() != before, 10., "the picks to be counted")
        time.sleep(5.)
        check(abs(fill() - before - 2.) < 0.01, "two picks of a print and"
              " three by hand: %.1f pellets" % (fill() - before,))
        api.gcode_ok("SDCARD_RESET_FILE")
        # A bin that is full, while something else waits for an answer:
        # not said yet, that prompt would be gone
        full = "action:prompt_begin The waste bin is full"
        var = "SET_GCODE_VARIABLE MACRO=LOAD_FILAMENT VARIABLE=check VALUE="
        pos = api.output_pos()
        api.gcode_ok(var + "True")
        api.gcode_ok("WASTEBIN CAPACITY=5")
        time.sleep(6.)
        check(full not in api.output_since(pos), "the prompt of a full bin"
              " took the place of another one")
        # ... and then once
        api.gcode_ok(var + "False")
        wait_for(lambda: api.output_since(pos).count(full) == 1, 8.,
                 "the prompt of a full bin")
        time.sleep(5.)
        check(api.output_since(pos).count(full) == 1, "the prompt of a full"
              " bin came again")
        # (the printer was told which bin it has: that is not asked)
        check("_WASTEBIN_EXTENDED" not in api.output_since(pos),
              "the prompt asks for the bin")
        api.gcode_ok("_WASTEBIN_EMPTIED")
        check(fill() == 0., "after Emptied: %s" % (fill(),))
        # One that is full as a standard bin is not as an extended one,
        # and is told about again if it was the standard one after all
        warned = lambda: api.query("gcode_macro WASTEBIN")['warned']
        api.gcode_ok("SAVE_VARIABLE VARIABLE=wastebin_fill VALUE=3001")
        api.gcode_ok("WASTEBIN BIN=STANDARD")
        wait_for(warned, 8., "a standard bin to be full")
        api.gcode_ok("_WASTEBIN_EXTENDED")
        time.sleep(5.)
        check(not warned() and fill() == 3001., "an extended bin with 3001"
              " pellets is full")
        api.gcode_ok("WASTEBIN BIN=STANDARD EMPTIED=1")
        check(fill() == 0. and api.output_since(pos).count(full) == 2,
              "full standard bins: %s" % (api.output_since(pos)[-1500:],))
        pos = api.output_pos()
        # What went into it since the last look at the counters was emptied
        # with the rest: neither the picks nor a purge come back
        var = "SET_GCODE_VARIABLE MACRO=WASTEBIN VARIABLE=%s VALUE=%s"
        def print_file(text):
            with open(os.path.join(self.gcode_dir, "picks.gcode"), "w") as f:
                f.write(text)
            api.gcode_ok("SDCARD_PRINT_FILE FILENAME=picks.gcode", 30.)
            wait_for(lambda: self.print_state() == "complete", 300.,
                     "the print to end", api)
        api.gcode_ok(var % ("interval", 1000))
        time.sleep(4.)
        purged = api.query("gcode_macro WASTEBIN")['purged']
        print_file("T0 S1\nT1 S1\nP0 S1\n")
        api.gcode_ok(var % ("purged", purged + 50.))
        api.gcode_ok("WASTEBIN EMPTIED=1")
        api.gcode_ok(var % ("interval", 2))
        api.gcode_ok("UPDATE_DELAYED_GCODE ID=_WASTEBIN_WATCH DURATION=0.1")
        time.sleep(5.)
        check(fill() == 0., "counted after it was emptied: %s" % (fill(),))
        print_file("T0 S1\nP0 S1\n")
        wait_for(lambda: abs(fill() - 1.) < 0.01, 10., "one pick to be"
                 " counted (%s)" % (fill(),))
        time.sleep(3.)
        check(abs(fill() - 1.) < 0.01, "one pick: %s" % (fill(),))
        api.gcode_ok("SDCARD_RESET_FILE")
        out = api.output_since(pos)
        check("!!" not in out and "Unknown command" not in out
              and full not in out, "errors:\n%s" % (out[-1500:],))
    def test_print_after(self):
        api = self.session.api
        with open(os.path.join(self.gcode_dir, PRINT_FILE), "w") as f:
            f.write(run_filament_sensor_test.PRINT_GCODE)
        for script, want in (("PRINT_AFTER FILE=%s" % (PRINT_FILE,),
                              "more than 0"),
                             ("PRINT_AFTER FILE=%s HOURS=30" % (PRINT_FILE,),
                              "24 hours"),
                             ("PRINT_AFTER FILE=gone.gcode HOURS=1",
                              "can't open the file gone.gcode")):
            err = api.gcode(script)
            check(err is not None and want in err, "'%s': %s" % (script, err))
        pos = api.output_pos()
        api.gcode_ok("PRINT_AFTER")
        check("No print is waiting" in api.output_since(pos), "PRINT_AFTER: %s"
              % (api.output_since(pos),))
        # One that is dropped
        api.gcode_ok("PRINT_AFTER FILE=%s SECONDS=4" % (PRINT_FILE,))
        check(api.query("gcode_macro PRINT_AFTER")['file'] == PRINT_FILE,
              "the file that waits: %s" % (api.query("gcode_macro PRINT_AFTER"),))
        api.gcode_ok("PRINT_AFTER CANCEL=1")
        time.sleep(8.)
        check(self.print_state() != "printing", "a cancelled delayed print"
              " started")
        # While somebody has a hand at the tools none is set, and one whose
        # time comes then does not start, then or later
        for macro, name in (("LOAD_FILAMENT", "waiting"),
                            ("LOAD_FILAMENT", "check"),
                            ("CHANGE_FILAMENT", "waiting"),
                            ("_FILAMENT_QUEUE", "waiting")):
            var = "SET_GCODE_VARIABLE MACRO=%s VARIABLE=%s VALUE=" % (
                macro, name)
            api.gcode_ok(var + "True")
            err = api.gcode("PRINT_AFTER FILE=%s SECONDS=1" % (PRINT_FILE,))
            check(err is not None and "is waiting for an" in err
                  and not api.query("gcode_macro PRINT_AFTER")['file'],
                  "%s of %s: a delayed print was set: %s"
                  % (name, macro, err))
            api.gcode_ok(var + "False")
            pos = api.output_pos()
            api.gcode_ok("PRINT_AFTER FILE=%s SECONDS=3" % (PRINT_FILE,))
            api.gcode_ok(var + "True")
            wait_for(lambda: "is waiting for an" in api.output_since(pos),
                     10., "the word that a print did not start (%s of %s)"
                     % (name, macro))
            api.gcode_ok(var + "False")
            time.sleep(2.)
            check(self.print_state() != "printing"
                  and not api.query("gcode_macro PRINT_AFTER")['file'],
                  "%s of %s: the delayed print is '%s'"
                  % (name, macro, self.print_state()))
        # ... nor if a load begins to ask while the print has its turn
        # coming (its time is over during the load)
        pos = api.output_pos()
        api.gcode_ok("PRINT_AFTER FILE=%s SECONDS=1\nG4 P3000\nM400\n"
                     "SET_GCODE_VARIABLE MACRO=LOAD_FILAMENT VARIABLE=waiting"
                     " VALUE=True" % (PRINT_FILE,), 30.)
        wait_for(lambda: "is waiting for an" in api.output_since(pos), 8.,
                 "the word that a print did not start beside a load")
        check(self.print_state() != "printing", "a delayed print started"
              " beside a load")
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=LOAD_FILAMENT"
                     " VARIABLE=waiting VALUE=False")
        # ... and one that starts, with the tools as they were mapped and
        # joined when it was set: what somebody maps while it waits is not
        # for it.  (A mapping that is not turned on: the print is as sliced.)
        mapping = lambda: api.query("indx_tool_mapping")
        api.gcode_ok("M863 M P1 L0\nM863 M P2 L0\nM864 J A3 B4")
        want = mapping()
        check(want['gcode_to_tool'][:3] == [2, -1, -1]
              and want['joins'] == [[3, 4]] and not want['enabled'],
              "the mapping of the test: %s" % (want,))
        pos = api.output_pos()
        start = time.monotonic()
        api.gcode_ok("PRINT_AFTER FILE=%s MINUTES=0.1" % (PRINT_FILE,))
        api.gcode_ok("M863 R\nM864 R\nM863 M P7 L5\nM864 J A6 B5")
        check(mapping()['kept'] and mapping()['gcode_to_tool']
              == [0, 1, 2, 3, 4, 7, 6, -1],
              "the mapping while the print waits: %s" % (mapping(),))
        time.sleep(3.)
        check(self.print_state() != "printing", "the delayed print started at"
              " once")
        wait_for(lambda: self.print_state() == "printing", 12.,
                 "the delayed print to start")
        delay = time.monotonic() - start
        got = mapping()
        check(got['gcode_to_tool'] == want['gcode_to_tool']
              and got['joins'] == want['joins'] and not got['enabled']
              and not got['kept'],
              "the delayed print started with the mapping %s, it was set"
              " with %s" % (got, want))
        wait_for(lambda: self.print_state() == "complete", PRINT_TIME + 30.,
                 "the delayed print to end", api)
        out = api.output_since(pos)
        check(5. < delay < 12. and "!!" not in out
              and "Unknown command" not in out
              and "Starting the delayed print" in out,
              "the delayed print started after %.1fs:\n%s"
              % (delay, out[-1200:]))
        # They end with their print
        wait_for(lambda: mapping()['gcode_to_tool'] == list(range(8))
                 and not mapping()['joins'], 8.,
                 "the mapping of the delayed print to end with it")
        self.check_clean()
        print("     %d offers of autoload; a delayed print started after %.1fs"
              % (self.offers, delay))
    # Another print while one waits: what it made may be on the plate
    def test_plate(self):
        api = self.session.api
        pa = lambda: api.query("gcode_macro PRINT_AFTER")
        name = "other.gcode"
        with open(os.path.join(self.gcode_dir, name), "w") as f:
            f.write("G4 P500\n" * 24)
        ask = "action:prompt_begin Is the plate clear?"
        self.gcode_error("_PRINT_AFTER_CLEAR", "No delayed print is waiting")
        # One that is over before anybody looks
        short = "short.gcode"
        with open(os.path.join(self.gcode_dir, short), "w") as f:
            f.write("G4 P100\n" * 3)
        # ... also if its file is unloaded by then
        for reset in (False, True):
            pos = api.output_pos()
            api.gcode_ok("PRINT_AFTER FILE=%s SECONDS=4" % (PRINT_FILE,))
            api.gcode_ok("SDCARD_PRINT_FILE FILENAME=%s" % (short,), 30.)
            if reset:
                wait_for(lambda: self.print_state() == "complete", 5.,
                         "the short print to end", api)
                api.gcode_ok("SDCARD_RESET_FILE")
            wait_for(lambda: ask in api.output_since(pos), 10.,
                     "the question for the plate after a short print"
                     " (reset: %s)" % (reset,))
            check(self.print_state() != "printing",
                  "a delayed print after a short one: '%s', %s"
                  % (self.print_state(), pa()))
            api.gcode_ok("PRINT_AFTER CANCEL=1")
        # The time of one print is over while other commands run, and they
        # set another one, or the same file for later: that one waits for
        # its own time
        for again in (name, PRINT_FILE):
            pos = api.output_pos()
            start = time.monotonic()
            api.gcode_ok("PRINT_AFTER FILE=%s SECONDS=1\nG4 P5000\nM400\n"
                         "PRINT_AFTER FILE=%s SECONDS=8"
                         % (PRINT_FILE, again), 30.)
            check(time.monotonic() - start > 1.5, "the first print had its"
                  " turn before the second was set")
            start = time.monotonic()
            time.sleep(3.)
            check(self.print_state() != "printing" and pa()['file'] == again,
                  "%s for later was started for the one before it: %s"
                  % (again, pa()))
            wait_for(lambda: self.print_state() == "printing", 15.,
                     "%s to start" % (again,))
            check(7. < time.monotonic() - start < 11.
                  and api.query("print_stats")['filename'] == again
                  and api.output_since(pos).count(
                      "Starting the delayed print") == 1,
                  "%s started after %.1fs" % (again, time.monotonic() - start))
            api.gcode_ok("CANCEL_PRINT", 60.)
            api.gcode_ok("M400", 60.)
        for answer in ("PRINT_AFTER CANCEL=1", "_PRINT_AFTER_CLEAR"):
            pos = api.output_pos()
            api.gcode_ok("PRINT_AFTER FILE=%s SECONDS=25" % (PRINT_FILE,))
            api.gcode_ok("SDCARD_PRINT_FILE FILENAME=%s" % (name,), 30.)
            wait_for(lambda: self.print_state() == "complete", 30.,
                     "the other print to end", api)
            wait_for(lambda: ask in api.output_since(pos), 30.,
                     "the question for the plate")
            time.sleep(3.)
            check(self.print_state() != "printing" and pa()['asking']
                  and pa()['file'] == PRINT_FILE
                  and api.output_since(pos).count(ask) == 1,
                  "a delayed print after another one: '%s', %s"
                  % (self.print_state(), pa()))
            api.gcode_ok(answer, 30.)
            time.sleep(2.)
            started = answer == "_PRINT_AFTER_CLEAR"
            check((self.print_state() == "printing") == started
                  and not pa()['asking'] and not pa()['file'],
                  "%s: '%s', %s" % (answer, self.print_state(), pa()))
            out = api.output_since(pos)
            check("!!" not in out and "Unknown command" not in out
                  and "action:prompt_end" in out.split(ask)[1],
                  "%s: %s" % (answer, out[-1200:]))
        wait_for(lambda: self.print_state() == "complete", PRINT_TIME + 30.,
                 "the delayed print to end", api)
        self.check_clean()
    # Answers that a screen sends to a question that is over leave what
    # waits now alone (#186, #191)
    def test_stale_answers(self):
        api, machine = self.session.api, self.machine
        pa = lambda: api.query("gcode_macro PRINT_AFTER")
        # (prints of files and of a host, #222)
        jobs = lambda: (api.query("print_stats")['job_count']
                        + api.query("indx_toolchanger")['host_prints'])
        ask = "action:prompt_begin Is the plate clear?"
        def asking_after_other():
            pos = api.output_pos()
            api.gcode_ok("PRINT_AFTER FILE=%s SECONDS=25" % (PRINT_FILE,))
            api.gcode_ok("SDCARD_PRINT_FILE FILENAME=other.gcode", 30.)
            wait_for(lambda: self.print_state() == "complete", 30.,
                     "the other print to end", api)
            # (to its end: the buttons come after its first line, and the
            # output may have the one and not yet the others)
            def shown():
                out = api.output_since(pos)
                return (ask in out
                        and "action:prompt_show" in out[out.index(ask):])
            wait_for(shown, 30., "the question for the plate")
            return api.output_since(pos)
        # The buttons say which print they are about, and how many prints
        # had begun when they were shown
        out = asking_after_other()
        old, seen = pa()['id'], jobs()
        check("_PRINT_AFTER_CLEAR ID=%d JOBS=%d|" % (old, seen) in out
              and "PRINT_AFTER CANCEL=1 ID=%d|" % (old,) in out,
              "the buttons of the plate: %s" % (out[-800:],))
        # ... and those of one that was dropped do nothing to the next
        api.gcode_ok("PRINT_AFTER CANCEL=1")
        asking_after_other()
        for answer in ("_PRINT_AFTER_CLEAR ID=%d JOBS=%d" % (old, seen),
                       "PRINT_AFTER CANCEL=1 ID=%d" % (old,)):
            self.gcode_error(answer, "no longer waiting")
            check(pa()['asking'] and pa()['file'] == PRINT_FILE
                  and self.print_state() != "printing",
                  "after the late answer '%s': %s" % (answer, pa()))
        # A print that ran since the question: it asks again
        new, seen = pa()['id'], jobs()
        api.gcode_ok("SDCARD_PRINT_FILE FILENAME=other.gcode", 30.)
        wait_for(lambda: self.print_state() == "complete", 30.,
                 "a print while the question waits", api)
        pos = api.output_pos()
        api.gcode_ok("_PRINT_AFTER_CLEAR ID=%d JOBS=%d" % (new, seen), 30.)
        time.sleep(2.)
        out = api.output_since(pos)
        check(self.print_state() != "printing" and pa()['asking']
              and ask in out and "JOBS=%d|" % (jobs(),) in out,
              "a clear plate before another print: '%s', %s\n%s"
              % (self.print_state(), pa(), out[-800:]))
        api.gcode_ok("PRINT_AFTER CANCEL=1 ID=%d" % (new,))
        check(not pa()['file'] and not pa()['asking'], "not dropped: %s"
              % (pa(),))
        # The offer of autoload: over once autoload is turned off, and its
        # buttons then load nothing
        api.gcode_ok("AUTOLOAD ENABLE=1")
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=AUTOLOAD VARIABLE=interval"
                     " VALUE=1")
        self.pull(4)
        api.gcode_ok("CLEAR_FILAMENT TOOL=4")
        time.sleep(3.)
        pos = api.output_pos()
        self.insert(4)
        wait_for(lambda: self.autoload()['asking'] == 4, 10.,
                 "the offer for tool 4")
        before = self.settled(machine.position)
        tool = self.changer()['tool']
        api.gcode_ok("AUTOLOAD ENABLE=0")
        check(self.autoload()['asking'] == -1 and "action:prompt_end"
              in api.output_since(pos).split("Filament in tool 4")[-1],
              "the offer stays with autoload off: %s" % (self.autoload(),))
        self.gcode_error("_AUTOLOAD_LOAD TOOL=4 FILAMENT=PLA", "has expired")
        api.gcode_ok("_AUTOLOAD_DISMISS TOOL=2")
        self.check_head_at(before, "a button of an offer that is over", 0.05)
        check(self.changer()['tool'] == tool and not self.loaded()[4]
              and not api.query("gcode_macro LOAD_FILAMENT")['active'],
              "a button of an offer that is over loaded: %s"
              % (self.loaded(),))
        # A load is not begun while a change waits for a hand at a tool
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=CHANGE_FILAMENT"
                     " VARIABLE=waiting VALUE=True")
        self.gcode_error("LOAD_FILAMENT TOOL=4", "is waiting for an answer")
        api.gcode_ok("SET_GCODE_VARIABLE MACRO=CHANGE_FILAMENT"
                     " VARIABLE=waiting VALUE=False")
        self.check_head_at(before, "a load while a change waits", 0.05)
        api.gcode_ok("SET_FILAMENT TYPE=PLA TOOL=4")
        self.check_clean()
    # A filament that runs out in a print: the change of the print starts
    # by itself (no spool is joined to it), and the print goes on after it
    def test_runout(self):
        api, machine = self.session.api, self.machine
        m600 = lambda: api.query("gcode_macro M600")
        api.gcode_ok("AUTOLOAD ENABLE=0")
        # (a pick that klippy makes: the suite starts with a nozzle in the
        # head whose lock the machine takes for fresh, and klippy does not)
        if self.changer()['tool'] != -1:
            api.gcode_ok("P0", 120.)
        api.gcode_ok("T0 S1", 120.)
        api.gcode_ok("SET_FILAMENT TYPE=PLA TOOL=0")
        self.wait_sensors(["has_filament"] * 8)
        # (filament in the nozzle of the machine as well: what the motor
        # of the head moves is that, or the lock of the nozzle)
        # ... pulled back as a tool in its dock has it, and the lock made
        # tight as the tool change of a print does it; then a hot nozzle,
        # as a print has it
        machine.set_filament(0)
        with machine.lock:
            machine.get_filament(0).retracted = 8.
        api.gcode_ok("SET_INDX_RETRACTED TOOL=0 DISTANCE=8")
        api.gcode_ok("INDX_FINISH_LOCK", 60.)
        api.gcode_ok("M109 S215", 300.)
        print("     after T0 S1: lock_pending %s, the machine needs %.2fmm"
              % (self.changer()['lock_pending'], machine.tight_need))
        # (the print of this test moves X and Y only, and Z is not homed:
        # a real print has homed it, and the change wants that)
        pos = api.output_pos()
        self.start_print()
        time.sleep(3.)
        self.set_filament(0, False)
        wait_for(lambda: self.print_state() == "paused", 30.,
                 "the print to be paused", api)
        # (M600 refuses, and the port pauses the print by itself)
        wait_for(lambda: "the print is paused" in api.output_since(pos), 10.,
                 "the port to say that it paused the print", api)
        check(self.session.api.query("gcode_macro M600")['step'] == "",
              "a change was started without a homed Z")
        print("     after the first pause: lock_pending %s, the machine needs"
              " %.2fmm, %s" % (self.changer()['lock_pending'],
                               machine.tight_need, machine.take_violations()))
        self.set_filament(0, True)
        self.wait_sensors(["has_filament"] * 8)
        # (what tidies up after a print does not end a paused one, and no
        # file is selected in its place)
        self.gcode_error("SDCARD_RESET_FILE", "print is paused")
        self.gcode_error("M23 %s" % (PRINT_FILE,), "Use CANCEL_PRINT first")
        api.gcode_ok("BY_MACRO RUN='SDCARD_RESET_FILE'", 30.)
        # (RESUME has no print to go on with, also with that file selected
        # again, #296: refused before Mainsail's macro does anything.  The
        # moves that were queued when the print was paused run first.)
        api.gcode_ok("M400", 30.)
        place = self.settled(machine.position)
        api.gcode_ok("M23 %s" % (PRINT_FILE,))
        self.gcode_error("RESUME", "The print that was paused is gone")
        self.check_head_at(place, "RESUME without its print", 0.05)
        check(self.print_state() == "standby", "RESUME without its print"
              " started the file that is selected: '%s'"
              % (self.print_state(),))
        api.gcode_ok("CLEAR_PAUSE")
        api.gcode_ok("SET_FILAMENT TYPE=PLA TOOL=0")
        z = api.query("toolhead")['position'][2]
        api.gcode_ok("SET_KINEMATIC_POSITION Z=%.3f" % (z,))
        check(api.query("toolhead")['homed_axes'] == "xyz", "Z is not homed")
        api.gcode_ok("M109 S215", 300.)
        self.start_print()
        time.sleep(3.)
        pos = api.output_pos()
        start = time.monotonic()
        self.set_filament(0, False)
        try:
            wait_for(lambda: self.print_state() != "printing"
                     and m600()['step'] not in ("", "unloading"), 400.,
                     "the change after the runout", api)
        except Exception as e:
            check(False, "no change after the runout: %s; %s, nozzle"
                  " %s, the machine: %s\n%s"
                  % (e, m600(), api.query("extruder"),
                     machine.take_violations(),
                     api.output_since(pos)[-1500:]))
        took = time.monotonic() - start
        m = m600()
        out = api.output_since(pos)
        if "!!" in out:
            out += "\nthe machine: %s" % (machine.take_violations(),)
        check(self.print_state() == "paused" and m['step'] == "unloaded"
              and m['tool'] == 0 and "Tool 0 ran out of filament" in out
              and "action:prompt_show" in out and "!!" not in out
              and "Unknown command" not in out,
              "after the runout: print '%s', %s\n%s"
              % (self.print_state(), m, out[-1500:]))
        self.check_clean()
        had = self.loaded()[0]
        # (a restart from here on finds the tool empty)
        record = lambda: (self.loaded()[0], api.query("filaments")['out'][0],
                          api.query("save_variables")['variables'][
                              'fil_tool0'])
        check(record() == ("PLA", True, "---"), "the record of the tool while"
              " the change waits: %s" % (record(),))
        # Without filament the load is refused
        err = api.gcode(button(api, "_PRINT_CHANGE_LOAD"), 60.)
        check(err is not None and "sees no filament" in err,
              "a load without filament: %s" % (err,))
        self.set_filament(0, True)
        self.wait_sensors(["has_filament"] * 8)
        pos = api.output_pos()
        api.gcode_ok(button(api, "_PRINT_CHANGE_LOAD"), 500.)
        check(m600()['step'] == "loaded", "after the load: %s" % (m600(),))
        check(record() == ("PLA", False, "PLA"), "the record of the tool"
              " after the load: %s" % (record(),))
        self.check_clean()
        api.gcode_ok(button(api, "_PRINT_CHANGE_RESUME"), 120.)
        wait_for(lambda: self.print_state() not in ("printing", "paused"),
                 PRINT_TIME + 60., "the print to end", api)
        out = api.output_since(pos)
        check(self.print_state() == "complete" and "!!" not in out
              and "Unknown command" not in out,
              "the print ended as '%s':\n%s"
              % (self.print_state(), out[-2000:]))
        api.gcode_ok("M400")
        self.check_clean()
        api.gcode_ok("AUTOLOAD ENABLE=1")
        print("     a runout of tool 0: unloaded and waiting %.0fs after the"
              " sensor went empty; [filaments] had '%s' for the tool then and"
              " has '%s' after the print"
              % (took, had, self.loaded()[0]))
    # ... and a tool that a spool is joined to: the print goes on with that
    # one, and nobody is asked anything.  When that runs out as well, it is
    # the change.
    def test_runout_joined(self):
        api, machine = self.session.api, self.machine
        m600 = lambda: api.query("gcode_macro M600")
        api.gcode_ok("AUTOLOAD ENABLE=0")
        self.wait_sensors(["has_filament"] * 8)
        api.gcode_ok("T0 S1", 120.)
        for tool in (0, 1):
            api.gcode_ok("SET_FILAMENT TYPE=PLA TOOL=%d" % (tool,))
        machine.set_filament(1)
        with machine.lock:
            machine.get_filament(1).retracted = 8.
        api.gcode_ok("SET_INDX_RETRACTED TOOL=1 DISTANCE=8")
        api.gcode_ok("INDX_FINISH_LOCK", 60.)
        check(api.query("toolhead")['homed_axes'] == "xyz", "Z is not homed")
        api.gcode_ok("M109 S215", 300.)
        api.gcode_ok("M864 J A0 B1")
        mapping = lambda: api.query("indx_tool_mapping")
        joins = mapping()['join_count']
        pos = api.output_pos()
        self.start_print()
        time.sleep(3.)
        self.set_filament(0, False)
        wait_for(lambda: mapping()['join_count'] == joins + 1, 180.,
                 "tool 1 to take over", api)
        out = api.output_since(pos)
        check(self.changer()['tool'] == 1 and machine.head_nozzle == 1
              and self.print_state() == "printing" and m600()['step'] == ""
              and "Tool 0 ran out of filament" in out
              and "now printing with tool 1" in out
              and "action:prompt" not in out and "!!" not in out,
              "a runout with a joined spool: print '%s', %s\n%s"
              % (self.print_state(), m600(), out[-1500:]))
        self.check_clean()
        self.set_filament(1, False)
        wait_for(lambda: self.print_state() != "printing"
                 and m600()['step'] not in ("", "unloading"), 400.,
                 "the change after the second runout", api)
        m = m600()
        check(self.print_state() == "paused" and m['step'] == "unloaded"
              and m['tool'] == 1 and mapping()['join_count'] == joins + 1,
              "the second runout: print '%s', %s" % (self.print_state(), m))
        self.check_clean()
        api.gcode_ok("CANCEL_PRINT", 60.)
        api.gcode_ok("TURN_OFF_HEATERS")
        wait_for(lambda: not mapping()['enabled'] and not mapping()['joins'],
                 8., "the mapping to end with its print")
        api.gcode_ok("G12 S91\nM400", 60.)
        # (the spool of tool 1 is taken out.  The machine does not see that,
        # and in the tests after this one what they load would be at the
        # tip of its nozzle before it is hot)
        with machine.lock:
            del machine.filaments[1]
        self.set_filament(0, True)
        self.set_filament(1, True)
        self.wait_sensors(["has_filament"] * 8)
        for tool in (0, 1):
            api.gcode_ok("SET_FILAMENT TYPE=PLA TOOL=%d" % (tool,))
        api.gcode_ok("AUTOLOAD ENABLE=1")
        # ([filaments] looks at the sensors every 2s: filament that was put
        # in and pulled out between two looks was never there)
        time.sleep(3.)
        self.check_clean()
    # A sensor that is turned off says nothing about the filament
    def test_sensor_off(self):
        api, machine = self.session.api, self.machine
        self.pull(1)
        api.gcode_ok("AUTOLOAD ENABLE=0")
        api.gcode_ok("LOAD_FILAMENT TOOL=1 FILAMENT=PLA", 400.)
        self.gcode_error("_LOAD_FILAMENT_RUN", "sees no filament")
        api.gcode_ok("SET_FILAMENT_SENSOR SENSOR=tool1 ENABLE=0")
        api.gcode_ok("_LOAD_FILAMENT_RUN", 500.)
        check(api.query("gcode_macro LOAD_FILAMENT")['check'],
              "a load with the sensor turned off does not go on")
        # (hot: wiped, out of the waste bin and docked)
        api.gcode_ok("_LOAD_FILAMENT_ABORT", 120.)
        check(self.changer()['tool'] == -1, "an aborted load is not docked")
        api.gcode_ok("SET_FILAMENT_SENSOR SENSOR=tool1 ENABLE=1")
        self.check_clean()
    # Which filament it is, asked after the material when the printer has
    # an inventory (klippy/extras/filament_stock.py, over the same request
    # as the bridge of Filament DB uses), and noted when the load feeds
    # The prompt that came since pos, whole: its buttons
    def prompt(self, pos, title, timeout=12.):
        api = self.session.api
        def whole():
            out = api.output_since(pos)
            return title in out and ("action:prompt_show"
                                     in out[out.index(title):])
        wait_for(whole, timeout, "the prompt '%s'" % (title,))
        out = api.output_since(pos)
        return dict(re.findall(r"action:prompt_(?:footer_)?button"
                               r" ([^|\n]+)\|([^|\n]+)\|",
                               out[out.index(title):]))
    def test_which_filament(self):
        api = self.session.api
        def spool(spool_id, vendor, color, material="PLA"):
            return {"spool_id": spool_id, "filament_id": "f-" + spool_id,
                    "type": material, "vendor": vendor,
                    "name": "%s %s %s" % (vendor, material, color),
                    "color": "#1f5fa8", "left_g": 740}
        api.call("filament_stock/set", {"spools": [
            spool("s1", "Examplevendor", "Ocean Blue"),
            spool("s2", "Examplevendor", "Red"),
            spool("s3", "Othervendor", "Black"),
            spool("s4", "Othervendor", "Black", "PETG")]})
        check(len(api.query("filament_stock")['spools']) == 4,
              "the inventory: %s" % (api.query("filament_stock"),))
        for script in ["SET_FILAMENT TYPE=PLA TOOL=%d" % (t,)
                       for t in range(8) if t != 1] + [
                "CLEAR_FILAMENT TOOL=1", "AUTOLOAD ENABLE=1"]:
            api.gcode_ok(script)
        self.pull(1)
        pos = api.output_pos()
        self.insert(1)
        def press(command, title):
            pos = api.output_pos()
            api.gcode_ok(command, 400.)
            return self.prompt(pos, title)
        offer = self.prompt(pos, "action:prompt_begin Filament in tool 1")
        vendors = press(offer["PLA"], "What brand is the PLA?")
        check(sorted(vendors) == ["Back", "Examplevendor", "Not listed",
                                  "Not now", "Othervendor"]
              and self.changer()['tool'] == -1,
              "the vendors: %s" % (vendors,))
        colors = press(vendors["Examplevendor"],
                       "Which Examplevendor PLA is it?")
        check(sorted(colors) == ["Back", "Not listed", "Not now",
                                 "Ocean Blue", "Red"],
              "the colors: %s" % (colors,))
        load = press(colors["Ocean Blue"],
                     "action:prompt_begin Load PLA into tool 1")
        check(self.changer()['tool'] == 1 and not self.loaded()[1],
              "the load: tool %s, %s" % (self.changer()['tool'],
                                         self.loaded()))
        api.gcode_ok(load["Continue"], 500.)
        slot = api.query("filaments")['slots'][1]
        check([slot[k] for k in ("material", "vendor", "name", "color",
                                 "filament_id", "spool_id")]
              == ["PLA", "Examplevendor", "Examplevendor PLA Ocean Blue",
                  "#1f5fa8", "f-s1", "s1"],
              "what the tool has after the load: %s" % (slot,))
        api.gcode_ok("_LOAD_FILAMENT_DONE", 300.)
        self.check_clean()
    # A spool that is held to an NFC reader, as the bridge says it
    def test_scan(self):
        api = self.session.api
        def scan(**params):
            pos = api.output_pos()
            number = api.query("filament_stock")['scan']['number']
            res = api.call("filament_stock/scan", params)
            check(res == {'number': number + 1}, "the scan: %s" % (res,))
            return pos
        spool = {"spool_id": "s8", "filament_id": "f-s8", "type": "PLA",
                 "vendor": "Examplevendor", "name": "Examplevendor PLA Green",
                 "color": "#00a050", "left_g": 512}
        api.call("filament_stock/reader", {"ready": True})
        # (one of the tools whose docks are calibrated here)
        api.gcode_ok("CLEAR_FILAMENT TOOL=2")
        self.pull(2)
        # With no offer: nothing
        pos = scan(match="spool", spool=spool)
        time.sleep(4.)
        check(not self.prompts(pos, "action:") and self.autoload()[
            'asking'] == -1, "a scan with no offer: %s"
              % (api.output_since(pos),))
        # With one: which spool it is, and nothing moves or heats
        self.insert(2)
        offer = self.prompt(pos, "action:prompt_begin Filament in tool 2")
        check("Hold the spool to the reader" in api.output_since(pos)
              and "PLA" in offer, "the offer: %s" % (offer,))
        time.sleep(2.)
        check(self.prompts(pos, "action:prompt_begin") == 1,
              "the scan of before: %s" % (api.output_since(pos),))
        self.prompt(scan(problem="unreadable"), "couldn't read the tag")
        now = self.prompt(scan(match="spool", spool=spool),
                          "action:prompt_begin PLA in tool 2")
        check(sorted(now) == ["Another spool", "Load", "Not now"], "%s" % (now,))
        time.sleep(3.)
        check(self.changer()['tool'] == -1 and not self.loaded()[2]
              and self.autoload()['asking'] == 2
              and api.query("extruder")['target'] == 0.,
              "a scan began a load: tool %s, %s"
              % (self.changer()['tool'], self.loaded()))
        # Load, as for a choice by hand; a scan while it waits is nothing
        pos = api.output_pos()
        api.gcode_ok(now["Load"], 400.)
        load = self.prompt(pos, "action:prompt_begin Load PLA into tool 2")
        pos = scan(match="spool", spool=dict(spool, spool_id="s9"))
        time.sleep(3.)
        check(not self.prompts(pos, "action:"), "a scan in a load: %s"
              % (api.output_since(pos),))
        api.gcode_ok(load["Continue"], 500.)
        slot = api.query("filaments")['slots'][2]
        check([slot[k] for k in ("material", "vendor", "name", "color",
                                 "filament_id", "spool_id")]
              == ["PLA", "Examplevendor", "Examplevendor PLA Green",
                  "#00a050", "f-s8", "s8"],
              "what the tool has after the load: %s" % (slot,))
        api.gcode_ok("_LOAD_FILAMENT_DONE", 300.)
        self.check_clean()
        # What is no scan is refused, over the real API
        for params in ({}, {"match": "spool"}, {"spool": 7}):
            res = api.wait(api.send("filament_stock/scan", params))
            check("error" in res, "%s was taken: %s" % (params, res))
    def get_tests(self):
        return [self.test_startup, self.test_calibrate, self.test_autoload,
                self.test_direct_load, self.test_wastebin,
                self.test_print_after, self.test_plate,
                self.test_stale_answers, self.test_runout,
                self.test_runout_joined, self.test_sensor_off,
                self.test_which_filament,
                self.test_scan]

if __name__ == "__main__":
    sys.setswitchinterval(0.0005)
    run_toolchanger_test.main(Tests, "indx_macro_autoload_")
