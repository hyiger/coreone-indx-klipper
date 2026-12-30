#!/usr/bin/env python3
# Look through the files of a release for what belongs to one person or to
# one printer, before anybody else gets them
#
#   privacy-check.py --image-root <directory>   the SD card image, mounted
#   privacy-check.py --firmware <file> ...      the firmware (.bin or .bbf)
#   privacy-check.py --repo <directory>         the files of a checkout
#
# The files of a release are built on GitHub from this repository, so
# nothing of a printer should get into them.  This is the check that
# nothing did: no account but the one that Raspberry Pi Imager renames, no
# keys, no Wi-Fi, no histories, no logs or prints, no serial number of a
# board, no address of a home network, and a firmware that was built from
# a clean checkout (one that was not carries the time and the name of the
# machine that built it).
#
# No list of names is needed for it.  What could get into an image is what
# the machine that builds it knows: its own name, its addresses and the
# name of who builds.  The script finds these by itself and searches the
# image for them (git, for one, writes "name@machine" into the log of a
# checkout).  The files of the repository are looked through for what a
# printer or a home network would leave in them.
#
# PRIVACY_WORDS in the environment is a list of more words that must not
# be anywhere in the files, one per line: for whoever wants to search for
# names of their own.  It is not kept in this repository, which is public.
# What is found of it is told by its number in the list and not by the
# word.
#
# The script ends with an error if it found something.  Lines with "note"
# are for a person to read, and no error.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json, os, re, socket, subprocess, sys, zlib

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
# Names that every machine has, and that say nothing of one
COMMON_NAMES = ("localhost", "runner", "root", "ubuntu", "debian", "admin",
                "user", "raspberrypi", USER)
# Network cards that every machine with Docker or a VM has the same
# addresses on
COMMON_CARDS = ("lo", "docker", "br-", "veth", "virbr")
ADDRESS = re.compile(r"[0-9A-Fa-f.:]*[.:][0-9A-Fa-f.:]*")
# The directories of Klipper itself: its examples name boards and homes
# of its authors
UPSTREAM = ("docs/", "config/", "scripts/", "lib/", "src/", "test/")
# The home directory of somebody (pi: the account of the image, anna: the
# one that check.sh renames it to)
HOME_OF = re.compile(r"/(Users|home)/([A-Za-z0-9_.-]+)")
# The simulator image creates the fixed, unprivileged user "sim".
EXAMPLE_HOMES = ("pi", "anna", "sim")
# (the example of coreone/telemetry)
EXAMPLE_ADDRESSES = ("192.168.1.10",)
# (the test of this script: made-up ones of all kinds)
EXAMPLE_FILES = ("coreone/test/indx/privacy_check_test.py",)
NO_SERIAL = re.compile(r"_0+(?:-if\d+)?$")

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

