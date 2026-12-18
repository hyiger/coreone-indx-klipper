#!/usr/bin/env python3
# The check of the files of a release for what belongs to one person or
# printer (coreone/image/privacy-check.py): an image and a firmware that
# are made up here, clean and with one thing left in them at a time
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import contextlib, importlib.util, io, json, os, sys, tempfile, zlib

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.normpath(os.path.join(TEST_DIR, "..", "..", "image",
                                       "privacy-check.py"))
spec = importlib.util.spec_from_file_location("privacy_check", SCRIPT)
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

PASSWD = ("root:x:0:0:root:/root:/bin/bash\n"
          "nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin\n"
          "pi:x:1000:1000:,,,:/home/pi:/bin/bash\n")
MOONRAKER = """[authorization]
cors_domains:
    http://*.local
trusted_clients:
    10.0.0.0/8
    127.0.0.0/8
    192.168.0.0/16
    FE80::/10
"""
PRINTER = """[mcu]
serial: /dev/coreone-xbuddy
"""
GIT = """[remote "origin"]
	url = https://github.com/hyiger/coreone-indx-klipper.git
"""

# A tree as the image of a release has it
def make_image(root, files={}):
    tree = {
        "etc/passwd": PASSWD, "etc/hostname": "mainsailos\n",
        "etc/machine-id": "", "etc/ssh/sshd_config": "Port 22\n",
        "etc/ssh/ssh_host_ed25519_key.pub": "",
        "home/pi/.bash_history": "",
        "home/pi/.bashrc": "alias ll='ls -l'\n",
        # (MainsailOS comes with it)
        "home/pi/.wget-hsts": "github.com\t0\t1\t1797500000\t31536000\n",
        "home/pi/printer_data/config/moonraker.conf": MOONRAKER,
        "home/pi/printer_data/config/printer.cfg": PRINTER,
        "home/pi/printer_data/logs/.keep": "",
        "home/pi/klipper/.git/config": GIT,
        "home/pi/klipper/README.md": "Klipper\n",
        "boot/firmware/config.txt": "dtparam=audio=on\n",
        "usr/share/doc/copyright": "Copyright somebody <a@example.org>\n",
    }
    tree.update(files)
    for name, content in tree.items():
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(content)

def run_image(files={}, words=()):
    with tempfile.TemporaryDirectory() as root:
        make_image(root, files)
        report = pc.Report(words)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            pc.check_image(root, report, list(words))
        return report, out.getvalue()

