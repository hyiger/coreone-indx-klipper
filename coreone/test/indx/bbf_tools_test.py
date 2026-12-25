#!/usr/bin/env python3
# Which images the tools that make a .bbf take, and what they leave behind:
# pack-bbf.sh, verify-bbf.py, bbf-to-swd.py and swd-image-check.py have to
# say the same of one that was cut short (coreone/firmware_image.py), and a
# file that is there stays as it was when they refuse one; and
# bbf-puppies.py, which writes the firmware of a sensor
#
# With images and .bbf files that are made up.  (A real build goes through
# pack-bbf.sh in the workflow that makes a release.)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import glob, hashlib, importlib.util, io, os, re, struct, subprocess, sys
import tarfile, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
COREONE = os.path.normpath(os.path.join(TEST_DIR, "..", ".."))
sys.dont_write_bytecode = True
sys.path[:0] = [TEST_DIR, COREONE]
import firmware_image
from swd_image_check_test import image

ADDR = 0x08020200
OLD = b"what was there before"

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def write(path, data):
    with open(path, "wb") as f:
        f.write(data)
    return path

def read(path):
    with open(path, "rb") as f:
        return f.read()

# A .bbf as utils/pack_fw.py writes it
def make_bbf(firmware, printer_type=7, bbf_version=2, printer_version=1,
             fw_len=None, tlv=b""):
    header = struct.pack("<I", len(firmware) if fw_len is None else fw_len)
    header += bytes(11) + bytes([printer_type, bbf_version, 0,
                                 printer_version])
    header = header.ljust(480, b"\0")
    return (bytes(64) + hashlib.sha256(header + firmware).digest() + header
            + firmware + tlv)

# Run a tool: (did it end well, what it says)
def run(*args, **env):
    path = os.pathsep.join([os.path.dirname(sys.executable),
                            os.environ.get("PATH", "")])
    res = subprocess.run(
        [str(a) for a in args], stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        env=dict({k: v for k, v in os.environ.items() if k not in (
            "PRINTER_VERSION", "FW_VERSION", "SWD_ALLOW_UNVERIFIED")},
                 PATH=path, PYTHONDONTWRITEBYTECODE="1", **env))
    out = res.stdout.decode()
    check("Traceback" not in out, "%s: %s" % (args, out))
    return not res.returncode, out

def tool(name, *args, **env):
    path = os.path.join(COREONE, name)
    if name.endswith(".sh"):
        return run("bash", path, *args, **env)
    return run(sys.executable, path, *args, **env)

# Each tool with a firmware image: does it take it?  "there": the file that
# it writes holds OLD before, and has to hold it after a refusal
def by_check(workdir, firmware):
    return tool("swd-image-check.py", "f427",
                write(os.path.join(workdir, "image.bin"), firmware),
                hex(ADDR), "0", SWD_ALLOW_UNVERIFIED="1")
def by_verify(workdir, firmware):
    return tool("verify-bbf.py", write(os.path.join(workdir, "image.bbf"),
                                       make_bbf(firmware)))
def by_convert(workdir, firmware):
    bbf = write(os.path.join(workdir, "image.bbf"), make_bbf(firmware))
    out = write(os.path.join(workdir, "flash.bin"), OLD)
    taken, said = tool("bbf-to-swd.py", bbf, out)
    check(read(out) == (read(bbf)[64:] if taken else OLD),
          "bbf-to-swd.py: what it wrote: %s" % (said,))
    return taken, said
def by_pack(workdir, firmware, name="image", **env):
    # (pack_fw.py asks for this module, which only a signature needs)
    stubs = os.path.join(workdir, "stubs")
    os.makedirs(stubs, exist_ok=True)
    write(os.path.join(stubs, "ecdsa.py"), b"SigningKey = None\n")
    path = write(os.path.join(workdir, name + ".bin"), firmware)
    out = write(os.path.join(workdir, name + ".bbf"), OLD)
    before = sorted(os.listdir(workdir))
    taken, said = tool("pack-bbf.sh", path, PYTHONPATH=stubs, **env)
    check(taken or read(out) == OLD,
          "pack-bbf.sh: a .bbf that was there is changed: %s" % (said,))
    check(sorted(os.listdir(workdir)) == before and read(path) == firmware,
          "pack-bbf.sh: files left behind: %s" % (os.listdir(workdir),))
    return taken, said

