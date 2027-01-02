# Temperature compensation and thermal model of the INDX hotend
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# The head measures the temperature of its nozzle without contact, at
# one spot.  That spot is not where the filament melts: the temperature
# along the nozzle depends on how much filament passes through it, on
# the print fan and on how fast the nozzle is being heated.  The head
# can not know these things - so the printer estimates the difference
# and sends it to the head, which regulates on the corrected reading.
#
# The same inputs, and the energy the head reports to have put into its
# coil, feed a model of how hot the nozzle should be.  A model that is
# far hotter than the reading means that the reading can not be trusted
# (a sensor that is stuck, a nozzle that fell off): heating stops.
#
# The formulas and their numbers are those of Prusa's firmware
# (src/feature/indx_hotend_temp_model/).
import logging, math
from . import filaments as filaments_module

# Heat capacity of a filament per length (J/K/m), by material
FILAMENT_HEAT_CAPACITY = {
    'PLA': 6.1, 'PETG': 4.3, 'ASA': 4.0, 'PC': 4.9, 'PVB': 4.5, 'ABS': 3.9,
    'HIPS': 3.9, 'PP': 5.1, 'FLEX': 5.9, 'PA': 5.2, 'PVA': 7.5, 'BVOH': 6.8,
}
UNKNOWN_FILAMENT_HEAT_CAPACITY = 5.8

# The firmware calculates without filament if it knows of none in a
# tool.  Klipper prints without being told what is loaded - and a model
# that does not count the heat that leaves with the filament takes a
# fast print for a runaway.  So a filament that is not known is taken to
# be an average one.  (Counting on filament that is not there is
# harmless: it only matters while the extruder feeds.)
# So is one that Prusa's table does not have, as in the firmware: PCTG is
# not PC.  (A name that goes on with a letter is another material, as in
# filaments.py.)
def lookup_heat_capacity(name):
    name = (name or "").upper()
    matches = [m for m in FILAMENT_HEAT_CAPACITY
               if name.startswith(m) and not name[len(m):][:1].isalpha()]
    if not matches:
        return UNKNOWN_FILAMENT_HEAT_CAPACITY
    return FILAMENT_HEAT_CAPACITY[max(matches, key=len)]

# Exponential moving average (with the same approximation of exp() as
# the firmware, so that both give the same numbers)
def moving_average(current, target, dt, tau):
    x = -dt / tau
    alpha = 1. - (1. + x * (1. + x * (.5 + x * (1. / 6.))))
    alpha = max(0., min(1., alpha))
    return alpha * target + (1. - alpha) * current


######################################################################
# Temperature compensation
######################################################################

# Thermal resistance of the tip of the nozzle to the air at full fan (K/W)
TIP_THERMAL_RESISTANCE = 200.
# Thermal resistance between the nozzle and the heat sink (K/W)
HEATBREAK_THERMAL_RESISTANCE = 160.
# Thermal resistance of the body of the nozzle per length (K/W/mm)
NOZZLE_LINEAR_THERMAL_RESISTANCE = 1.7
# Heat capacity of the body of the nozzle (J/K)
NOZZLE_BODY_HEAT_CAPACITY = 1.17
# The share of the temperature gradient that is compensated
COMPENSATION_FACTOR = 0.15
# Where things are along the nozzle (mm)
HEATBREAK_POSITION = 0.
NOZZLE_TIP_POSITION = 28.
HEAT_CAPACITY_CENTER = 11.5
TEMP_SENSOR_POSITION = 11.

FAN_OFFSET_WEIGHT = ((NOZZLE_TIP_POSITION - TEMP_SENSOR_POSITION)
                     * NOZZLE_LINEAR_THERMAL_RESISTANCE
                     / TIP_THERMAL_RESISTANCE)
HEATBREAK_OFFSET_WEIGHT = ((HEATBREAK_POSITION - TEMP_SENSOR_POSITION)
                           * NOZZLE_LINEAR_THERMAL_RESISTANCE
                           / HEATBREAK_THERMAL_RESISTANCE)
HEATING_OFFSET_WEIGHT = ((HEAT_CAPACITY_CENTER - TEMP_SENSOR_POSITION)
                         * NOZZLE_BODY_HEAT_CAPACITY
                         * NOZZLE_LINEAR_THERMAL_RESISTANCE)