def test_image():
    report, out = run_image()
    check(not report.problems and report.checks == 7,
          "a clean image: %s\n%s" % (report.problems, out))
    check(any("PRIVACY_WORDS" in n for n in report.notes)
          and any("mainsailos" in n for n in report.notes),
          "notes %s" % (report.notes,))
    for what, files, text in (
            ("an account", {"etc/passwd": PASSWD
                            + "anna:x:1001:1001::/home/anna:/bin/bash\n"},
             "the account 'anna'"),
            ("a home directory", {"home/anna/notes.txt": "x"}, "/home/anna"),
            ("a login by key", {"home/pi/.ssh/authorized_keys":
                                "ssh-ed25519 AAAA anna@laptop\n"},
             "/home/pi/.ssh/authorized_keys"),
            ("host keys", {"etc/ssh/ssh_host_ed25519_key": "secret"},
             "/etc/ssh/ssh_host_ed25519_key"),
            ("a login at GitHub", {"home/pi/.config/gh/hosts.yml": "x"},
             "/home/pi/.config/gh/hosts.yml"),
            ("a Wi-Fi", {"etc/NetworkManager/system-connections/home"
                         ".nmconnection": "[wifi]\nssid=Home\n"},
             "system-connections/home.nmconnection"),
            ("an old Wi-Fi", {"etc/wpa_supplicant/wpa_supplicant.conf":
                              'network={\n  ssid="Home"\n  psk="x"\n}\n'},
             "/etc/wpa_supplicant/wpa_supplicant.conf"),
            ("a history", {"home/pi/.bash_history": "ssh anna@nas\n"},
             "/home/pi/.bash_history"),
            ("a login for the network", {"root/.netrc": "machine x\n"},
             "/root/.netrc"),
            ("a name for git", {"root/.gitconfig":
                                "[user]\n\tname = Anna\n"},
             "/root/.gitconfig"),
            ("a log", {"home/pi/printer_data/logs/klippy.log": "Start\n"},
             "/home/pi/printer_data/logs/klippy.log"),
            ("a print", {"home/pi/printer_data/gcodes/part.gcode": "G28\n"},
             "/home/pi/printer_data/gcodes/part.gcode"),
            ("saved variables", {"home/pi/printer_data/variables.cfg":
                                 "[Variables]\n"}, "variables.cfg"),
            ("a board", {"home/pi/printer_data/config/printer.cfg":
                         "[mcu]\nserial: /dev/serial/by-id/usb-Klipper_"
                         "stm32f427xx_3A0041000F51333031373532-if00\n"},
             "printer.cfg has the serial number of a board"),
            ("a home network", {"home/pi/printer_data/config/moonraker.conf":
                                MOONRAKER + "    192.168.4.49\n"},
             "moonraker.conf has an address in a home network"),
            ("a login in a checkout", {"home/pi/klipper/.git/config":
                                       GIT.replace("https://", "https://"
                                                   "anna:token@")},
             "has a login in an address"),
            ("a name in a checkout", {"home/pi/klipper/.git/config":
                                      GIT + "[user]\n\tname = Anna\n"},
             "names a person or a login")):
        report, out = run_image(files)
        check(len(report.problems) == 1 and text in report.problems[0],
              "%s: %s" % (what, report.problems))
    # An e-mail address in a configuration file is for a person to read
    report, out = run_image({"home/pi/printer_data/config/crowsnest.conf":
                             "# by somebody <dev@example.org>\n"})
    check(not report.problems and any("dev@example.org" in n
                                      for n in report.notes),
          "an address: %s, %s" % (report.problems, report.notes))
    # What Raspberry Pi Imager is to fill in
    report, out = run_image({"boot/firmware/user-data":
                             "hostname: anna-printer\nusers:\n"})
    check(not report.problems and any("user-data sets hostname" in n
                                      for n in report.notes),
          "user-data: %s" % (report.notes,))
    report, out = run_image({"etc/machine-id": "0123456789abcdef\n"})
    check(any("machine-id" in n for n in report.notes), "machine-id")
    # A directory that is no image
    with tempfile.TemporaryDirectory() as root:
        report = pc.Report()
        with contextlib.redirect_stdout(io.StringIO()):
            pc.check_image(root, report, [])
        check(len(report.problems) == 1, "no image: %s" % (report.problems,))

def test_words():
    words = ["Anna Example", "ab", "KLIPPER-HOME-17"]
    check(pc.get_words({"PRIVACY_WORDS": "\n".join(words) + "\n\n"})
          == ["Anna Example", "KLIPPER-HOME-17"], "the list of words")
    check(pc.get_words({}) == [], "no list")
    words = pc.get_words({"PRIVACY_WORDS": "\n".join(words)})
    report, out = run_image(words=words)
    check(not report.problems and report.checks == 8
          and not any("PRIVACY_WORDS" in n for n in report.notes),
          "a clean image with words: %s" % (report.problems,))
    report, out = run_image({"usr/share/doc/notes": "made by anna example\n",
                             "var/lib/x.bin": "\x00\x01klipper-home-17\x02"},
                            words)
    check(len(report.problems) == 1
          and "word 1 of the list in /usr/share/doc/notes"
          in report.problems[0]
          and "word 2 of the list in /var/lib/x.bin" in report.problems[0],
          "words: %s" % (report.problems,))
    # The words themselves are not told
    check("anna" not in out.lower() and "home-17" not in out.lower(),
          "the output has a word: %s" % (out,))
    # ... wherever they are: the name of a file, of an account, of the
    # machine, an address in a configuration file
    report, out = run_image({
        "etc/passwd": PASSWD + "annaexample:x:1001:1001::/home/x:/bin/sh\n",
        "etc/hostname": "klipper-home-17\n",
        "home/pi/.ssh/Anna Example.pub": "ssh-ed25519 AAAA\n",
        "home/pi/printer_data/config/sonar.conf":
        "# anna example <a@klipper-home-17.example>\n"},
                            ["Anna Example", "annaexample",
                             "KLIPPER-HOME-17"])
    check(len(report.problems) >= 3 and "anna" not in out.lower()
          and "home-17" not in out.lower() and "[word 2]" in out
          and "[word 3]" in out and "[word 1]" in out,
          "names with a word in them: %s" % (out,))

