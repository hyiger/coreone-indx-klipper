#!/usr/bin/env python3
# The slicer profile of coreone/slicer/make_profile.py: an output file
# that is there stays as it was when the input is not a whole
# configuration, when it is the input, or when writing fails
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import importlib.util, os, stat, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.normpath(os.path.join(TEST_DIR, "..", "..", "slicer",
                                       "make_profile.py"))
spec = importlib.util.spec_from_file_location("make_profile", SCRIPT)
mp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mp)

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

OLD = "; what was there before\nkeep = this\n"
# A configuration with every setting that the script replaces
WHOLE = "".join(["%s = old\n" % (key,) for key in
                 sorted(list(mp.SETTINGS) + list(mp.GCODE_FILES))]
                + ["printer_settings_id = draft\n",
                   "printer_notes = PRINTER_VENDOR_PRUSA3D\n"])

def write(path, text):
    with open(path, "w") as f:
        f.write(text)

def read(path):
    with open(path) as f:
        return f.read()

# What main() ends with: None, or the message of SystemExit
def run(*argv):
    try:
        mp.main(list(argv))
    except SystemExit as e:
        return str(e)
    return None

def test_not_whole(tmp):
    src, dst = os.path.join(tmp, "in.ini"), os.path.join(tmp, "out.ini")
    # (the settings that are replaced come early in the file: what is behind
    # them can be missing as well, and the last number be cut short)
    behind = WHOLE + "travel_speed = 300\n"
    for text in ("printer_settings_id = draft\n", "", behind[:-1],
                 behind[:-3], behind[:-10]):
        write(src, text)
        write(dst, OLD)
        err = run(src, dst)
        check(err is not None and "not a whole configuration" in err,
              "a part of a configuration, %r: %s" % (text[-20:], err))
        check(read(dst) == OLD, "the output was changed: %r" % (read(dst),))
    check(sorted(os.listdir(tmp)) == ["in.ini", "out.ini"],
          "files left behind: %s" % (os.listdir(tmp),))

def test_same_file(tmp):
    src = os.path.join(tmp, "in.ini")
    link = os.path.join(tmp, "link.ini")
    os.symlink(src, link)
    for text in ("printer_settings_id = draft\n", WHOLE):
        write(src, text)
        for dst in (src, link, os.path.join(tmp, ".", "in.ini")):
            err = run(src, dst)
            check(err is not None and "input as well" in err,
                  "%s for %s: %s" % (dst, src, err))
            check(read(src) == text, "the input was changed")
    os.unlink(link)

def test_failed_write(tmp):
    src, dst = os.path.join(tmp, "in.ini"), os.path.join(tmp, "out.ini")
    write(src, WHOLE)
    write(dst, OLD)
    replace = os.replace
    def fail(a, b):
        raise OSError(28, "No space left on device")
    os.replace = fail
    try:
        run(src, dst)
        check(False, "the write did not fail")
    except OSError:
        pass
    finally:
        os.replace = replace
    check(read(dst) == OLD, "the output was changed: %r" % (read(dst),))
    check(sorted(os.listdir(tmp)) == ["in.ini", "out.ini"],
          "files left behind: %s" % (os.listdir(tmp),))

def test_converts(tmp):
    src, dst = os.path.join(tmp, "in.ini"), os.path.join(tmp, "out.ini")
    write(src, WHOLE)
    # Into a new file, and over one that is there (whose mode it keeps,
    # and through a link to it)
    check(run(src, dst) is None, "a whole configuration was refused")
    new = read(dst)
    check("gcode_flavor = klipper\n" in new
          and "printer_settings_id = draft (Klipper)\n" in new
          and mp.NOTE in new and "= old\n" not in new,
          "the profile: %r" % (new,))
    write(dst, OLD)
    os.chmod(dst, 0o640)
    link = os.path.join(tmp, "link.ini")
    os.symlink(dst, link)
    check(run(src, link) is None, "a whole configuration was refused")
    check(os.path.islink(link) and read(dst) == new,
          "the profile through a link")
    check(stat.S_IMODE(os.stat(dst).st_mode) == 0o640,
          "the mode of the output: %o" % (os.stat(dst).st_mode,))
    os.unlink(link)
    check(sorted(os.listdir(tmp)) == ["in.ini", "out.ini"],
          "files left behind: %s" % (os.listdir(tmp),))

def main():
    for test in (test_not_whole, test_same_file, test_failed_write,
                 test_converts):
        with tempfile.TemporaryDirectory() as tmp:
            test(tmp)
        print("ok   %s" % (test.__name__,))

if __name__ == "__main__":
    main()
