# Prusa's tool offset sensor behind the extension board on stock firmware
#
# The sensor hangs on the CAN FD bus of the extension board.  With
# Prusa's firmware on that board (see [stock_extension]) the board is
# the master of that bus: it takes the sensor into use once the printer
# has shown it the digest of the sensor's firmware, serves the sensor's
# registers at a Modbus address of its own, and queues the samples that
# the sensor streams for the printer to fetch.  This module is the
# sensor as [indx_tool_offset] wants it, on top of that:
#   [stock_tool_offset_sensor]
#
# The queue of the board holds 512 bytes - what the sensor streams in
# two thirds of a second - and the board halts when it overflows (until
# it is reset: a FIRMWARE_RESTART does that, as it resets the xBuddy
# that powers the board).  So
# the queue is read many times a second while the sensor streams, the
# sensor only streams for the time of a measurement, and the
# micro-controller is left the request that stops the stream, to make
# by itself should klippy no longer renew it (see set_aux_final() in
# indx_head.py): klippy does with every read that worked.  A stream is
# over when the sensor has confirmed that it stopped - until then the
# queue is read on, and the request stays with the micro-controller.
# A read is an exchange of a dozen milliseconds on the
# bus of the head, in which the head is not asked for the samples of
# its load cell: the stream is not for the time of a probing move.
#
# The samples carry no time.  The sensor sends a frame when it is full,
# so the samples that a read has brought were all taken before that
# read, and the last of them not long before it if the frame had just
# arrived.  Over many reads that gives the pace of the samples by the
# clock of the micro-controller and the time of the first one.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
from . import cyphal_can

SAMPLE_MASK = 0x0fffffff
# How often the queue is read (seconds), and by how much that is varied
# (a steady pace could keep step with the frames of the sensor)
READ_INTERVAL = 0.060
READ_JITTER = 0.010
# The micro-controller stops the stream if klippy has not read the
# queue for this long
FINAL_TIMEOUT = 0.300
# Reads in a row that may fail
MAX_READ_FAILURES = 3
# Reads that empty the queue of what an earlier stream left in it
DRAIN_READS = 8
# What a frame takes from the sensor to the queue of the board, and how
# long the last one of a stream is waited for
FRAME_TIME = 0.005
STOP_TIME = 0.030
# The pace of the samples.  The sensor tells it, by its own clock; the
# reads tell it by the clock of the micro-controller, but only as well
# as the luckiest of them came after a frame: to some milliseconds
# (FIT_SLACK) over the time between two such reads.  On the first
# printer the sensor's figure was right to 0.04% (a stream of thirty
# seconds), and what the reads of three seconds gave was 0.9% off.  So
# the sensor is believed unless the reads say otherwise by more than
# they can be wrong, and never when they are this far from it
# (MAX_FIT_DEVIATION).  The first second of a stream is left out: the
# first samples came closer together than the rest there.
FIT_SKIP_TIME = 1.
FIT_SLACK = 0.020
MAX_FIT_DEVIATION = 0.03
# No stream in the first seconds of klippy: on the first printer the
# screen is drawn then (half a megabyte to the micro-controller in three
# seconds), a request to the board waited behind that for longer than
# its answer is waited for, and the stream was given up
START_SETTLE_TIME = 8.
# What the board says of the coils of the sensor is some tenths of a
# second old: it counts as "stopped" this long after the sensor was
# told to stop, not before
STATUS_SETTLE_TIME = 1.
MAX_READS = 20000

NODE_ERRORS = {
    "verify": ("The extension board has not taken the tool offset sensor"
               " into use: it waits for the digest of the sensor's"
               " firmware (see 'tool_offset_sensor_firmware' in"
               " [stock_extension])"),
    "flash": ("The extension board wants to flash the tool offset sensor:"
              " the file of 'tool_offset_sensor_firmware' in"
              " [stock_extension] is not the firmware that the sensor has"),
    "absent": ("The extension board finds no tool offset sensor. Check"
               " that it is connected."),
}

