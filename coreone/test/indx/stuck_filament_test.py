#!/usr/bin/env python3
# Filament that is stuck in a print ([indx_stuck_filament],
# klippy/extras/indx_stuck_filament.py), with the load cell and the
# extruder played to it:
#
# - a filament that was held by hand on the first printer (2026-12-25) is
#   found within half a second, and the print before that is no alarm;
# - not while the extruder stands or pulls back, not for a sample or two
#   that are wrong, not across a hole in the samples, and not without a
#   print;
# - it pauses the print once, runs a script of the printer's own instead,
#   and pauses when that fails; a tool change that came first is left
#   alone;
# - the message goes when the print goes on or is over, and not before;
# - a tool that feeds nothing in its purge, also recorded there, is found
#   out before it prints, and one that feeds is not taken for it: not for
#   filament that was pulled back and only comes forth again, by whomever
#   and however far;
# - M591 switches it for the moves that follow, until the end of the print,
#   and the highest pull of each tool is noted also while it is off.
#
# And the other part of the head whose failure clogs a print: the fan of
# the heat break ([indx_heatbreak_fan], klippy/extras/indx_heatbreak_fan.py),
# with the head played to it and the print job of the real tool changer:
#
# - one that has stopped for 10 seconds pauses a print, of a file or of a host,
#   once for each stall, and switches the nozzle off;
# - without a print it switches the nozzle off, in a pause that somebody
#   made it only says so, and pauses the print when it goes on;
# - not for a fan that turns now and then, that is off or starts, in the
#   self-tests, nor by reports that are old.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import contextlib, logging, os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
import configfile
from extras import indx_heatbreak_fan, indx_stuck_filament
import print_job_test

