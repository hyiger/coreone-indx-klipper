#!/usr/bin/env python3
# Look through the files of a release for what belongs to one person or to
# one printer, before anybody else gets them
#
#   privacy-check.py --image-root <directory>   the SD card image, mounted
#   privacy-check.py --firmware <file> ...      the firmware (.bin or .bbf)
#
# The files of a release are built on GitHub from this repository, so
# nothing of a printer should get into them.  This is the check that
# nothing did: no account but the one that Raspberry Pi Imager renames, no
# keys, no Wi-Fi, no histories, no logs or prints, no serial number of a
# board, no address of a home network, and a firmware that was built from
# a clean checkout (one that was not carries the time and the name of the
# machine that built it).
#
# PRIVACY_WORDS in the environment is a list of words that must not be
# anywhere in the files, one per line: names, addresses, serial numbers.
# It is not kept in this repository, which is public (on GitHub: a secret
# of the repository).  What is found of it is told by its number in the
# list and not by the word.
#
# The script ends with an error if it found something.  Lines with "note"
# are for a person to read, and no error.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json, os, re, subprocess, sys, zlib

USER = "pi"
HOME = "home/" + USER
# Accounts of people (as Debian numbers them)
UID_MIN, UID_MAX = 1000, 59999
# (not .wget-hsts: MainsailOS comes with the one of its own build, which
# names the servers that its packages are from)
HISTORIES = (".bash_history", ".python_history", ".viminfo", ".lesshst",
             ".node_repl_history", ".mysql_history", ".git-credentials",
             ".netrc")
# An address in a private network, but not a whole network (10.0.0.0/8 of
# Moonraker's trusted_clients) and not this machine itself
PRIVATE_IP = re.compile(
    r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b"
    r"(?!/\d)")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
MAC = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")
# The serial number of a board in the name of its USB device
USB_SERIAL = re.compile(r"/dev/serial/by-id/[\w.-]*_[0-9A-Fa-f]{12,}[\w.-]*")
# A version of Klipper that was not built from a clean checkout:
# ...-dirty, or ...-<date>_<time>-<name of the machine>
STAMPED = re.compile(r"dirty|-\d{8}_\d{6}-")
BUILD_PATHS = (b"/home/", b"/Users/", b"/root/")
ZLIB_CMF, ZLIB_FLG = 0x78, (0x01, 0x5e, 0x9c, 0xda)
WORD_MIN = 4

# What is found goes to a log that others read: a word of PRIVACY_WORDS
# in it - in the name of a file, in a version - is told by its number
class Report:
    def __init__(self, words=()):
        self.problems, self.notes, self.checks = [], [], 0
        self.words = [(number, re.compile(re.escape(word), re.I))
                      for number, word in enumerate(words, 1)]
    def redact(self, text):
        for number, pattern in self.words:
            text = pattern.sub("[word %d]" % (number,), text)
        return text
    def fail(self, text):
        text = self.redact(text)
        self.problems.append(text)
        print("FAIL %s" % (text,))
    def ok(self, text):
        print("ok   %s" % (self.redact(text),))
    def note(self, text):
        text = self.redact(text)
        self.notes.append(text)
        print("note %s" % (text,))
    # One line for a check: what was found, or that nothing was
    def check(self, what, found):
        self.checks += 1
        if found:
            self.fail("%s: %s" % (what, ", ".join(found[:8])
                                  + (" ..." if len(found) > 8 else "")))
        else:
            self.ok(what)

def get_words(environ=os.environ):
    words = [w.strip() for w in environ.get("PRIVACY_WORDS", "").split("\n")]
    return [w for w in words if len(w) >= WORD_MIN]

def read_text(path, limit=1 << 20):
    try:
        with open(path, "rb") as f:
            return f.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""

def files_below(root, relative):
    top = os.path.join(root, relative)
    for base, dirs, names in os.walk(top):
        for name in names:
            path = os.path.join(base, name)
            if os.path.isfile(path) and not os.path.islink(path):
                yield path

def rel(root, path):
    return "/" + os.path.relpath(path, root)

######################################################################
# The image
######################################################################

def check_accounts(root, report):
    found = []
    for line in read_text(os.path.join(root, "etc/passwd")).split("\n"):
        parts = line.split(":")
        if (len(parts) >= 3 and parts[2].isdigit()
            and UID_MIN <= int(parts[2]) <= UID_MAX and parts[0] != USER):
            found.append("the account '%s'" % (parts[0],))
    home = os.path.join(root, "home")
    if os.path.isdir(home):
        found += ["/home/%s" % (name,) for name in sorted(os.listdir(home))
                  if name != USER]
    report.check("no account but '%s'" % (USER,), found)

