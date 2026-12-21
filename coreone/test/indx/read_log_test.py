#!/usr/bin/env python3
# What the tests of the simulated machine read of klippy's log
# (read_log() of run_tool_offset_test.py) when the log rotates at
# midnight between two reads: the new file is shorter than the old one
# was, and every line comes once
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
from run_tool_offset_test import read_log

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def append(path, text):
    with open(path, "a") as f:
        f.write(text)

# As queuelogger.py's TimedRotatingFileHandler does it
def rotate(path, date):
    os.rename(path, "%s.%s" % (path, date))
    open(path, "w").close()

def test_plain(tmp):
    path = os.path.join(tmp, "klippy.log")
    append(path, "start\n")
    text, state = read_log(path, None)
    check(text == "start\n", "the first read: %r" % (text,))
    append(path, "one\n")
    text, state = read_log(path, state)
    check(text == "one\n", "a read after it: %r" % (text,))
    text, state = read_log(path, state)
    check(text == "", "nothing new: %r" % (text,))

def test_rotated(tmp):
    path = os.path.join(tmp, "klippy.log")
    append(path, "x" * 5000 + "\n")
    text, state = read_log(path, None)
    # What came before midnight, and what after it
    append(path, "lost samples were noticed\n")
    rotate(path, "2026-01-01")
    append(path, "klippy restarts: the stream is stopped\n")
    text, state = read_log(path, state)
    check(text == "lost samples were noticed\n"
          "klippy restarts: the stream is stopped\n",
          "the read over the rotation: %r" % (text,))
    text, state = read_log(path, state)
    check(text == "", "a read after it: %r" % (text,))
    append(path, "two\n")
    text, state = read_log(path, state)
    check(text == "two\n", "the new file: %r" % (text,))

def test_rotated_away(tmp):
    # (the old file is gone already: the new one is read whole)
    path = os.path.join(tmp, "klippy.log")
    append(path, "x" * 5000 + "\n")
    text, state = read_log(path, None)
    rotate(path, "2026-01-01")
    os.unlink(path + ".2026-01-01")
    append(path, "new\n")
    text, state = read_log(path, state)
    check(text == "new\n", "the read: %r" % (text,))

def test_truncated(tmp):
    path = os.path.join(tmp, "klippy.log")
    append(path, "x" * 5000 + "\n")
    text, state = read_log(path, None)
    with open(path, "w") as f:
        f.write("short\n")
    text, state = read_log(path, state)
    check(text == "short\n", "a file that was cut short: %r" % (text,))

def main():
    for test in (test_plain, test_rotated, test_rotated_away,
                 test_truncated):
        with tempfile.TemporaryDirectory() as tmp:
            test(tmp)
        print("ok   %s" % (test.__name__,))

if __name__ == "__main__":
    main()
