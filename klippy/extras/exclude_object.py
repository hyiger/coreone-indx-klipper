# Exclude moves toward and inside objects
#
# Copyright (C) 2019  Eric Callahan <arksine.code@gmail.com>
# Copyright (C) 2021  Troy Jacobson <troy.d.jacobson@gmail.com>
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import logging
import json
import webhooks

class ExcludeObject:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.gcode_move = self.printer.load_object(config, 'gcode_move')
        self.printer.register_event_handler('klippy:connect',
                                        self._handle_connect)
        # (a print that was canceled: of a file, or of a host)
        for event in ("virtual_sdcard:cancel_file",
                      "pause_resume:cancel_host_print"):
            self.printer.register_event_handler(event, self._reset_file)
        self.printer.register_event_handler("virtual_sdcard:reset_file",
                                            self._handle_reset_file)
        self.printer.register_event_handler("virtual_sdcard:start_file",
                                            self._handle_start_file)
        self.printer.register_event_handler("indx_toolchanger:host_print",
                                            self._handle_host_print)
        self.printer.register_event_handler("indx_toolchanger:job",
                                            self._handle_job)
        self.printer.register_event_handler("homing:home_rails_end",
                                            self._handle_homed)
        self.printer.register_event_handler("homing:home_via_probe_end",
                                            self._handle_homed)
        self.next_transform = None
        # Where the last move that was made has left the head, past the
        # offsets
        self.last_position_extruded = [0., 0., 0., 0.]

        self._reset_state()
        self.gcode.register_command(
            'EXCLUDE_OBJECT_START', self.cmd_EXCLUDE_OBJECT_START,
            desc=self.cmd_EXCLUDE_OBJECT_START_help)
        self.gcode.register_command(
            'EXCLUDE_OBJECT_END', self.cmd_EXCLUDE_OBJECT_END,
            desc=self.cmd_EXCLUDE_OBJECT_END_help)
        self.gcode.register_command(
            'EXCLUDE_OBJECT', self.cmd_EXCLUDE_OBJECT,
            desc=self.cmd_EXCLUDE_OBJECT_help)
        self.gcode.register_command(
            'EXCLUDE_OBJECT_DEFINE', self.cmd_EXCLUDE_OBJECT_DEFINE,
            desc=self.cmd_EXCLUDE_OBJECT_DEFINE_help)

    def _register_transform(self):
        if self.next_transform is None:
            tuning_tower = self.printer.lookup_object('tuning_tower')
            if tuning_tower.is_active():
                logging.info('The ExcludeObject move transform is not being '
                    'loaded due to Tuning tower being Active')
                return

            self.next_transform = self.gcode_move.set_move_transform(self,
                                                                     force=True)
            self.extrusion_offsets = {}
            # How far the filament is pulled back: as the g-code has it,
            # and really (which differs behind an excluded object)
            self.retracted_gcode = self.retracted = 0.
            self.initial_extrusion_moves = 5
            self.last_position_extruded[:] = self.next_transform.get_position()
            self.last_position = list(self.last_position_extruded)
            self.last_extruder = self.toolhead.get_extruder().get_name()
            self.gcode_move.absolute_move_callback = self._note_places

    def _handle_connect(self):
        self.toolhead = self.printer.lookup_object('toolhead')

    def _unregister_transform(self):
        if self.next_transform:
            tuning_tower = self.printer.lookup_object('tuning_tower')
            if tuning_tower.is_active():
                logging.error('The Exclude Object move transform was not '
                    'unregistered because it is not at the head of the '
                    'transform chain.')
                return

            self.gcode_move.set_move_transform(self.next_transform, force=True)
            self.gcode_move.absolute_move_callback = None
            self.next_transform = None
            self.gcode_move.reset_last_position()

    def _reset_state(self):
        self.objects = []
        self.excluded_objects = []
        self.current_object = None
        self.in_excluded_region = False
        # (another file was selected in the print of a host)
        self.reset_due = False
        self.jog_places = []

    def _reset_file(self):
        self._reset_state()
        self._clear_offsets((0, 1, 2))
        self._unregister_transform()

    # Another file is selected, or none any more.  In the print of a host that
    # changes nothing (M23 may come at any time, #444), until that file prints.
    def _handle_reset_file(self):
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if (changer is not None
            and changer.host_job(handoff=True) is not None):
            self.reset_due = True
            return
        self._reset_file()

    def _handle_start_file(self):
        if self.reset_due:
            self._reset_file()

    # Whether a file prints, or is paused.  (One that is only selected does
    # not: a host may print meanwhile.)
    def _is_file_job(self):
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        return sdcard is not None and (sdcard.is_active()
                                       or sdcard.is_job_paused())

    # The print of a host is over, or its host says that one begins (one that
    # is seen by its moves has sent its objects by then).  Not while a file
    # prints: a host may have handed its print to the virtual SD card.
    def _handle_host_print(self, state, marked=False):
        if (marked or state == "end") and not self._is_file_job():
            self._reset_file()

    # The print of a file is over, also at its normal end: a host that prints
    # after it, and doesn't say so, has objects of its own.  (This may come in
    # the middle of a move, as a status is asked for: the transform stays.)
    def _handle_job(self, number, source, state, prev_state):
        if source == "file" and state == "none":
            self.objects = []
            self.excluded_objects = []
            self.current_object = None

    # A homed axis is where it was homed, whatever the g-code had for it
    def _handle_homed(self, homing_state, rails):
        self._clear_offsets(homing_state.get_axes())

    def _clear_offsets(self, axes):
        if self.next_transform is None:
            return
        for offset in self.extrusion_offsets.values():
            for axis in axes:
                offset[axis] = 0.
        self.gcode_move.reset_last_position()

    def _get_extrusion_offsets(self, num_coord):
        ename = self.toolhead.get_extruder().get_name()
        offset = self.extrusion_offsets.get(ename)
        if offset is None:
            offset = [0.] * num_coord
            self.extrusion_offsets[ename] = offset
        if len(offset) < num_coord:
            offset.extend([0.] * (num_coord - len(offset)))
        return offset

    # This is asked for whenever the printer has moved the head by itself (a
    # tool change, the nozzle cleaner, a home): the g-code goes on from
    # there.  An offset in X or Y that an excluded object has left is of the
    # place where the head was before, and a later line would make up for it
    # with a move to the side - in the waste bin, for one.  The height is
    # still the one that the g-code has: a tool change ends where it began.
    def get_position(self):
        pos = self.next_transform.get_position()
        offset = self._get_extrusion_offsets(len(pos))
        last = self.last_position_extruded
        if abs(pos[0] - last[0]) > 1e-6 or abs(pos[1] - last[1]) > 1e-6:
            offset[0] = offset[1] = 0.
        ename = self.toolhead.get_extruder().get_name()
        if ename != self.last_extruder:
            self.last_extruder = ename
            self.retracted_gcode = self.retracted = 0.
        else:
            delta_e = pos[3] - last[3]
            self.retracted_gcode = max(0., self.retracted_gcode - delta_e)
            self.retracted = max(0., self.retracted - delta_e)
        last[:] = pos
        self.last_position[:] = [p + o for p, o in zip(pos, offset)]
        return list(self.last_position)

    # Follow the retraction of the g-code.  (A line that prints does so with
    # a full nozzle, also the first one of a tool that was just picked.)
    def _track_retraction(self, newpos):
        delta_e = newpos[3] - self.last_position[3]
        if delta_e > 0. and newpos[:2] != self.last_position[:2]:
            self.retracted_gcode = 0.
        else:
            self.retracted_gcode = max(0., self.retracted_gcode - delta_e)

    def _normal_move(self, newpos, speed):
        offset = self._get_extrusion_offsets(len(newpos))
        moves_xy = newpos[:2] != self.last_position[:2]
        moves_e = newpos[3] != self.last_position[3]

        if self.initial_extrusion_moves > 0 and moves_e \
            and self._is_file_line():
            # Since the transform is not loaded until there is a request to
            # exclude an object, the transform needs to track a few extrusions
            # to get the state of the extruder
            self.initial_extrusion_moves -= 1

        # These next few conditionals handle the moves immediately after leaving
        # and excluded object.  The toolhead is at the end of the last printed
        # object and the gcode is at the end of the last excluded object.
        #
        # Ideally, there will be Z and E moves right away to adjust any offsets
        # before moving away from the last position.  Any remaining corrections
        # will be made on the firs XY move.
        #
        # (If the move is refused, they are still to be made.)
        new_offset = list(offset)
        if moves_xy:
            for i in range(len(newpos)):
                if i != 3:
                    new_offset[i] = 0.
        elif newpos[2] != self.last_position[2]:
            new_offset[2] = 0.

        if moves_xy or moves_e:
            # This adjustment value is used to compensate for any retraction
            # differences between the last object printed and excluded one.
            new_offset[3] += self.retracted_gcode - self.retracted

        tx_pos = [p - o for p, o in zip(newpos, new_offset)]
        self.next_transform.move(tx_pos, speed)
        offset[:] = new_offset
        if moves_xy or moves_e:
            self._track_retraction(newpos)
            self.retracted = self.retracted_gcode
        self.last_position[:] = newpos
        self.last_position_extruded[:] = tx_pos

    # What somebody moves in the middle of the print (#448): by as much as they
    # say from where the head is, whatever the file has left out.  The print
    # goes on from there, with the file's places as they were: also if the
    # move is refused (out of range), then nothing has changed
    def _jog_move(self, newpos, speed, places):
        offset = self._get_extrusion_offsets(len(newpos))
        new_offset = [0. if i in places else o for i, o in enumerate(offset)]
        tx_pos = [p - o for p, o in zip(newpos, new_offset)]
        self.next_transform.move(tx_pos, speed)
        offset[:] = new_offset
        delta_e = newpos[3] - self.last_position[3]
        self.retracted_gcode = max(0., self.retracted_gcode - delta_e)
        self.retracted = max(0., self.retracted - delta_e)
        self.last_position[:] = newpos
        self.last_position_extruded[:] = tx_pos

    # ... or to the place that they say, on the axes that they name.  (Of the
    # move that comes next.)
    def _note_places(self, params):
        self.jog_places = [i for i, axis in enumerate("XYZ") if axis in params]

    def _ignore_move(self, newpos, speed):
        offset = self._get_extrusion_offsets(len(newpos))
        for i in range(len(newpos)):
            if i != 3:
                offset[i] = newpos[i] - self.last_position_extruded[i]
        offset[3] = offset[3] + newpos[3] - self.last_position[3]
        self._track_retraction(newpos)
        self.last_position[:] = newpos

    def _move_into_excluded_region(self, newpos, speed):
        self.in_excluded_region = True
        self._ignore_move(newpos, speed)

    def _move_from_excluded_region(self, newpos, speed):
        self.in_excluded_region = False
        self._normal_move(newpos, speed)

    def _test_in_excluded_region(self):
        # Inside cancelled object
        return self.current_object in self.excluded_objects \
            and self.initial_extrusion_moves == 0 \
            and self._is_file_line() and not self._is_in_cleaner()

    # Only the lines of the file are of an object: those that come from the
    # virtual SD card, or from a host that is not paused.  The steps of a
    # macro (PAUSE, M600, a home) and what somebody sends in between move the
    # printer as they would anywhere else.  (The move of a G10 is the G10.)
    def _is_file_line(self):
        if self._is_step():
            return False
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        if sdcard is not None and sdcard.is_cmd_from_sd():
            return not sdcard.is_on_error_running()
        return self._is_host_line()

    def _is_step(self):
        retraction = self.printer.lookup_object('firmware_retraction', None)
        own = getattr(retraction, 'is_running', False)
        return self.gcode.script_depth > own

    def _is_paused(self):
        pause_resume = self.printer.lookup_object('pause_resume', None)
        return getattr(pause_resume, 'is_paused', False)

    # A line of the pseudo-terminal is one of the print of a host, unless
    # that is paused (by klippy, or as the host says), or a file prints or is
    # paused, also by M25 (#449): then somebody has typed it
    def _is_host_line(self):
        gcode_io = self.printer.lookup_object('gcode_io', None)
        if (not getattr(gcode_io, 'is_dispatching', False)
            or self._is_paused() or self._is_file_job()):
            return False
        changer = self.printer.lookup_object('indx_toolchanger', None)
        return changer is None or changer.current_job(False)[2] != "paused"

    # Whether a move is somebody's, and the head is not where the g-code has
    # it, behind an excluded object.  (The steps of a PAUSE and of what comes
    # after it start from where the file is: that is as high as the print.)
    def _is_jog(self):
        offset = self._get_extrusion_offsets(4)
        if not any(offset[:3]):
            return False
        sdcard = self.printer.lookup_object('virtual_sdcard', None)
        if sdcard is not None and sdcard.is_cmd_from_sd():
            return False
        if self._is_step() and self._is_paused():
            return False
        return not self._is_host_line()

    # ... nor is the purge of a tool change, over the waste bin
    def _is_in_cleaner(self):
        cleaner = self.printer.lookup_object('indx_nozzle_cleaner', None)
        return cleaner is not None and cleaner.is_in_cleaner()

    def get_status(self, eventtime=None):
        status = {
            "objects": self.objects,
            "excluded_objects": self.excluded_objects,
            "current_object": self.current_object
        }
        return status

    def move(self, newpos, speed):
        move_in_excluded_region = self._test_in_excluded_region()
        self.last_speed = speed
        places, self.jog_places = self.jog_places, []

        if self._is_jog():
            self._jog_move(newpos, speed, places)
        elif move_in_excluded_region:
            if self.in_excluded_region:
                self._ignore_move(newpos, speed)
            else:
                self._move_into_excluded_region(newpos, speed)
        else:
            if self.in_excluded_region:
                self._move_from_excluded_region(newpos, speed)
            else:
                self._normal_move(newpos, speed)

    cmd_EXCLUDE_OBJECT_START_help = "Marks the beginning the current object" \
                                    " as labeled"
    def cmd_EXCLUDE_OBJECT_START(self, gcmd):
        name = gcmd.get('NAME').upper()
        if not any(obj["name"] == name for obj in self.objects):
            self._add_object_definition({"name": name})
        self.current_object = name
        self.was_excluded_at_start = self._test_in_excluded_region()

    cmd_EXCLUDE_OBJECT_END_help = "Marks the end the current object"
    def cmd_EXCLUDE_OBJECT_END(self, gcmd):
        if self.current_object == None and self.next_transform:
            gcmd.respond_info("EXCLUDE_OBJECT_END called, but no object is"
                              " currently active")
            return
        name = gcmd.get('NAME', default=None)
        if name != None and name.upper() != self.current_object:
            gcmd.respond_info("EXCLUDE_OBJECT_END NAME=%s does not match the"
                              " current object NAME=%s" %
                              (name.upper(), self.current_object))

        self.current_object = None

    # What a screen sends may wait for its turn until that print is over, or
    # until somebody else has skipped the other objects.  JOB: the number of
    # the print that it means (indx_toolchanger.job), whatever is asked for
    def _check_job(self, gcmd):
        job = gcmd.get_int('JOB')
        changer = self.printer.lookup_object('indx_toolchanger', None)
        if changer is not None:
            number, source, state = changer.current_job(False)
            if state == "none" or number != job:
                raise gcmd.error("That print is already over, so nothing was"
                                 " changed")
    def _check_object(self, gcmd, name):
        names = [obj["name"] for obj in self.objects]
        if name not in names:
            raise gcmd.error("This print has no object %s, so no object was"
                             " skipped" % (name,))
        if not [n for n in names if n not in self.excluded_objects + [name]]:
            raise gcmd.error("%s is the last object of this print, so it"
                             " wasn't skipped. Cancel the print instead"
                             % (name,))
    cmd_EXCLUDE_OBJECT_help = "Cancel moves inside a specified objects"
    def cmd_EXCLUDE_OBJECT(self, gcmd):
        reset = gcmd.get('RESET', None)
        current = gcmd.get('CURRENT', None)
        name = gcmd.get('NAME', '').upper()
        if gcmd.get('JOB', None) is not None:
            self._check_job(gcmd)
            # (whichever way it is named)
            meant = name or (current and self.current_object)
            if meant and not reset:
                self._check_object(gcmd, meant)

        if reset:
            if name:
                self._unexclude_object(name)

            else:
                self.excluded_objects = []

        elif name:
            if name.upper() not in self.excluded_objects:
                self._exclude_object(name.upper())

        elif current:
            if not self.current_object:
                raise self.gcode.error('There is no current object to cancel')

            else:
                self._exclude_object(self.current_object)

        else:
            self._list_excluded_objects(gcmd)

    cmd_EXCLUDE_OBJECT_DEFINE_help = "Provides a summary of an object"
    def cmd_EXCLUDE_OBJECT_DEFINE(self, gcmd):
        reset = gcmd.get('RESET', None)
        name = gcmd.get('NAME', '').upper()

        if reset:
            self._reset_file()

        elif name:
            parameters = gcmd.get_command_parameters().copy()
            parameters.pop('NAME')
            center = parameters.pop('CENTER', None)
            polygon = parameters.pop('POLYGON', None)

            obj = {"name": name.upper()}
            obj.update(parameters)

            try:
                if center != None:
                    obj['center'] = json.loads('[%s]' % center)

                if polygon != None:
                    obj['polygon'] = json.loads(polygon)
            except (ValueError, RecursionError):
                raise gcmd.error("Unable to parse the CENTER or the POLYGON of"
                                 " object '%s'" % (name,))
            try:
                # (the status is sent to clients)
                webhooks.json_dumps(obj)
            except Exception:
                raise gcmd.error("Invalid text in the definition of object"
                                 " '%s'" % (name,))

            self._add_object_definition(obj)

        else:
            self._list_objects(gcmd)

    def _add_object_definition(self, definition):
        self.objects = sorted(self.objects + [definition],
                              key=lambda o: o["name"])

    def _exclude_object(self, name):
        self._register_transform()
        self.gcode.respond_info('Excluding object {}'.format(name.upper()))
        if name not in self.excluded_objects:
            self.excluded_objects = sorted(self.excluded_objects + [name])

    def _unexclude_object(self, name):
        self.gcode.respond_info('Unexcluding object {}'.format(name.upper()))
        if name in self.excluded_objects:
            excluded_objects = list(self.excluded_objects)
            excluded_objects.remove(name)
            self.excluded_objects = sorted(excluded_objects)

    def _list_objects(self, gcmd):
        if gcmd.get('JSON', None) is not None:
            object_list = json.dumps(self.objects)
        else:
            object_list = " ".join(obj['name'] for obj in self.objects)
        gcmd.respond_info('Known objects: {}'.format(object_list))

    def _list_excluded_objects(self, gcmd):
        object_list = " ".join(self.excluded_objects)
        gcmd.respond_info('Excluded objects: {}'.format(object_list))

def load_config(config):
    return ExcludeObject(config)