TOOLS = {"swd-image-check.py": by_check, "verify-bbf.py": by_verify,
         "bbf-to-swd.py": by_convert, "pack-bbf.sh": by_pack}

# With a word of an image changed
def patched(firmware, offset, value):
    data = bytearray(firmware)
    struct.pack_into("<I", data, offset, value)
    return bytes(data)

def test_images(workdir):
    whole = image(ADDR, 0x9000)
    # (the highest of the vectors of image() is at 0x201 + 8 * 14)
    last = 0x200 + 8 * 14
    cases = [
        ("a whole one", True, whole),
        ("one that is as short as its vectors allow", True,
         image(ADDR, last + 1, names_base=False)),
        ("a stack at the end of the RAM", True,
         patched(whole, 0, 0x20030000)),
        ("a stack in the other RAM", True, patched(whole, 0, 0x10010000)),
        ("another one, for no bootloader", False, image(0x08000000, 0x9000)),
        ("another one, for Katapult", False, image(0x08008000, 0x9000)),
        ("one with the descriptor before it", False, bytes(512) + whole),
        ("no vector table", False, bytes(0x9000)),
        ("no reset vector", False, patched(whole, 4, 0)),
        ("a stack that is no RAM", False, patched(whole, 0, ADDR))]
    # (nothing of it, a part of its vector table, no code behind that, and
    # all of its code but what the last of the vectors points to)
    cases += [("one that ends after %d bytes" % (size,), False, whole[:size])
              for size in (0, 4, 8, 63, 64, 128, 0x200, last)]
    # (every vector on its own, that points right behind the image)
    cases += [("vector %d behind its end" % (number,), False,
               patched(whole, 4 * number, ADDR + len(whole) + 1))
              for number in range(1, 16)]
    # (... and without the Thumb bit: of a handler, each of which this image
    # has.  The core never reads the ones between them, see PM0214 and the
    # vector tables of ST: 7 to 10 and 13.  Prusa's firmware has zeros in
    # them, and Klipper the address of its default handler)
    reserved = (7, 8, 9, 10, 13)
    for number in range(1, 16):
        cases.append(("vector %d without the Thumb bit" % (number,),
                      number in reserved,
                      patched(whole, 4 * number, ADDR + 0x200)))
    for value in (0, ADDR + 0x201):
        filled = whole
        for number in reserved:
            filled = patched(filled, 4 * number, value)
        cases.append(("0x%08X in the reserved vectors" % (value,), True,
                      filled))
    for what, want, firmware in cases:
        for name, ask in sorted(TOOLS.items()):
            taken, said = ask(workdir, firmware)
            check(taken == want, "%s: %s: %s\n%s" % (
                name, what, "taken" if taken else "refused", said))
    print("ok   %d images, %d tools" % (len(cases), len(TOOLS)))

# Every tool here that knows where Prusa's bootloader has the firmware goes
# by the shared check, and is one of the ones above
def test_all_tools():
    names = []
    for path in sorted(glob.glob(os.path.join(COREONE, "*.py"))):
        with open(path) as f:
            text = f.read()
        if (re.search(r"0x080202?00", text)
            and os.path.basename(path) != "firmware_image.py"):
            names.append(os.path.basename(path))
            check("import firmware_image" in text
                  and re.search(r"unpack\S*\('<15I'", text) is None,
                  "%s has a check of its own" % (path,))
    check(names == sorted([n for n in TOOLS if n.endswith(".py")]),
          "the tools: %s" % (names,))
    print("ok   no other tool")