def firmware(version, extra=b""):
    data = {"version": version, "build_versions": "gcc: 14.2.1",
            "commands": {}}
    return (b"\x00" * 64 + b"vectors" + zlib.compress(
        json.dumps(data).encode(), 9) + b"\xff" * 32 + extra)

def run_firmware(blob, words=()):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "klipper.bbf")
        with open(path, "wb") as f:
            f.write(blob)
        report = pc.Report(words)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            pc.check_firmware(path, report, list(words))
        return report, out.getvalue()

def test_firmware():
    report, out = run_firmware(firmware("v0.13.0-indx.1"))
    check(not report.problems and "version v0.13.0-indx.1" in out,
          "a release: %s\n%s" % (report.problems, out))
    report, out = run_firmware(firmware("v0.13.0-1108-g9ca3f26da"))
    check(not report.problems, "a commit: %s" % (report.problems,))
    for version in ("v0.13.0-1108-g9ca3f26da-dirty-20261217_101500-annas-pi",
                    "v0.13.0-1108-g9ca3f26da-20261217_101500-buildhost", ""):
        report, out = run_firmware(firmware(version))
        check(len(report.problems) == 1 and "checkout with changes"
              in report.problems[0], "'%s': %s" % (version, report.problems))
    report, out = run_firmware(firmware("v0.13.0-indx.1",
                                        b"/home/anna/klipper/src/x.c"))
    check(len(report.problems) == 1 and "/home/" in report.problems[0],
          "a path: %s" % (report.problems,))
    report, out = run_firmware(b"\x00" * 500)
    check(len(report.problems) == 1 and "no data dictionary"
          in report.problems[0], "no firmware: %s" % (report.problems,))
    # Words, in the file and in its compressed dictionary
    words = ["Anna Example", "annas-pi"]
    report, out = run_firmware(firmware("v0.13.0-indx.1"), words)
    check(not report.problems, "clean with words: %s" % (report.problems,))
    report, out = run_firmware(firmware("v0.13.0-1-gabc-ANNAS-PI"), words)
    check(len(report.problems) == 1 and "word 2 of the list"
          in report.problems[0] and "annas" not in out.lower()
          and "version v0.13.0-1-gabc-[word 2]" in out,
          "a word in the version: %s\n%s" % (report.problems, out))
    report, out = run_firmware(firmware(
        "v0.13.0-1-gabc-dirty-20261217_101500-annas-pi"), words)
    check(len(report.problems) == 2 and "annas" not in out.lower(),
          "a word in a version with changes: %s" % (out,))

def test_command():
    with tempfile.TemporaryDirectory() as tmp:
        make_image(tmp)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            check(pc.main(["--image-root", tmp]) == 0, "a clean image")
        check("PASSED: 7 checks" in out.getvalue(), out.getvalue())
        os.makedirs(os.path.join(tmp, "home/anna"))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            check(pc.main(["--image-root", tmp]) == 1, "an account")
        check("FAILED: 1 of 7" in out.getvalue(), out.getvalue())
    with contextlib.redirect_stderr(io.StringIO()):
        check(pc.main([]) == 2 and pc.main(["--firmware"]) == 2, "usage")

def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok   %s" % (name,))
    print("PASSED")

if __name__ == "__main__":
    main()