RATE = 366.2
BATCH = 36
# The record of a print with 1.75 mm PLA at 5.3 mm/s of filament (0.4 mm
# nozzle, 220 C), force in 10 g, 91.5 values in a second.  Tool 0 prints
# (2 s) ...
FREE = """
-662 -656 -650 -639 -636 -641 -642 -642 -618 -562 -481 -431 -464 -552 -621
-637 -630 -618 -611 -607 -611 -611 -614 -607 -577 -500 -422 -408 -477 -580
-646 -656 -649 -650 -656 -657 -652 -654 -656 -644 -596 -518 -448 -465 -536
-609 -628 -622 -621 -624 -624 -630 -631 -631 -628 -600 -539 -459 -449 -470
-460 -488 -568 -629 -655 -652 -652 -651 -644 -646 -637 -637 -634 -629 -599
-538 -465 -442 -489 -576 -628 -634 -629 -621 -620 -615 -617 -612 -587 -527
-453 -412 -441 -528 -617 -649 -652 -652 -655 -652 -652 -649 -642 -644 -650
-637 -577 -497 -452 -487 -573 -633 -643 -636 -632 -629 -624 -615 -617 -606
-569 -484 -433 -463 -466 -470 -536 -627 -663 -667 -659 -658 -645 -640 -639
-643 -645 -648 -647 -640 -600 -531 -454 -456 -530 -609 -637 -625 -614 -616
-620 -616 -611 -568 -497 -427 -421 -491 -586 -643 -657 -652 -652 -654 -655
-658 -656 -664 -666 -669 -664 -633 -567 -487 -463 -518 -598 -632 -639 -638
-633 -635 -634
"""
# ... and here its filament was held between two fingers: it goes tight in
# the last one and a half seconds
HELD = """
-573 -571 -573 -567 -564 -569 -573 -576 -578 -579 -571 -530 -457 -397 -399 -405
-376 -391 -409 -408 -443 -514 -549 -540 -490 -423 -392 -420 -500 -569 -577 -576
-571 -570 -568 -569 -570 -565 -560 -564 -570 -571 -575 -577 -582 -582 -582 -563
-511 -433 -380 -402 -473 -531 -555 -538 -477 -408 -404 -468 -553 -591 -589 -583
-575 -573 -570 -563 -567 -569 -573 -570 -576 -575 -579 -576 -580 -581 -569 -539
-476 -400 -392 -402 -345 -214 -106 -64 -73 -85 -88 -91 -95 -102 -104 -112 -114
-117 -118 -121 -122 -123 -124 -126 -123 -154 -229 -307 -347 -409 -438 -412 -426
-492 -522 -481 -426 -408 -458 -551 -602 -599 -585 -579 -570 -568 -573 -573 -579
-573 -579 -575 -577 -578 -580 -573 -565 -573 -574 -568 -521 -446 -387 -394 -459
-523 -524 -479 -425 -431 -500 -582 -601 -592 -585 -586 -589 -588 -590 -588 -593
-591 -597 -596 -596 -590 -601 -612 -619 -633 -632 -609 -549 -483 -473 -491 -476
-478 -512 -507 -521 -601 -684 -707 -698 -659 -598 -541 -543 -617 -705 -736 -732
-724 -728 -725 -726 -723 -715 -717 -718 -726 -723 -729 -724 -728 -736 -731 -685
-613 -543 -548 -636 -732 -780 -799 -773 -709 -624 -606 -677 -769 -824 -840 -841
-847 -852 -853 -861 -880 -899 -914 -926 -940 -964 -976 -985 -982 -978 -941 -881
-806 -806 -831 -828 -877 -987 -1101 -1149 -1165 -1146 -1090 -1005 -940 -973
-1069 -1144 -1169 -1164 -1176 -1185 -1188 -1200 -1221 -1247 -1261 -1269 -1262
-1260 -1251 -1259 -1257 -1239 -1179 -1097 -1056 -1101 -1188 -1264 -1297 -1298
-1285 -1236 -1172 -1107 -1105 -1169 -1231 -1260 -1265 -1266 -1270 -1271 -1269
-1266 -1266 -1263 -1263 -1258 -1262 -1269 -1273 -1272 -1253 -1203 -1127 -1090
-1113 -1111 -1121 -1191 -1269 -1299 -1300 -1291 -1292 -1267 -1211 -1134 -1102
"""
# The purge of a tool change, from 0.7 s before the extruder begins on: of
# a tool that feeds ...
FEEDS = """
-297 -297 -296 -296 -297 -295 -296 -295 -296 -296 -296 -296 -295 -295 -296 -295
-294 -295 -295 -295 -296 -294 -295 -294 -295 -293 -294 -294 -295 -294 -292 -294
-293 -294 -294 -296 -293 -295 -296 -296 -294 -293 -295 -296 -297 -296 -296 -293
-294 -294 -295 -298 -295 -295 -293 -295 -294 -294 -295 -294 -294 -295 -294 -294
-295 -294 -294 -299 -301 -301 -304 -305 -309 -314 -317 -322 -325 -334 -341 -344
-349 -353 -357 -359 -361 -367 -370 -373 -378 -380 -386 -389 -395 -399 -403 -405
-414 -420 -426 -433 -440 -448 -457 -479 -489 -475 -463 -487 -534 -579 -593 -575
-549 -521 -496 -485 -493 -500 -506 -510 -515 -519 -523 -529 -530 -536 -536 -537
-537 -536 -541 -546 -551 -557 -561 -565 -571 -576 -583 -584 -589 -590 -611 -644
-678 -701 -717 -730 -737 -745 -750 -753 -750 -747 -753 -754 -756 -761 -761 -762
-764 -767 -768 -770 -768 -768 -765 -764 -762 -761 -757 -755 -756 -758 -757 -761
-759 -758 -756 -756 -754 -752 -751 -750 -749 -748 -747 -744 -739 -731 -736 -733
-733 -737 -736 -741 -740 -738 -740 -741 -738 -736 -733 -733 -732 -732 -725 -718
-722 -725 -728 -730 -730 -732 -731 -734 -733 -733 -721 -675 -639 -614 -596 -579
-566 -556 -547 -541 -535 -527 -525 -520 -517 -514 -510 -508 -506 -505 -503 -501
-499 -498 -496 -495 -494 -493 -492 -492 -491 -490 -488 -488 -487 -486 -486 -485
-486 -485 -484 -483 -482 -484 -482 -483 -480 -480 -479 -480 -477 -478 -468
"""
# ... and of one whose filament did not reach the gears.  (It printed air
# for a quarter of an hour, 2026-12-25.)
EMPTY = """
-166 -167 -167 -165 -167 -165 -164 -164 -164 -166 -165 -164 -164 -165 -162 -165
-164 -163 -163 -164 -164 -164 -162 -163 -162 -165 -165 -163 -162 -164 -163 -164
-163 -164 -163 -164 -164 -164 -163 -164 -163 -165 -163 -163 -162 -161 -164 -162
-162 -162 -163 -162 -164 -161 -164 -162 -162 -162 -165 -165 -164 -163 -163 -164
-162 -162 -164 -162 -163 -163 -160 -160 -159 -159 -158 -158 -158 -157 -156 -152
-153 -152 -152 -152 -152 -146 -145 -146 -146 -145 -145 -143 -144 -142 -144 -144
-142 -144 -143 -144 -145 -144 -145 -145 -145 -145 -145 -143 -143 -143 -145 -145
-146 -143 -138 -133 -132 -131 -132 -133 -133 -134 -134 -137 -138 -137 -138 -138
-137 -141 -140 -143 -142 -143 -144 -146 -146 -145 -148 -149 -148 -149 -149 -148
-149 -152 -153 -152 -151 -152 -152 -152 -152 -151 -151 -151 -153 -152 -154 -153
-154 -152 -152 -151 -153 -153 -154 -153 -153 -153 -155 -152 -155 -155 -154 -153
-155 -152 -153 -153 -155 -152 -151 -153 -152 -152 -152 -152 -149 -150 -149 -150
-150 -150 -149 -150 -150 -150 -149 -148 -150 -148 -147 -147 -149 -148 -148 -145
-146 -144 -144 -142 -143 -143 -143 -143 -144 -147 -148 -148 -148 -148 -147 -149
-149 -148 -148 -149 -149 -148 -147 -148 -148 -147 -148 -147 -148 -149 -147 -149
-148 -149 -149 -149 -148 -147 -147 -149 -148 -148 -148 -148 -150 -147 -148 -147
-150 -148 -148 -147 -147 -150 -149 -147 -148 -147 -148 -147 -148 -147 -149
"""
# How far the extruder was in both (0.01 mm)
PURGED = """
0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 2 17 39 61 82 104 126
148 170 192 214 235 257 279 301 323 345 366 388 410 432 454 476 497 519 541 563
585 607 629 650 672 694 716 738 760 781 797 801 814 836 857 875 880 880 880 880
881 883 885 888 890 892 895 897 899 902 904 906 909 911 913 915 918 920 922 925
927 929 932 934 936 939 941 944 949 953 958 963 967 972 977 981 986 990 995
1000 1004 1009 1014 1018 1023 1028 1032 1037 1041 1046 1051 1055 1060 1065 1069
1074 1078 1083 1088 1092 1097 1102 1106 1111 1116 1120 1125 1129 1134 1139 1143
1148 1153 1157 1162 1166 1171 1176 1180 1185 1190 1194 1199 1203 1208 1213 1217
1222 1227 1231 1236 1241 1245 1250 1254 1259 1264 1268 1273 1278 1282 1287 1291
1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296
1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296
1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296 1296
1296 1296 1296 1296 1296
"""
# The first purge of a tool that had waited for a day (2026-12-26): it feeds,
# but its nozzle is not full yet, and the pull goes up slowly.  Half as many
# values a second, and how far the extruder was
FILLS = """
-147 -148 -147 -148 -147 -148 -148 -147 -148 -148 -149 -147 -147 -146 -148 -147
-149 -147 -148 -148 -151 -152 -153 -153 -154 -154 -153 -155 -154 -153 -154 -154
-154 -154 -154 -155 -154 -154 -154 -182 -191 -203 -212 -210 -206 -213 -214 -210
-205 -204 -196 -197 -196 -198 -198 -196 -196 -194 -196 -195 -192 -166 -164 -176
-178 -178 -182 -183 -184 -185 -185 -189 -193 -196 -200 -207 -214 -223 -236 -247
-260 -257 -266 -285 -291 -290 -301 -308 -308 -304 -303 -303 -274 -233 -224 -219
-218 -215 -213 -212 -211 -210 -210 -210 -207 -207 -206 -209 -214 -213 -213 -216
-217 -217 -218 -216 -215 -217 -216 -216 -214 -214 -214 -214 -213 -216 -216 -217
-216 -214 -214 -216 -216 -215 -217 -215 -215 -216 -215 -221 -253 -278 -285 -285
-291 -294 -293 -296 -296 -299 -304 -273 -245 -237 -233 -232 -230 -230 -230 -230
-230 -228 -227 -225 -228 -228 -228 -228 -251 -284 -299 -306 -311 -309 -313 -318
-318 -321 -317 -317 -269 -255 -249 -248 -247 -247 -247 -248 -247 -245 -246 -247
-246 -247 -247 -246 -252 -300 -318 -326 -335 -339 -340 -334 -334 -341 -342 -343
-316 -273 -263 -257 -255 -254 -255 -255 -256 -255 -254 -254 -253 -253 -251 -252
-250 -280 -326 -337 -339 -345 -351 -349 -344 -345 -352 -355 -354 -301 -268 -261
-254 -254 -251 -250 -253 -252 -251 -250 -249 -250 -249 -251 -249 -249 -241 -234
-233 -234 -232 -232 -231 -231 -230 -230 -231 -229 -229 -229 -228 -228 -228 -229
-239 -241 -240 -243 -242 -242 -243 -242 -242 -240 -242 -241 -242 -243 -243 -245
-243 -245 -245 -245 -245 -244 -244 -243 -244 -242 -241 -241 -242 -242 -242 -251
-335 -351 -350 -352 -352 -347 -350 -355 -361 -364 -366 -312 -195 -210 -223 -224
-228 -226 -229 -228 -228 -227 -227 -230 -229 -230 -230 -228 -278 -380 -369 -366
-373 -375 -375 -371 -374 -382 -388 -388 -261 -196 -218 -227 -232 -234 -236 -236
-235 -237 -235 -236 -235 -235 -232
"""
FILLED = """
0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 38 75 113 150
188 225 263 300 338 375 413 450 488 525 563 600 638 675 713 750 788 800 800 800
800 800 800 800 800 800 815 832 849 866 883 900 917 933 950 967 984 1001 1018
1035 1052 1069 1086 1103 1120 1137 1154 1170 1187 1204 1221 1238 1255 1272 1289
1300 1300 1300 1300 1300 1300 1300 1300 1300 1300 1300 1300 1300 1300 1300 1301
1302 1304 1306 1307 1309 1311 1312 1314 1316 1317 1319 1321 1323 1324 1326 1328
1329 1331 1333 1334 1336 1338 1339 1341 1343 1345 1346 1348 1350 1351 1353 1356
1373 1390 1406 1423 1440 1457 1474 1491 1508 1525 1542 1552 1553 1555 1557 1558
1560 1562 1564 1565 1567 1569 1570 1572 1574 1575 1577 1579 1588 1604 1621 1638
1655 1672 1689 1706 1723 1740 1757 1774 1777 1779 1781 1782 1784 1786 1788 1789
1791 1793 1794 1796 1798 1799 1801 1803 1805 1819 1836 1853 1870 1887 1904 1921
1938 1955 1972 1989 2001 2003 2005 2006 2008 2010 2012 2013 2015 2017 2018 2020
2022 2023 2025 2027 2028 2034 2051 2068 2085 2102 2119 2136 2153 2170 2187 2204
2221 2227 2229 2231 2232 2234 2236 2237 2239 2241 2242 2244 2246 2247 2249 2251
2253 2254 2254 2254 2254 2254 2254 2254 2254 2254 2254 2254 2254 2254 2254 2254
2254 2254 2254 2254 2255 2257 2259 2260 2262 2264 2266 2267 2269 2271 2272 2274
2276 2277 2279 2281 2282 2284 2286 2288 2289 2291 2293 2294 2296 2298 2299 2301
2303 2304 2306 2308 2315 2332 2349 2366 2383 2400 2417 2434 2451 2467 2484 2501
2506 2508 2510 2512 2513 2515 2517 2518 2520 2522 2523 2525 2527 2528 2530 2532
2533 2547 2564 2581 2598 2615 2632 2649 2666 2682 2699 2716 2731 2732 2734 2736
2737 2739 2741 2742 2744 2746 2747 2749 2751 2752 2754
"""
FREE, HELD, FEEDS, EMPTY, FILLS = [
    [10. * float(v) for v in text.split()]
    for text in (FREE, HELD, FEEDS, EMPTY, FILLS)]
PURGED, FILLED = [[.01 * float(v) for v in text.split()]
                  for text in (PURGED, FILLED)]

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

class CommandError(Exception):
    pass

class Gcmd:
    error = CommandError
    def __init__(self, printer, **params):
        self.printer, self.params = printer, params
    def get_command_parameters(self):
        return self.params
    def get_int(self, name, default=None, minval=None, maxval=None):
        value = int(self.params[name])
        if not minval <= value <= maxval:
            raise CommandError(name)
        return value
    def respond_info(self, msg, log=True):
        self.printer.said.append(msg)

class Template:
    def __init__(self, script):
        self.script = script
    def create_template_context(self):
        return {}
    def render(self, context):
        return self.script.replace("{tool}", str(context.get('tool')))

