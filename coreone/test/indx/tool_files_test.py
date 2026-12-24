#!/usr/bin/env python3
# The files that the tools and scripts of coreone/ write: whole or not at
# all.  A file is written next to its place and moved there when it is
# done, so that an error (a full disk) leaves no half of it where the next
# step takes it for a whole one.  Every place that writes is found in the
# source here; and coreone/image/build.sh checks what it is asked for
# before it changes the image.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import ast, glob, os, re, subprocess, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
COREONE = os.path.normpath(os.path.join(TEST_DIR, "..", ".."))

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def sources(*patterns):
    for pattern in patterns:
        for path in sorted(glob.glob(os.path.join(COREONE, pattern))):
            with open(path) as f:
                yield os.path.relpath(path, COREONE), f.read()

# The functions of a program that open a file to write it: {name: the
# names of what the function calls}
def writers(text):
    found = {}
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, ast.FunctionDef):
            continue
        calls = [n for n in ast.walk(node) if isinstance(n, ast.Call)]
        names = [n.func.attr if isinstance(n.func, ast.Attribute)
                 else getattr(n.func, "id", None) for n in calls]
        for name, call in zip(names, calls):
            words = [a.value for a in call.args[1:2]
                     + [k.value for k in call.keywords if k.arg == "mode"]
                     if isinstance(a, ast.Constant)]
            if ((name in ("open", "fdopen") and
                 any([set(str(w)) & set("wax+") for w in words]))
                or name in ("write_text", "write_bytes")):
                found[node.name] = names
    return found

def test_programs():
    places = []
    for path, text in sources("*.py", "slicer/*.py", "image/*.py",
                              "tools/*.py"):
        for name, calls in writers(text).items():
            places.append("%s: %s()" % (path, name))
            check("replace" in calls and "mkstemp" in calls,
                  "%s writes its file in place" % (places[-1],))
    check(places == ["bbf-puppies.py: write_file()",
                     "firmware_image.py: write_file()",
                     "slicer/make_multicolor_3mf.py: write_3mf()",
                     "slicer/make_profile.py: write_file()"],
          "the places that write: %s" % (places,))
    print("ok   %d programs" % (len(places),))

# What a script may write to at once: a file that is moved to its place
# later, one of a directory that goes with the script, the mounted image...
TEMPORARY = re.compile(r'\.new"?$|^"?\$(TMP|WORK|MOUNT_DIR|LOW)/|^/dev/null$')
# ... and these
IN_PLACE = {
    # half of a checksum fits no file
    "build.sh": ['"$HERE/out/$ART.layout"', ".config"],
    "build-release.sh": ['"$NAME.sha256"'],
    # a copy of a file that is changed after that; one line, which is made
    # again when it is found empty; and a file that every run compares
    "install.sh": ['"$KEPT"', '"$MARK"', '"$RULE"'],
    "host/dockside-web.sh": ['"$SITE.before-dockside"'],
    # (from the checkout, all of them again with every run)
    "host/install-mcu-recover.sh": [
        "/usr/local/bin/klipper-mcu-recover.sh",
        "/etc/systemd/system/klipper-mcu-recover.service",
        "/etc/udev/rules.d/99-klipper-mcu-recover.rules"]}

# What the lines of a shell script write to: by ">", cp, install and tee
def targets(text):
    until = None
    for line in text.replace("\\\n", " ").splitlines():
        if until is not None:
            if line.strip() == until:
                until = None
            continue
        here = re.search(r"(?<!<)<<-?\s*'?(\w+)'?", line)
        if here is not None:
            until = here.group(1)
        if line.lstrip().startswith("#"):
            continue
        if "echo" in line:
            # (what it says can have a ">" in it)
            line = re.sub(r'(?<!>)(?<!> )"[^"]*"', '""', line)
        for target in re.findall(
                r"(?<![0-9&<>=-])>(?!>)\s*(\"[$][^\"]*\"|/[^\s;&|)]+)", line):
            yield target
        for args in re.findall(r"(?:^|[;&|{(]|\bsudo)\s*(?:cp|install|tee)"
                               r"\s+((?:\"[^\"]*\"|\$\([^)]*\)|[^;&|)}\"])+)",
                               line):
            if not args.startswith("-d "):
                yield args.split()[-1]

def test_scripts():
    count = 0
    for path, text in sources("*.sh", "host/*.sh", "image/*.sh"):
        for target in targets(text):
            count += 1
            check(TEMPORARY.search(target) or target in IN_PLACE.get(path, []),
                  "%s writes %s in place" % (path, target))
    check(count > 40, "%d places that write in the scripts" % (count,))
    print("ok   %d places in the scripts" % (count,))

# image/build.sh changes the image that it is given.  With a release that
# there is none of, it says so before that.  (As root: what it calls is a
# stand-in here, which writes to the image or fails.)
def test_image_build():
    with tempfile.TemporaryDirectory() as workdir:
        tools = os.path.join(workdir, "bin")
        os.mkdir(tools)
        for name, does in (("id", "echo 0"),
                           ("truncate", 'echo more >> "$3"'),
                           ("sfdisk", "exit 1"), ("losetup", "exit 1"),
                           ("mount", "exit 1"), ("chroot", "exit 1")):
            path = os.path.join(tools, name)
            with open(path, "w") as f:
                f.write("#!/bin/sh\n%s\n" % (does,))
            os.chmod(path, 0o755)
        path = os.path.join(workdir, "image.img")
        for version, changed in (("v9.9.9-indx.999", False), ("", False),
                                 ("main", True)):
            with open(path, "w") as f:
                f.write("an image\n")
            res = subprocess.run(
                ["bash", os.path.join(COREONE, "image", "build.sh"), path,
                 version], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                env=dict(os.environ, PATH=os.pathsep.join(
                    [tools, os.environ.get("PATH", "")])))
            said = res.stdout.decode()
            with open(path) as f:
                now = f.read()
            check(res.returncode
                  and (now != "an image\n") == changed
                  and ("there is no release" in said) == (not changed),
                  "image/build.sh with version %r: %s" % (version, said))
    print("ok   image/build.sh")

def main():
    test_programs()
    test_scripts()
    test_image_build()
    print("PASSED")

if __name__ == "__main__":
    main()
