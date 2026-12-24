#!/usr/bin/env python3
# Which images swd-image-check.py lets swd-flash.sh write where
#
# With images that are made up: a vector table, some code, and the word
# that Klipper sets the vector base with.  (The images of a real build are
# held against it in the workflow of this repository.)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import hashlib, os, struct, subprocess, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.normpath(os.path.join(TEST_DIR, "..", "..",
                                      "swd-image-check.py"))
FLASH = 0x08000000
H503_APP = 0x08002000

# An image that was linked for "base": the stack pointer, 15 vectors, and
# code that names the base
def image(base, size, msp=0x20004000, names_base=True):
    data = bytearray(size)
    struct.pack_into("<I", data, 0, msp)
    for i in range(15):
        # (some are reserved, and zero)
        struct.pack_into("<I", data, 4 + 4 * i,
                         0 if 6 <= i < 10 else (base + 0x201 + 8 * i))
    if names_base:
        struct.pack_into("<I", data, 0x300, base)
    return bytes(data)

# The app behind the bootloader of the H503, as h5/build-h5.sh pads it
def puppy(size=0x9000, number=0):
    app = even(image(H503_APP, size), number)
    app += bytes(0x1e000 - 128 - len(app))
    return app + (struct.pack("<II", 12321, 0)
                  + hashlib.sha256(app).digest()).ljust(128, b"\0")

def combined(app, boot=image(FLASH, 0x1800)):
    return boot.ljust(0x2000, b"\0") + app

# With one of its vectors not set to Thumb code
def even(data, number):
    data = bytearray(data)
    data[4 * number] &= ~1
    return bytes(data)

def run(workdir, target, data, addr, voff=0, layout=None, args=(), env={}):
    path = os.path.join(workdir, "image.bin")
    with open(path, "wb") as f:
        f.write(data)
    if os.path.exists(path + ".layout"):
        os.remove(path + ".layout")
    if layout is not None:
        with open(path + ".layout", "w") as f:
            f.write("vectors=0x%08x sha256=%s\n"
                    % (layout, hashlib.sha256(data).hexdigest()))
    full_env = {k: v for k, v in os.environ.items()
                if k != "SWD_ALLOW_UNVERIFIED"}
    full_env.update(env)
    res = subprocess.run([sys.executable, CHECK, target, path, hex(addr),
                          str(voff)] + list(args), env=full_env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return not res.returncode, res.stdout.decode()

def main():
    noboot = image(FLASH, 0x9000)
    app = puppy()
    broken = bytearray(combined(app))
    broken[0x5000] ^= 1
    old_app = combined(app[:-128] + bytes(128))
    silent = image(FLASH, 0x9000, names_base=False)
    allow = {"SWD_ALLOW_UNVERIFIED": "1"}
    cases = [
        # (target, what, accepted, data, address, options)
        ('h503', "no bootloader", True, noboot, FLASH, {}),
        ('h503', "no bootloader, with a layout", True, noboot, FLASH,
         {'layout': FLASH}),
        ('h503', "the app behind the bootloader", False, app, FLASH, {}),
        ('h503', "that app, with its layout", False, app, FLASH,
         {'layout': H503_APP}),
        ('h503', "that app before it is padded", False,
         image(H503_APP, 0x9000), FLASH, {}),
        ('h503', "that app, unverified", False, app, FLASH, {'env': allow}),
        ('h503', "bootloader and app", True, combined(app), FLASH, {}),
        ('h503', "bootloader and an app with another digest", False,
         bytes(broken), FLASH, {}),
        ('h503', "bootloader and an app without a descriptor", False,
         old_app, FLASH, {}),
        ('h503', "an image that does not tell", False, silent, FLASH, {}),
        ('h503', "an image that does not tell, unverified", True, silent,
         FLASH, {'env': allow}),
        ('h503', "no vector table", False, bytes(0x9000), FLASH, {}),
        ('h503', "a stock image that is known", True,
         image(FLASH, 0x20000, names_base=False), FLASH, {'args': ["known"]}),
        ('f427', "no bootloader", True, noboot, FLASH, {}),
        ('f427', "no bootloader, behind Katapult", False, noboot, 0x08008000,
         {}),
        ('f427', "Katapult", True, image(0x08008000, 0x9000), 0x08008000, {}),
        ('f427', "Katapult, at the start", False, image(0x08008000, 0x9000),
         FLASH, {}),
        ('f427', "behind Prusa's bootloader", True,
         bytes(512) + image(0x08020200, 0x9000), 0x08020000, {'voff': 512}),
    ]
    # Handlers without the Thumb bit, of all that has a vector table: the
    # descriptor of the app is right in each
    for number in (1, 3, 11, 15):
        what = "with vector %d even" % (number,)
        cases += [
            ('h503', "no bootloader, " + what, False, even(noboot, number),
             FLASH, {'env': allow}),
            ('h503', "a bootloader " + what, False,
             combined(app, even(image(FLASH, 0x1800), number)), FLASH,
             {'env': allow}),
            ('h503', "an app behind its bootloader, " + what, False,
             combined(puppy(number=number)), FLASH, {}),
            ('f427', "Katapult, " + what, False,
             even(image(0x08008000, 0x9000), number), 0x08008000,
             {'env': allow}),
            ('f427', "a stock image that is known, " + what, False,
             even(noboot, number), FLASH, {'args': ["known"]})]
    # (each one that is accepted by its vectors, cut short behind its vector
    # table; bbf_tools_test.py has more of this)
    cases += [(target, what + ", cut short", False,
               data[:options.get('voff', 0) + 0x80], addr, options)
              for target, what, want, data, addr, options in cases
              if want and 'args' not in options and len(data) < 0x20000]
    with tempfile.TemporaryDirectory() as workdir:
        for target, what, want, data, addr, options in cases:
            got, out = run(workdir, target, data, addr, **options)
            if got != want:
                raise SystemExit("FAIL %s, %s: %s\n%s" % (
                    target, what, "accepted" if got else "refused", out))
    print("PASSED")

if __name__ == "__main__":
    main()
