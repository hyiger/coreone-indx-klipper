# Soft-abort: a graceful, non-destructive cancel that interrupts in-flight
# BLOCKING waits without an emergency stop -- so the printer parks to idle and
# stays connected (no FIRMWARE_RESTART needed).
#
# The problem it solves: M190/M109 (heater waits), TEMPERATURE_WAIT (chamber
# soak) and the probe loops (BED_MESH_CALIBRATE, G28 Z) all run inside a single
# gcode command that holds the gcode mutex for its whole duration. A normal
# CANCEL_PRINT is itself queued gcode, so it can't run until the blocking wait
# finishes -- which is why mid-heat / mid-soak cancel "hangs" today.
#
# The fix has two halves:
#   1) An OUT-OF-BAND trigger. A klippy webhook endpoint ("soft_cancel/abort")
#      is dispatched from the reactor and NOT under the gcode mutex (same path
#      as emergency_stop, see webhooks.py). So it can flip a flag + drop heater
#      targets while a blocking wait still holds the mutex.
#   2) Whatever keeps g-code to itself while it waits (the heater waits,
#      TEMPERATURE_WAIT, SOAK_WAIT, a long G4, each probed point, the port's own
#      loops) asks check_abort() below, which raises a command_error the instant
#      the flag is seen. That unwinds the running macro; the virtual SD card
#      asks too, and takes no further line of its file; we then run CANCEL_PRINT
#      for the normal cleanup.
#
# A CANCEL_PRINT that a screen sends ends the heater waits as well, without
# this section: pause_resume.py notes it before it waits for the mutex, and
# check_abort() asks for that too.  A PAUSE ends those that the print can do
# again: M190 and M191 of a file.
#
# Config (empty section enables it):
#   [soft_cancel]
#   #poll: 0.25     # seconds between flag checks during a wait

import logging


# Whether what runs now is being stopped, and why: None, or the reason.  The
# one question of all that keeps g-code to itself while it waits, as the rest
# of a stop needs g-code, and of the virtual SD card before each line and each
# start.  A stop is a soft abort, or a print in a chamber that is too hot (with
# or without a [soft_cancel] section).  What a stop runs itself - CANCEL_PRINT,
# or the on_error_gcode of the print - is not stopped by it.
# A lost nozzle and a heater that is off are no stop: the loops that heat look
# at the target for those.
def get_stop_reason(printer):
    if _is_cleanup(printer):
        return None
    protection = printer.lookup_object('chamber_protection', None)
    if getattr(printer.lookup_object('soft_cancel', None), 'aborting', False):
        return "Soft abort"
    if protection is not None and protection.is_stopping_print():
        return "Chamber too hot"
    return None
# What ends a print runs: its own waits go on
def _is_cleanup(printer):
    sdcard = printer.lookup_object('virtual_sdcard', None)
    soft = printer.lookup_object('soft_cancel', None)
    protection = printer.lookup_object('chamber_protection', None)
    return ((sdcard is not None and sdcard.is_on_error_running())
            or getattr(soft, 'cleaning', False)
            or (protection is not None and protection.is_cancelling()))
# Whether a cancel that somebody sent waits for its turn (pause_resume.py).
# That is no stop: the heaters are on, and the SD card waits for the cancel
def is_canceled(printer):
    pause_resume = printer.lookup_object('pause_resume', None)
    return (pause_resume is not None and pause_resume.is_cancel_asked()
            and not _is_cleanup(printer))
# Either: what runs now is not to begin anything more
def is_aborting(printer):
    return get_stop_reason(printer) is not None or is_canceled(printer)

# The waits that a cancel ends.  (A dwell, a probe and a homing move go on to
# their end: a probe that stops halfway in a G28 turns the motors off.)
HEAT_WAITS = ("heat wait", "temperature wait", "heat soak")

