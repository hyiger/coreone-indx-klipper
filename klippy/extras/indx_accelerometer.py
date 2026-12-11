# The accelerometer of a Prusa INDX tool head
#
# Copyright (C) 2026
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
from . import adxl345, bulk_sensor

# The head samples an AIS2IH at this rate, with a range of 2g, and sends
# the upper 10 bits of each axis.
SAMPLE_RATE = 1600.
SCALE = 64. * 2. * adxl345.FREEFALL_ACCEL / 32767.
# Flags that the head sets in a sample
BUFFER_OVERFLOW = 1 << 30
SAMPLE_OVERRUN = 1 << 31
# The chip is upright in the head: its x is the x of the printer, its y
# points down and its z is the y of the printer.
DEFAULT_AXES_MAP = ('x', 'z', '-y')

BATCH_UPDATES = 0.100

# One axis of a sample, in units of 64 counts of the chip
def unpack_axis(sample, shift):
    value = (sample >> shift) & 0x3ff
    return value - ((value & 0x200) << 1)

def unpack_sample(sample):
    return (unpack_axis(sample, 0), unpack_axis(sample, 10),
            unpack_axis(sample, 20))

class IndxAccelerometer:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.name = config.get_name().split()[-1]
        adxl345.AccelCommandHelper(config, self)
        am = {'x': (0, SCALE), 'y': (1, SCALE), 'z': (2, SCALE),
              '-x': (0, -SCALE), '-y': (1, -SCALE), '-z': (2, -SCALE)}
        axes_map = [a.strip() for a in config.getlist(
            'axes_map', DEFAULT_AXES_MAP, count=3)]
        if any([a not in am for a in axes_map]):
            raise config.error("Invalid axes_map parameter")
        self.axes_map = [am[a] for a in axes_map]
        self.head = head = printer.load_object(config, 'indx_head')
        self.mcu = mcu = head.mcu
        self.oid = mcu.create_oid()
        self.query_cmd = None
        mcu.register_config_callback(self._build_config)
        # Bulk sample message reading
        chip_smooth = SAMPLE_RATE * BATCH_UPDATES * 2
        self.ffreader = bulk_sensor.FixedFreqReader(mcu, chip_smooth, "<I")
        self.last_error_count = self.clipped_count = 0
        self.warned = False
        # Process messages in batches
        self.batch_bulk = bulk_sensor.BatchBulkHelper(
            printer, self._process_batch,
            self._start_measurements, self._finish_measurements, BATCH_UPDATES)
        hdr = ('time', 'x_acceleration', 'y_acceleration', 'z_acceleration')
        self.batch_bulk.add_mux_endpoint(
            "indx_accelerometer/dump_indx_accelerometer", "sensor",
            self.name, {'header': hdr})
    def _build_config(self):
        # (after the head has added its own config commands)
        self.mcu.add_config_cmd("config_indx_head_accel oid=%d head_oid=%d"
                                % (self.oid, self.head.oid))
        self.mcu.add_config_cmd("query_indx_head_accel oid=%d enable=0"
                                % (self.oid,), on_restart=True)
        cmdqueue = self.head.cmd_queue
        self.query_cmd = self.mcu.lookup_command(
            "query_indx_head_accel oid=%c enable=%c", cq=cmdqueue)
        self.ffreader.setup_query_command(
            "query_indx_head_accel_status oid=%c", oid=self.oid, cq=cmdqueue)
    # The chip is the head's own: there are no registers to reach
    def read_reg(self, reg):
        raise self.printer.command_error(
            "The INDX head does not give access to its accelerometer")
    def set_reg(self, reg, val, minclock=0):
        self.read_reg(reg)
    def start_internal_client(self):
        aqh = adxl345.AccelQueryHelper(self.printer)
        self.batch_bulk.add_client(aqh.handle_batch)
        return aqh
    # Measurement decoding
    def _convert_samples(self, samples):
        (x_pos, x_scale), (y_pos, y_scale), (z_pos, z_scale) = self.axes_map
        count = 0
        for ptime, sample in samples:
            if sample & (BUFFER_OVERFLOW | SAMPLE_OVERRUN):
                # The head lost samples before this one
                self.last_error_count += 1
            raw_xyz = unpack_sample(sample)
            if min(raw_xyz) == -512 or max(raw_xyz) == 511:
                self.clipped_count += 1
            x = round(raw_xyz[x_pos] * x_scale, 6)
            y = round(raw_xyz[y_pos] * y_scale, 6)
            z = round(raw_xyz[z_pos] * z_scale, 6)
            samples[count] = (round(ptime, 6), x, y, z)
            count += 1
        del samples[count:]
    # Start, stop, and process message batches
    def _start_measurements(self):
        self.head._check_ready()
        # The head takes samples all the time - have it send them
        self.head.set_accelerometer(True)
        self.query_cmd.send([self.oid, 1])
        logging.info("INDX accelerometer starting '%s' measurements",
                     self.name)
        # Initialize clock tracking
        self.ffreader.note_start()
        self.last_error_count = self.clipped_count = 0
        self.warned = False
    def _finish_measurements(self):
        # don't use serial connection after shutdown
        if self.printer.is_shutdown():
            return
        self.query_cmd.send_wait_ack([self.oid, 0])
        self.head.set_accelerometer(False)
        self.ffreader.note_end()
        logging.info("INDX accelerometer finished '%s' measurements",
                     self.name)
        if self.clipped_count:
            # A recording with such samples understates what it shows
            self.printer.lookup_object('gcode').respond_info(
                "INDX accelerometer: %d samples were at the limit of what"
                " it measures (2g)" % (self.clipped_count,))
    def _process_batch(self, eventtime):
        samples = self.ffreader.pull_samples()
        self._convert_samples(samples)
        if not samples:
            return {}
        overflows = self.ffreader.get_last_overflows()
        if (self.last_error_count or overflows) and not self.warned:
            # Samples carry no time of their own, so the ones after a
            # loss are off by the time of the lost ones
            self.warned = True
            logging.warning(
                "INDX accelerometer '%s': samples were lost (%d flagged by"
                " the head, %d fifo reads failed)", self.name,
                self.last_error_count, overflows)
        return {'data': samples, 'errors': self.last_error_count,
                'overflows': overflows}
    def get_status(self, eventtime):
        return {'errors': self.last_error_count,
                'overflows': self.ffreader.get_last_overflows(),
                'clipped': self.clipped_count}

def load_config(config):
    return IndxAccelerometer(config)

def load_config_prefix(config):
    return IndxAccelerometer(config)