# Klippy, the tool changer, the extruder and the load cell in one
class Printer:
    config_error = command_error = CommandError
    counts_per_gram = 78.
    tool_count = 8
    diameter = .4
    step_dist = .0025
    def __init__(self, options=""):
        # What was pulled back before a purge: 8.8 mm in the record
        self.auto_retract, self.retracted = self, [8.8] * self.tool_count
        # From when on klippy counts the extruder from somewhere else, and
        # how far that is off (a move of force_move)
        self.shifts_at, self.shift = None, 17.
        self.now, self.e, self.speed = 100., 0., 5.3
        self.path = []
        self.tool, self.job, self.state = 0, 1, "none"
        self.handlers, self.callbacks, self.commands = {}, [], {}
        self.said, self.raw, self.ran, self.flushes = [], [], [], []
        self.fails = ()
        self.beeps = 0
        self.client = None
        self.shutdown = False
        text = "[indx_stuck_filament]\n" + options
        fileconfig = configfile.ConfigFileReader().build_fileconfig(
            text, "printer.cfg")
        self.module = indx_stuck_filament.load_config(
            configfile.ConfigWrapper(self, fileconfig, {},
                                     "indx_stuck_filament"))
        for event in ("klippy:connect", "klippy:ready"):
            self.handlers[event]()
        self.run_callbacks()
        check(self.client is not None, "it does not ask the load cell")
        self.set_state("printing")
    # klippy
    def get_reactor(self):
        return self
    def lookup_object(self, name, default=None):
        return self
    def load_object(self, config, name):
        return self
    def register_event_handler(self, event, callback):
        self.handlers[event] = callback
    def send_event(self, event, *params):
        check(event == "indx_beeper:needs_user" and self.state == "paused",
              event)
        self.beeps += 1
    def is_shutdown(self):
        return self.shutdown
    def monotonic(self):
        return self.now
    def estimated_print_time(self, eventtime):
        return eventtime
    def get_nozzle(self, tool):
        return self
    def register_callback(self, callback):
        self.callbacks.append(callback)
    def run_callbacks(self):
        while self.callbacks:
            self.callbacks.pop(0)(self.now)
    def load_template(self, config, option):
        return Template(config.get(option).strip())
    # the g-code
    def register_command(self, name, func, desc=None):
        self.commands[name] = func
    @contextlib.contextmanager
    def get_mutex(self):
        yield
    def respond_info(self, msg, log=True):
        self.said.append(msg)
    def respond_raw(self, msg):
        self.raw.append(msg)
    # (or the print comes to its end before it can stop: no pause)
    ends = False
    def send_pause_command(self):
        self.ran.append("(pause)")
        if self.ends:
            self.set_state("none")
        return not self.ends
    def run_script_from_command(self, script):
        command = script.split()[0]
        self.ran.append(script)
        if command in self.fails:
            raise CommandError(command)
        if command in ("PAUSE", "_FILAMENT_STUCK", "_FILAMENT_EMPTY"):
            self.set_state("paused")
    def M591(self, **params):
        self.commands["M591"](Gcmd(self, **params))
    # the tool changer
    def current_job(self, fresh=True):
        return self.job, "file", self.state
    def is_printing(self):
        return self.state == "printing"
    def set_state(self, state, job=None):
        if job is not None:
            self.job = job
        prev, self.state = self.state, state
        self.handlers["indx_toolchanger:job"](self.job, "file", state, prev)
    # the motion: what is sent now is done when flush() says so.  (busy:
    # there are moves that nobody knows the time of yet)
    busy = False
    def check_busy(self, eventtime):
        return self.now, self.now, not self.busy
    def register_lookahead_callback(self, callback):
        self.flushes.append(callback)
    def flush(self, print_time):
        for callback in self.flushes:
            callback(print_time)
        self.flushes = []
    def get_extruder(self):
        return self
    def _place(self, print_time):
        return min(self.path, key=lambda p: abs(p[0] - print_time))[1]
    def find_past_position(self, print_time):
        shifted = self.shifts_at is not None and self.now >= self.shifts_at
        return self._place(print_time) + (self.shift if shifted else 0.)
    e_stepper = property(lambda self: self)
    def get_past_mcu_position(self, print_time):
        return int(self._place(print_time) / self.step_dist)
    def get_step_dist(self):
        return self.step_dist
    # the load cell
    def add_client(self, callback):
        self.client = callback
    # A tool change begins or is over
    def change(self, changing):
        self.handlers["indx_toolchanger:change"](changing)
    # The samples from now on come late: once this is called again
    held = None
    def hold(self, on):
        if on:
            self.held, self.real_client = [], self.client
            self.client = lambda msg: self.held.append(msg) or True
            return
        self.client, held, self.held = self.real_client, self.held, None
        for msg in held:
            check(self.client(msg), "it left the load cell")
        self.run_callbacks()
    # So many seconds of a force, one that changes (values in turn), or
    # one that stays.  Returns when the print was paused, from the start
    # of it (s), or None
    def play(self, force, seconds=None, scale=1., rate=RATE / 4.,
             places=None):
        start, e_start = self.now, self.e
        count = int((seconds if seconds is not None
                     else len(force) / rate) * RATE)
        paused, data = None, []
        for i in range(count):
            self.now += 1. / RATE
            self.e += self.speed / RATE
            if places is not None:
                at = i / RATE * rate
                near = places[int(at):int(at) + 2]
                self.e = e_start + near[0] + (at % 1.) * (near[-1] - near[0])
            self.path.append((self.now, self.e))
            value = force
            if isinstance(force, list):
                value = force[int(i / RATE * rate) % len(force)]
            data.append([self.now, scale * value, 0, 0])
            if len(data) == BATCH or i == count - 1:
                check(self.client({'data': data, 'errors': 0,
                                   'overflows': 0}), "it left the load cell")
                data = []
                self.run_callbacks()
                if paused is None and self.state == "paused":
                    paused = self.now - start
        self.path = self.path[-int(2. * RATE):]
        return paused
    # A tool purges into the waste bin
    def purge(self, force, places=PURGED, **kwargs):
        self.handlers["indx_nozzle_cleaner:purge_position"]()
        return self.play(force, places=places, **kwargs)
    def purge_pull(self):
        return self.module.get_status(0.)['purge_pull']

ON = "enable: True\n"

def test_record():
    p = Printer(ON)
    for i in range(20):
        check(p.play(FREE) is None, "an alarm in a print: %s" % (p.said,))
    peak = p.module.get_status(0.)['highest_pull']
    check(6000 < peak[0] < 6700 and not any(peak[1:]),
          "the highest pull of the print: %s" % (peak,))
    print("ok   40 s of a print: no alarm, highest pull %.1f kg"
          % (peak[0] / 1000.,))
    # (more than a print without a hand at the filament has needed)
    tight = [v < -7000. for v in HELD].index(True) / (RATE / 4.)
    when = p.play(HELD)
    check(when is not None and tight < when < tight + 1.25,
          "a filament that was held stopped the print after %s s, it was"
          " tight after %.1f s" % (when, tight))
    check(p.ran == ["(pause)", "PAUSE\nM400"] and p.beeps == 1
          and "Tool 0's filament is stuck" in p.said[0]
          and "partly clogged" in p.said[0],
          "a filament that was held: %s, %s" % (p.ran, p.said))
    status = p.module.get_status(0.)
    check(status['stuck_tool'] == 0 and status['stuck_job'] == 1,
          "after the pause: %s" % (status,))
    print("ok   a filament that was held stops the print, once: %.1f s"
          " after it went tight" % (when - tight,))

def test_no_alarm():
    # The same pull, but the extruder stands, or pulls back
    for speed in (0., -5.):
        p = Printer(ON)
        p.speed = speed
        check(p.play(-15000., 2.) is None, "an alarm at %.0f mm/s" % (speed,))
        check(not any(p.module.peaks), "a pull at %.0f mm/s counts" % (speed,))
    # A nozzle that is pressed up, as by a probe
    p = Printer(ON)
    check(p.play(15000., 2.) is None, "an alarm of a nozzle on the bed")
    # Up to the limit, and over it
    check(p.play(-11900., 2.) is None, "an alarm below the limit")
    check(p.play(-12100., 2.) is not None, "none over the limit")
    # Samples that are wrong
    p = Printer(ON)
    for i in range(10):
        check(p.play(-5000., .3) is None and p.play(-1e6, .02) is None,
              "an alarm of a few samples")
    # Nothing is known of what was between two pieces
    p = Printer(ON)
    for i in range(10):
        p.now += .2
        check(p.play(-15000., .15) is None, "an alarm across a hole")
    # No print, no tool, no calibration
    for state in ("none", "paused"):
        p = Printer(ON)
        p.state = state
        p.play(-15000., 1.)
        check(not p.ran and not any(p.module.peaks), "state %s" % (state,))
    p = Printer(ON)
    p.tool = None
    p.play(-15000., 1.)
    check(not p.ran, "an alarm without a tool")
    p = Printer(ON)
    check(p.client({'data': [[1., None, 0, None]] * 40}), "no calibration")
    check(p.play(-15000., 1.) is not None, "nothing after that")
    print("ok   no alarm without a push, without a print, or from a few"
          " samples")