FILAMENT_LINEAR_COEF = 2.5 * 0.001
FILAMENT_CONST_COEF = -0.12
FILAMENT_THRESHOLD = 28.
FEEDRATE_SMOOTH_TIME = 1.
MAX_COMPENSATION = 80.

class HotendTempCompensator:
    def __init__(self):
        self.feedrate = 0.
    def reset_state(self):
        self.feedrate = 0.
    # Returns what the head is to subtract from its reading.  "temp" and
    # "temp_rate" are the reading without compensation and its slope,
    # "fan" is the power of the print fan (0. to 1.)
    def step(self, dt, chamber_temp, feedrate, temp, temp_rate, fan,
             heat_capacity):
        temp_diff = temp - chamber_temp
        self.feedrate = moving_average(self.feedrate, feedrate, dt,
                                       FEEDRATE_SMOOTH_TIME)
        # Filament: constant up to a feedrate, then towards zero
        slope = 0.
        if heat_capacity > 0.:
            slope = max(0., self.feedrate - FILAMENT_THRESHOLD / heat_capacity)
        coef = (FILAMENT_CONST_COEF
                + slope * FILAMENT_LINEAR_COEF * heat_capacity)
        filament_offset = min(0., temp_diff * coef)
        fan_offset = FAN_OFFSET_WEIGHT * math.sqrt(fan) * temp_diff
        heatbreak_offset = HEATBREAK_OFFSET_WEIGHT * temp_diff
        heating_offset = HEATING_OFFSET_WEIGHT * temp_rate
        offset = COMPENSATION_FACTOR * (fan_offset + heating_offset
                                        + heatbreak_offset + filament_offset)
        # (the head fades from one value to the next by itself)
        return max(-MAX_COMPENSATION, min(MAX_COMPENSATION, offset))


######################################################################
# Thermal model
######################################################################

# Share of the power of the coil that arrives in the nozzle
INDUCTION_EFFICIENCY = 0.94
# Thermal resistance to the surroundings (K/W)
AMBIENT_THERMAL_RESISTANCE = 30.
# Thermal resistance to the air of the print fan at full power (K/W)
FAN_THERMAL_RESISTANCE = 145.
# Heat capacity of the nozzle, its sock and the filament in it (J/K)
NOZZLE_HEAT_CAPACITY = 1.68
# The reading is poor while the nozzle is about as warm as the head
LOW_TEMP_THRESHOLD = 30.
LOW_TEMP_HYSTERESIS = 10.
LOW_TEMP_MODEL_LIMIT = 100.
FAN_SMOOTH_TIME = 0.7
# The energy is only compared over intervals of this length
ACCUM_INTERVAL = 0.5

class HotendThermalModel:
    def __init__(self):
        self.modelled_temp = self.fan = self.feedrate = None
        self.is_initialized = False
        self.recalibration_armed = True
        self.dt_accum = self.power = None
        self.last_energy = 0
    def reset_state(self):
        self.is_initialized = False
    # Returns True if the modelled temperature was updated.  "energy" is
    # the (wrapping, 32bit) count of micro joules of the head, "fan" is
    # the power of the print fan (0. to 1.)
    def step(self, dt, energy, nozzle_temp, board_temp, feedrate, fan,
             chamber_temp, heat_capacity):
        above_board = nozzle_temp - board_temp
        should_initialize = not self.is_initialized
        if should_initialize:
            self.dt_accum = 0.
            self.feedrate = feedrate
            self.fan = fan
            self.modelled_temp = nozzle_temp
            self.last_energy = energy
            self.recalibration_armed = False
            self.is_initialized = True
        # Take the reading over once, as soon as it can be trusted (and
        # not all the time: a sensor that is stuck on a low reading must
        # still be found)
        if self.recalibration_armed and above_board > LOW_TEMP_THRESHOLD:
            self.modelled_temp = nozzle_temp
            self.recalibration_armed = False
        self.fan = moving_average(self.fan, fan, dt, FAN_SMOOTH_TIME)
        self.feedrate = moving_average(self.feedrate, feedrate, dt,
                                       FEEDRATE_SMOOTH_TIME)
        self.dt_accum += dt
        if self.dt_accum < ACCUM_INTERVAL and not should_initialize:
            return False
        # Power that went into the nozzle
        energy_diff = (energy - self.last_energy) & 0xffffffff
        self.power = 0.
        if self.dt_accum > 0.:
            self.power = (energy_diff * 1e-6 / self.dt_accum
                          * INDUCTION_EFFICIENCY)
        # Power that left it, per degree
        conductivity = math.sqrt(max(0., self.fan)) / FAN_THERMAL_RESISTANCE
        ambient_diff = nozzle_temp - chamber_temp
        ambient_conductivity = 1. / AMBIENT_THERMAL_RESISTANCE
        if ambient_diff > 50.:
            # (the surroundings of the nozzle are as warm as the head)
            ambient_conductivity *= max(0., above_board) / ambient_diff
        conductivity += ambient_conductivity
        conductivity += heat_capacity * self.feedrate * 0.001
        power_balance = (self.power
                         - conductivity * (self.modelled_temp - chamber_temp))
        self.modelled_temp += (power_balance / NOZZLE_HEAT_CAPACITY
                               * self.dt_accum)
        if (above_board < LOW_TEMP_THRESHOLD - LOW_TEMP_HYSTERESIS
            and self.modelled_temp < LOW_TEMP_MODEL_LIMIT):
            self.recalibration_armed = True
        self.dt_accum = 0.
        self.last_energy = energy
        return True