def test_verify(workdir):
    whole = image(ADDR, 0x9000)
    bbf = make_bbf(whole)
    broken = bytearray(bbf)
    broken[-1] ^= 1
    for what, want, data, args in (
            ("a .bbf", True, bbf, ()),
            ("... with more behind it", True, make_bbf(whole, tlv=b"more"), ()),
            ("the printer version asked for", True,
             make_bbf(whole, printer_version=10), ("10",)),
            ("another printer version", False, bbf, ("10",)),
            ("another printer", False, make_bbf(whole, printer_type=8), ()),
            ("another kind of .bbf", False, make_bbf(whole, bbf_version=1),
             ()),
            ("another SHA", False, bytes(broken), ()),
            ("a .bbf that is cut short", False, bbf[:-1], ()),
            ("... in its header", False, bbf[:200], ()),
            ("... right behind its header", False, bbf[:576], ()),
            ("... with its first words only", False, bbf[:584], ()),
            ("a .bbf without a firmware", False, make_bbf(b""), ()),
            ("an empty file", False, b"", ())):
        path = write(os.path.join(workdir, "a.bbf"), data)
        taken, said = tool("verify-bbf.py", path, *args)
        check(taken == want, "verify-bbf.py: %s: %s" % (what, said))
        if args:
            continue
        # The conversion takes the same ones
        out = write(os.path.join(workdir, "a.bin"), OLD)
        taken, said = tool("bbf-to-swd.py", path, out)
        check(taken == want, "bbf-to-swd.py: %s: %s" % (what, said))
        check(read(out) == (data[64:576 + len(whole)] if want else OLD),
              "bbf-to-swd.py: %s: what it wrote" % (what,))
    # The .bbf itself, also by a link, is no place for the output
    path = write(os.path.join(workdir, "a.bbf"), bbf)
    link = os.path.join(workdir, "link.bin")
    os.symlink(path, link)
    for out in (path, link):
        taken, said = tool("bbf-to-swd.py", path, out)
        check(not taken and "as well" in said and read(path) == bbf,
              "bbf-to-swd.py over its input: %s" % (said,))
    print("ok   verify-bbf.py and bbf-to-swd.py")

