# Start this fork of Klippy with timing allowances for a userspace MCU.
# This file may be distributed under the terms of the GNU GPLv3 license.
from pathlib import Path
import sys


if __name__ == "__main__":
    sys.path[0] = str(Path(__file__).resolve().parents[2] / "klippy")
    import klippy
    from extras import trigger_analog

    # A Linux process can deliver multiple buffered 366 Hz load cell samples
    # together after a scheduling delay. Match the virtual head's 50 ms
    # response budget. Keep the sample rate and force thresholds unchanged.
    trigger_analog.MCU_trigger_analog.MONITOR_MAX = 18
    klippy.main()