def check_keys(root, report):
    found = []
    for where in (HOME + "/.ssh", "root/.ssh"):
        found += [rel(root, p) for p in files_below(root, where)
                  if os.path.getsize(p)]
    ssh = os.path.join(root, "etc/ssh")
    if os.path.isdir(ssh):
        found += ["/etc/ssh/" + name for name in sorted(os.listdir(ssh))
                  if name.startswith("ssh_host_") and name.endswith("_key")]
    for where in (HOME + "/.gnupg", "root/.gnupg", HOME + "/.config/gh"):
        found += [rel(root, p) for p in files_below(root, where)]
    report.check("no keys of ssh, gpg or GitHub", found)

def check_network(root, report):
    found = [rel(root, p) for p in files_below(
        root, "etc/NetworkManager/system-connections")]
    for path in (list(files_below(root, "etc/wpa_supplicant"))
                 + [os.path.join(root, "boot/firmware/wpa_supplicant.conf")]):
        if re.search(r"(?m)^\s*(psk|ssid)\s*=", read_text(path)):
            found.append(rel(root, path))
    report.check("no Wi-Fi or other network of somebody", found)
    # What Raspberry Pi Imager and cloud-init fill in at the first start
    for name in ("user-data", "network-config", "firstrun.sh", "custom.toml"):
        text = read_text(os.path.join(root, "boot/firmware", name))
        keys = sorted(set(re.findall(
            r"(?im)^\s*-?\s*(ssid|psk|password|passwd|hashed_passwd"
            r"|ssh_authorized_keys|hostname)\s*[:=]\s*\S", text)))
        if keys:
            report.note("/boot/firmware/%s sets %s" % (name, ", ".join(keys)))

def check_histories(root, report):
    found = []
    for where in (HOME, "root"):
        for name in HISTORIES:
            path = os.path.join(root, where, name)
            if os.path.isfile(path) and os.path.getsize(path):
                found.append(rel(root, path))
    for where in (HOME, "root"):
        text = read_text(os.path.join(root, where, ".gitconfig"))
        if re.search(r"(?m)^\s*(name|email)\s*=", text):
            found.append("/%s/.gitconfig (a name or an address)" % (where,))
    report.check("no histories of a shell or a program, no name for git",
                 found)

def check_printer_data(root, report):
    data = HOME + "/printer_data"
    found = []
    for where in ("logs", "gcodes", "database", "backup", "certs"):
        found += [rel(root, p) for p in files_below(root, data + "/" + where)
                  if os.path.getsize(p)]
    for name in (".moonraker_api_key", "variables.cfg",
                 "config/variables.cfg", "moonraker.asvc.bak"):
        if os.path.isfile(os.path.join(root, data, name)):
            found.append("/%s/%s" % (data, name))
    report.check("no logs, prints, database or settings of a printer", found)
    found = []
    for path in files_below(root, data + "/config"):
        text = read_text(path)
        for what, pattern in (("the serial number of a board", USB_SERIAL),
                              ("an address in a home network", PRIVATE_IP),
                              ("the address of a network card", MAC)):
            if pattern.search(text):
                found.append("%s has %s" % (rel(root, path), what))
        # (that of an author, in the comments of a file that came with
        # the system, is none of a printer's owner: for a person to read)
        for address in sorted(set(EMAIL.findall(text))):
            report.note("%s has the e-mail address %s"
                        % (rel(root, path), address))
    report.check("the configuration names no board and no address of a"
                 " home network", found)

def check_git(root, report):
    found = []
    home = os.path.join(root, HOME)
    names = sorted(os.listdir(home)) if os.path.isdir(home) else []
    for path in [os.path.join(home, name, ".git", "config")
                 for name in names]:
        if not os.path.isfile(path):
            continue
        text = read_text(path)
        if re.search(r"(?m)^\s*url\s*=\s*\w+://[^/\s]*@", text):
            found.append("%s has a login in an address" % (rel(root, path),))
        if re.search(r"(?m)^\[(user|credential)", text):
            found.append("%s names a person or a login" % (rel(root, path),))
    report.check("the checkouts have no login and no name", found)

def check_identity(root, report):
    machine_id = read_text(os.path.join(root, "etc/machine-id")).strip()
    if machine_id and machine_id != "uninitialized":
        report.note("/etc/machine-id is set: every card of this image would"
                    " have the same one")
    hostname = read_text(os.path.join(root, "etc/hostname")).strip()
    if hostname:
        report.note("the name of the machine is '%s'" % (hostname,))

