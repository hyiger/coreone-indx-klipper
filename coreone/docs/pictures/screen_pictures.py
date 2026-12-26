#!/usr/bin/env python3
# The pictures of the printer's own screen in the guides.
#
#   python3 coreone/docs/pictures/screen_pictures.py <folder> [name ...]
#
# No printer is needed: the questions are the ones that the macros of
# coreone/macros make, drawn by the code of the screen
# (klippy/extras/ili9488_ui.py) as coreone/test/indx/prompt_fit_test.py
# draws them.  So a text that was changed in a macro needs no new photo:
# run this again.  Without a name, every picture is made; "--list" says
# which questions there are.
#
# Needs what screen_ui_test.py needs (the python modules of klippy).
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "test", "indx"))
import prompt_fit_test as prompts
import screen_ui_test as screen

# The file, and the question that is on it (see --list)
PICTURES = {
    "screen-setup": "setup, a new printer",
    "screen-selftest": "self-test in the setup, 0 failed",
    "screen-parts": "parts: ready, found, missing",
    "screen-calibrate": "calibration.cfg, step docks",
    "screen-dock": "calibration.cfg, a dock",
    "screen-offer": "which one, no choice",
    "screen-offer-reader": "an offer with a reader",
    "screen-vendor": "which vendor",
    "screen-scanned": "scanned: one of the inventory",
    "screen-stuck": "filament.cfg, Tool 7's filament is stuck",
    "screen-no-filament": "filament.cfg, Tool 7 isn't feeding",
}

def draw(prompt, filename, zoom=2):
    pp = screen.PromptPrinter(loaded=["PLA"] * 8)
    screen.say(pp.printer, *(prompt + ["show"]))
    pp.printer.flush()
    panel = pp.printer.panel
    big = screen.Panel()
    big.pixels = [[px for px in row for _ in range(zoom)]
                  for row in panel.pixels for _ in range(zoom)]
    size = screen.ui.SCREEN_W, screen.ui.SCREEN_H
    screen.ui.SCREEN_W, screen.ui.SCREEN_H = [n * zoom for n in size]
    try:
        big.write_png(filename)
    finally:
        screen.ui.SCREEN_W, screen.ui.SCREEN_H = size

def main():
    args = sys.argv[1:]
    found = {}
    for name, prompt in prompts.all_prompts():
        found.setdefault(name, prompt)
    if args == ["--list"]:
        for name, prompt in found.items():
            print("%-52s %s" % (name, prompt[0][6:]))
        return
    if not args:
        raise SystemExit(__doc__ or "usage: screen_pictures.py <folder>")
    folder, only = args[0], args[1:]
    for name, question in PICTURES.items():
        if only and name not in only:
            continue
        if question not in found:
            raise SystemExit("%s: there is no question %r any more (--list)"
                             % (name, question))
        draw(found[question], os.path.join(folder, name + ".png"))
        print("ok   %s" % (name,))

if __name__ == "__main__":
    main()
