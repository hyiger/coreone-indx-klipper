#!/usr/bin/env python3
# The file that opens Raspberry Pi Imager with the image of a release: a
# double click on it, and Imager offers that image and asks for Wi-Fi, name
# and account, as it does for the systems of its own list.  (For an image
# that is chosen as a file it does not ask.)
#
#   imager-manifest.py <packed image> <size unpacked> <sha256 unpacked>
#                      <tag of the release> > <name>.rpi-imager-manifest
#
# The format is described in doc/json-schema of
# https://github.com/raspberrypi/rpi-imager
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import datetime, json, os, sys

URL = "https://github.com/hyiger/coreone-indx-klipper/releases/download/%s/%s"
ICONS = "https://downloads.raspberrypi.com/imager/icons/"
# (as in the list of Raspberry Pi itself; without any Imager does not get
# past its first page)
DEVICES = [
    ("Raspberry Pi 5", "pi5-64bit", "RPi_5.png",
     "Raspberry Pi 5, 500 / 500+, and Compute Module 5"),
    ("Raspberry Pi 4", "pi4-64bit", "RPi_4.png",
     "Raspberry Pi 4 Model B, 400, and Compute Module 4 / 4S"),
]

def main():
    path, size, digest, tag = sys.argv[1:]
    entry = {
        "name": "Core One with INDX, Klipper %s" % (tag,),
        "description": "MainsailOS with the Klipper of coreone-indx-klipper"
                       " for a Prusa Core One with INDX",
        "icon": "https://os.mainsail.xyz/rpi-imager.png",
        "url": URL % (tag, os.path.basename(path)),
        "release_date": datetime.date.today().isoformat(),
        "extract_size": int(size),
        "extract_sha256": digest,
        "image_download_size": os.path.getsize(path),
        "devices": [tag for name, tag, icon, desc in DEVICES],
        "init_format": "cloudinit-rpi",
        # (the account of the image has a password that everybody knows)
        "capabilities": ["user_required"],
    }
    devices = [{"name": name, "tags": [tag], "icon": ICONS + icon,
                "description": desc, "matching_type": "exclusive",
                "capabilities": []}
               for name, tag, icon, desc in DEVICES]
    json.dump({"imager": {"devices": devices}, "os_list": [entry]},
              sys.stdout, indent=2)
    sys.stdout.write("\n")

if __name__ == "__main__":
    main()
