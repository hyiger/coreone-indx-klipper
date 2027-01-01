#!/usr/bin/env python3
# The pictures of a command window in the quick start (coreone/docs/QUICKSTART.md).
#
#   CHROME=<a Chrome or Chromium> python3 coreone/docs/pictures/terminal_pictures.py [name ...]
#
# They are drawn, not taken: the lines are those that coreone/install.sh and
# coreone/host/check-install.sh write (the words of their "say", "ok" and
# "echo" lines), with a made-up version and printer name.  When the words of
# a script change, change them here as well and run this again.
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import html, os, re, subprocess, sys, tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.realpath(__file__))
VERSION = "v0.13.0-indx.2"
PROMPT = "pi@printer:~ $ "

# Use the same revision that check-install.sh compares with the installed copy.
installer = Path(HERE).parents[1] / "host" / "dockside-web.sh"
pin = re.search(r'^DOCKSIDE_COMMIT="([0-9a-f]{40})"$', installer.read_text(), re.M)
if not pin:
    sys.exit("Cannot read DOCKSIDE_COMMIT from %s" % installer)
DOCKSIDE = pin.group(1)[:7]

PICTURES = {
    "qs-term-update": [
        ("prompt", "~/klipper/coreone/install.sh --version " + VERSION),
        ("say", "Fetching the Klipper of https://github.com/hyiger/coreone-indx-klipper.git"),
        ("say", "Python modules"),
        ("say", "Klipper " + VERSION),
        ("say", "printer.cfg stays as it is"),
        ("say", "Dockside"),
        ("say", "Dockside on the display starts again, with the new version"),
        ("say", "Done: Klipper %s (%s)" % (VERSION, VERSION)),
        ("", ""),
        ("", "The firmware of the printer has to be of the same version:"),
        ("", "  https://github.com/hyiger/coreone-indx-klipper/releases/tag/" + VERSION),
        ("", "How it gets on the printer, and what comes after: ~/klipper/coreone/docs/INSTALL.md"),
        ("", ""),
        ("say", "Checking the installation"),
        ("", "(Until the firmware file is flashed, it says that Klipper can not reach the printer)"),
        ("dim", "..."),
    ],
    "qs-term-check": [
        ("prompt", "~/klipper/coreone/install.sh --check"),
        ("", "The Raspberry Pi printer, 2026-12-26 14:05"),
        ("ok", "Klipper for the Core One with INDX is installed: " + VERSION),
        ("ok", "Moonraker answers"),
        ("ok", "Klipper is ready"),
        ("ok", "the printer is connected by USB (/dev/coreone-xbuddy)"),
        ("ok", "the printer's firmware is the version of Klipper (%s)" % VERSION),
        ("ok", "Dockside is the version of this Klipper (%s)" % DOCKSIDE),
        ("ok", "Dockside opens in a browser: http://printer.local/dockside/"),
        ("ok", "Filament DB and its bridge are the version of this Klipper"),
        ("ok", "Dockside runs on the display"),
        ("ok", "the Raspberry Pi has enough power"),
        ("ok", "21 GB are free on the Raspberry Pi"),
        ("", ""),
        ("", "Everything that was looked at is right."),
        ("prompt", ""),
    ],
}

STYLE = """
body { margin: 0; background: #ffffff; }
.win { margin: 16px; border-radius: 10px; overflow: hidden; width: 980px;
       box-shadow: 0 4px 18px rgba(0,0,0,.25); font: 15px/1.45 Menlo, "DejaVu Sans Mono", monospace; }
.bar { background: #3a3d41; height: 30px; display: flex; align-items: center; padding: 0 12px; gap: 8px; }
.dot { width: 12px; height: 12px; border-radius: 50%; }
.title { color: #c8c8c8; font: 13px -apple-system, "Segoe UI", sans-serif; margin-left: 12px; }
pre { margin: 0; padding: 14px 16px 18px; background: #1e1f22; color: #d7d7d7; white-space: pre-wrap; }
.prompt { color: #7fd17f; } .cmd { color: #ffffff; } .say { color: #8ab4f8; }
.ok { color: #7fd17f; } .dim { color: #888888; }
"""

def line(kind, text):
    t = html.escape(text)
    if kind == "prompt":
        return '<span class="prompt">%s</span><span class="cmd">%s</span>' % (html.escape(PROMPT), t)
    if kind == "say":
        return '<span class="say">==&gt;</span> ' + t
    if kind == "ok":
        return '<span class="ok">OK</span>       ' + t
    if kind == "dim":
        return '<span class="dim">%s</span>' % t
    return t

def page(lines):
    body = "\n".join(line(k, t) for k, t in lines)
    dots = "".join('<span class="dot" style="background:%s"></span>' % c
                   for c in ("#ff5f57", "#febc2e", "#28c840"))
    return ('<!DOCTYPE html><html><head><meta charset="utf-8"><style>%s</style></head><body>'
            '<div class="win"><div class="bar">%s<span class="title">pi@printer: ~</span></div>'
            '<pre>%s</pre></div></body></html>') % (STYLE, dots, body)

def main(names):
    chrome = os.environ.get("CHROME")
    if not chrome:
        sys.exit("CHROME has to name a Chrome or Chromium")
    for name in names or PICTURES:
        lines = PICTURES[name]
        height = 32 + 30 + 32 + int(len(lines) * 15 * 1.45) + 24
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "page.html")
            with open(src, "w") as f:
                f.write(page(lines))
            out = os.path.join(HERE, name + ".png")
            subprocess.run([chrome, "--headless", "--disable-gpu", "--hide-scrollbars",
                            "--force-device-scale-factor=1", "--window-size=1012,%d" % height,
                            "--screenshot=" + out, "file://" + src],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("ok    ", name)

if __name__ == "__main__":
    main(sys.argv[1:])
