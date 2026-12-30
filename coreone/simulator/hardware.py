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
    # Until when it is known what the load cell feels (LiveMachine)
    known_until = staticmethod(time.monotonic)

    def __init__(self, port):
        self.selected = None
        # Share the host's monotonic clock. The virtual MCU times a contact
        # by the time stamp of the reading, not by when it arrived.
        super().__init__(port, clock_drift=0.)
        self.start_time = 0.
        self.nozzle = False
        self.parked = {}

    def _update_loadcell(self, now_us):
        # After a pause the MCU still has to make the steps that were due.
        # Take readings only up to there. The next FIFO read has the rest.
        super()._update_loadcell(
            min(now_us, self.clock_us(self.known_until())))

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
    # After a pause of the VM or the process, the MCU makes all late steps
    # in a burst. Klipper counts each at the time it was scheduled for, so
    # the sensors have to see the motors where they were by that schedule.
    def clock_lag(self):
        until_us = self.mem[machine_sim.STEPS_UNTIL_US]
        behind_us = (int(time.monotonic() * 1e6) - until_us) & 0xffffffff
        if not until_us or behind_us >= 0x80000000:
            return 0.
        return behind_us * 1e-6

    def steps_until(self):
        return time.monotonic() - self.clock_lag()

    def _update(self):
        super()._update()
        if self.last_depth == "crash":
            # Beside a dock it leaves out the rest. The readings of the
            # load cell still wait for the pressure (known_until).
            self._update_pressure(0., True)

    def _update_pressure(self, delta_e, pushing):
        # Push the filament by the schedule too, a little at a time.
        until, last = self.steps_until(), self.pressure_time
        if last is None or until - last > 1.:
            last = until - .002
            self.pressure_e = self.motor_steps(last)[3]
        while last < until:
            last = min(last + .002, until)
            e = self.motor_steps(last)[3]
            super()._update_pressure(
                (e - self.pressure_e) / machine_sim.E_STEPS, pushing, last)
            self.pressure_e = e

    # What the load cell feels: contact and the pressure in the nozzle
    def contact_force(self, when):
        return self.nozzle_force(when) + self.pressure_force(when)

    def known_until(self):
        until, pressure = self.steps_until(), self.pressure_time
        return until if pressure is None else min(until, pressure)

    def coil_signal(self, now, late=0.):
        when = self.head_sim.extension.sensor_sample_time
        return (machine_sim.COIL_BASE
                + self.rnd.gauss(0., machine_sim.COIL_NOISE)
                + self._coil_pull(self.nozzle_position(when)))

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
