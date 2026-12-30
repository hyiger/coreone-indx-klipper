# Start this fork of Klippy with timing allowances for a userspace MCU.
# This file may be distributed under the terms of the GNU GPLv3 license.
from pathlib import Path
import sys


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "klippy"))
    import klippy
    from extras import indx_head, trigger_analog

    # A VM can deliver samples in bursts after descheduling both processes.
    # Allow one FIFO of outstanding samples before declaring the sensor
    # missing. Preserve the sample rate, range checks and trigger force.
    sys.path.append(str(Path(__file__).resolve().parents[1] / "test/indx"))
    from hardware import LiveHead
    trigger_analog.MCU_trigger_analog.MONITOR_MAX = LiveHead.loadcell_capacity
    # The answer that was under way when the VM paused comes after it, with
    # the readings of that time. Wait for it as long as those are kept.
    indx_head.MAX_RESPONSE_TIMEOUT = .250
    klippy.main()