def test_action():
    # A script of the printer's own
    script = ON + "stuck_gcode:\n    _FILAMENT_STUCK TOOL={tool}\n"
    p = Printer(script)
    p.tool = 3
    p.play(-15000., 2.)
    check(p.ran == ["_FILAMENT_STUCK TOOL=3\nM400"], "ran %s" % (p.ran,))
    # ... an empty one is none, and one that fails leaves the print paused
    p = Printer(ON + "stuck_gcode:\n")
    p.play(-15000., 1.)
    check(p.ran == ["(pause)", "PAUSE\nM400"], "an empty script: %s"
          % (p.ran,))
    p = Printer(script)
    p.fails = ("_FILAMENT_STUCK",)
    p.play(-15000., .4)
    check(p.ran[1:] == ["(pause)", "PAUSE\nM400"] and p.state == "paused",
          "a script that failed: %s" % (p.ran,))
    # The print comes to its end before it can stop: no pause is held for it
    # (#480)
    for options in (ON + "stuck_gcode:\n", script):
        p = Printer(options)
        p.fails, p.ends = ("_FILAMENT_STUCK",), True
        p.play(-15000., .4)
        check(p.ran[-1:] == ["(pause)"] and p.state == "none" and not p.beeps
              and not [s for s in p.said if "is paused" in s],
              "a pause at the end of the print: %s, %s" % (p.ran, p.said))
    # The turn of the pause comes late: after a tool change, or the end
    for tool, state in ((1, "printing"), (None, "printing"), (0, "none"),
                        (0, "paused")):
        p = Printer(ON)
        register, late = p.register_callback, []
        p.register_callback = late.append
        p.play(-15000., .5)
        check(len(late) == 1, "%d turns for one filament" % (len(late),))
        p.tool, p.state = tool, state
        late[0](p.now)
        check(not p.ran and p.module.stuck_tool is None,
              "tool %s, %s: %s" % (tool, state, p.ran))
    # ... and the next one is found again
    p.register_callback = register
    p.tool, p.state = 1, "printing"
    check(p.play(-15000., 1.) is not None, "the next one is not found")
    # ... or after the end, and the beginning of another print with the
    # same tool (#437)
    for cause in ("stuck", "empty"):
        for other in (True, False):
            p = Printer(script + "empty_gcode:\n    _FILAMENT_EMPTY\n")
            register, late = p.register_callback, []
            p.register_callback = late.append
            if cause == "stuck":
                p.play(-15000., .5)
            else:
                p.purge(EMPTY)
            check(len(late) == 1, "%s: %d turns" % (cause, len(late)))
            if other:
                p.set_state("none")
                p.set_state("printing", 2)
            late[0](p.now)
            if not other:
                check(len(p.ran) == 1 and p.module.stuck_job == 1
                      and p.beeps == 1, "%s: %s" % (cause, p.ran))
                continue
            check(not p.ran and p.module.stuck_job is None and not p.beeps
                  and p.state == "printing",
                  "%s, in the next print: %s" % (cause, p.ran))
            p.register_callback = register
            if cause == "stuck":
                p.play(-15000., .5)
            else:
                p.purge(EMPTY)
            check(len(p.ran) == 1 and p.module.stuck_job == 2
                  and p.module.cause == cause and p.beeps == 1,
                  "%s, found in the next print: %s" % (cause, p.ran))
    print("ok   a pause, a script, and a turn that came late")

# (#446) A pull is one of the time in which the detection is on, and of the
# print that runs: also when both change within a batch of samples
def test_borders():
    # M591 S1, with the filament tight until then, at each place of a batch
    for lag in (.02, .095, .11, .2):
        p = Printer()
        p.M591(S="1")
        p.flush(p.now + lag)
        n = int(lag * RATE)
        check(p.play([-25000.] * n + [-5000.] * 110, rate=RATE) is None
              and p.module.enabled, "M591 S1 after %.3f s of a pull: %s"
              % (lag, p.said))
        check(p.play(-15000., .5) is not None, "none after S1")
        # (and as short as that after it)
        p = Printer()
        p.M591(S="1")
        p.flush(p.now + lag)
        when = p.play([0.] * n + [-15000.] * 400, rate=RATE)
        check(when is not None and when < lag + .4, "a pull right after S1:"
              " %s" % (when,))
        # S0 and R: what came before them counts, and nothing after them
        for params in ({'S': "0"}, {'R': ""}):
            for early in (True, False):
                if lag > .15 and not early:
                    continue    # (that is long enough for an alarm)
                p = Printer()
                p.M591(S="1")
                p.flush(p.now)
                p.play(-5000., .3)
                p.M591(**params)
                p.flush(p.now + (.3 if early else 0.) + lag)
                p.module.enabled = True     # (for the turn of the alarm)
                got = p.play(-15000., 1.)
                check((got is not None) == early, "%s after %.3f s: %s"
                      % (params, lag, got))
        # S1 once more changes nothing
        p = Printer(ON)
        p.play(-15000., .15)
        p.M591(S="1")
        p.flush(p.now + .02)
        when = p.play(-15000., .3)
        check(when is not None and when < .15, "S1 twice: %s" % (when,))
    # The next print, right after one that ended with a pull
    for busy in (False, True):
        p = Printer(ON)
        check(p.play(-18000., .19) is None, "an alarm after 0.19 s")
        p.set_state("none")
        p.busy = busy
        p.set_state("printing", 2)
        if busy:
            # (the last moves of the one before are still under way)
            check(p.play(-18000., .5) is None, "an alarm of the last print")
            p.flush(p.now + .1)
            check(p.play(-18000., .1) is None, "an alarm of its last move")
        check(p.play(0., .15) is None and not any(p.module.peaks),
              "the pull of the last print: %s, %s"
              % (p.said, p.module.peaks))
        check(p.play(-15000., .5) is not None and p.module.stuck_job == 2,
              "none in the next print")
        # ... or after its pause
        p.busy = False
        p.play(-18000., .19)
        p.set_state("printing")
        check(p.play(0., .15) is None, "a pull of the pause")
    # A print that nobody has looked at yet: found with the first samples
    p = Printer(ON)
    p.play(-18000., .19)
    def look():
        p.is_printing = lambda: p.state == "printing"
        p.set_state("none")
        p.set_state("printing", 2)
        return True
    p.is_printing = look
    check(p.play(-18000., .09) is None and p.play(0., .15) is None
          and not any(p.module.peaks), "a print that was just seen: %s"
          % (p.said,))
    # M591 is of the print that has begun, though nobody has looked
    p = Printer()
    def begun():
        del p.current_job, p.is_printing
        p.set_state("none")
        p.set_state("printing", 2)
        return True
    p.is_printing = begun
    p.current_job = lambda fresh=True: (
        (fresh and begun() and None) or (1, "file", "printing"))
    p.M591(S="1")
    p.flush(p.now)
    check(p.module.enabled and p.play(-15000., .5) is not None,
          "M591 S1 at the beginning of a print")
    # A purge that S1 comes into the middle of says nothing yet
    for lag, alarm in ((.3, False), (-.1, True)):
        p = Printer()
        p.play(FREE, .3)
        p.M591(S="1")
        p.flush(p.now + lag)
        p.purge(EMPTY)
        check(p.purge_pull()[0] is not None and bool(p.ran) == alarm,
              "S1 %.1f s after a purge began: %s" % (lag, p.ran))
    print("ok   a pull before the switch, or before the print, is none")

# The lock of a tool whose nozzle is put into its dock: the motor goes back
# and forth by 0.27 mm, stands still while its current is set, and opens it
LOCK = ([0.] * 9 + [-.09, -.18, -.27, -.27, -.18, -.09] + [0.] * 27
        + [-.2 * i for i in range(1, 60)])
LOCK_PULL = -13400.