# ... for a loop, whose command it ends
def check_abort(printer, what="heat wait"):
    reason = get_stop_reason(printer)
    if reason is not None:
        raise printer.command_error("%s during %s" % (reason, what))
    if what not in HEAT_WAITS or _is_cleanup(printer):
        return
    pause_resume = printer.lookup_object('pause_resume', None)
    if pause_resume is None:
        return
    if pause_resume.is_cancel_asked():
        reason = "Print canceled"
    elif pause_resume.is_pause_due():
        reason = "Print paused"
    else:
        return
    # Somebody asked for that, so it is no error of the print (gcode.py and
    # virtual_sdcard.py look at is_asked)
    error = printer.command_error("%s during %s" % (reason, what))
    error.is_asked = True
    raise error


class SoftCancel:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        # What runs now is to end (until the cleanup has its turn), and the
        # cleanup runs
        self.aborting = self.cleaning = False
        # The abort is one of a print that a host streams (noted when it
        # is asked for)
        self.host_print = False
        self.poll = config.getfloat('poll', 0.25, above=0.)
        self.pheaters = None
        self.printer.register_event_handler("klippy:connect", self._connect)
        # Out-of-band trigger: runs in the reactor, NOT under the gcode mutex.
        webhooks = self.printer.lookup_object('webhooks')
        webhooks.register_endpoint("soft_cancel/abort", self._web_abort)
        # Mutex-bound helpers (only useful when idle, or in a file).
        self.gcode.register_command(
            "SOFT_ABORT", self.cmd_SOFT_ABORT,
            desc="Soft-cancel in-flight waits, then CANCEL_PRINT (out-of-band "
                 "callers should use the soft_cancel/abort webhook)")
        self.gcode.register_command(
            "SOFT_ABORT_RESET", self.cmd_SOFT_ABORT_RESET,
            desc="Tell whether a soft abort is in progress (it ends by"
                 " itself)")
        self.gcode.register_command(
            "SOAK_WAIT", self._cmd_SOAK_WAIT,
            desc="Timed heat-soak dwell that reports temperatures")

    def _connect(self):
        self.pheaters = self.printer.lookup_object('heaters')
        # Make the heater wait (covers M190 + M109 + SET_HEATER_TEMPERATURE wait)
        # honour the flag. Instance-attribute shadowing: set_temperature() calls
        # self._wait_for_temperature(heater), so our version takes over.
        self.pheaters._wait_for_temperature = self._wait_for_temperature
        # Re-point the registered TEMPERATURE_WAIT command at our flag-aware copy.
        self.gcode.register_command("TEMPERATURE_WAIT", None)
        self.gcode.register_command(
            "TEMPERATURE_WAIT", self._cmd_TEMPERATURE_WAIT,
            desc="Wait for temperature on a sensor (soft-abortable)")
        # Route any LCD-menu SOFT_ABORT around the gcode mutex. Patches the MenuManager
        # CLASS, so it is safe (and a no-op) on a machine with no display configured.
        self._install_menu_hook()

    # --- flag-aware reimplementations of the blocking waits -----------------

    def _wait_for_temperature(self, heater):
        # Mirror of heaters.PrinterHeaters._wait_for_temperature with a flag check.
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        toolhead = self.printer.lookup_object("toolhead")
        eventtime = self.reactor.monotonic()
        i = 0
        while not self.printer.is_shutdown() and heater.check_busy(eventtime):
            check_abort(self.printer)
            if not heater.get_temp(eventtime)[1]:
                # (turned off meanwhile, as in heaters.py)
                return
            toolhead.get_last_move_time()
            if i % 4 == 0:
                self.gcode.respond_raw(self.pheaters._get_temp(eventtime))
            i += 1
            eventtime = self.reactor.pause(eventtime + self.poll)

    def _cmd_TEMPERATURE_WAIT(self, gcmd):
        # Mirror of heaters.PrinterHeaters.cmd_TEMPERATURE_WAIT with a flag check.
        sensor_name = gcmd.get('SENSOR')
        min_temp = gcmd.get_float('MINIMUM', float('-inf'))
        max_temp = gcmd.get_float('MAXIMUM', float('inf'), above=min_temp)
        # TIMEOUT (s): 0 = wait forever (native/default, backward compatible). >0 = warn + CONTINUE
        # if the sensor doesn't reach the band in time, so a passive chamber warm-up can't hang the
        # print indefinitely (cellar-cold day, or CHAMBER_MIN set above the passive ceiling). The
        # print proceeds -- better a possibly-cool chamber than a silent 15+ min idle needing a
        # manual SOFT_ABORT (slicer chat hit exactly this twice calibrating ASA, 2026-07-07). Still
        # soft-abortable (the flag check below fires every poll regardless of the deadline).
        timeout = gcmd.get_float('TIMEOUT', 0., minval=0.)
        if min_temp == float('-inf') and max_temp == float('inf'):
            raise gcmd.error(
                "Error on 'TEMPERATURE_WAIT': missing MINIMUM or MAXIMUM.")
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        if sensor_name in self.pheaters.heaters:
            sensor = self.pheaters.heaters[sensor_name]
        else:
            sensor = self.printer.lookup_object(sensor_name)
        toolhead = self.printer.lookup_object("toolhead")
        eventtime = self.reactor.monotonic()
        start = eventtime
        deadline = (eventtime + timeout) if timeout > 0. else None
        wait_check = self.pheaters.get_wait_check(
            sensor_name, sensor, min_temp)
        i = 0
        while not self.printer.is_shutdown():
            check_abort(self.printer, "temperature wait")
            temp, target = sensor.get_temp(eventtime)
            if temp >= min_temp and temp <= max_temp:
                return
            if wait_check.check(temp, target):
                return
            if deadline is not None and eventtime >= deadline:
                goal = min_temp if min_temp != float('-inf') else max_temp
                gcmd.respond_info(
                    "TEMPERATURE_WAIT: %s only reached %.1f (target %.0f) in %.0fs -- "
                    "continuing anyway" % (sensor_name, temp, goal, timeout))
                return
            toolhead.get_last_move_time()
            if i % 40 == 0:      # ~every 10s: clear progress so a long soak never reads as a hang
                goal = min_temp if min_temp != float('-inf') else max_temp
                gcmd.respond_info(
                    "TEMPERATURE_WAIT: %s %.1f -> %.0f (%.0fs elapsed%s)" % (
                        sensor_name, temp, goal, eventtime - start,
                        "" if deadline is None else ", %.0fs cap" % timeout))
            i += 1
            eventtime = self.reactor.pause(eventtime + self.poll)

    def _cmd_SOAK_WAIT(self, gcmd):
        # Abortable timed dwell (heat-soak). A bare `G4` dwell holds the gcode mutex
        # for its whole duration (it asks once a second whether it is to stop).
        # This mirrors the temp-wait poll loop so a soak aborts instantly, and
        # tells how warm things are on the way.
        minutes = gcmd.get_float('MINUTES', 0., minval=0.)
        seconds = gcmd.get_float('SECONDS', minutes * 60., minval=0.)
        if seconds <= 0.:
            return
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        toolhead = self.printer.lookup_object("toolhead")
        eventtime = self.reactor.monotonic()
        deadline = eventtime + seconds
        i = 0
        while not self.printer.is_shutdown():
            check_abort(self.printer, "heat soak")
            if eventtime >= deadline:
                return
            toolhead.get_last_move_time()
            if i % 40 == 0:                 # periodic temp report (~10s at poll 0.25)
                gcmd.respond_raw(self.pheaters._get_temp(eventtime))
            i += 1
            eventtime = self.reactor.pause(eventtime + self.poll)

    # --- trigger + cleanup ---------------------------------------------------

    # --- LCD menu: route SOFT_ABORT AROUND the gcode mutex ------------------
    #
    # 🚨 WHY THIS EXISTS. A `[menu]` item of `type: command` reaches the gcode path via
    # MenuManager.queue_gcode -> dispatch_gcode -> gcode.run_script, and run_script ACQUIRES
    # THE GCODE MUTEX. But every wait this module overrides (M190 / M109 / TEMPERATURE_WAIT /
    # SOAK_WAIT) HOLDS that mutex for its whole duration while it polls. So an
    # LCD "Soft Abort" button would sit in the queue for the entire heat soak and fire only
    # once the thing it was meant to interrupt had finished -- decorative in exactly the case
    # the feature exists for, and worse than absent because it looks like a working e-stop.
    # (Found while reviewing the Phase-1 LCD menu, 2026-10-09, before it shipped.)
    #
    # The webhook (_web_abort) already bypasses the mutex; _do_abort is deliberately
    # mutex-free -- it sets the flag, drops heater targets directly, and defers the
    # CANCEL_PRINT cleanup to a reactor callback that takes the mutex cooperatively. So the
    # fix is to give the menu the same door: intercept the queued script and call _do_abort
    # directly. The menu config stays a plain `type: command / gcode: SOFT_ABORT`.
    #
    # Patching queue_gcode (not the menu item) keeps this in the module that OWNS the
    # out-of-band knowledge, and means any future menu/button wired to SOFT_ABORT inherits it.
    def _install_menu_hook(self):
        try:
            from .display import menu as menu_mod
        except Exception:
            logging.info("soft_cancel: no display menu module; LCD hook not installed")
            return
        mgr = getattr(menu_mod, 'MenuManager', None)
        if mgr is None or getattr(mgr, '_soft_cancel_hooked', False):
            return
        orig_queue = mgr.queue_gcode
        sc = self

        def queue_gcode(mself, script):
            gcmd = sc.gcode.get_single_command(script or '')
            # SOFT_ABORT only -- SOFT_ABORT_RESET must take the normal path (it is not
            # urgent, and only tells whether an abort is under way).
            if gcmd is not None and gcmd.get_command() == 'SOFT_ABORT':
                sc._do_abort("lcd menu")
                try:
                    sc.gcode.respond_info("Soft abort requested (LCD)")
                except Exception:
                    pass          # feedback is best-effort; the abort itself already ran
                return
            return orig_queue(mself, script)

        mgr.queue_gcode = queue_gcode
        mgr._soft_cancel_hooked = True
        logging.info("soft_cancel: LCD menu SOFT_ABORT routed out-of-band"
                     " (bypasses the gcode mutex)")

    def _web_abort(self, web_request):
        self._do_abort("webhook")
        web_request.send({"status": "aborting"})

    def cmd_SOFT_ABORT(self, gcmd):
        self._do_abort("gcode")
        gcmd.respond_info("Soft abort requested")

    def cmd_SOFT_ABORT_RESET(self, gcmd):
        # (an abort always clears its flag itself.  Not here before that: the
        # print that it stops would go on, with its heaters off)
        if self.aborting:
            gcmd.respond_info("A soft abort is in progress. It ends by itself"
                              " once the print is canceled")
            return
        gcmd.respond_info("No soft abort is in progress")

    # A print that a host streams line by line (as OctoPrint does), and
    # that runs or is paused: print_stats says "standby" for it, the tool
    # changer knows of it.  (Without one there is none.)  Or a pause of
    # klippy with no print, which CANCEL_PRINT ends as well.
    def _host_printing(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        return (changer is not None and changer.print_or_pause()
                and changer.current_job(fresh=False)[1] != "file")

    def _heaters_off(self):
        try:
            for heater in self.pheaters.heaters.values():
                heater.set_temp(0.)
        except Exception:
            logging.exception("soft_cancel: error dropping heater targets")

    def _do_abort(self, source):
        if self.aborting or self.cleaning:
            return
        # Before anything unwinds: a wait that ends, or the motion that
        # stops, changes what tells of the host's print
        self.host_print = self._host_printing()
        self.aborting = True
        logging.info("soft_cancel: abort requested via %s%s", source,
                     " (a print of a host)" if self.host_print else "")
        # Immediately stop heating. This also lets a *stock* heater wait exit via
        # check_busy(), as defence in depth if the patch ever isn't in place.
        self._heaters_off()
        # The normal cleanup, in a greenlet of its own: this may be a command
        # that the virtual SD card runs, which must not wait for its worker.
        self.reactor.register_callback(self._finish_abort)

    # The cleanup is for what ran when the abort was asked for. A print of a
    # file that ends meanwhile (its on_error_gcode may cancel it) is followed
    # by no other: virtual_sdcard starts none while get_stop_reason() has a
    # reason. And a print of a host has no worker to wait for: the cleanup is
    # in line for g-code at once, before any line that the host sends after
    # that.
    def _finish_abort(self, eventtime):
        # If the aborted print's sdcard work-handler hasn't finished unwinding
        # yet, its cmd_from_sd flag is still set and CANCEL_PRINT's
        # SDCARD_RESET_FILE trips "cannot be run from the sdcard" -- the rest of
        # the cleanup (CANCEL_PRINT_BASE) is then skipped, leaving print_stats
        # stuck at 'error'. Do NOT force cmd_from_sd=False to dodge this: that
        # deadlocks do_pause()'s wait loop (it spins while work_timer is set and
        # cmd_from_sd is False, holding the gcode mutex -> full hang). Instead
        # wait for the work-handler to stop on its own, however long the line
        # takes that it runs: it takes no other one (it asks get_stop_reason()),
        # and clears work_timer and cmd_from_sd. Then run the cleanup.
        vsd = self.printer.lookup_object('virtual_sdcard', None)
        while vsd is not None and vsd.is_active():
            self.reactor.pause(self.reactor.monotonic() + 0.05)
        try:
            with self.gcode.get_mutex():
                # From here on what runs is the cleanup, and that may wait
                self.aborting, self.cleaning = False, True
                self._cleanup(vsd)
        except Exception:
            logging.exception("soft_cancel: cleanup error")
        finally:
            self.aborting = self.cleaning = False

    # (with the mutex of g-code)
    def _cleanup(self, vsd):
        # (what ran until now may have set a heater)
        self._heaters_off()
        ps = self.printer.lookup_object('print_stats', None)
        state = None
        if ps is not None:
            state = ps.get_status(self.reactor.monotonic()).get('state')
        # 'error' is included on purpose: when the abort interrupts a PRINT,
        # the sdcard work-handler catches our raised command_error and sets
        # print_stats to 'error' (note_error) as it unwinds -- so by the time
        # we get here (after the wait above), the state is 'error', not
        # 'printing'. Without it we'd skip CANCEL_PRINT and leave the print
        # half-cancelled (error state + file still loaded). (It is 'paused'
        # when the command that ran took no notice.) cmd_from_sd is
        # clear by now, so CANCEL_PRINT's SDCARD_RESET_FILE runs cleanly.
        # A print of a host goes through CANCEL_PRINT as well: that of
        # [pause_resume] tells the host to stop ("action:cancel") and
        # ends a pause of it.  Without that command the host is told
        # directly.
        host_print, self.host_print = self.host_print, False
        printing = host_print or state in ('printing', 'paused', 'error')
        handlers = getattr(self.gcode, 'ready_gcode_handlers', {})
        try:
            if printing and 'CANCEL_PRINT' in handlers:
                self.gcode.run_script_in_mutex("CANCEL_PRINT")
            else:
                if host_print:
                    self.gcode.respond_info("action:cancel")
                    self.printer.send_event("pause_resume:cancel_host_print")
                self.gcode.run_script_in_mutex("TURN_OFF_HEATERS")
        except Exception:
            # Without [pause_resume], which sees to that itself: a macro may
            # have turned one on before it failed.  (A print that it has begun
            # keeps its heaters)
            if vsd is None or not vsd.is_active():
                self._heaters_off()
            raise
        finally:
            # A file that is still loaded (there is no CANCEL_PRINT, or it
            # failed): nothing is to go on with it
            if vsd is not None:
                vsd.cancel_stopped_job()


def load_config(config):
    return SoftCancel(config)