# The addresses of this machine, without the ones that every machine has
def get_addresses():
    try:
        res = subprocess.run(["ip", "-o", "addr", "show", "scope", "global"],
                             stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
    except OSError:
        return []
    addresses = []
    for line in res.stdout.decode("utf-8", "replace").split("\n"):
        parts = line.split()
        if (len(parts) >= 4 and parts[2] in ("inet", "inet6")
            and not parts[1].startswith(COMMON_CARDS)):
            addresses.append(parts[3].split("/")[0])
    return addresses

# A word as a pattern (of grep -E and of Python alike): an address not as
# a part of a longer one or of a number (1.0.5.2 is not in 11.0.5.21)
def word_pattern(word):
    pattern = re.escape(word)
    if ADDRESS.fullmatch(word):
        pattern = ("(^|[^0-9A-Fa-f.:])%s"
                   "($|[^0-9A-Fa-f.:]|[.:]($|[^0-9A-Fa-f]))" % (pattern,))
    return pattern

# What to search the files for: (what it is, its pattern).  The words of
# PRIVACY_WORDS, and what the machine that builds could leave behind: its
# addresses, and its name and the name of who builds where they stand
# for the two - name@machine, the home directory.  (Not the bare names: a
# machine that is called "klipper" is no find in the files of Klipper.)
def get_terms(words, environ=os.environ, hostname=None, addresses=None):
    if hostname is None:
        hostname = socket.gethostname()
    if addresses is None:
        addresses = get_addresses()
    terms = [("word %d of the list" % (number,), word_pattern(word))
             for number, word in enumerate(words, 1)]
    names = []
    for name in (hostname, hostname.split(".")[0]):
        name = name.strip()
        if (len(name) >= WORD_MIN and name.lower() not in COMMON_NAMES
            and name not in names):
            names.append(name)
            terms.append(("the name of the machine that builds",
                          "@%s($|[^A-Za-z0-9-])" % (re.escape(name),)))
    user = environ.get("SUDO_USER", "").strip()
    if len(user) >= WORD_MIN and user.lower() not in COMMON_NAMES:
        user = re.escape(user)
        terms.append(("the name of who builds",
                      "(/home|/Users)/%s($|[^A-Za-z0-9_.-])"
                      "|(^|[^A-Za-z0-9_.-])%s@" % (user, user)))
    terms += [("an address of the machine that builds", word_pattern(a))
              for a in addresses if len(a) >= WORD_MIN]
    return terms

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

# The words, anywhere in the files of the image
def check_words(root, report, terms, tops=("boot", "etc", "home", "opt",
                                            "root", "srv", "usr", "var")):
    if not terms:
        report.note("nothing to search the files for: this machine has no"
                    " name of its own, and there is no PRIVACY_WORDS")
        return
    found = []
    tops = [os.path.join(root, t) for t in tops
            if os.path.isdir(os.path.join(root, t))]
    def grep(patterns, where, options):
        command = ["grep", "-a", "-i", "-E"] + options
        for pattern in patterns:
            command += ["-e", pattern]
        res = subprocess.run(command + ["--"] + where,
                             stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
        return [n for n in res.stdout.decode("utf-8", "replace").split("\n")
                if n]
    # (once through all of the files, then through the ones that have
    # something for which word it is)
    names = grep([pattern for what, pattern in terms], tops, ["-r", "-l"])
    for name in names[:20]:
        whats = []
        for what, pattern in terms:
            if what not in whats and grep([pattern], [name], ["-l"]):
                whats.append(what)
        found.append("%s in %s" % (" and ".join(whats), rel(root, name)))
    if len(names) > 20:
        found.append("and in %d more files" % (len(names) - 20,))
    own = len([1 for what, pattern in terms if what.startswith("word ")])
    report.check("nothing of the machine that builds (searched for %d names"
                 " and addresses of it)%s"
                 % (len(terms) - own, " and none of the %d words of"
                    " PRIVACY_WORDS" % (own,) if own else ""), found)

def check_image(root, report, terms):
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
    check_words(root, report, terms)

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

def check_firmware(path, report, terms):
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
    if not terms:
        return
    patterns = [(what, re.compile(pattern.encode(), re.I))
                for what, pattern in terms]
    report.check("%s has nothing of the machine that builds, and no word of"
                 " PRIVACY_WORDS (%d in all)" % (name, len(terms)),
                 sorted(set([what for what, pattern in patterns
                             if any(pattern.search(text)
                                    for text in texts)])))

######################################################################
# The repository
######################################################################

# What a printer or a home network would leave in a file: the lines of
# the text with it, as (number of the line, what it is)
def find_personal(text):
    found = []
    for number, line in enumerate(text.split("\n"), 1):
        for match in USB_SERIAL.finditer(line):
            if not NO_SERIAL.search(match.group(0)):
                found.append((number, "the serial number of a board"))
        for match in PRIVATE_IP.finditer(line):
            if match.group(0) not in EXAMPLE_ADDRESSES:
                found.append((number, "an address in a home network"))
        if MAC.search(line):
            found.append((number, "the address of a network card"))
        for match in HOME_OF.finditer(line):
            if (match.group(1) == "Users"
                or match.group(2) not in EXAMPLE_HOMES):
                found.append((number, "the home directory of somebody"))
    return found

def check_repo(top, report, words):
    try:
        res = subprocess.run(["git", "-C", top, "ls-files", "-z"],
                             stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
        names = [n for n in res.stdout.decode("utf-8", "replace").split("\0")
                 if n]
    except OSError:
        names = []
    if not names:
        report.fail("%s is no checkout of git" % (top,))
        return
    patterns = [(number, re.compile(word_pattern(word), re.I))
                for number, word in enumerate(words, 1)]
    found, found_words, count = [], [], 0
    for name in names:
        try:
            with open(os.path.join(top, name), "rb") as f:
                blob = f.read()
        except OSError:
            continue
        text = blob.decode("utf-8", "replace")
        for number, pattern in patterns:
            if pattern.search(text) or pattern.search(name):
                found_words.append("word %d of the list in %s"
                                   % (number, name))
        if (name.startswith(UPSTREAM) or name in EXAMPLE_FILES
            or b"\0" in blob[:8192]):
            continue
        count += 1
        found += ["%s:%d has %s" % (name, number, what)
                  for number, what in find_personal(text)]
    report.check("the %d files of the port name no board, no address of a"
                 " home network and nobody's home directory" % (count,),
                 found)
    if words:
        report.check("none of the %d words of PRIVACY_WORDS in the %d files"
                     " of the repository" % (len(words), len(names)),
                     found_words)

def main(argv):
    words = get_words()
    report = Report(words)
    if len(argv) == 2 and argv[0] == "--image-root":
        check_image(argv[1], report, get_terms(words))
    elif len(argv) >= 2 and argv[0] == "--firmware":
        for path in argv[1:]:
            check_firmware(path, report, get_terms(words))
    elif len(argv) == 2 and argv[0] == "--repo":
        check_repo(argv[1], report, words)
    else:
        sys.stderr.write("usage: privacy-check.py --image-root <directory>"
                         " | --firmware <file> ... | --repo <directory>\n")
        return 2
    if report.problems:
        print("FAILED: %d of %d checks found something"
              % (len(report.problems), max(report.checks, 1)))
        return 1
    print("PASSED: %d checks, %d notes" % (report.checks, len(report.notes)))
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