# A tool change is no part of the print: the motor of the extruder turns the
# lock.  (Seen on 2026-12-26: 13.4 kg of tool 3, which the printer had picked
# for the lever of the chamber vent and put away again)
def test_tool_change():
    def quiet(p, what):
        check(not p.ran and not any(p.module.peaks) and not p.module.acting,
              "%s: %s, %s" % (what, p.ran, p.module.peaks))
    def lock(p):
        p.play(LOCK_PULL, places=LOCK, seconds=1.)
    p = Printer(ON)
    lock(p)
    check(p.ran, "the lock is no pull: this test says nothing")
    # On time, and with all its samples, or the last of them, too late
    for late in (None, 0., .9):
        p = Printer(ON)
        p.tool = 3
        p.change(True)
        if late is not None:
            p.play(0., late or .01)
            p.hold(True)
        lock(p)
        p.change(False)
        if late is not None:
            p.hold(False)
        quiet(p, "a tool change, late: %s" % (late,))
        # ... and a filament that is stuck right after it is found as ever
        when = p.play(-15000., 1.)
        check(when is not None and when < .35 and p.module.stuck_tool == 3,
              "stuck right after a tool change: %s" % (when,))
    # What was pulled right before it does not add to what comes after it
    p = Printer(ON)
    p.play(-18000., .19)
    p.change(True)
    p.change(False)
    check(p.play(-18000., .15) is None, "a pull across a tool change")
    # The lever of the vent, between two changes
    p = Printer(ON)
    for i in range(2):
        p.change(True)
        lock(p)
        p.change(False)
        p.speed = 0.
        p.play(-15000., 1.)
    quiet(p, "the vent")
    # It fails, and its last moves are still queued
    p = Printer(ON)
    p.change(True)
    p.busy = True
    p.change(False)
    lock(p)
    quiet(p, "a tool change that failed")
    p.flush(p.now)
    check(p.play(-15000., 1.) is not None, "none after one that failed")
    # The next one begins before that is known
    p = Printer(ON)
    p.busy = True
    p.change(True)
    p.change(False)
    p.change(True)
    p.flush(p.now)
    lock(p)
    quiet(p, "the second of two")
    # The print is only seen to have begun, or goes on, in the middle of it
    p = Printer(ON)
    p.set_state("none")
    p.change(True)
    p.set_state("printing", 2)
    lock(p)
    quiet(p, "a print that begins in a tool change")
    p.change(False)
    check(p.play(-15000., 1.) is not None and p.module.stuck_job == 2,
          "none in a print that began in a tool change")
    print("ok   a tool change is no pull at the filament")

def test_message():
    end = "// action:prompt_end"
    p = Printer(ON)
    p.set_state("none")
    p.set_state("printing", 2)
    check(p.raw == [], "it closes a message that is not its own")
    p.play(-15000., 1.)
    check(p.state == "paused" and p.raw == [], "the message is gone at once")
    p.set_state("printing")
    check(p.raw == [end] and p.module.stuck_tool is None,
          "RESUME: %s" % (p.raw,))
    # Still stuck: the next message, which stays
    check(p.play(-15000., 1.) is not None and p.raw == [end],
          "a filament that is still stuck: %s, %s" % (p.state, p.raw))
    p.set_state("none")
    check(p.raw == [end] * 2 and p.module.stuck_tool is None,
          "CANCEL_PRINT: %s" % (p.raw,))
    print("ok   the message goes with its pause")

def test_M591():
    p = Printer()
    check(p.play(-15000., 1.) is None and not p.module.enabled,
          "on without a word of the configuration")
    check(round(p.module.peaks[0]) == 15000, "the pull is not noted: %s"
          % (p.module.peaks,))
    # On for the moves that come after it: the ones before it are in
    # the queue still
    p.M591(S="1")
    p.play(-15000., 1.)
    check(p.module.enabled and not p.ran, "M591 S1 came too early")
    p.flush(p.now + .5)
    when = p.play(-15000., 1.5)
    check(when is not None and .6 < when < 1.,
          "M591 S1 for what comes in 0.5 s: %s" % (when,))
    p.set_state("printing")
    p.M591(S="0")
    p.flush(p.now)
    p.play(-5000., .1)
    check(p.play(-15000., 1.) is None, "M591 S0")
    # ... until the print is over, which is as M591 R
    p.M591(S="1")
    p.set_state("none")
    p.flush(p.now)
    check(not p.module.enabled, "it stays on after the print")
    p = Printer(ON)
    p.M591(S="0")
    p.M591(R="")
    p.flush(p.now)
    p.play(-5000., .1)
    check(p.play(-15000., 1.) is not None, "M591 R")
    # A switch that the end of its print overtakes does not come through
    # in the next one
    p = Printer(ON)
    p.M591(S="0")
    p.set_state("none")
    p.flush(p.now)
    p.set_state("printing", 2)
    p.play(-5000., .1)
    check(p.module.enabled and p.play(-15000., 1.) is not None,
          "M591 S0 of the print before")
    p = Printer(ON)
    p.play(-12100., 1.)
    try:
        p.M591(S="2")
        check(False, "M591 S2 is taken")
    except CommandError:
        pass
    p.said = []
    p.M591()
    check("on" in p.said[0] and "T0 12." in p.said[0], "%s" % (p.said,))
    # The next print begins with none
    p.set_state("none")
    p.set_state("printing", 2)
    check(not any(p.module.peaks), "the pull of the print before")
    print("ok   M591 S1, S0, R and the report")

def test_empty():
    # A tool that feeds, in many purges
    p = Printer(ON)
    for i in range(10):
        check(p.purge(FEEDS) is None, "a tool that feeds: %s" % (p.said,))
    pull = p.purge_pull()
    check(3000 < pull[0] < 5000 and pull[1:] == [None] * 7,
          "the pull of a tool that feeds: %s" % (pull,))
    # ... and one that does not: a pause before its purge is over
    p = Printer(ON)
    p.tool = 3
    when = p.purge(EMPTY)
    status = p.module.get_status(0.)
    check(when is not None and p.ran == ["(pause)", "PAUSE\nM400"]
          and p.beeps == 1 and "Tool 3 isn't feeding" in p.said[0]
          and (status['stuck_tool'], status['stuck_job'], status['cause'])
          == (3, 1, "empty") and -300 < status['purge_pull'][3] < 400,
          "a tool that feeds nothing: %s, %s, %s" % (when, p.said, status))
    print("ok   a tool that feeds nothing stops the print %.1f s after its"
          " extruder began; the pull went up by %d g, and by %d g of one that"
          " feeds" % (when - .7, status['purge_pull'][3], pull[0]))
    # The message goes when the print goes on, and the next purge of a
    # tool that feeds nothing still stops it
    p.set_state("printing")
    status = p.module.get_status(0.)
    check(status['cause'] is None and status['stuck_tool'] is None
          and p.raw == ["// action:prompt_end"], "after RESUME: %s" % (p.raw,))
    check(p.purge(EMPTY) is not None, "the second purge")
    # The script of the configuration
    p = Printer(ON + "empty_gcode: _FILAMENT_EMPTY TOOL={tool}\n"
                "stuck_gcode: _FILAMENT_STUCK TOOL={tool}\n")
    p.purge(EMPTY)
    check(p.ran == ["_FILAMENT_EMPTY TOOL=0\nM400"], "the script: %s"
          % (p.ran,))
    # Off: only noted
    p = Printer()
    check(p.purge(EMPTY) is None and not p.ran and p.purge_pull()[0] < 400,
          "with the detection off: %s, %s" % (p.ran, p.purge_pull()))
    p.purge(FEEDS)
    check(p.purge_pull()[0] < 400, "the lowest pull is not kept: %s"
          % (p.purge_pull(),))
    p.said = []
    p.M591()
    check("Lowest pull during a purge: T0 " in p.said[0], "%s" % (p.said,))
    # The next print begins with none
    p.set_state("none")
    p.set_state("printing", 2)
    check(p.purge_pull() == [None] * 8, "the purges of the print before")
    print("ok   the script, the detection off, the report, the next print")

