# Virtual sdcard support (print files directly from a host g-code file)
#
# Copyright (C) 2018-2024  Kevin O'Connor <kevin@koconnor.net>
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys, logging, io, time
from . import soft_cancel

VALID_GCODE_EXTS = ['gcode', 'g', 'gco']

# States in which loading a new file is safe. ALLOWLIST, not a denylist: an
# unknown or future state must refuse rather than be permitted. Notably a
# PAUSED job is not here -- see _check_can_load().
PRINT_START_STATES = ('standby', 'complete', 'cancelled')

DEFAULT_ERROR_GCODE = """
{% if 'heaters' in printer %}
   TURN_OFF_HEATERS
{% endif %}
"""

# A line that sets the temperature of the bed or of the chamber and waits
WAIT_LINES = ('M190', 'M191')

class VirtualSD:
    # The line of the file that runs, and whether the print has failed and
    # only has its on_error_gcode left
    line = ""
    failing = False
    # The file that the SDCARD_PRINT_FILE that runs names, what it was sent
    # with (see _get_seen), and its DUE
    seen_file = ("", (None, None, None), 0)
    # When files were written that were newer than the clock, see
    # _is_other_file
    times_ahead = ()
    def __init__(self, config):
        self.printer = config.get_printer()
        # sdcard state
        sd = config.get('path')
        self.sdcard_dirname = os.path.normpath(os.path.expanduser(sd))
        self.current_file = None
        self.file_position = self.file_size = 0
        # Print Stat Tracking
        self.print_stats = self.printer.load_object(config, 'print_stats')
        # Work timer
        self.reactor = self.printer.get_reactor()
        self.must_pause_work = self.cmd_from_sd = False
        self.paused_by_file = False
        # (what a print that was paused goes on with, note_pause_place)
        self.pause_place = None
        self.next_file_position = 0
        self.work_timer = None
        # Error handling
        gcode_macro = self.printer.load_object(config, 'gcode_macro')
        aio = self.printer.load_object(config, 'aio_executor')
        self.executor = aio.allocate_executor("virtual_sdcard")
        self.on_error_gcode = gcode_macro.load_template(
            config, 'on_error_gcode', DEFAULT_ERROR_GCODE)
        self.on_error_running = False
        # Register commands
        self.gcode = self.printer.lookup_object('gcode')
        for cmd in ['M20', 'M21', 'M23', 'M24', 'M25', 'M26', 'M27']:
            self.gcode.register_command(cmd, getattr(self, 'cmd_' + cmd))
        for cmd in ['M28', 'M29', 'M30']:
            self.gcode.register_command(cmd, self.cmd_error)
        self.gcode.register_command(
            "SDCARD_RESET_FILE", self.cmd_SDCARD_RESET_FILE,
            desc=self.cmd_SDCARD_RESET_FILE_help)
        self.gcode.register_command(
            "SDCARD_PRINT_FILE", self.cmd_SDCARD_PRINT_FILE,
            desc=self.cmd_SDCARD_PRINT_FILE_help)
        self.gcode.register_command(
            "_SDCARD_CHECK_RESUME", self.cmd__SDCARD_CHECK_RESUME)
        self.gcode.register_command(
            "_SDCARD_CHECK_START", self.cmd__SDCARD_CHECK_START)
        self.printer.register_event_handler("klippy:analyze_shutdown",
                                            self._handle_analyze_shutdown)
        self.printer.register_event_handler("gcode:debuginput_exit",
                                            self._handle_debuginput_exit)
        self.printer.register_event_handler("klippy:ready",
                                            self._handle_ready)
    def _handle_analyze_shutdown(self, msg, details):
        # (a print that closes its file may be active without one)
        if self.work_timer is None or self.current_file is None:
            return
        file_position = self.file_position
        filename = self.current_file.name
        self.must_pause_work = True
        readpos = max(file_position - 1024, 0)
        readcount = file_position - readpos
        # (from a file object of its own: the one of the print may be in the
        # middle of a read, and refuses another one until that is done)
        def read_debug_data():
            with io.open(filename, 'rb') as f:
                f.seek(readpos)
                return f.read(readcount + 128)
        def log_debug_data(eventtime):
            try:
                data = self.executor.submit(read_debug_data)
            except:
                logging.exception("virtual_sdcard shutdown read")
                return
            logging.info("Virtual sdcard (%d): %s\nUpcoming (%d): %s",
                         readpos, repr(data[:readcount]),
                         file_position, repr(data[readcount:]))
        self.reactor.register_callback(log_debug_data)
    # Somebody may have a macro in place of SDCARD_PRINT_FILE, which waits for
    # something, or selects the file with M23, and passes on its name alone.
    # So a step in front of it notes the rest, as in pause_resume.py
    def _handle_ready(self):
        self.prev_print_file = self.gcode.register_command(
            "SDCARD_PRINT_FILE", None)
        if self.prev_print_file is not None:
            self.gcode.register_command("SDCARD_PRINT_FILE",
                                        self.cmd_seen_SDCARD_PRINT_FILE)
    def cmd_seen_SDCARD_PRINT_FILE(self, gcmd):
        outer = self.seen_file
        self.seen_file = (self._strip_name(gcmd.get("FILENAME", "")),
                          self._get_seen(gcmd),
                          gcmd.get_int("DUE", 0, minval=0, maxval=1))
        try:
            self.prev_print_file(gcmd)
        finally:
            self.seen_file = outer
    def _handle_debuginput_exit(self):
        # When in batch debugging mode, wait until sdcard idle before exiting
        return self.work_timer is None
    def stats(self, eventtime):
        if self.work_timer is None:
            return False, ""
        return True, "sd_pos=%d" % (self.file_position,)
    # An entry that can not be looked at (a link to a file that was deleted,
    # a file that goes away while the list is made) is not in the list
    def _get_file_size(self, path):
        try:
            return os.path.getsize(path)
        except OSError:
            return None
    def get_file_list(self, check_subdirs=False):
        if check_subdirs:
            flist = []
            for root, dirs, files in os.walk(
                    self.sdcard_dirname, followlinks=True):
                for name in files:
                    ext = name[name.rfind('.')+1:].lower()
                    if ext not in VALID_GCODE_EXTS:
                        continue
                    full_path = os.path.join(root, name)
                    r_path = full_path[len(self.sdcard_dirname) + 1:]
                    size = self._get_file_size(full_path)
                    if size is not None:
                        flist.append((r_path, size))
            return sorted(flist, key=lambda f: f[0].lower())
        else:
            dname = self.sdcard_dirname
            try:
                filenames = os.listdir(self.sdcard_dirname)
                flist = [(fname,
                          self._get_file_size(os.path.join(dname, fname)))
                         for fname in sorted(filenames, key=str.lower)
                         if not fname.startswith('.')
                         and os.path.isfile((os.path.join(dname, fname)))]
                return [f for f in flist if f[1] is not None]
            except:
                logging.exception("virtual_sdcard get_file_list")
                raise self.gcode.error("Unable to get file list")
    def get_status(self, eventtime):
        return {
            'file_path': self.file_path(),
            'progress': self.progress(),
            'is_active': self.is_active(),
            'file_position': self.file_position,
            'file_size': self.file_size,
        }
    def file_path(self):
        if self.current_file:
            return self.current_file.name
        return None
    def progress(self):
        if self.file_size:
            return float(self.file_position) / self.file_size
        else:
            return 0.
    def is_active(self):
        return self.work_timer is not None
    def is_job_paused(self):
        # A print that is loaded and stopped, without an error and before
        # its end: one that M25 (or PAUSE) paused
        return (self.work_timer is None and self.current_file is not None
                and self.print_stats.state == 'paused')
    # What a print that M25 pauses goes on with, from where the head is
    # when M24 comes: the tool, and whether the nozzle is in the waste bin
    def note_pause_place(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        self.pause_place = None
        if changer is not None:
            self.pause_place = (changer.get_print_tool(), changer.is_in_bin())
    # (a spool join gave the paused print another tool)
    def note_pause_tool(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None and self.pause_place is not None:
            self.pause_place = (changer.get_print_tool(), self.pause_place[1])
    # Why M24 can't go on with it now, and what to do, or None (#438)
    def get_pause_problem(self):
        if self.pause_place is None:
            return None
        changer = self.printer.lookup_object('indx_toolchanger')
        tool, in_bin = self.pause_place
        return (changer.get_resume_problem(*tool)
                or changer.get_bin_problem(in_bin))
    # Whether no print is left to pause: it is at its end, a line of it has
    # canceled it, or one failed (what that runs, on_error_gcode, may still
    # wait for its turn)
    def is_job_over(self):
        if self.work_timer is not None:
            return self.failing or self.current_file is None
        return self.current_file is None or self.print_stats.state != 'paused'
    # This waits for the print to stop, and it may come to its end instead:
    # look again after it (is_job_over), as at everything that reads, opens
    # or closes the file, which a thread does (#480)
    def do_pause(self):
        if self.work_timer is not None:
            # (a line of the file asks for it, and nobody else)
            self.paused_by_file = self.cmd_from_sd
            self.must_pause_work = True
            while self.work_timer is not None and not self.cmd_from_sd:
                self.reactor.pause(self.reactor.monotonic() + .001)
    def do_resume(self):
        if self.work_timer is not None:
            raise self.gcode.error("SD busy")
        self._check_stop_done()
        self.must_pause_work = False
        # The print runs from here on, for all that asks: its first line is
        # only read once the g-code that runs now is done, and what is
        # still in that must not get the head in between (#372)
        if self.current_file is not None:
            if self.print_stats.state != 'paused':
                self.printer.send_event("virtual_sdcard:start_file")
            self.print_stats.note_start()
        self.work_timer = self.reactor.register_timer(
            self.work_handler, self.reactor.NOW)
    # Returns whether there was a print to cancel: one that came to its end
    # before it could stop is complete, and stays that
    def do_cancel(self):
        self.do_pause()
        f, self.current_file = self.current_file, None
        if f is None:
            return False
        self.file_position = self.file_size = 0
        self.print_stats.note_cancel()
        self.printer.send_event("virtual_sdcard:cancel_file")
        # (last, as others run meanwhile)
        self._close_file(f)
        return True
    def cancel_stopped_job(self):
        # CANCEL_PRINT for a job that neither runs nor was paused by PAUSE:
        # one that stopped with an error, or that M25 paused.  Until it is
        # gone _check_can_load() refuses every other file.
        if self.work_timer is not None:
            return
        state = self.print_stats.state
        if state == 'error':
            # print_stats has closed this job (there is nothing left to
            # note as cancelled): unload it, as SDCARD_RESET_FILE does
            self._reset_file()
        elif self.current_file is not None and state == 'paused':
            self.do_cancel()
    # G-Code commands
    def cmd_error(self, gcmd):
        raise gcmd.error("SD write not supported")
    def _reset_file(self):
        self.do_pause()
        f, self.current_file = self.current_file, None
        self.file_position = self.file_size = 0
        self.print_stats.reset()
        self.printer.send_event("virtual_sdcard:reset_file")
        if f is not None:
            self._close_file(f)
    cmd_SDCARD_RESET_FILE_help = "Clears a loaded SD File. Stops the print "\
        "if necessary"
    def cmd_SDCARD_RESET_FILE(self, gcmd):
        if self.cmd_from_sd:
            raise gcmd.error(
                "SDCARD_RESET_FILE cannot be run from the sdcard")
        self._reset_file()
    cmd_SDCARD_PRINT_FILE_help = "Loads a SD file and starts the print.  May "\
        "include files in subdirectories."
    # A print that is being stopped (a soft abort, a critical chamber) has
    # its file, its state and the heaters until the end of that: what ends
    # it is for the print that there is then, and that is to be no other
    # one (#399)
    def _check_stop_done(self):
        reason = soft_cancel.get_stop_reason(self.printer)
        if reason is not None:
            raise self.gcode.error(
                "The last print is still being stopped (%s). You can't select"
                " or print a file until that is done. Try again in a moment."
                % (reason,))
    def _check_can_load(self, gcmd):
        # Refuse to load a file over a job that is not finished.
        #
        # The historical guard was `work_timer is not None`, which is true only
        # while a print is ACTIVELY RUNNING. Pausing clears work_timer (see
        # work_handler's exit block), so a paused job passed this check and the
        # following _reset_file() discarded it silently -- a print destroyed by
        # a console SDCARD_PRINT_FILE/M23 or a macro, with no error and no
        # record of what was lost. Moonraker's API path gained its own guard in
        # f3fe0a6; this covers the console/macro path, which no server-side
        # guard can reach.
        #
        # Both commands of the message end such a job: CANCEL_PRINT also one
        # that stopped with an error (see cancel_stopped_job()).  With an INDX
        # only CANCEL_PRINT ends a paused one (indx_gate.py).
        if self.work_timer is not None:
            raise gcmd.error("SD busy")
        self._check_stop_done()
        state = self.print_stats.state
        if state not in PRINT_START_STATES:
            way = "SDCARD_RESET_FILE (or CANCEL_PRINT)"
            if state == 'paused':
                way = "CANCEL_PRINT"
            raise gcmd.error(
                "Cannot load a file while the previous print is in state '%s'."
                " Use %s first." % (state, way))
    def _check_host_job(self, gcmd, handoff=False):
        # A print that a host streams to the pseudo-terminal (OctoPrint)
        # leaves the SD worker and print_stats idle: the INDX tool changer
        # knows of it.  Another job on top of it, or in its pause, would
        # move the head (#273).
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is None:
            return
        state = changer.host_job(handoff)
        if state == "paused":
            raise gcmd.error(
                "Cannot start an SD print while a print streamed by a host is"
                " paused. Resume or cancel it in the host first.")
        if state is not None:
            raise gcmd.error(
                "Cannot start an SD print while a print streamed by a host is"
                " running. Wait for it to end, or cancel it in the host"
                " first.")
    def _check_can_start(self, gcmd, handoff=False):
        # Whether a print may start now: asked by every command that
        # starts one, before anything is reset or moved.  (M24 of a print
        # that M25 paused starts none: it goes on.)
        self._check_host_job(gcmd, handoff)
        # The place that RESUME goes back to is that of another print, or
        # of none, and somebody may handle the filament (#296)
        pause_resume = self.printer.lookup_object('pause_resume', None)
        if pause_resume is not None and pause_resume.is_pause_held():
            raise gcmd.error(
                "Cannot start an SD print while Klipper is paused. Run"
                " CANCEL_PRINT or CLEAR_PAUSE to end the pause.")
        # Somebody may have a hand at the tools (#297), or puts a nozzle back
        # that the head has lost
        changer = self.printer.lookup_object('indx_toolchanger', None)
        waits = changer.get_start_problem() if changer is not None else None
        if waits is not None:
            raise gcmd.error("Cannot start an SD print: %s." % (waits,))
    def _check_change_done(self, gcmd):
        # A filament change of this print (M600) that is not done, without
        # its pause: the nozzle may be in the waste bin and somebody's hand
        # at it, and the place to go back to is lost (#373).  (A macro's
        # CLEAR_PAUSE keeps that pause, pause_resume.py.)
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is None:
            return
        if changer.get_change_due() is not None:
            raise gcmd.error(
                "A tool change of this print isn't finished, and its pause was"
                " cleared, so the print can't continue. Run CANCEL_PRINT to"
                " end it.")
        if changer.get_change_waits() is not None:
            raise gcmd.error(
                "The filament change of this print is not done, and its pause"
                " was cleared, so the print can't continue. Run CANCEL_PRINT"
                " to end it.")
    def cmd_SDCARD_PRINT_FILE(self, gcmd):
        filename = self._strip_name(gcmd.get("FILENAME"))
        if not filename.strip():
            raise gcmd.error("SDCARD_PRINT_FILE: FILENAME is empty")
        self._check_can_load(gcmd)
        self._check_can_start(gcmd)
        self._reset_file()
        self._load_file(gcmd, filename, check_subdirs=True)
        try:
            # (a sensor that waits for no g-code may have paused meanwhile,
            # or somebody asked for a soft abort)
            self._check_can_start(gcmd)
            self.do_resume()
        except self.gcode.error:
            # (or a later M24 would print it)
            self._reset_file()
            raise
    def cmd_M20(self, gcmd):
        # List SD card
        files = self.get_file_list()
        gcmd.respond_raw("Begin file list")
        for fname, fsize in files:
            # (a name may be made of bytes that are no text)
            fname = os.fsencode(fname).decode(errors='backslashreplace')
            gcmd.respond_raw("%s %d" % (fname, fsize))
        gcmd.respond_raw("End file list")
    def cmd_M21(self, gcmd):
        # Initialize SD card
        gcmd.respond_raw("SD card ok")
    def cmd_M23(self, gcmd):
        # Select SD file
        self._check_can_load(gcmd)
        self._reset_file()
        filename = self._strip_name(gcmd.get_raw_command_parameters().strip())
        self._load_file(gcmd, filename)
    def _strip_name(self, filename):
        return filename[1:] if filename.startswith('/') else filename
    # The listed files that a name can mean: the one that has it, or else
    # all whose names differ only in upper and lower case
    def _find_files(self, filename, check_subdirs=False):
        names = [name for name, size in self.get_file_list(check_subdirs)]
        if filename in names:
            return [filename]
        return [name for name in names if name.lower() == filename.lower()]
    # Open the file that has this very name.  One whose name differs in upper
    # and lower case is another one, which may be all that is left when a
    # print starts later (#483)
    def _open_exact_file(self, gcmd, filename, check_subdirs=True):
        name = self._strip_name(filename)
        names = self._find_files(name, check_subdirs)
        hint = "Check that it is in the G-code folder."
        if names == [name]:
            try:
                return self._open_file(gcmd, name)
            except self.gcode.error:
                pass
        elif names:
            hint = ("The G-code folder has %s, but upper and lower case must"
                    " match." % (", ".join(names),))
        raise gcmd.error("The printer can't open the file %s. %s"
                         % (filename, hint))
    # Open a file by its name in the list
    def _open_file(self, gcmd, filename):
        fname = os.path.join(self.sdcard_dirname, filename)
        try:
            f = self.executor.submit(io.open, fname, 'rb', buffering=0)
            f = self.executor.wrap_obj(f)
            f = io.BufferedReader(f)
            f.seek(0, os.SEEK_END)
            fsize = f.tell()
            f.seek(0)
            f = io.TextIOWrapper(f, newline='')
        except:
            logging.exception("virtual_sdcard file open")
            raise gcmd.error("Unable to open file")
        return f, fsize
    # An error of that is only noted: what was read of the file is right all the
    # same, and a print that has run to its end is complete (#513)
    def _close_file(self, f):
        try:
            f.close()
        except Exception:
            logging.exception("virtual_sdcard file close")
    # The file that somebody has looked at, and wants printed as it was then:
    # its SIZE and the time that it was MODIFIED, as the list of files has
    # them, and when it was SEEN, by the clock of this computer.  None for
    # each that was not sent
    def _get_seen(self, gcmd):
        return (gcmd.get_int('SIZE', None, minval=0),
                gcmd.get_float('MODIFIED', None),
                gcmd.get_float('SEEN', None))
    # Whether a file is another one than that.  It has to be open: under its
    # name there may be yet another one a moment later.  One of the same size
    # and time that was written since has a newer st_ctime, which nothing but
    # the clock sets.  (One that is still to come tells nothing, also when it
    # has come: the clock was set back since, or is not set yet)
    def _is_other_file(self, f, seen):
        size, modified, at = seen
        if size is None and modified is None and at is None:
            return False
        try:
            st = self.executor.submit(os.fstat, f.fileno())
        except OSError:
            logging.exception("virtual_sdcard fstat")
            return True
        written = st.st_ctime
        if written > time.time() and written not in self.times_ahead:
            self.times_ahead += (written,)
        return ((size is not None and st.st_size != size)
                or (modified is not None
                    and abs(st.st_mtime - modified) > .001)
                or (at is not None and at < written
                    and written not in self.times_ahead))
    def _tell_due_changed(self, filename):
        return ("The delayed print of %s wasn't started: the file has changed"
                " since it was scheduled. Check it, then start or schedule it"
                " again." % (filename,))
    # What is wrong with a file that is about to be printed, or None.  (In
    # whatever capitals somebody names it, see _load_file)
    def _tell_changed(self, f, filename):
        name, seen, is_due = self.seen_file
        if (name.lower() != filename.lower()
            or not self._is_other_file(f, seen)):
            return None
        if is_due:
            return self._tell_due_changed(filename)
        return ("The file %s has changed since it was checked, so it wasn't"
                " printed. Check it again." % (filename,))
    def _load_file(self, gcmd, filename, check_subdirs=False):
        name, seen, is_due = self.seen_file
        if is_due and filename.lower() == name.lower():
            # A print that was set for later: its name means the file that has
            # it, and none whose name is similar, as long as its start runs.
            # (A macro in place of SDCARD_PRINT_FILE may have waited, or loaded
            # another file, since that was looked for)
            filename = name
            f, fsize = self._open_exact_file(gcmd, filename, check_subdirs)
        else:
            # Old hosts send names in capitals: that is the one file that
            # differs only in that.  Of several nobody knows which one (#483)
            names = self._find_files(filename, check_subdirs)
            if not names:
                logging.info("virtual_sdcard: there is no file '%s'", filename)
                raise gcmd.error("Unable to open file")
            if len(names) > 1:
                raise gcmd.error(
                    "There is no file %s, but several whose names differ only"
                    " in upper and lower case: %s. Use the exact name of one."
                    % (filename, ", ".join(names)))
            # (what is told from here on is the file that is really there)
            filename = names[0]
            f, fsize = self._open_file(gcmd, filename)
        changed = self._tell_changed(f, filename)
        if changed is not None:
            self._close_file(f)
            raise gcmd.error(changed)
        gcmd.respond_raw("File opened:%s Size:%d" % (filename, fsize))
        gcmd.respond_raw("File selected")
        self.current_file = f
        self.file_position = 0
        self.file_size = fsize
        self.print_stats.set_current_file(filename)
    def _check_M24(self, gcmd):
        # What M24 is refused for, before anything of it is done
        self._check_stop_done()
        pause_resume = self.printer.lookup_object('pause_resume', None)
        if (pause_resume is not None and pause_resume.is_sd_paused()
            and not pause_resume.is_sd_print_gone()):
            # (the head is somewhere else, and may be in somebody's hands;
            # also after a PAUSE, as of M600, in a print that M25 paused.
            # A pause whose print is gone is one that no print starts in.)
            raise gcmd.error(
                "The print was paused with PAUSE. Run RESUME to continue it"
                " from where it stopped.")
        if self.current_file is not None and self.work_timer is None:
            if self.print_stats.state == 'paused':
                self._check_host_job(gcmd, handoff=True)
                self._check_change_done(gcmd)
                problem = self.get_pause_problem()
                if problem is not None:
                    raise gcmd.error(problem)
            else:
                # (a macro in place of SDCARD_PRINT_FILE may have waited since
                # the file was selected, and that can be written over in its
                # place.  First, as others run while this looks at it)
                changed = self._tell_changed(self.current_file,
                                             self.print_stats.filename)
                if changed is not None:
                    self._reset_file()
                    raise gcmd.error(changed)
                self._check_can_start(gcmd, handoff=True)
    def cmd_M24(self, gcmd):
        # Start/resume SD print
        self._check_M24(gcmd)
        self.do_resume()
    # For a macro in place of M24 that does something before the M24 here,
    # as heat the nozzle again (idle_timeout.cfg): an error if that M24
    # would be refused now (#397)
    def cmd__SDCARD_CHECK_RESUME(self, gcmd):
        self._check_M24(gcmd)
    # For a macro that prints a file later (print_delay.cfg): an error if
    # SDCARD_PRINT_FILE would be refused now, but for a failed print that is
    # still loaded, which that macro closes itself.  Only the very name of
    # the file will do, also in its start (SDCARD_PRINT_FILE DUE=1).
    # With DUE=1 the time of that print has come: the tools that were kept
    # for it go then, and the error says that it was not started.
    # SIZE, MODIFIED and SEEN are those of _get_seen: nor will a newer version
    # of the file do.  (For now alone: the start is sent with them again)
    def cmd__SDCARD_CHECK_START(self, gcmd):
        filename = gcmd.get("FILENAME")
        is_due = gcmd.get_int("DUE", 0, minval=0, maxval=1)
        seen = self._get_seen(gcmd)
        try:
            self._check_stop_done()
            self._check_can_start(gcmd)
            f = self._open_exact_file(gcmd, filename)[0]
        except self.gcode.error as e:
            if not is_due:
                raise
            self.gcode.run_script_from_command("_PRINT_AFTER_UNMAP")
            raise gcmd.error("The delayed print of %s wasn't started. %s"
                             % (filename, e))
        is_other = self._is_other_file(f, seen)
        self._close_file(f)
        if is_other and is_due:
            self.gcode.run_script_from_command("_PRINT_AFTER_UNMAP")
            raise gcmd.error(self._tell_due_changed(filename))
        if is_other:
            raise gcmd.error(
                "PRINT_AFTER: the file %s has changed since it was checked, so"
                " nothing was changed. Check it again." % (filename,))
    def cmd_M25(self, gcmd):
        # Pause SD print
        self.do_pause()
    def cmd_M26(self, gcmd):
        # Set SD position
        if self.work_timer is not None:
            raise gcmd.error("SD busy")
        pos = gcmd.get_int('S', minval=0)
        self.file_position = pos
    def cmd_M27(self, gcmd):
        # Report SD print status
        if self.current_file is None:
            gcmd.respond_raw("Not SD printing.")
            return
        gcmd.respond_raw("SD printing byte %d/%d"
                         % (self.file_position, self.file_size))
    def get_file_position(self):
        return self.next_file_position
    def set_file_position(self, pos):
        self.next_file_position = pos
    def is_cmd_from_sd(self):
        return self.cmd_from_sd
    # The end of the file before the size that it had when it was selected:
    # it was cut short since, and is no print that is done.  (The place in
    # the bytes of the file: how its text is encoded, a line that is not run
    # yet and a skip do not matter, nor does a file that grew.)
    def _check_whole_file(self):
        end = self.current_file.buffer.tell()
        if end < self.file_size:
            raise EOFError("the file ended at byte %d, but it had %d bytes"
                           " when it was selected" % (end, self.file_size))
    # What a print that stops with an error runs.  (cmd_from_sd: a
    # CANCEL_PRINT in it does not wait for this print to pause)
    def _run_on_error(self):
        self.cmd_from_sd = self.failing = True
        try:
            script = self.on_error_gcode.render()
            with self.gcode.get_mutex():
                self.on_error_running = True
                self.gcode.run_script_in_mutex(script)
        except:
            logging.exception("virtual_sdcard on_error")
            # (it did not get to the end, where the heaters go off)
            heaters = self.printer.lookup_object('heaters', None)
            if heaters is not None and not self.printer.is_shutdown():
                heaters.turn_off_all_heaters()
        self.on_error_running = False
    # (what stops the print does not stop that, see soft_cancel.py)
    # Whether a line of the file runs that sets the temperature of the bed
    # or of the chamber and waits for it, and does nothing else: it can run
    # again.  (Not a macro that somebody has in its place)
    def is_wait_line(self):
        return (self.cmd_from_sd and not self.gcode.script_depth
                and self.gcode.get_command_name(self.line) in WAIT_LINES)
    def is_on_error_running(self):
        return self.on_error_running
    # Background work timer
    def work_handler(self, eventtime):
        logging.info("Starting SD card print (position %d)", self.file_position)
        self.reactor.unregister_timer(self.work_timer)
        if self.current_file is None:
            # (M24 without a file: no print, and so none that fails)
            logging.info("No SD file is loaded")
            self.work_timer = None
            return self.reactor.NEVER
        read_error = None
        try:
            self.current_file.seek(self.file_position)
        except Exception as e:
            logging.exception("virtual_sdcard seek")
            read_error = e
        gcode_mutex = self.gcode.get_mutex()
        partial_input = ""
        lines = []
        newline = 1
        error_message = None
        while not self.must_pause_work:
            if soft_cancel.get_stop_reason(self.printer) is not None:
                # The print is being stopped, whatever its last command made
                # of that: it is cancelled once this has ended (#398)
                logging.info("The SD card print is being stopped")
                break
            if read_error is not None:
                # The rest of the file is not to be had: an error of the
                # print as one of its commands would be.  (Not while other
                # g-code runs: that may wait for this print to pause, and
                # the file is read again when it goes on.)
                if gcode_mutex.test():
                    self.reactor.pause(self.reactor.monotonic() + 0.050)
                    continue
                error_message = ("Unable to read the print file after byte %d:"
                                 " %s" % (self.file_position, read_error))
                self.gcode.respond_raw("!! %s" % (error_message,))
                self._run_on_error()
                break
            if not lines:
                # Read more data
                try:
                    data = self.current_file.read(8192)
                    if not data:
                        self._check_whole_file()
                except Exception as e:
                    logging.exception("virtual_sdcard read")
                    read_error = e
                    continue
                if not data and partial_input:
                    # The last line of a file that does not end with a
                    # newline
                    lines = [partial_input]
                    partial_input = ""
                    newline = 0
                    continue
                if not data:
                    # End of file
                    self._close_file(self.current_file)
                    self.current_file = None
                    logging.info("Finished SD card print")
                    self.gcode.respond_raw("Done printing file")
                    break
                lines = data.split('\n')
                lines[0] = partial_input + lines[0]
                partial_input = lines.pop()
                lines.reverse()
                self.reactor.pause(self.reactor.NOW)
                continue
            # Pause if any other request is pending in the gcode class
            if gcode_mutex.test():
                self.reactor.pause(self.reactor.monotonic() + 0.050)
                continue
            # Dispatch command
            self.cmd_from_sd = True
            self.line = line = lines.pop()
            if sys.version_info.major >= 3:
                line_size = len(line.encode())
            else:
                line_size = len(line)
            next_file_position = self.file_position + line_size + newline
            self.next_file_position = next_file_position
            try:
                self.gcode.run_script(line)
            except self.gcode.error as e:
                if getattr(e, 'is_asked', False):
                    # A cancel or a pause ended its wait and has the next
                    # turn.  The line isn't done: a print that goes on
                    # waits for that temperature again
                    self.cmd_from_sd = False
                    self.next_file_position = self.file_position
                    lines.append(line)
                    self.reactor.pause(self.reactor.monotonic() + 0.050)
                    continue
                error_message = str(e)
                self._run_on_error()
                break
            except:
                logging.exception("virtual_sdcard dispatch")
                break
            self.cmd_from_sd = False
            self.file_position = self.next_file_position
            # Do we need to skip around?
            if self.next_file_position != next_file_position:
                try:
                    self.current_file.seek(self.file_position)
                except Exception as e:
                    logging.exception("virtual_sdcard seek")
                    read_error = e
                lines = []
                partial_input = ""
                newline = 1
        logging.info("Exiting SD card print (position %d)", self.file_position)
        self.work_timer = None
        self.cmd_from_sd = self.failing = False
        # (indx_beeper.py: the print stopped, and nobody stopped it)
        by_itself = False
        if error_message is not None:
            self.print_stats.note_error(error_message)
            by_itself = soft_cancel.get_stop_reason(self.printer) is None
        elif self.current_file is not None:
            self.print_stats.note_pause()
            self.note_pause_place()
            by_itself = self.must_pause_work and self.paused_by_file
        else:
            self.print_stats.note_complete()
            if self.print_stats.state == "complete":
                self.printer.send_event("indx_beeper:print_done")
        self.paused_by_file = False
        if by_itself:
            self.printer.send_event("indx_beeper:needs_user")
        return self.reactor.NEVER

def load_config(config):
    return VirtualSD(config)