# The time between two samples by the clock of the reads: reads is
# [(time of a read, samples that had arrived with it)], and those
# samples were all taken before the read.  Returns (the period to go
# by, what the reads say - 0. if they say nothing).
def fit_period(reads, reported):
    if not reported or not reads:
        return reported, 0.
    start = reads[0][0] + FIT_SKIP_TIME
    reads = [r for r in reads if r[0] >= start]
    if len(reads) < 6:
        return reported, 0.
    third = len(reads) // 3
    period = reported
    for i in range(3):
        # The reads that came soonest after their last sample, early
        # and late in the stream
        early = min(reads[:third], key=(lambda r: r[0] - r[1] * period))
        late = min(reads[-third:], key=(lambda r: r[0] - r[1] * period))
        if late[1] <= early[1]:
            return reported, 0.
        period = (late[0] - early[0]) / (late[1] - early[1])
    # How far off the fit may be for what the reads are
    doubt = FIT_SLACK / (late[0] - early[0]) * reported
    deviation = abs(period - reported)
    if deviation <= doubt or deviation > MAX_FIT_DEVIATION * reported:
        return reported, period
    return period, period

class Capture:
    def __init__(self):
        self.samples = []
        self.reads = []
        self.last_time = 0.
        self.lost = False

class StockToolOffsetSensor:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.name = config.get_name()
        self.extension = printer.load_object(
            config, config.get('extension', 'stock_extension'))
        # Which of the two coils (INDX has the second one)
        self.channel = config.getint('channel', 1, minval=0, maxval=1)
        self.port = cyphal_can.TOS_SUBJECT_DATA[self.channel]
        self.read_interval = config.getfloat('read_interval', READ_INTERVAL,
                                             minval=0.020, maxval=0.200)
        self.is_shutdown = False
        # started: the sensor streams and its samples are wanted;
        # stopping: it was told to stop and has not confirmed it
        self.started = self.stopping = False
        self.stop_time = 0.
        self.ready_time = None
        self.timer = self.reactor.register_timer(self._read_event)
        self.capture = None
        self.trouble = None
        self.jitter = 1
        self.state = "unknown"
        self._reset_stream()
        printer.register_event_handler("klippy:shutdown",
                                       self._handle_shutdown)
        printer.register_event_handler("homing:homing_move_begin",
                                       self._handle_homing_move_begin)
        printer.register_event_handler("gcode:request_restart",
                                       self._handle_request_restart)
        printer.register_event_handler("klippy:ready", self._handle_ready)
        gcode = printer.lookup_object('gcode')
        gcode.register_command(
            "STOCK_TOOL_OFFSET_SENSOR_STATUS",
            self.cmd_STOCK_TOOL_OFFSET_SENSOR_STATUS,
            desc=self.cmd_STOCK_TOOL_OFFSET_SENSOR_STATUS_help)
        gcode.register_command(
            "STOCK_TOOL_OFFSET_SENSOR_TEST",
            self.cmd_STOCK_TOOL_OFFSET_SENSOR_TEST,
            desc=self.cmd_STOCK_TOOL_OFFSET_SENSOR_TEST_help)
    def _reset_stream(self):
        self.stream_reads = []
        self.stream_samples = 0
        self.stream_sequence = None
        self.stream_frames = self.stream_gaps = 0
        self.read_count = self.read_failures = self.failed_reads = 0
        self.last_period = self.last_fit = 0.
    def _handle_shutdown(self):
        # (the micro-controller stops the stream)
        self.is_shutdown = True
        self.started = self.stopping = False
    # A probing move has the bus for the head.  A stream ends here, and
    # a sensor that does not confirm that it stopped is left alone until
    # the move is over (stock_extension.py counts the moves): if it
    # does stream on, the board may halt in a long move - the price of a
    # probe that is not disturbed.  The move is not refused: others
    # have prepared for it by the time this is asked.
    def _handle_homing_move_begin(self, hmove):
        if self.started:
            self._abort("a probing move began while it streamed")
        if self.stopping:
            # (nor does the micro-controller ask the sensor meanwhile:
            # the next read of the queue leaves it the request again)
            head = self.extension.get_head()
            if head is not None:
                head.set_aux_final(None)
    # A sensor that streams as klippy starts (a klippy that went away
    # in the middle of a measurement, and a micro-controller that could
    # not stop the sensor) is stopped - and so is one that does not say
    # whether it does
    def _handle_ready(self):
        self.ready_time = self.reactor.monotonic()
        self.reactor.register_callback(self._check_idle)
    def _check_idle(self, eventtime):
        if self.started or self.stopping or self.get_state() != "ready":
            return
        sensor = self.extension.read_tool_offset_sensor()
        if self.started or self.stopping or self.is_shutdown:
            return
        if sensor is not None and True not in sensor['channels']:
            return
        logging.info("%s: the sensor %s, and nothing asked it to", self.name,
                     "does not say whether it streams" if sensor is None
                     else "streams")
        self._stop_stream()
    # Klippy is about to go, and may reset the micro-controller: then
    # nothing reads the queue of the board any more.  The sensor is told
    # to stop, once more if it was told before.  That is all that can be
    # done here: the head may have turned the reports of the
    # micro-controller off already (it does for a restart), so the
    # answer may not come, and a restart that others have prepared for
    # can not be called off.  The micro-controller makes its own request
    # too if it is not reset, and one that is reset starts the board
    # anew.
    def _handle_request_restart(self, print_time):
        if not self.started and not self.stopping:
            return
        logging.info("%s: klippy restarts: the stream is stopped", self.name)
        self.trouble = "klippy restarts"
        self.started = False
        capture = self.capture
        if capture is not None:
            capture.lost = True
        self._begin_stop()
        self._finish_stop(1)
    def _error(self, msg):
        return self.printer.command_error(msg)
    # What the board says of the sensor: "ready" when it can be used
    def get_state(self):
        nodes = self.extension.read_nodes()
        if nodes is None:
            state = "no_board"
        else:
            states = [s for n, name, s in nodes
                      if name == "tool_offset_sensor"]
            state = states[0] if states else "absent"
        self.state = state
        return state
    def _state_error(self, state):
        if state in NODE_ERRORS:
            return NODE_ERRORS[state]
        if state == "no_board":
            return ("The extension board does not tell of the tool offset"
                    " sensor (%s)" % (self.extension.status_error,))
        return "The tool offset sensor is not ready (%s)" % (state,)
    def wait_ready(self, timeout=5.):
        end = self.reactor.monotonic() + timeout
        while 1:
            state = self.get_state()
            if state == "ready":
                return
            if self.is_shutdown or self.reactor.monotonic() > end:
                raise self._error(self._state_error(state))
            self.reactor.pause(self.reactor.monotonic() + 0.25)
    # The queue of the board
    def _drain(self):
        for i in range(DRAIN_READS):
            res = self.extension.read_bridge()
            if res is None:
                return False
            if not res[1]:
                return True
        self.extension.status_error = "the queue of the board does not empty"
        return False
    def _next_read(self, eventtime):
        # (a small pseudo-random step)
        self.jitter = (self.jitter * 1103515245 + 12345) & 0x7fffffff
        step = (self.jitter >> 16) / 32768. * 2. - 1.
        when = eventtime + self.read_interval + step * READ_JITTER
        return max(when, self.reactor.monotonic() + 0.010)
    # When the timer runs next once the samples are no longer wanted:
    # the queue is read on until the sensor is known to have stopped.
    # (Whoever ended the stream while this timer was at work could not
    # set it: the reactor takes the value that the timer returns.)
    def _idle_read(self, eventtime):
        if self.stopping:
            return self._next_read(eventtime)
        return self.reactor.NEVER
    def _read_event(self, eventtime):
        if self.stopping:
            # (not during a probing move: every exchange with the board
            # keeps the samples of the load cell waiting, and the probe
            # comes first - see _handle_homing_move_begin)
            if not self.extension.hold:
                if self.extension.read_bridge() is not None:
                    self._arm_final()
                if self.stopping and not self.extension.hold:
                    self._finish_stop(1)
            return self._idle_read(eventtime)
        if not self.started:
            return self.reactor.NEVER
        res = self.extension.read_bridge()
        if not self.started:
            return self._idle_read(eventtime)
        if res is None:
            # (what the board took out of its queue for this read is
            # gone: the numbers of the frames will show)
            self.read_failures += 1
            self.failed_reads += 1
            logging.info("%s: read %d of the queue failed: %s", self.name,
                         self.read_count + self.failed_reads,
                         self.extension.status_error)
            if self.read_failures >= MAX_READ_FAILURES:
                self._abort("the extension board does not hand out its"
                            " samples (%s)" % (self.extension.status_error,))
                return self._idle_read(eventtime)
        else:
            self.read_failures = 0
            self._handle_read(*res)
            # The samples are taken: the micro-controller need not stop
            # the stream
            self._arm_final()
        return self._next_read(eventtime)
    def _handle_read(self, messages, left, read_time):
        if read_time is None:
            # (never with a micro-controller that passes such reads on)
            mcu = self.extension.bus.mcu
            read_time = mcu.estimated_print_time(self.reactor.monotonic())
        capture = self.capture
        self.read_count += 1
        for port, payload in messages:
            if port != self.port:
                continue
            sequence, pace, samples = cyphal_can.tos_decode_data(payload)
            period = cyphal_can.tos_sample_period(pace)
            if period:
                self.last_period = period
            prev = self.stream_sequence
            self.stream_sequence = sequence
            self.stream_frames += 1
            if prev is not None and sequence != ((prev + 1) & 0xff):
                logging.info("%s: frame %d follows frame %d (read %d, %d"
                             " samples so far)", self.name, sequence, prev,
                             self.read_count, self.stream_samples)
                # Frames were lost: the count of samples no longer
                # tells the time
                self.stream_gaps += 1
                self.stream_reads = []
                if capture is not None:
                    capture.lost = True
            self.stream_samples += len(samples)
            if capture is not None:
                capture.samples.extend([s & SAMPLE_MASK for s in samples])
        reads = self.stream_reads
        reads.append((read_time, self.stream_samples))
        if len(reads) > MAX_READS:
            del reads[:MAX_READS // 2]
        if capture is not None:
            capture.reads.append((read_time, len(capture.samples)))
            capture.last_time = read_time
    # The stream can not go on
    def _abort(self, reason):
        logging.info("%s: stream stopped: %s", self.name, reason)
        self.trouble = reason
        self._stop_stream()
    # Leave the request that stops the stream with the micro-controller
    # (anew: it makes it FINAL_TIMEOUT after the last time)
    def _arm_final(self):
        extension = self.extension
        head = extension.get_head()
        return head is not None and head.set_aux_final(
            extension.get_sensor_off_request(), FINAL_TIMEOUT)
    # Tell the sensor to stop, and see that it did: it acknowledges, or
    # the board reports that no coil measures - which only counts a
    # while after the sensor was first told (see STATUS_SETTLE_TIME:
    # until then it may be what the board knew from before)
    def _confirm_stopped(self, tries):
        extension = self.extension
        for i in range(tries):
            if extension.write_tool_offset_sensor(False, False):
                return True
            if (self.reactor.monotonic()
                < self.stop_time + STATUS_SETTLE_TIME):
                continue
            sensor = extension.read_tool_offset_sensor()
            if sensor is not None and True not in sensor['channels']:
                return True
        return False
    # From here until the sensor has confirmed that it stopped, the
    # micro-controller holds the request that stops it - also for a
    # sensor that klippy did not start - renewed with every read of the
    # queue: should klippy stop reading, or shut down, the request is
    # made.
    def _begin_stop(self):
        if not self.stopping:
            self.stopping = True
            self.stop_time = self.reactor.monotonic()
        self._arm_final()
    # Returns True once the stream is over for good
    def _finish_stop(self, tries):
        if not self._confirm_stopped(tries):
            return False
        self.stopping = False
        # (the sensor sends what it has gathered as it stops)
        self.reactor.pause(self.reactor.monotonic() + STOP_TIME)
        self._drain()
        head = self.extension.get_head()
        if head is not None:
            head.set_aux_final(None)
        return True
    def _stop_stream(self):
        self.started = False
        capture = self.capture
        if capture is not None:
            capture.lost = True
        if self.is_shutdown:
            return True
        self._begin_stop()
        if self._finish_stop(3):
            return True
        # The sensor may stream on.  The request that stops it stays
        # with the micro-controller, which makes it as it is no longer
        # renewed; the queue is read on, and the sensor is told again.
        logging.info("%s: the sensor does not confirm that it stopped (%s)",
                     self.name, self.extension.status_error)
        reactor = self.reactor
        reactor.update_timer(self.timer, reactor.monotonic() + 0.020)
        return False
    # Have the sensor measure - returns once samples arrive
    def start(self, timeout=3.):
        reactor = self.reactor
        if self.ready_time is not None:
            # (see START_SETTLE_TIME)
            settled = self.ready_time + START_SETTLE_TIME
            if reactor.monotonic() < settled:
                reactor.pause(settled)
        self.wait_ready()
        extension = self.extension
        head = extension.get_head()
        if head is None or not head.has_aux_final():
            raise self._error(
                "The tool offset sensor can not be read: the firmware of"
                " the micro-controller is too old to fetch its samples"
                " from the extension board")
        if (self.started or self.stopping) and not self._stop_stream():
            raise self._error(
                "The tool offset sensor does not confirm that it stopped"
                " (%s)" % (extension.status_error,))
        self.trouble = None
        if not self._drain():
            raise self._error(
                "The samples of the tool offset sensor can not be read (%s)"
                % (extension.status_error,))
        self._reset_stream()
        self._arm_final()
        if not extension.write_tool_offset_sensor(self.channel == 0,
                                                  self.channel == 1):
            # The sensor may have started all the same (an answer that
            # was lost): it is stopped as a stream is
            error = extension.status_error
            self._stop_stream()
            raise self._error("The tool offset sensor does not start (%s)"
                              % (error,))
        self.started = True
        reactor = self.reactor
        reactor.update_timer(self.timer, reactor.monotonic() + 0.020)
        end = reactor.monotonic() + timeout
        while self.started and not self.stream_frames:
            if reactor.monotonic() > end:
                self._stop_stream()
                raise self._error(
                    "The tool offset sensor does not send any samples%s"
                    % (self._describe_trouble(),))
            reactor.pause(reactor.monotonic() + 0.02)
        if not self.started:
            raise self._error(
                "The tool offset sensor does not send any samples%s"
                % (self._describe_trouble(),))
    def stop(self, timeout=1.):
        self.capture = None
        if self.started or self.stopping:
            self._stop_stream()
    def is_started(self):
        return self.started
    def start_capture(self):
        self.capture = Capture()
    # Wait for the samples up to a print time
    def wait_capture(self, print_time, timeout=2.):
        capture = self.capture
        mcu = self.extension.bus.mcu
        reactor = self.reactor
        est_print_time = mcu.estimated_print_time(reactor.monotonic())
        end = reactor.monotonic() + max(0., print_time - est_print_time) \
            + timeout
        while (capture is not None and capture is self.capture
               and self.started and not capture.lost
               and capture.last_time < print_time
               and reactor.monotonic() < end):
            reactor.pause(reactor.monotonic() + 0.02)
    # Returns (samples, time between samples, print time of the first
    # sample) - raises an error if samples were lost
    def finish_capture(self):
        capture = self.capture
        self.capture = None
        if capture is None:
            raise self._error("The tool offset sensor was stopped%s"
                              % (self._describe_trouble(),))
        if capture.lost or not self.started:
            raise self._error("Samples of the tool offset sensor were lost%s"
                              % (self._describe_trouble(),))
        period, fit = fit_period(self.stream_reads, self.last_period)
        reads = [(t, n) for t, n in capture.reads if n]
        if not reads or period <= 0.:
            return capture.samples, 0., 0.
        # The read that came soonest after its last sample tells when
        # the first one was taken
        first_time = min([t - n * period for t, n in reads]) - FRAME_TIME
        self.last_fit = fit
        logging.info(
            "%s: %d samples in %d reads, every %.6fs (the sensor says"
            " %.6fs, the reads %.6fs), %d frames and %d gaps since the"
            " start", self.name, len(capture.samples), len(capture.reads),
            period, self.last_period, fit, self.stream_frames,
            self.stream_gaps)
        return capture.samples, period, first_time
    def _describe_trouble(self):
        parts = []
        if self.trouble is not None:
            parts.append(self.trouble)
        if self.stream_gaps:
            parts.append("%d frames out of turn" % (self.stream_gaps,))
        if not self.is_shutdown:
            sensor = self.extension.read_tool_offset_sensor()
            if sensor is not None and (sensor['fault'] or sensor['errors']):
                parts.append("the sensor reports %serrors 0x%04x" % (
                    "a fault, " if sensor['fault'] else "",
                    sensor['errors']))
        if not parts:
            return ""
        return " (%s)" % ("; ".join(parts),)
    def get_status(self, eventtime):
        return {'state': self.state, 'started': self.started,
                'stopping': self.stopping,
                'frames': self.stream_frames, 'gaps': self.stream_gaps,
                'failed_reads': self.failed_reads,
                'sample_period': self.last_period}
    cmd_STOCK_TOOL_OFFSET_SENSOR_STATUS_help = (
        "Report the state of the tool offset sensor")
    def cmd_STOCK_TOOL_OFFSET_SENSOR_STATUS(self, gcmd):
        state = self.get_state()
        lines = ["Tool offset sensor: %s" % (state,)]
        if state != "ready":
            lines.append(self._state_error(state))
        else:
            sensor = self.extension.read_tool_offset_sensor()
            if sensor is None:
                lines.append("no status (%s)"
                             % (self.extension.status_error,))
            else:
                channels = [str(i) for i, on
                            in enumerate(sensor['channels']) if on]
                lines.append("measuring: %s%s, errors 0x%04x" % (
                    ("coil " + ", ".join(channels)) if channels else "no",
                    ", fault" if sensor['fault'] else "", sensor['errors']))
        if self.stopping:
            lines.append("The sensor was told to stop and has not confirmed"
                         " it: its samples are taken from the board until"
                         " it does")
        lines.append(
            "last stream: %d frames in %d reads (%d more failed), %d gaps,"
            " sample period %dus%s" % (
                         self.stream_frames, self.read_count,
                         self.failed_reads, self.stream_gaps,
                         self.last_period * 1e6,
                         "" if self.trouble is None
                         else "; stopped: %s" % (self.trouble,)))
        gcmd.respond_info("\n".join(lines))
    cmd_STOCK_TOOL_OFFSET_SENSOR_TEST_help = (
        "Have the tool offset sensor measure for a moment (nothing moves)")
    def cmd_STOCK_TOOL_OFFSET_SENSOR_TEST(self, gcmd):
        duration = gcmd.get_float('DURATION', 3., above=0., maxval=30.)
        reactor = self.reactor
        self.start()
        try:
            self.start_capture()
            capture = self.capture
            end = reactor.monotonic() + duration
            while (self.started and not capture.lost
                   and reactor.monotonic() < end):
                reactor.pause(reactor.monotonic() + 0.05)
            samples, period, first_time = self.finish_capture()
            reads = len(capture.reads)
        finally:
            self.stop()
        if not samples or period <= 0.:
            raise gcmd.error("The tool offset sensor sent %d samples and no"
                             " pace" % (len(samples),))
        mean = sum(samples) / float(len(samples))
        gcmd.respond_info(
            "Tool offset sensor, coil %d: %d samples in %d reads, one every"
            " %.1fus (the sensor says %.0fus, the reads %.1fus)\n"
            "values %d to %d, mean %.0f"
            % (self.channel, len(samples), reads, period * 1e6,
               self.last_period * 1e6, self.last_fit * 1e6, min(samples),
               max(samples), mean))

def load_config(config):
    return StockToolOffsetSensor(config)