######################################################################
# The model of the nozzle that is in the head
######################################################################

STEP_TIME = 0.100
# A status that is this old says nothing about the present
MAX_STEP_TIME = 2.
# The filament has left the gears if it was retracted by more (mm)
EXTRUDER_TO_NOZZLE_DISTANCE = 27.
# The model compares its temperature to one "in the middle" of the
# readings with and without compensation
REFERENCE_WEIGHT = 0.5
# A model this much hotter than the reading (and this hot) is a runaway
RUNAWAY_MIN_TEMP = 200.
RUNAWAY_MAX_DIFF = 60.
# A nozzle that fell off looks the same - the head is asked for it
RUNAWAY_NOZZLE_TIMEOUT = 1.
# How long a tool changer has to deal with a nozzle that is gone
RUNAWAY_TAKEOVER_TIME = 12.
DEFAULT_CHAMBER_TEMP = 25.

INHIBIT_MSG = ("The thermal model of the INDX hotend stopped the heater"
               " (the nozzle is being checked)")

class IndxHotendModel:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.name = config.get_name()
        self.head = self.printer.load_object(config, 'indx_head')
        self.extruder_name = config.get('extruder', 'extruder')
        self.chamber_sensor_name = config.get('chamber_sensor', None)
        self.chamber_temp = config.getfloat('chamber_temp',
                                            DEFAULT_CHAMBER_TEMP,
                                            minval=0., maxval=100.)
        self.runaway_check = config.getboolean('runaway_check', True)
        self.compensator = HotendTempCompensator()
        self.thermal_model = HotendThermalModel()
        self.extruder = self.e_stepper = self.heater = None
        self.chamber_sensor = self.filaments = self.changer = None
        # State
        self.managed = False
        self.tool = None
        self.is_initialized = False
        self.heat_capacity = None
        self.filament = None
        self.last_read_time = 0.
        self.last_e_steps = 0
        self.retracted = 0.
        self.compensation = 0.
        self.feedrate = 0.
        self.reference_temp = None
        self.pending_runaway = None
        self.runaway_handler = None
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
        self.printer.register_event_handler("klippy:ready",
                                            self._handle_ready)
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command(
            "INDX_HOTEND_MODEL_STATUS", self.cmd_INDX_HOTEND_MODEL_STATUS,
            desc=self.cmd_INDX_HOTEND_MODEL_STATUS_help)
    def _handle_connect(self):
        self.extruder = self.printer.lookup_object(self.extruder_name, None)
        extruder_stepper = getattr(self.extruder, 'extruder_stepper', None)
        if extruder_stepper is None:
            raise self.printer.config_error(
                "%s needs an [%s] with a stepper"
                % (self.name, self.extruder_name))
        self.e_stepper = extruder_stepper.stepper
        self.heater = self.extruder.get_heater()
        if self.chamber_sensor_name is not None:
            self.chamber_sensor = self.printer.lookup_object(
                self.chamber_sensor_name, None)
            if (self.chamber_sensor is None
                or not hasattr(self.chamber_sensor, 'get_status')):
                raise self.printer.config_error(
                    "%s: unknown chamber_sensor '%s'"
                    % (self.name, self.chamber_sensor_name))
        self.filaments = self.printer.lookup_object('filaments', None)
        self.changer = self.printer.lookup_object('indx_toolchanger', None)
    def _handle_ready(self):
        if self.head.mcu.is_fileoutput():
            return
        self.reactor.register_timer(self._step_event,
                                    self.reactor.monotonic() + STEP_TIME)

    # Inputs
    def _get_held_tool(self):
        if self.changer is None:
            return True, 0
        return self.changer.get_held_tool()
    def _get_chamber_temp(self, eventtime):
        if self.chamber_sensor is not None:
            temp = self.chamber_sensor.get_status(eventtime).get('temperature')
            # (a sensor that has no reading yet reports zero)
            if temp:
                return temp
        return self.chamber_temp
    def _get_filament(self):
        # Returns the name of the filament in the tool (None: not known)
        filaments, tool = self.filaments, self.tool
        if filaments is None or tool is None or tool >= filaments.tools:
            return None
        # What is in the tool - or what was, if that is not known
        for name in (filaments.loaded[tool], filaments.prev_material[tool]):
            if name != filaments_module.NONE:
                return filaments.base_preset(name) or name
        return None
    def _set_compensation(self, compensation):
        self.compensation = compensation
        self.head.set_temperature_compensation(compensation)

    # The model
    def _step_event(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        self._step(eventtime)
        return eventtime + STEP_TIME
    def _step(self, eventtime):
        managed, tool = self._get_held_tool()
        if managed != self.managed or tool != self.tool:
            # The model belongs to the one nozzle that is in the head
            self.managed, self.tool = managed, tool
            self.is_initialized = False
            self._set_compensation(0.)
        self._check_pending_runaway(eventtime)
        if not managed:
            return
        head = self.head
        status = head.status
        if head.state != "ready" or status.get('nozzle_temp') is None:
            # No (valid) readings - start over once there are
            self.is_initialized = False
            self._set_compensation(0.)
            return
        read_time = status['read_time']
        if read_time == self.last_read_time:
            return
        dt = read_time - self.last_read_time
        self.last_read_time = read_time
        e_steps = self.e_stepper.get_past_mcu_position(read_time)
        e_delta = (e_steps - self.last_e_steps) * self.e_stepper.get_step_dist()
        self.last_e_steps = e_steps
        self.filament = self._get_filament()
        heat_capacity = lookup_heat_capacity(self.filament)
        if heat_capacity != self.heat_capacity:
            # Another filament - the models start over
            self.heat_capacity = heat_capacity
            self.compensator.reset_state()
            self.thermal_model.reset_state()
        if dt <= 0. or dt > MAX_STEP_TIME:
            self.is_initialized = False
        if not self.is_initialized:
            # (the compensation stays for this one step - that is better
            # than a jump to zero and back)
            self.compensator.reset_state()
            self.thermal_model.reset_state()
            self.retracted = 0.
            self.is_initialized = True
            return
        # Only what left the nozzle counts as extrusion - not the way
        # back from a retraction
        extruded = max(0., e_delta - self.retracted)
        self.feedrate = feedrate = min(extruded / dt,
                                       self.extruder.max_e_velocity)
        self.retracted = max(0., min(EXTRUDER_TO_NOZZLE_DISTANCE,
                                     self.retracted - e_delta))
        chamber_temp = self._get_chamber_temp(eventtime)
        temp, temp_raw = status['nozzle_temp'], status['nozzle_temp_raw']
        fan = status['print_fan_speed']
        self._set_compensation(self.compensator.step(
            dt, chamber_temp, feedrate, temp_raw, status['nozzle_temp_rate'],
            fan, heat_capacity))
        self.reference_temp = reference_temp = (
            temp_raw * (1. - REFERENCE_WEIGHT) + temp * REFERENCE_WEIGHT)
        energy = int(status['energy'] * 1e6 + .5)
        updated = self.thermal_model.step(
            dt, energy, reference_temp, status['board_temp'], feedrate, fan,
            chamber_temp, heat_capacity)
        if not updated or not self.runaway_check:
            return
        # A model that is colder than the reading is no danger, and
        # neither is one that is not hot
        model_temp = self.thermal_model.modelled_temp
        if (model_temp > RUNAWAY_MIN_TEMP
            and model_temp > reference_temp + RUNAWAY_MAX_DIFF):
            self._handle_runaway(eventtime, model_temp, reference_temp)

    # Thermal runaway
    # A test of the heater takes a runaway as its result: the handler is
    # told (the heater is turned off first), and nothing else happens
    def set_runaway_handler(self, handler):
        self.runaway_handler = handler
    def _handle_runaway(self, eventtime, model_temp, reference_temp):
        if self.pending_runaway is not None:
            return
        msg = ("INDX hotend thermal runaway: the heater used enough energy for"
               " %.0fC, but the nozzle measures %.0fC"
               % (model_temp, reference_temp))
        if self.runaway_handler is not None:
            self.heater.set_temp(0.)
            # (the model starts over, or it would report the same again
            # once the test is over)
            self.thermal_model.reset_state()
            self.runaway_handler(msg)
            return
        logging.warning("%s: %s - checking the nozzle", self.name, msg)
        self.heater.set_temp(0.)
        self.head.set_heater_inhibit(INHIBIT_MSG)
        self.pending_runaway = {'msg': msg, 'deadline': None}
        self.reactor.register_callback(self._check_nozzle)
    def _check_nozzle(self, eventtime):
        pending = self.pending_runaway
        if pending is None or self.printer.is_shutdown():
            return
        try:
            present = self.head.query_nozzle(RUNAWAY_NOZZLE_TIMEOUT)
        except self.printer.command_error as e:
            present = None
        if self.pending_runaway is not pending or self.printer.is_shutdown():
            return
        if present is None:
            self.printer.invoke_shutdown(
                pending['msg'] + " (and the head couldn't tell if it's holding"
                " a nozzle)")
        elif present or self.changer is None:
            self.printer.invoke_shutdown(pending['msg'])
        else:
            # The nozzle fell off - that is for the tool changer to handle
            pending['deadline'] = (self.reactor.monotonic()
                                   + RUNAWAY_TAKEOVER_TIME)
            self.changer.note_lost_tool()
    def _check_pending_runaway(self, eventtime):
        pending = self.pending_runaway
        if pending is None:
            return
        if not self.managed:
            # The nozzle left the head in the meantime
            self.pending_runaway = None
            if self.head.heater_inhibit is INHIBIT_MSG:
                self.head.set_heater_inhibit(None)
            logging.info("%s: thermal runaway dropped - there is no nozzle"
                         " in the head", self.name)
        elif (pending['deadline'] is not None
              and eventtime > pending['deadline']):
            self.printer.invoke_shutdown(pending['msg'])

    # Reports
    cmd_INDX_HOTEND_MODEL_STATUS_help = (
        "Report the temperature model of the INDX hotend")
    def cmd_INDX_HOTEND_MODEL_STATUS(self, gcmd):
        status = self.get_status(self.reactor.monotonic())
        if not status['active']:
            gcmd.respond_info("INDX hotend model: not active (there is no"
                              " nozzle in the head, or no reading)")
            return
        def fmt(temp):
            return "none" if temp is None else "%.1fC" % (temp,)
        gcmd.respond_info(
            "INDX hotend model: compensation %.2fC, modeled %s, measured %s"
            "\nfilament %s (%.1f J/K/m), feedrate %.2f mm/s, chamber %.1fC"
            % (status['compensation'], fmt(status['modelled_temp']),
               fmt(status['reference_temp']), status['filament'] or "unknown",
               status['heat_capacity'], status['feedrate'],
               status['chamber_temp']))
    def get_status(self, eventtime):
        active = self.managed and self.is_initialized
        modelled_temp = None
        if active and self.thermal_model.is_initialized:
            modelled_temp = self.thermal_model.modelled_temp
        return {
            'active': active,
            'tool': self.tool,
            'compensation': self.compensation,
            'modelled_temp': modelled_temp,
            'reference_temp': self.reference_temp if active else None,
            'feedrate': self.feedrate if active else 0.,
            'filament': self.filament if active else None,
            'heat_capacity': (self.heat_capacity or 0.) if active else 0.,
            'chamber_temp': self._get_chamber_temp(eventtime),
            'runaway_pending': self.pending_runaway is not None,
        }

def load_config(config):
    return IndxHotendModel(config)