def test_not_empty():
    def quiet(p, what, force=EMPTY, **kwargs):
        check(p.purge(force, **kwargs) is None and not p.ran
              and p.purge_pull() == [None] * 8,
              "%s: %s, %s" % (what, p.ran, p.purge_pull()))
    # What is not looked for, or was not measured
    quiet(Printer(ON + "min_pull: 0\n"), "min_pull 0")
    p = Printer(ON)
    p.diameter = .6
    quiet(p, "a wide nozzle")
    p = Printer(ON)
    p.set_state("none")
    quiet(p, "a purge without a print")
    # The extruder did not rest before, so that there is nothing to hold
    # the pull against
    quiet(Printer(ON), "no rest", EMPTY[64:], places=PURGED[64:])
    # Too little filament
    quiet(Printer(ON), "a short purge", EMPTY[:110], places=PURGED[:110])
    # It pushes only what it pulled back before
    back = [-(i % 40) * .2 for i in range(200)]
    p = Printer(ON)
    p.retracted = [0.] * 8
    quiet(p, "back and forth", [0.] * 264, places=[0.] * 64 + back)
    # How far the filament is from the tip is not known, or nothing on
    # this printer keeps track of it
    p = Printer(ON)
    p.retracted = [None] * 8
    quiet(p, "a filament that is anywhere")
    p = Printer(ON)
    p.auto_retract = None
    quiet(p, "no automatic retraction")
    # A purge that is too short, and then the print, with less of a pull:
    # it is no part of the purge (none is with the nozzle out of the bin)
    p = Printer(ON)
    p.speed = 3.
    check(p.purge(FEEDS[:110], places=PURGED[:110]) is None, "a short purge")
    p.handlers["indx_nozzle_cleaner:leaves_bin"]()
    p.flush(p.now)
    check(p.play(-3500., 8.) is None and p.purge_pull() == [None] * 8
          and p.module.purge is None, "the print after a short purge: %s"
          % (p.said,))
    # Another tool is in the head by now
    p = Printer(ON)
    p.purge(EMPTY[:110], places=PURGED[:110])
    p.tool = 1
    p.play(EMPTY[110:], places=[v - PURGED[110] for v in PURGED[110:]])
    check(not p.ran and p.purge_pull() == [None] * 8,
          "a tool change in the purge: %s" % (p.ran,))
    # Without a purge, nothing is looked for: a print may take little
    p = Printer(ON)
    p.play(EMPTY, places=PURGED)
    check(not p.ran and p.purge_pull() == [None] * 8, "not a purge")
    print("ok   what is no tool that feeds nothing")

# Moves of the extruder, (mm, mm/s) each, or (0, s) for a rest, and a pull
# of 0.5 kg for each mm/s of what leaves the nozzle - none for filament
# that is not at its tip, or that the tool does not have.  Returns the
# force and the places.
def extrude(back, moves, feeds=True):
    places, force = [0.] * 64, [0.] * 64
    place, tip = 0., back
    for dist, speed in moves:
        seconds = abs(dist) / speed if dist else speed
        count = max(1, int(round(seconds * RATE / 4.)))
        for i in range(count):
            place += dist / count
            places.append(place)
            out = feeds and dist > 0. and place > tip
            force.append(-500. * speed if out else 0.)
        tip = max(tip, place)
    return force, places

# Filament that was pulled back pulls at nothing until it is at the tip of
# the nozzle again: whoever pulled it back, a tool that feeds is none that
# does not, and one that does not is still found
def test_pulled_back():
    flush = ((1.6, 20.), (6., 3.), (0, .5))
    for what, back, moves, shifts in (
        # (the printer pushes it forth by itself, ahead of the first move of
        # the file: the first purge of a print)
        ("the printer", 8., ((8., 15.),) + flush, True),
        ("the file", 8.8, ((8., 20.), (.8, 20.)) + flush, False),
        ("both", 14.8, ((8., 15.), (6.8, 20.)) + flush, True),
        ("the file, in the purge", 8.,
         ((-7., 40.), (0., .5), (15., 15.)) + flush, False),
        ("nobody", 0., flush, False)):
        for feeds in (True, False):
            p = Printer(ON)
            p.retracted = [back] * 8
            if shifts:
                # (a moment after the first push has begun)
                p.shifts_at = p.now + .8
            force, places = extrude(back, moves, feeds)
            when, pull = p.purge(force, places=places), p.purge_pull()[0]
            check(pull is not None and (when is None) == feeds
                  and (1400. < pull < 10000. if feeds else pull == 0.),
                  "pulled back by %s, a tool that feeds: %s - paused: %s, %s"
                  % (what, feeds, when, pull))
        # Too short to tell: nothing is said, and the next purge that is
        # long enough does
        p = Printer(ON)
        p.retracted = [back] * 8
        force, places = extrude(back, moves[:-2] + ((1., 3.), (0, .5)), False)
        check(p.purge(force, places=places) is None
              and p.purge_pull()[0] is None, "pulled back by %s, a short"
              " purge: %s, %s" % (what, p.ran, p.purge_pull()))
        force, places = extrude(back, moves, False)
        check(p.purge(force, places=places) is not None,
              "pulled back by %s, the purge after a short one" % (what,))
    print("ok   filament that was pulled back, and only comes forth again")

