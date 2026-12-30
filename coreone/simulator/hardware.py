# Hardware state that must survive across G-code commands and tool changes.
# This file may be distributed under the terms of the GNU GPLv3 license.
import json
import math
import time

import head_sim
import machine_sim


def saved_distances(data):
    """Read the same parked filament distances that Klipper will restore."""
    try:
        state = json.loads((data / "config/indx_auto_retract.state").read_text())
        distances = {}
        for tool, value in enumerate(state["retracted"][:8]):
            if value is not None:
                distance = float(value)
                if distance > 0 and math.isfinite(distance):
                    # Klipper also requires a matching entry in the auto array.
                    if tool >= len(state["auto"]):
                        return {}
                    distances[tool] = distance
        return distances
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return {}


class LiveHead(head_sim.HeadSim):
    # Retain one virtual MCU backlog window of readings during VM pauses.
    loadcell_capacity = math.ceil(250000 / head_sim.LOADCELL_PERIOD_US)

    def __init__(self, port):
        self.selected = None
        super().__init__(port)
        self.nozzle = False
        self.parked = {}

    def _cool(self, temp, elapsed):
        # Passive cooling with neither fan nor heater, as in HeadSim.
        return self.ambient + (temp - self.ambient) * math.exp(
            -elapsed / (1.68 * 30.))

    def _power_on(self):
        if self.selected is not None:
            temp, since = self.temp, self.last_thermal_time
        super()._power_on()
        if self.selected is not None:
            self.temp = self._cool(temp, self.last_thermal_time - since)
        self.feedrate = self.flow_mm = 0.
        self.flow_start = self.last_thermal_time

    def select(self, tool):
        if tool == self.selected:
            return
        with self.lock:
            now = time.monotonic()
            if self.selected is not None:
                self._update_thermal(now)
                self.parked[self.selected] = self.temp, now
            self.selected = tool
            temp, since = self.parked.pop(tool, (self.ambient, now))
            self.temp = self._cool(temp, now - since)
            self.nozzle = tool is not None
            self.compensation = self.target_compensation = 0.
            self.last_reading = None
            self.last_thermal_time = self.flow_start = now
            self.feedrate = self.flow_mm = 0.
            self.heater_pwm = 0

    def _update_thermal(self, now):
        if self.selected is None:
            self.last_thermal_time = now
            self.heater_pwm = 0
            return
        # Average executed steps over several status packets. A single
        # microstep divided by a near-zero config interval is not a rate.
        dt = now - self.flow_start
        if dt >= .05:
            self.feedrate = self.flow_mm / dt
            self.flow_start, self.flow_mm = now, 0.
        super()._update_thermal(now)


class LiveMachine(machine_sim.MachineSim):
    def _update_head(self):
        self.head_sim.select(self.head_nozzle)
        super()._update_head()

    def _update_filament(self, delta_e):
        filament = self.get_filament()
        if (delta_e > 0. and filament is not None
                and self.head_sim.temp >= filament.melt_temp):
            # Exclude gear travel closing the lock and restoring retraction.
            out = delta_e - self.tight_need - filament.retracted
            if out > 0.:
                with self.head_sim.lock:
                    self.head_sim.flow_mm += out
        super()._update_filament(delta_e)