# The words of PRIVACY_WORDS, anywhere in the files of the image
def check_words(root, report, words, tops=("boot", "etc", "home", "opt",
                                            "root", "srv", "usr", "var")):
    if not words:
        report.note("no PRIVACY_WORDS: the files were not searched for the"
                    " words of a person")
        return
    found = []
    tops = [os.path.join(root, t) for t in tops
            if os.path.isdir(os.path.join(root, t))]
    def grep(patterns, where, options):
        command = ["grep", "-a", "-i", "-F"] + options
        for pattern in patterns:
            command += ["-e", pattern]
        res = subprocess.run(command + ["--"] + where,
                             stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
        return [n for n in res.stdout.decode("utf-8", "replace").split("\n")
                if n]
    # (once through all of the files, then through the ones that have
    # something for which word it is)
    names = grep(words, tops, ["-r", "-l"])
    for name in names[:20]:
        numbers = [str(number) for number, word in enumerate(words, 1)
                   if grep([word], [name], ["-l"])]
        found.append("word %s of the list in %s" % (" and ".join(numbers),
                                                    rel(root, name)))
    if len(names) > 20:
        found.append("and in %d more files" % (len(names) - 20,))
    report.check("none of the %d words of PRIVACY_WORDS" % (len(words),),
                 found)

def check_image(root, report, words):
    if not os.path.isfile(os.path.join(root, "etc/passwd")):
        report.fail("%s is no mounted image (no /etc/passwd)" % (root,))
        return
    check_accounts(root, report)
    check_keys(root, report)
    check_network(root, report)
    check_histories(root, report)
    check_printer_data(root, report)
    check_git(root, report)
    check_identity(root, report)
    check_words(root, report, words)

######################################################################
# The firmware
######################################################################

# Klipper's data dictionary is in the firmware, compressed: its version
# is what "git describe" said of the checkout that it was built from
def find_dictionaries(blob):
    res = []
    start = 0
    while 1:
        start = blob.find(bytes([ZLIB_CMF]), start)
        if start < 0 or start + 1 >= len(blob):
            return res
        if blob[start + 1] in ZLIB_FLG:
            try:
                text = zlib.decompressobj().decompress(blob[start:],
                                                       1 << 22)
                if text.startswith(b"{"):
                    res.append((json.loads(text.decode("utf-8", "replace")),
                                text))
            except Exception:
                pass
        start += 1

def check_firmware(path, report, words):
    name = os.path.basename(path)
    try:
        with open(path, "rb") as f:
            blob = f.read()
    except OSError as e:
        report.fail("%s can not be read: %s" % (name, e))
        return
    dictionaries = find_dictionaries(blob)
    if not dictionaries:
        report.fail("%s has no data dictionary of Klipper: is it a"
                    " firmware?" % (name,))
        return
    found = []
    for data, text in dictionaries:
        version = str(data.get("version", ""))
        if not version or STAMPED.search(version):
            found.append("built from a checkout with changes (version"
                         " '%s': it carries the time and the name of the"
                         " machine)" % (version,))
        else:
            report.ok("%s is version %s" % (name, version))
    texts = [blob] + [text for data, text in dictionaries]
    for needle in BUILD_PATHS:
        if any(needle in text for text in texts):
            found.append("it has a path of the machine that built it (%s)"
                         % (needle.decode(),))
    report.check("%s was built from a clean checkout, and names no"
                 " directory of a person" % (name,), found)
    if not words:
        report.note("no PRIVACY_WORDS: %s was not searched for the words of"
                    " a person" % (name,))
        return
    lowered = [text.lower() for text in texts]
    report.check("%s has none of the %d words of PRIVACY_WORDS"
                 % (name, len(words)),
                 ["word %d of the list" % (number,)
                  for number, word in enumerate(words, 1)
                  if any(word.lower().encode() in text for text in lowered)])

def main(argv):
    words = get_words()
    report = Report(words)
    if len(argv) == 2 and argv[0] == "--image-root":
        check_image(argv[1], report, words)
    elif len(argv) >= 2 and argv[0] == "--firmware":
        for path in argv[1:]:
            check_firmware(path, report, words)
    else:
        sys.stderr.write("usage: privacy-check.py --image-root <directory>"
                         " | --firmware <file> ...\n")
        return 2
    if report.problems:
        print("FAILED: %d of %d checks found something"
              % (len(report.problems), max(report.checks, 1)))
        return 1
    print("PASSED: %d checks, %d notes" % (report.checks, len(report.notes)))
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
