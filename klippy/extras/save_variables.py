# Save arbitrary variables so that values can be kept across restarts.
#
# Copyright (C) 2020 Dushyant Ahuja <dusht.ahuja@gmail.com>
# Copyright (C) 2016-2020  Kevin O'Connor <kevin@koconnor.net>
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, logging, ast, configparser, shutil, tempfile
import webhooks

class SaveVariables:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.filename = os.path.expanduser(config.get('filename'))
        self.allVariables = {}
        try:
            if not os.path.exists(self.filename):
                # (one that only could not be looked at is not emptied)
                open(self.filename, "a").close()
            self.loadVariables()
        except self.printer.command_error as e:
            raise config.error(str(e))
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('SAVE_VARIABLE', self.cmd_SAVE_VARIABLE,
                               desc=self.cmd_SAVE_VARIABLE_help)
    def _read_file(self, filename):
        allvars = {}
        varfile = configparser.ConfigParser()
        # (varfile.read() takes a file that it can't open for an empty one,
        # and the next save would write that)
        with open(filename) as f:
            varfile.read_file(f)
        if varfile.has_section('Variables'):
            for name, val in varfile.items('Variables'):
                allvars[name] = ast.literal_eval(val)
        return allvars
    def loadVariables(self):
        try:
            self.allVariables = self._read_file(self.filename)
        except:
            msg = "Unable to read or parse existing variable file"
            logging.exception(msg)
            raise self.printer.command_error(msg)
    # Whether the next start of klippy finds in a new file what was to be
    # saved, and can send it to a client (an error there is a shutdown): a name
    # or a value may be one that such a file or a message can't hold
    def _is_readable(self, filename, newvars, values):
        try:
            allvars = self._read_file(filename)
            # (of the others a client has been told by now)
            for varname in values:
                webhooks.json_dumps(allvars[varname])
            return allvars == newvars
        except Exception:
            logging.exception("The new variable file can't be read")
            return False
    cmd_SAVE_VARIABLE_help = "Save arbitrary variables to disk"
    def cmd_SAVE_VARIABLE(self, gcmd):
        varname = gcmd.get('VARIABLE')
        if (varname.lower() != varname):
            raise gcmd.error("VARIABLE must not contain upper case")
        value = gcmd.get('VALUE')
        try:
            value = ast.literal_eval(value)
        except Exception as e:
            # (which one depends on what is wrong with it)
            raise gcmd.error("Unable to parse '%s' as a literal" % (value,))
        self.save({varname: value})
    # Save these values by name: all of them, or none and an error
    def save(self, values):
        newvars = dict(self.allVariables)
        newvars.update(values)
        # Write file (a new one, put in its place once it is whole and can be
        # read: what is saved must survive a full disk, and a value like 1e999.
        # If there is a link to a file that is kept elsewhere, that one)
        filename = os.path.realpath(self.filename)
        temp_name = None
        msg = "Unable to save variable"
        try:
            # (as ever: made if it is gone, and an error if it is read-only)
            open(filename, "a").close()
            varfile = configparser.ConfigParser()
            varfile.add_section('Variables')
            for name, val in sorted(newvars.items()):
                # (in there "%%" is a percent sign)
                varfile.set('Variables', name, repr(val).replace('%', '%%'))
            # (beside it, under a name that no other file has)
            fd, temp_name = tempfile.mkstemp(
                ".tmp", os.path.basename(filename) + ".",
                os.path.dirname(filename))
            os.close(fd)
            with open(temp_name, "w") as f:
                varfile.write(f)
            if not self._is_readable(temp_name, newvars, values):
                msg = ("Unable to save %s: it could not be used again"
                       % (", ".join(["%s = %r" % v for v in values.items()]),))
                raise ValueError(msg)
            shutil.copymode(filename, temp_name)
            os.rename(temp_name, filename)
        except:
            logging.exception(msg)
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
            raise self.printer.command_error(msg)
        # (as they were just read from it: another read could fail)
        self.allVariables = newvars
    def get_status(self, eventtime):
        return {'variables': self.allVariables}

def load_config(config):
    return SaveVariables(config)