def test_pack(workdir):
    whole = image(ADDR, 0x9000)
    for name, env, version in (("klipper", {}, 1), ("klipper-indx", {}, 10),
                               ("klipper", {"PRINTER_VERSION": "10"}, 10)):
        taken, said = by_pack(workdir, whole, name, **env)
        bbf = read(os.path.join(workdir, name + ".bbf"))
        check(taken and bbf[576:] == whole and bbf[96 + 18] == version,
              "%s, %s: %s" % (name, env, said))
    # What it can not pack
    for env in ({"PRINTER_VERSION": "one"}, {"FW_VERSION": "new"}):
        path = write(os.path.join(workdir, "image.bbf"), OLD)
        res = subprocess.run(
            ["bash", os.path.join(COREONE, "pack-bbf.sh"),
             write(os.path.join(workdir, "image.bin"), whole)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=dict(os.environ, PYTHONPATH=os.path.join(workdir, "stubs"),
                     **env))
        check(res.returncode and read(path) == OLD, "pack-bbf.sh with %s: %s"
              % (env, res.stdout.decode()))
    # What build.sh says of the image: also one byte less is not that image
    path = os.path.join(workdir, "image.bin")
    for data, linked, want in ((whole, ADDR, True), (whole[:-1], ADDR, False),
                               (whole, 0x08000000, False)):
        with open(path + ".layout", "w") as f:
            f.write("vectors=0x%08x sha256=%s\n"
                    % (linked, hashlib.sha256(whole).hexdigest()))
        for name in ("pack-bbf.sh", "swd-image-check.py"):
            taken, said = TOOLS[name](workdir, data)
            check(taken == want, "%s: %d bytes with a layout for 0x%08x: %s"
                  % (name, len(data), linked, said))
    os.unlink(path + ".layout")
    print("ok   pack-bbf.sh")

def load_puppies():
    spec = importlib.util.spec_from_file_location(
        "bbf_puppies", os.path.join(COREONE, "bbf-puppies.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def test_puppies(workdir):
    archive = io.BytesIO()
    files = {"fw-one.bin": b"one" * 700, "fw-two.bin": b"two" * 900}
    with tarfile.open(fileobj=archive, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo("res/puppies/" + name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    entry = archive.getvalue()
    tlv = b"\x09" + struct.pack("<I", len(entry)) + entry
    data = make_bbf(image(ADDR, 0x1000), tlv=tlv)
    bbf = write(os.path.join(workdir, "prusa.bbf"), data)
    out = os.path.join(workdir, "puppies")
    # What it is asked for is checked before it writes anything
    salt = "01020304"
    want = hashlib.sha256(bytes([4, 3, 2, 1]) + files["fw-one.bin"])
    for text in ("", "one", salt, salt + ":", ":" + want.hexdigest(),
                 salt + ":" + want.hexdigest()[2:], "0102:" + want.hexdigest(),
                 salt + ":zz" + want.hexdigest()[2:],
                 salt + ":" + want.hexdigest() + ":00"):
        taken, said = tool("bbf-puppies.py", bbf, "-x", out, "-c", text)
        check(not taken and "SALT:FINGERPRINT" in said
              and not os.path.exists(out), "-c %r: %s" % (text, said))
    taken, said = tool("bbf-puppies.py", bbf, "-x", out, "-c",
                       salt + ":" + want.hexdigest())
    check(taken and "salt %s: fw-one.bin" % (salt,) in said
          and {n: read(os.path.join(out, n)) for n in os.listdir(out)}
          == files, "the files: %s" % (said,))
    # A .bbf that is cut short, at any place: no file of it is written
    puppies = load_puppies()
    for size in list(range(600, len(data), 512)) + [len(data) - 1]:
        write(bbf, data[:size])
        try:
            found = puppies.read_puppies(bbf)
        except ValueError:
            found = {}
        check(not found, "%d of %d bytes: %s" % (size, len(data),
                                                 sorted(found)))
    # It is run on its own by the installer: with nothing next to it
    alone = os.path.join(workdir, "alone")
    os.mkdir(alone)
    write(bbf, data)
    script = write(os.path.join(alone, "bbf-puppies.py"),
                   read(os.path.join(COREONE, "bbf-puppies.py")))
    taken, said = run(sys.executable, script, bbf, "-x", alone)
    check(taken and read(os.path.join(alone, "fw-two.bin"))
          == files["fw-two.bin"], "on its own: %s" % (said,))
    print("ok   bbf-puppies.py")

# A write that fails, as with a full disk: the file that is there stays,
# and nothing is left next to it
def test_writes(workdir):
    path = os.path.join(workdir, "file.bin")
    for module in (firmware_image, load_puppies()):
        umask = os.umask(0o022)
        try:
            module.write_file(path, OLD)
        finally:
            os.umask(umask)
        check(read(path) == OLD and os.stat(path).st_mode & 0o777 == 0o644,
              "%s: a new file" % (module.__name__,))
        for owner, name in ((os, "fdopen"), (os, "replace")):
            method = getattr(owner, name)
            def fail(*args, **kwargs):
                raise OSError(28, "No space left on device")
            setattr(owner, name, fail)
            try:
                module.write_file(path, b"new")
                check(False, "%s: no error" % (module.__name__,))
            except OSError:
                pass
            finally:
                setattr(owner, name, method)
            check(read(path) == OLD and os.listdir(workdir) == ["file.bin"],
                  "%s: %s failed: %s" % (module.__name__, name,
                                         os.listdir(workdir)))
        module.write_file(path, b"new")
        check(read(path) == b"new", "%s: written over" % (module.__name__,))
        os.unlink(path)
    print("ok   writes that fail")

def main():
    for test in (test_images, test_verify, test_pack, test_puppies,
                 test_writes):
        with tempfile.TemporaryDirectory() as workdir:
            test(workdir)
    test_all_tools()
    print("PASSED")

if __name__ == "__main__":
    main()
