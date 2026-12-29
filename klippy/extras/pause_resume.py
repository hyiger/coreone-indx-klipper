# Pause/Resume functionality with position capture/restore
#
# Copyright (C) 2019  Eric Callahan <arksine.code@gmail.com>
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import shlex
from . import indx_gate

# What a screen sends to end, to pause or to resume a print, and what that
# did to it
DONE = {'CANCEL_PRINT': "canceled", 'PAUSE': "paused", 'RESUME': "resumed"}

class PauseResume:
    # What screens have sent and what waits for its turn: (command, number
    # of the print), and whether the pause that waits was told of
    requests = ()
    pause_told = False
    # The print that there was when the PAUSE or the CANCEL_PRINT that runs
    # began (_find_job).  And whether a cancel runs, and its base command has
    # done its work
    begun_in = (None, None)
    canceling = canceled = False
    # Whether a host was told of a pause, and sends nothing until it is told
    # to go on or that its print is canceled
    host_waits = False
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.recover_velocity = config.getfloat('recover_velocity', 50.)
        self.v_sd = None
        self.is_paused = False
        # (tells a pause from the next one, for macros)
        self.pause_count = 0
        self.sd_paused = False
        # (the file of the print that sd_paused is about)
        self.sd_file = None
        # (the print of a host that the pause is about, as the INDX tool
        # changer counts them, from 1; None: of none that is known)
        self.host_print = None
        # (the tool that the print goes on with, see note_tool)
        self.print_tool = (None, None)
        # (whether it was paused with the nozzle in the waste bin)
        self.in_bin = False
        self.pause_command_sent = False
        # (a macro has cleared the pause of a print that is still there:
        # it ends once that print is gone)
        self.clear_asked = False
        self.printer.register_event_handler("virtual_sdcard:reset_file",
                                            self._handle_print_gone)
        self.printer.register_event_handler("virtual_sdcard:cancel_file",
                                            self._handle_sd_cancel)
        self.printer.register_event_handler("pause_resume:cancel_host_print",
                                            self.note_host_canceled)
        self.printer.register_event_handler("klippy:connect",
                                            self.handle_connect)
        self.printer.register_event_handler("indx_toolchanger:host_print",
                                            self.handle_host_print)
        self.printer.register_event_handler("klippy:ready",
                                            self.handle_ready)
        self.gcode.register_command("PAUSE", self.cmd_PAUSE,
                                    desc=self.cmd_PAUSE_help)
        self.gcode.register_command("RESUME", self.cmd_RESUME,
                                    desc=self.cmd_RESUME_help)
        self.gcode.register_command("CLEAR_PAUSE", self.cmd_CLEAR_PAUSE,
                                    desc=self.cmd_CLEAR_PAUSE_help)
        self.gcode.register_command("CANCEL_PRINT", self.cmd_CANCEL_PRINT,
                                    desc=self.cmd_CANCEL_PRINT_help)
        webhooks = self.printer.lookup_object('webhooks')
        webhooks.register_endpoint("pause_resume/cancel",
                                   self._handle_cancel_request)
        webhooks.register_endpoint("pause_resume/pause",
                                   self._handle_pause_request)
        webhooks.register_endpoint("pause_resume/resume",
                                   self._handle_resume_request)
    def handle_connect(self):
        self.v_sd = self.printer.lookup_object('virtual_sdcard', None)
    # A client may have a macro in place of each of these commands
    # (Mainsail's, say), which does more before and after the one here.  In
    # front of it, or of the one here, comes a step that everybody goes
    # through who sends the command: a screen, a file, a host or a macro
    def handle_ready(self):
        self.prev = {}
        for name, func in (("PAUSE", self.cmd_PAUSE_checked),
                           ("RESUME", self.cmd_RESUME_checked),
                           ("CANCEL_PRINT", self.cmd_CANCEL_PRINT_checked)):
            prev = self.gcode.register_command(name, None)
            if prev is not None:
                self.prev[name] = prev
                self.gcode.register_command(name, func)
    # The print of a host that runs or is paused now, or None.  (look: the
    # tool changer looks for one first, which asks for the status here)
    def _find_host_print(self, look=True):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        return changer.get_host_print(look) if changer is not None else None
    # A print of a host that is only seen now is the one that was paused in
    # its first lines.  But one whose host says that it begins (marked) is
    # another print than that of the pause, or came after a PAUSE at idle
    def handle_host_print(self, what, marked):
        if (what == "start" and self.is_pause_held() and not self.sd_paused
            and self.host_print is None):
            self.host_print = 0 if marked else self._find_host_print()
        if what == "end":
            self._handle_print_gone()
    def _handle_print_gone(self):
        if (self.clear_asked
            and indx_gate.get_clear_problem(self.printer, False) is None):
            self._forget_pause()
    # A print that is canceled leaves no pause, whoever cancels it: a stop
    # (soft_cancel.py, chamber_protection.py) does so itself where a macro in
    # place of CANCEL_PRINT did not
    def _handle_sd_cancel(self):
        if self.sd_paused:
            self._forget_pause()
    # (whoever calls this tells the host)
    def note_host_canceled(self):
        self.host_waits = False
    def _handle_cancel_request(self, web_request):
        self.run_sent("CANCEL_PRINT")
    def _handle_pause_request(self, web_request):
        self.run_sent("PAUSE")
    def _handle_resume_request(self, web_request):
        self.run_sent("RESUME")
    # The print that runs or is paused: its number and source, or None twice
    def _find_job(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            number, source, state = changer.current_job(False)
            return (number, source) if state != "none" else (None, None)
        stats = self.printer.lookup_object('print_stats', None)
        if stats is None or stats.state not in ("printing", "paused"):
            return None, None
        return stats.job_count, "file"
    # The number of the pause that this print is in, or None
    def _find_pause(self):
        stats = self.printer.lookup_object('print_stats', None)
        # (a line of the file has paused it and still runs: print_stats counts
        # that pause as the line ends)
        is_due = (stats is not None and stats.state == "printing"
                  and self.is_paused and self.sd_paused)
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            return changer.current_pause(is_due)
        if is_due:
            return stats.pause_count + 1
        if stats is None or stats.state != "paused":
            return None
        return stats.pause_count
    # The cancel, the pause or the resume that a script is, or None.  (In a
    # longer script they are what they were)
    def _find_sent(self, script):
        gcmd = self.gcode.get_single_command(script)
        if gcmd is None or gcmd.get_command() not in DONE:
            return None
        return gcmd
    def is_sent(self, script):
        return self._find_sent(script) is not None
    # JOB is the number of the print that is meant (indx_toolchanger.job), and
    # PAUSE of a RESUME that of its pause (indx_toolchanger.pause).  They are
    # none of the command's own parameters: those numbers, None for one that
    # there is not, and the script without them.  One that is no number is an
    # error, as without it the command would be for any print (#477)
    def split_job(self, gcmd, script):
        name = gcmd.get_command()
        params = self.gcode._get_extended_params(gcmd).get_command_parameters()
        found = {}
        for key in ('JOB', 'PAUSE')[:1 + (name == "RESUME")]:
            if key not in params:
                continue
            try:
                found[key] = int(params.pop(key))
            except ValueError:
                found[key] = -1
            if found[key] < 0:
                raise self.gcode.error("%s: %s has to be a whole number. No"
                                       " print was %s."
                                       % (name, key, DONE[name]))
        if name == "RESUME" and 'FAN' in params:
            found['FAN'] = 0
            if params.pop('FAN').strip() != "0":
                raise self.gcode.error("RESUME: FAN has to be 0. No print was"
                                       " resumed.")
        if found:
            script = " ".join([name] + ["%s=%s" % (key, shlex.quote(value))
                                        for key, value in params.items()])
        return (found.get('JOB'), found.get('PAUSE'), 'FAN' in found, script)
    # (a menu and a touch screen only log an error)
    def _refuse(self, msg):
        self.gcode._respond_error(msg)
        raise self.gcode.error(msg)
    # A script as a screen sends it.  A cancel, a pause or a resume is
    # noted for the print that there is now, before it waits for its turn:
    # it is for no other print, and a wait for a temperature ends for a
    # cancel (soft_cancel.py)
    def run_sent(self, script):
        gcmd = self._find_sent(script)
        if gcmd is None:
            self.gcode.run_script(script)
            return
        name = gcmd.get_command()
        try:
            job, pause, needs_fan, script = self.split_job(gcmd, script)
        except self.gcode.error as e:
            # (it is no error of the line that may run now)
            with self.gcode.get_mutex():
                self._refuse(str(e))
        if job is None:
            job = self._find_job()[0]
        if (pause is None and name == "RESUME"
            and not self._is_asked("PAUSE")):
            # (a pause that a screen has sent before it, and that still
            # waits, is meant as well.  None if there is no pause yet: a line
            # that runs now may begin one, and it is for that then)
            pause = self._find_pause()
        request = (name, job)
        self.requests = list(self.requests) + [request]
        if name == "PAUSE":
            self.pause_told = False
        with self.gcode.get_mutex():
            # (first of all: a request that stays would end the same wait
            # again and again)
            self.requests.remove(request)
            if self._is_due(name, job, pause):
                if needs_fan:
                    self._check_fan()
                self.gcode.run_script_in_mutex(script)
    def _is_due(self, name, job, pause):
        now, source = self._find_job()
        # (no print when it was sent, and one of a host now: that one was
        # only seen since)
        if job != now and not (job is None and source == "host"):
            if now is None:
                self.gcode.respond_info("That print is already over, so it"
                                        " wasn't %s" % (DONE[name],))
                return False
            self._refuse("Another print has started since, so it wasn't %s."
                         " Try again if you mean this one" % (DONE[name],))
        if name != "CANCEL_PRINT" and self.is_cancel_asked():
            self.gcode.respond_info("The print is being canceled, so it"
                                    " wasn't %s" % (DONE[name],))
            return False
        # Somebody else has let the print go on and paused it again: that
        # pause is theirs.  (One that no longer is in any pause: RESUME says
        # so.  A pause without a print has no number, so it is not the one)
        if pause is not None:
            pause_now = self._find_pause()
            if pause_now != pause and (pause_now is not None
                                       or self.is_paused):
                self._refuse("The print went on and was paused again since, so"
                             " it wasn't %s. Try again if you mean this pause"
                             % (DONE[name],))
        return True
    # What a screen sends that showed a fan that turns (FAN=0, as that of
    # _PRINT_CHECK): it may have stopped while this waited for its turn, and to
    # resume heats the nozzle first of all
    def _check_fan(self):
        fan = self.printer.lookup_object('indx_heatbreak_fan', None)
        if fan is not None and fan.stalled:
            self._refuse("The heat break fan isn't turning, so the print wasn't"
                         " resumed. Check the fan first")
    def _is_asked(self, name):
        if not self.requests:
            return False
        job = self._find_job()[0]
        return job is not None and (name, job) in self.requests
    # For soft_cancel.py: whether the print that there is waits to be
    # canceled (the waits of the cancel itself go on)
    def is_cancel_asked(self):
        return not self.canceling and self._is_asked("CANCEL_PRINT")
    # ... and whether a pause ends the wait that runs now: one that is a
    # line of the file by itself, which runs again when the print goes on.
    # Any other pause has to wait for the step that runs, and says so once
    def is_pause_due(self):
        if self.is_paused or not self._is_asked("PAUSE"):
            return False
        if self.v_sd is not None and self.v_sd.is_wait_line():
            return True
        if not self.pause_told:
            self.pause_told = True
            self.gcode.respond_info("The print will pause after this step")
        return False
    # (for the status.  Of several the one for the print that there is now:
    # its number alone, as current_job() asks for this status itself)
    def _find_request(self, name):
        jobs = [job for sent, job in self.requests if sent == name]
        if len(jobs) > 1:
            changer = self.printer.lookup_object('indx_toolchanger', None)
            if changer is not None and changer.print_job.number in jobs:
                return changer.print_job.number
        return jobs[0] if jobs else None
    def get_status(self, eventtime):
        # print_gone: klipper still holds the pause of a print that is
        # over.  What it kept (a temperature, the place) is not the next
        # print's (#408).
        # paused_tool: the tool that it was paused with (-1: none)
        # paused_in_bin: it was paused with the nozzle in the waste bin,
        # and goes on in there
        # cancel_job, pause_job: the number of the print that a screen has
        # sent a cancel or a pause for, while that waits for its turn
        return {
            'is_paused': self.is_paused,
            'pause_count': self.pause_count,
            'paused_tool': self.print_tool[0] if self.is_paused else None,
            'paused_in_bin': self.is_paused and self.in_bin,
            'print_gone': self.is_print_gone(look=False),
            'cancel_job': self._find_request("CANCEL_PRINT"),
            'pause_job': self._find_request("PAUSE")
        }
    def is_sd_active(self):
        return self.v_sd is not None and self.v_sd.is_active()
    # Whether a print from the virtual sdcard waits for RESUME (or will,
    # once the PAUSE that was asked for has run)
    def is_sd_paused(self):
        return self.sd_paused and (self.is_paused or self.pause_command_sent)
    # Whether the print from the virtual sdcard that was paused is gone: it
    # was unloaded since, whatever file (or the same one) is selected now
    def is_sd_print_gone(self):
        return self.sd_paused and self.v_sd.current_file is not self.sd_file
    # The same for the print that a host streams: its host said that it is
    # over, or has begun the next one (#374)
    def is_host_print_gone(self, look=True):
        return (self.host_print is not None
                and self._find_host_print(look) != self.host_print)
    # Either, while klipper holds the pause of that print.  (look: as
    # for _find_host_print)
    def is_print_gone(self, look=True):
        return self.is_pause_held() and (self.is_sd_print_gone()
                                         or self.is_host_print_gone(look))
    # The pause of a print that is over does not stand in the way of a
    # pause of the next one, which would go on ("already paused")
    def _drop_old_pause(self):
        if self.is_print_gone() and (self.is_sd_active()
                                     or self._find_host_print() is not None):
            self._forget_pause()
    # Whether klipper holds a pause (or will, as above), of whatever: the
    # place that RESUME goes back to is kept until it ends
    def is_pause_held(self):
        return self.is_paused or self.pause_command_sent
    # (another file: that of the next print)
    def _is_sd_job_over(self, sd_file):
        return (self.v_sd.current_file is not sd_file
                or self.v_sd.is_job_over())
    def send_pause_command(self):
        # This sends the appropriate pause command from an event.  Note
        # the difference between pause_command_sent and is_paused, the
        # module isn't officially paused until the PAUSE gcode executes.
        # Returns whether there is a pause now: a print that came to its
        # end, or failed, before it could stop has none (#480)
        self._drop_old_pause()
        if self.pause_command_sent:
            if (self._is_sd_job_over(self.sd_file) if self.sd_paused
                else not self.is_paused and self.is_host_print_gone()):
                self._take_back_pause()
                return False
        else:
            self.host_print = None
            if self.is_sd_active():
                # Printing from virtual sd, run pause command
                sd_file = self.v_sd.current_file
                self.v_sd.do_pause()
                if self._is_sd_job_over(sd_file):
                    return False
                self.sd_paused, self.sd_file = True, sd_file
            elif self.v_sd is not None and self.v_sd.is_job_paused():
                # A print from the virtual sd that M25 has paused: this
                # pause is the print's, M24 waits for its RESUME, and
                # RESUME goes on with the print (not a host's)
                self.sd_paused = True
                self.sd_file = self.v_sd.current_file
            else:
                self.sd_paused = False
                self.host_print = self._find_host_print()
                self.gcode.respond_info("action:paused")
                self.host_waits = True
            self.pause_command_sent = True
            self.clear_asked = False
        return True
    # There is nothing to pause any more: a host whose print came to its end
    # may have another one to send
    def _take_back_pause(self):
        host_waits = self.host_waits
        self._forget_pause()
        if host_waits:
            self.gcode.respond_info("action:resumed")
    # The same for who has sent the pause command, and whose turn comes when
    # that print is over
    def drop_late_pause(self):
        if (self.pause_command_sent and not self.is_paused
            and (self._is_sd_job_over(self.sd_file) if self.sd_paused
                 else self.is_host_print_gone())):
            self._take_back_pause()
    # Whether the print of a file that there was when this PAUSE or
    # CANCEL_PRINT began is over: it needs no g-code to come to its end, and
    # does so while a client's macro waits for something.  (A print of a host
    # needs g-code for that, and the macro has it)
    def _is_begun_over(self):
        return self.begun_in[1] == "file" and self._find_job() != self.begun_in
    # A host may have sent lines of its print that have not run yet.  Unless
    # this pause is one of them they come first, as the head is to be where the
    # print is when the pause notes the place, and none of them may move it
    # after that: the host is told, and what it has sent by then runs here.
    # Returns whether that print is still there (it may have ended with them)
    def _run_lines_ahead(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        gcode_io = self.printer.lookup_object('gcode_io', None)
        if (changer is None or gcode_io is None or gcode_io.is_dispatching
            or self.canceling):
            return True
        job = changer.current_job()
        if job[1:] != ("host", "printing") or not changer.is_at_print():
            return True
        self.send_pause_command()
        # (the pause is due until then: one of these lines may wait for a
        # temperature, and that says so.  A command that is none of a screen
        # is noted like one, too)
        request = ("PAUSE", job[0])
        self.requests = list(self.requests) + [request]
        self.pause_told = False
        try:
            gcode_io.run_sent_lines()
        finally:
            self.requests.remove(request)
        if changer.current_job(False)[:2] == job[:2]:
            return True
        if not self.is_paused:
            self._take_back_pause()
        return False
    def cmd_PAUSE_checked(self, gcmd):
        if not self._run_lines_ahead():
            self._refuse_late_pause(gcmd)
            return
        outer, self.begun_in = self.begun_in, self._find_job()
        try:
            self.prev["PAUSE"](gcmd)
        finally:
            self.begun_in = outer
            if (self.pause_command_sent and not self.is_paused
                and not self.printer.is_shutdown()):
                # (a client's macro that failed before it got to the pause.
                # The host was told, or the file has stopped)
                self.cmd_PAUSE(gcmd)
    def _refuse_late_pause(self, gcmd):
        msg = "That print is already over, so it wasn't paused"
        if self.gcode.script_depth:
            # (a step of a macro, which would go on to park the head)
            raise gcmd.error(msg)
        gcmd.respond_info(msg)
    cmd_PAUSE_help = ("Pauses the current print")
    def cmd_PAUSE(self, gcmd):
        self._drop_old_pause()
        if self.is_paused:
            gcmd.respond_info("Print already paused")
            return
        if self._is_begun_over() or not self.send_pause_command():
            self._refuse_late_pause(gcmd)
            return
        self.note_place()
        self.is_paused = True
        self.pause_count += 1
    # Where and how the print goes on: the state of the g-code, the tool, and
    # whether the nozzle is in the waste bin
    def note_place(self):
        self.gcode.run_script_from_command("SAVE_GCODE_STATE NAME=PAUSE_STATE")
        self.note_tool()
        changer = self.printer.lookup_object('indx_toolchanger', None)
        self.in_bin = changer is not None and changer.is_in_bin()
    # The tool that the print goes on with, as the INDX tool changer tells
    # it (get_print_tool).  What gives a paused print another one, as a
    # spool join does, notes it anew
    def note_tool(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        self.print_tool = (None, None)
        if changer is not None:
            self.print_tool = changer.get_print_tool()
    def send_resume_command(self):
        if self.sd_paused:
            # Printing from virtual sd, run pause command (not for
            # another file than the one that was paused)
            if not self.is_sd_print_gone():
                self.v_sd.do_resume()
            self.sd_paused = False
        else:
            self.gcode.respond_info("action:resumed")
            changer = self.printer.lookup_object('indx_toolchanger', None)
            if changer is not None:
                changer.note_host_resumed()
        self.host_print = None
        self.pause_command_sent = self.clear_asked = self.host_waits = False
    # A host goes on with a print whose pause is not its own: it was told of
    # that one, and its user has pressed Resume there.  Its next lines are to
    # run from where the print is, so this ends like any RESUME.  Returns
    # whether there is no such pause (any more)
    def resume_for_host(self, number):
        if (self.is_paused and not self.sd_paused
            and self.host_print == number):
            self.gcode.run_script_from_command("RESUME")
            return not self.is_paused
        return True
    def _check_resume(self, gcmd):
        # (no error: it stops nothing, and a host's script may send one
        # RESUME more than there are pauses)
        if not self.is_paused:
            gcmd.respond_info("Print is not paused, resume aborted")
            return False
        # Without its print there is nothing to go back to, and somebody
        # may have a hand at the tools: nothing is moved, and the file
        # that is selected now is not started (#296), nor is a print of a
        # host heated for or moved back that is over (#374)
        if self.is_sd_print_gone() or self.is_host_print_gone():
            raise gcmd.error("The print that was paused is gone. Run"
                             " CANCEL_PRINT or CLEAR_PAUSE to end the pause.")
        return True
    # The pause may be that of a filament change which still needs the
    # operator (#328).  step: the client's macro has got to the RESUME
    # here, whose way back is the same (#395); that the nozzle is out of
    # the waste bin was asked before the macro, which may take it back
    # there itself.
    def _check_hands_off(self, gcmd, step=False):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is None:
            return
        waits = changer.get_hands_on()
        if waits is None and not step:
            waits = changer.get_pause_waits(self.pause_count)
        if waits is not None:
            # (whoever closed the prompt of a failed tool change needs it)
            changer.show_change_prompt()
            raise gcmd.error("Cannot resume the print: %s." % (waits,))
    # Nor does the print go on with the tool that somebody picked in the
    # pause, or without the one that it had
    def _check_tool(self, gcmd):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is None:
            return
        problem = changer.get_resume_problem(*self.print_tool)
        if problem is not None:
            raise gcmd.error(problem)
    # The way back is a straight line.  A client's macro takes the nozzle
    # out of the waste bin before it gets here, or back into it (#443)
    def _check_way(self, gcmd):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is None:
            return
        problem = changer.get_bin_problem(self.in_bin)
        if problem is not None:
            raise gcmd.error(problem)
    # A host goes on with its next lines, whatever came of its RESUME
    def cmd_RESUME_checked(self, gcmd):
        try:
            self._resume(gcmd)
        finally:
            changer = self.printer.lookup_object('indx_toolchanger', None)
            if self.is_paused and changer is not None:
                changer.note_still_paused()
    def _resume(self, gcmd):
        if not self._check_resume(gcmd):
            return
        self._check_hands_off(gcmd)
        self._check_tool(gcmd)
        # (a print that was paused without a tool may go on without one:
        # the client's macro would wait for a hot nozzle)
        if (self.print_tool[0] == -1 and self.printer.lookup_object(
                'gcode_macro _RESUME_EMPTY_HEAD', None) is not None):
            self.gcode.run_script_from_command("_RESUME_EMPTY_HEAD")
        self.prev["RESUME"](gcmd)
    cmd_RESUME_help = ("Resumes the print from a pause")
    def cmd_RESUME(self, gcmd):
        if not self._check_resume(gcmd):
            return
        # (sent by its other name, RESUME_BASE say, it is no step)
        self._check_hands_off(gcmd, step=self.gcode.script_depth > 0)
        self._check_tool(gcmd)
        self._check_way(gcmd)
        velocity = gcmd.get_float('VELOCITY', self.recover_velocity)
        self.gcode.run_script_from_command(
            "RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=1 MOVE_SPEED=%.4f"
            % (velocity))
        self.send_resume_command()
        self.is_paused = False
    cmd_CLEAR_PAUSE_help = (
        "Clears the current paused state without resuming the print")
    def cmd_CLEAR_PAUSE(self, gcmd):
        # With an INDX a command that somebody sends is refused while the
        # print of the pause is still there.  This is a step of a macro,
        # which goes on, as it may be about to end that print: until then
        # the pause stays, with the place that RESUME goes back to and with
        # all that looks for a pause before it moves the head.
        problem = indx_gate.get_clear_problem(self.printer)
        if problem is not None:
            self.clear_asked = True
            gcmd.respond_info("CLEAR_PAUSE: %s. The pause stays until then."
                              % (problem,))
            return
        self._forget_pause()
    def _forget_pause(self):
        # (also the pause of a print from the virtual sdcard: else the
        # CANCEL_PRINT of a later print of a host would not tell it)
        self.is_paused = self.pause_command_sent = self.sd_paused = False
        self.clear_asked = self.host_waits = False
        self.host_print = None
    # A client's macro may fail, before the cancel in it or after that.  What
    # it leaves out is done here: nobody else turns the heaters off (#479),
    # and a print whose wait was cut short for the cancel must not go on
    # without that temperature
    def cmd_CANCEL_PRINT_checked(self, gcmd):
        if self.canceling:
            # (a step of the cancel that runs)
            self.prev["CANCEL_PRINT"](gcmd)
            return
        outer, self.begun_in = self.begun_in, self._find_job()
        self.canceling, self.canceled = True, False
        try:
            self.prev["CANCEL_PRINT"](gcmd)
        except self.gcode.error:
            if not self.printer.is_shutdown():
                self._finish_cancel(gcmd)
            raise
        finally:
            self.canceling, self.begun_in = False, outer
    def _finish_cancel(self, gcmd):
        job = self._find_job()
        if job[1] == "file" and job != self.begun_in:
            # (the macro has begun the next print)
            return
        heaters = self.printer.lookup_object('heaters', None)
        if heaters is not None:
            heaters.turn_off_all_heaters()
        # (also without a print: one of a host that is not known, a file that
        # is still loaded or a pause that is held after its print)
        if not self.canceled:
            self.cmd_CANCEL_PRINT(gcmd)
    cmd_CANCEL_PRINT_help = ("Cancel the current print")
    def cmd_CANCEL_PRINT(self, gcmd):
        on_file = self.is_sd_active() or self.sd_paused
        if on_file:
            self.v_sd.do_cancel()
        if on_file or self._is_begun_over():
            # (no print of a host: that is told nothing)
            if self.v_sd.print_stats.state == "complete":
                gcmd.respond_info("That print is already over, so it wasn't"
                                  " canceled")
        else:
            # (the host is told last: what it has sent by then is of the
            # print, GCodeIO._handle_cancel, and what it sends for the cancel
            # is not)
            self.printer.send_event("pause_resume:cancel_host_print")
            gcmd.respond_info("action:cancel")
        if self.v_sd is not None:
            # A print from the virtual sdcard that stopped with an error
            # (or that M25 paused) is still loaded
            self.v_sd.cancel_stopped_job()
        self._forget_pause()
        self.canceled = True

def load_config(config):
    return PauseResume(config)