# A nozzle that is not full yet: the pull takes its time.  It is no tool
# that feeds nothing, and one that does not feed is found when its purge is
# over, however that ends
def test_fills():
    # (wherever the batches of the samples begin)
    for skip in range(8):
        p = Printer(ON)
        p.retracted = [8.8] * 8
        check(p.purge(FILLS[skip:], FILLED[skip:], rate=RATE / 8.) is None
              and not p.ran and p.purge_pull()[0] >= 1000.,
              "a nozzle that fills: %s, %s" % (p.said, p.purge_pull()))
    def paused(moves, leaves=None, length=0.):
        p = Printer(ON)
        force, places = extrude(0., ((20., 5.),) + moves, False)
        if leaves is not None:
            p.handlers["indx_nozzle_cleaner:purge_position"]()
            p.handlers["indx_nozzle_cleaner:leaves_bin"]()
            p.flush(p.now + leaves)
            when = p.play(force, places=places)
        else:
            when = p.purge(force, places=places)
        check(when is not None and p.ran == ["(pause)", "PAUSE\nM400"]
              and p.module.purge is None, "a purge without a pull, then %s,"
              " %s: %s" % (moves, leaves, when))
        return when - .8
    # (20 mm take 4 s)
    for moves in ((0, 2.),), ((-1., 20.), (0, 2.)):
        when = paused(moves)
        check(3.9 < when < 4.5, "it stops, %s: %s" % (moves, when))
    check(3. < paused(((0, 2.),), 3.8) < 3.3, "it leaves the bin")
    # The pull is enough only in the last samples before the nozzle leaves
    # the bin, and more of the same batch come after that (#460).  What
    # comes after it does not count
    for part, enough in ((.25, False), (.5, False), (.75, True), (1., True)):
        p = Printer(ON)
        p.handlers["indx_nozzle_cleaner:purge_position"]()
        # (60 batches, a third of them at rest)
        batch = BATCH / RATE
        places = [0.] * 20 + [5. * batch * i for i in range(41)]
        p.handlers["indx_nozzle_cleaner:leaves_bin"]()
        p.flush(p.now + (50. + part) * batch)
        def pull(at):
            return 0. if at < 20. else -900. if at < 50.5 else -8000.
        force = [pull(i / 16.) for i in range(60 * 16)]
        when = p.play(force, rate=16. / batch,
                      places=[places[i // 16] + i % 16 / 16.
                              * (places[i // 16 + 1] - places[i // 16])
                              for i in range(60 * 16)])
        check((when is None) == enough and p.module.purge is None,
              "the nozzle leaves in a batch, %s: %s, %s"
              % (part, when, p.purge_pull()))
    # Nothing tells that it is over: it is after 20 mm (and the 9.8 before)
    when = paused(((60., 5.),))
    check(5.9 < when < 6.3, "it never ends: %s" % (when,))
    print("ok   a nozzle that is not full yet, and when a purge is over")

######################################################################
# The fan of the heat break
######################################################################

FAN_SCRIPT = "stall_gcode:\n    _HEATBREAK_FAN_STALLED\n"

# The head, which runs its fan by itself (Prusa's app.cpp and hal_tim.cpp):
# at full power while its nozzle is heated or hot, while its board is hot,
# and in its test mode.  It is fine when it is off, when it turns, and in
# its first two seconds.
class FanHead:
    def __init__(self):
        self.mcu, self.fileoutput = self, False
        self.state, self.reports, self.frozen = "ready", 100, False
        self.temp, self.target, self.testing = 25., 0, False
        self.hot_board = False
        # Its target after an M104 S0, and how long that takes (s)
        self.off_at, self.lag = None, 0.
        self.stopped, self.started, self.wrong_flag = False, None, False
        self.last = self._report(0.)
    def is_fileoutput(self):
        return self.fileoutput
    def _report(self, now):
        on = (self.target > 0 or (self.temp or 0.) > 50. or self.hot_board
              or self.testing)
        if not on:
            self.started = None
        elif self.started is None:
            self.started = now
        since = now - self.started if on else 0.
        rpm = 13363 if on and since > .5 and not self.stopped else 0
        ok = not on or rpm > 0 or since < 2.
        return {'state': self.state, 'nozzle_temp': self.temp,
                'target': self.target, 'heatbreak_fan_rpm': rpm,
                'heatbreak_fan_speed': 1. if on else 0.,
                'heatbreak_fan_ok': ok and not self.wrong_flag}
    def report(self, now):
        if self.off_at is not None and now >= self.off_at:
            self.target, self.off_at = 0, None
        if not self.frozen:
            self.reports += 1
            self.last = self._report(now)
    def get_status(self, eventtime):
        return dict(self.last, state=self.state, status_reports=self.reports)

# Klippy with the real tool changer (print_job_test.py)
class FanPrinter(print_job_test.Machine):
    config_error = command_error = CommandError
    NOW, NEVER = 0., 9e99
    def __init__(self, options=FAN_SCRIPT):
        self.handlers, self.callbacks, self.timer = {}, [], None
        self.said, self.raw = [], []
        self.fails, self.beeps, self.shutdown = (), 0, False
        # (what fails when it has paused the print: the park, say)
        self.fails_paused = ()
        # (a command that runs: what waits for the g-code has to wait)
        self.running = False
        print_job_test.Machine.__init__(self)
        self.head = FanHead()
        self.selftest = type("Selftest", (), {'running': False})()
        self.reactor.NOW, self.reactor.NEVER = self.NOW, self.NEVER
        self.reactor.register_timer = self.register_timer
        self.reactor.register_callback = self.callbacks.append
        self.objects.update({
            'gcode': self, 'gcode_macro': self, 'indx_head': self.head,
            'indx_toolchanger': self.changer,
            'indx_selftest': self.selftest})
        resume, self.pause_sent = self.objects['pause_resume'], False
        resume.send_pause_command = self.send_pause
        resume.is_pause_held = lambda: resume.is_paused or self.pause_sent
        fileconfig = configfile.ConfigFileReader().build_fileconfig(
            "[indx_heatbreak_fan]\n" + options, "printer.cfg")
        self.module = indx_heatbreak_fan.load_config(
            configfile.ConfigWrapper(self, fileconfig, {},
                                     "indx_heatbreak_fan"))
        if "klippy:ready" in self.handlers:
            self.handlers["klippy:ready"]()
    # (or there is no pause: the print comes to its end before it can stop, or
    # a line of it has failed, and it is only over once that has its turn)
    ends = None
    def send_pause(self):
        self.ran.append("(pause)")
        self.pause_sent = self.ends is None
        if self.ends in ("complete", "cold"):
            self.end()
        if self.ends == "cold":
            # (its last lines have turned the nozzle off)
            self.head.target = 0
            self.head.report(self.reactor.now)
        return self.pause_sent
    # klippy
    def get_reactor(self):
        return self.reactor
    def load_object(self, config, name):
        return self.objects[name]
    def register_event_handler(self, event, callback):
        self.handlers[event] = callback
    def register_timer(self, callback, waketime):
        self.timer, self.waketime = callback, waketime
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
        return Template(config.get(option).strip())
    @contextlib.contextmanager
    def get_mutex(self):
        yield
    def respond_info(self, msg, log=True):
        check(';' not in msg, msg)
        self.said.append(msg)
    def respond_raw(self, msg):
        self.raw.append(msg)
    def run_script_from_command(self, script):
        self.ran.append(script)
        for line in script.split("\n"):
            if line in self.fails:
                raise CommandError(line)
            # (the script of the macros: sd_error_cancel_test.py)
            if line in ("PAUSE", "_HEATBREAK_FAN_STALLED"):
                self.pause()
            if line in self.fails_paused:
                raise CommandError(line)
            if line in ("M104 S0", "_HEATBREAK_FAN_STALLED"):
                if self.head.lag:
                    self.head.off_at = self.reactor.now + self.head.lag
                else:
                    self.head.target = 0
    # A print of a file, or of a host; its pause and its resume
    def print_file(self):
        self.objects['print_stats'].start()
        self.heat()
        self.look()
    def print_host(self):
        self.host_print('start')
        self.host_streams()
        self.heat()
    def heat(self):
        self.head.target, self.head.temp = 215, 215.
    def pause(self):
        self.objects['pause_resume'].is_paused = True
        stats = self.objects['print_stats']
        if stats.state == "printing":
            stats.state = "paused"
        self.look()
    def resume(self):
        self.heat()
        self.objects['pause_resume'].is_paused = False
        stats = self.objects['print_stats']
        if stats.state == "paused":
            stats.state = "printing"
        self.look()
    def end(self):
        self.objects['pause_resume'].is_paused = False
        self.objects['print_stats'].state = "complete"
        if self.changer.from_host is not None:
            self.host_print('end')
        self.look()
    # So many seconds.  Returns when the first thing was said or run (s)
    def play(self, seconds):
        start, before = self.reactor.now, len(self.said) + len(self.ran)
        first = None
        for i in range(int(seconds * 10. + .5)):
            self.reactor.now += .1
            self.head.report(self.reactor.now)
            while self.timer is not None and self.waketime <= self.reactor.now:
                self.waketime = self.timer(self.reactor.now)
            while self.callbacks and not self.running:
                self.callbacks.pop(0)(self.reactor.now)
            if first is None and len(self.said) + len(self.ran) > before:
                first = self.reactor.now - start
        return first
    def took(self):
        res = self.said, self.ran, self.raw, self.beeps
        self.said, self.ran, self.raw, self.beeps = [], [], [], 0
        return res

STALL, ALREADY = "The heat break fan on the tool head isn't", "already been"
END_PROMPT = "// action:prompt_end"

def quiet(p, seconds, what):
    p.play(seconds)
    said, ran, raw, beeps = p.took()
    check(not said and not ran and not beeps, "%s: said %s, ran %s"
          % (what, said, ran))

def test_fan_in_a_print():
    for kind in ("file", "host"):
        p = FanPrinter()
        getattr(p, "print_" + kind)()
        quiet(p, 1800., "a fan that turns")
        p.head.stopped = True
        when = p.play(60.)
        said, ran, raw, beeps = p.took()
        check(9.9 <= when <= 11. and len(said) == 1 and STALL in said[0]
              and ALREADY not in said[0]
              and ran == ["_HEATBREAK_FAN_STALLED\nM400"] and beeps == 1
              and not raw and p.look()[2] == "paused"
              and p.module.get_status(0.)['stalled'],
              "a %s's print after %s s: %s, %s, %d beeps, %s"
              % (kind, when, said, ran, beeps, p.look()))
        # In the pause it cools down, and the fan goes off.  RESUME heats
        # it again: the message goes, and a fan that still doesn't turn is
        # said once more, but the print goes on
        p.head.temp = 30.
        quiet(p, 600., "the pause")
        p.resume()
        when = p.play(300.)
        said, ran, raw, beeps = p.took()
        check(9.9 <= when <= 14. and len(said) == 1 and STALL in said[0]
              and ALREADY in said[0] and not ran and not beeps
              and raw == [END_PROMPT] and p.look()[2] == "printing",
              "it goes on without its fan: %s, %s, %s" % (said, ran, raw))
        # It turns, for a moment: the next stall is another one
        p.head.stopped = False
        p.play(.6)
        p.head.stopped = True
        p.play(60.)
        said, ran, raw, beeps = p.took()
        check(len(said) == 1 and ALREADY not in said[0] and len(ran) == 1
              and beeps == 1 and p.look()[2] == "paused",
              "another stall in the print: %s, %s" % (said, ran))
        # A cancel ends the message, too.  The next print has its own
        # pause for a fan that nobody has looked at
        p.end()
        check(p.took()[2] == [END_PROMPT], "the message after a cancel")
        getattr(p, "print_" + kind)()
        p.play(60.)
        said, ran, raw, beeps = p.took()
        check(len(said) == 1 and len(ran) == 1 and beeps == 1
              and p.look()[2] == "paused", "the next print: %s, %s"
              % (said, ran))
    print("ok   a heat break fan that has stopped pauses a print, once")

def test_fan_no_alarm():
    # A fan that turns now and then
    p = FanPrinter()
    p.print_file()
    p.play(5.)
    for i in range(30):
        p.head.stopped = True
        quiet(p, 9.5, "9.5 s without a good report")
        p.head.stopped = False
        quiet(p, .6, "a good report")
    p.head.stopped = True
    # The head does not report, or starts again
    p.play(6.)
    p.head.frozen = True
    quiet(p, 60., "reports that are old")
    p.head.frozen = False
    quiet(p, 9., "reports that come again")
    p.head.state = "startup"
    quiet(p, 60., "a head that starts")
    p.head.state = "ready"
    quiet(p, 9., "a head that has just started")
    # Not fine, and a speed all the same
    p.head.stopped, p.head.wrong_flag = False, True
    quiet(p, 60., "13363 rpm")
    # The nozzle is cold and the fan off, and whether it could turn
    # makes no difference
    p = FanPrinter()
    p.head.stopped = True
    p.print_file()
    p.head.target, p.head.temp = 0, 25.
    quiet(p, 60., "a cold nozzle")
    p.head.temp = None
    quiet(p, 60., "no nozzle")
    # ... nor the fan that runs for the board of the head alone
    p.head.hot_board = True
    quiet(p, 60., "a hot board")
    # The self-tests turn it on, and say themselves what they find
    p.end()
    p.head.testing = p.selftest.running = True
    p.heat()
    quiet(p, 60., "a self-test")
    # Switched off, in klippy's batch mode, and after a shutdown
    p = FanPrinter("enable: False\n" + FAN_SCRIPT)
    check(p.timer is None and p.module.get_status(0.) == {
        'enabled': False, 'stalled': False}, "it is not off")
    p.head.stopped = True
    p.print_file()
    quiet(p, 60., "enable: False")
    p = FanPrinter()
    p.head.stopped, p.shutdown = True, True
    p.print_file()
    quiet(p, 60., "a shutdown")
    p.timer, p.head.fileoutput = None, True
    p.handlers["klippy:ready"]()
    check(p.timer is None, "it looks in batch mode")
    print("ok   no alarm of the heat break fan without a stall")

def test_fan_without_a_print():
    p = FanPrinter()
    p.head.stopped = True
    for i in range(2):
        # Each time that the nozzle is heated; and once
        p.heat()
        when = p.play(60.)
        said, ran, raw, beeps = p.took()
        check(9.9 <= when <= 14. and len(said) == 2 and STALL in said[0]
              and "nozzle heater was turned off" in said[1]
              and ran == ["M104 S0"] and not beeps and not p.head.target,
              "no print: %s, %s" % (said, ran))
        p.head.temp = 25.
        quiet(p, 60., "it is cold")
    # Somebody heats it again and again while it is still hot, and the head
    # takes a moment for its target: it goes off each time, said each time
    p = FanPrinter()
    p.head.stopped, p.head.lag = True, .6
    p.heat()
    p.play(60.)
    p.took()
    for i in range(3):
        p.head.temp = 150.
        quiet(p, 30., "still hot, and not heated")
        p.heat()
        when = p.play(30.)
        said, ran, raw, beeps = p.took()
        check(when <= 2. and len(said) == 1
              and "nozzle heater was turned off" in said[0]
              and ran == ["M104 S0"] and not beeps and not p.head.target,
              "heated again while hot: after %s s %s, %s"
              % (when, said, ran))
    # Hot, but not heated: nothing to switch off
    p = FanPrinter()
    p.head.stopped = True
    p.head.temp = 120.
    p.play(60.)
    said, ran, raw, beeps = p.took()
    check(len(said) == 1 and not ran, "a nozzle that cools down: %s, %s"
          % (said, ran))
    # A pause that somebody else made (M600 has its own message, and needs
    # the nozzle).  The print is paused for the fan when it goes on.
    for kind in ("file", "host"):
        p = FanPrinter()
        getattr(p, "print_" + kind)()
        p.play(20.)
        p.pause()
        p.head.stopped = True
        p.play(300.)
        said, ran, raw, beeps = p.took()
        check(len(said) == 1 and STALL in said[0] and not ran and not beeps
              and p.head.target == 215, "in a pause of a %s's print: %s, %s"
              % (kind, said, ran))
        p.resume()
        when = p.play(60.)
        said, ran, raw, beeps = p.took()
        check(9.9 <= when <= 11. and len(ran) == 1 and beeps == 1
              and p.look()[2] == "paused", "after that pause: %s, %s"
              % (said, ran))
    # ... and a pause of klippy without a print
    p = FanPrinter()
    p.heat()
    p.pause()
    p.head.stopped = True
    p.play(60.)
    said, ran, raw, beeps = p.took()
    check(len(said) == 1 and not ran, "a pause with no print: %s, %s"
          % (said, ran))
    print("ok   a heat break fan that has stopped without a print")

# The pause has to wait for the command that runs
def test_fan_late():
    def busy(change):
        p = FanPrinter()
        p.print_file()
        p.head.stopped = p.running = True
        p.play(200.)
        said, ran, raw, beeps = p.took()
        check(len(said) == 1 and not ran, "while a command runs: %s, %s"
              % (said, ran))
        change(p)
        p.running = False
        p.play(5.)
        return p, p.took()
    p, (said, ran, raw, beeps) = busy(lambda p: None)
    check(len(ran) == 1 and beeps == 1, "after the command: %s" % (ran,))
    def turns(p):
        p.head.stopped = False
        p.play(1.)
    p, (said, ran, raw, beeps) = busy(turns)
    check(not said and not ran and p.look()[2] == "printing",
          "a fan that turns again: %s, %s" % (said, ran))
    p, (said, ran, raw, beeps) = busy(lambda p: p.end())
    check(ran == ["M104 S0"] and not beeps, "the print is over: %s, %s"
          % (said, ran))
    p, (said, ran, raw, beeps) = busy(lambda p: p.pause())
    check(not said and not ran and not beeps, "a pause came first: %s, %s"
          % (said, ran))
    # The next print has begun by then: its fan has its own time to turn, and
    # it is stopped once if it doesn't (#486)
    for kind in ("file", "host"):
        for turned in (False, True):
            def follows(p):
                p.end()
                getattr(p, "print_" + kind)()
                p.head.stopped = not turned
            p, (said, ran, raw, beeps) = busy(follows)
            check(not said and not ran and not beeps
                  and p.look()[2] == "printing", "the print after it, of a"
                  " %s: %s, %s" % (kind, said, ran))
            when = p.play(60.)
            said, ran, raw, beeps = p.took()
            check((when is None and not ran) if turned else
                  (4.9 <= when <= 6. and len(said) == len(ran) == beeps == 1
                   and p.look()[2] == "paused"), "the fan of the print after"
                  " it, of a %s: after %s s %s, %s" % (kind, when, said, ran))
    # A host's print of which nothing moves right then
    p = FanPrinter()
    p.print_host()
    p.objects['idle_timeout'].state = "Ready"
    p.head.stopped = True
    p.play(60.)
    said, ran, raw, beeps = p.took()
    check(len(said) == 1 and not ran, "a print that waits: %s, %s"
          % (said, ran))
    p.host_streams()
    p.play(1.)
    said, ran, raw, beeps = p.took()
    check(not said and len(ran) == 1 and beeps == 1, "it moves again: %s, %s"
          % (said, ran))
    # Without a script, and with one that fails: before it has paused the
    # print, or in its pause, which is not made again then.  And a PAUSE that
    # fails.  The nozzle is off after all of them
    script, pause = "_HEATBREAK_FAN_STALLED", ["(pause)", "PAUSE"]
    for options, fails, fails_paused, want in (
            ("", (), (), pause), ("stall_gcode:\n", (), (), pause),
            (FAN_SCRIPT, (script,), (), pause),
            (FAN_SCRIPT, (), (script,), []),
            ("", (), ("PAUSE",), pause),
            (FAN_SCRIPT, (script,), ("PAUSE",), pause)):
        p = FanPrinter(options)
        p.fails, p.fails_paused = fails, fails_paused
        p.print_file()
        p.head.stopped = True
        p.play(60.)
        said, ran, raw, beeps = p.took()
        want = ([script + "\nM400"] * (options == FAN_SCRIPT) + want
                + ["M104 S0\nM400"])
        check(ran == want and beeps == 1 and p.look()[2] == "paused"
              and p.head.target == 0 and "Heat the nozzle" in said[-1],
              "%r: %s, %s" % (options, said, ran))
    # The print comes to its end before it can stop, or has just failed: no
    # pause is held for it, nobody is told of one, and the nozzle is off (#480)
    for options, fails in (("", ()), (FAN_SCRIPT, (script,))):
        for ends in ("complete", "cold", "failing"):
            off = ends != "cold"
            p = FanPrinter(options)
            p.fails, p.ends = fails, ends
            p.print_file()
            p.head.stopped = True
            p.play(60.)
            said, ran, raw, beeps = p.took()
            check(ran == [script + "\nM400"] * len(fails)
                  + ["(pause)"] + ["M104 S0"] * off and not beeps
                  and p.head.target == 0
                  and ("nozzle heater was turned off" in said[-1]) == off
                  and not [s for s in said if "is paused" in s
                           or "you resume" in s],
                  "%r, a print that is %s: %s, %s" % (options, ends, said, ran))
    print("ok   a pause for the heat break fan that comes late")

def main():
    logging.disable(logging.CRITICAL)
    test_record()
    test_no_alarm()
    test_action()
    test_borders()
    test_tool_change()
    test_message()
    test_M591()
    test_empty()
    test_not_empty()
    test_pulled_back()
    test_fills()
    test_fan_in_a_print()
    test_fan_no_alarm()
    test_fan_without_a_print()
    test_fan_late()
    print("PASSED")

if __name__ == "__main__":
    main()
