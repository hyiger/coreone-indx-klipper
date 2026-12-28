#!/usr/bin/env python3
# Tests of the tool mapping and of the spool joins
# (klippy/extras/indx_tool_mapping.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, os, sys, types

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import filaments, indx_filament_sensors, indx_toolchanger
from extras import indx_tool_mapping as tm

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

def test_mapper():
    mapper = tm.ToolMapper(8)
    check(not mapper.is_enabled(), "a new mapping is off")
    check([mapper.to_tool(t) for t in range(8)] == list(range(8)),
          "a new mapping changes nothing")
    # A mapping is only used once it is turned on
    check(mapper.set_mapping(0, 7), "set_mapping")
    check(mapper.to_tool(0) == 0, "a mapping that is off")
    check(mapper.to_tool(0, ignore_enabled=True) == 7, "ignore_enabled")
    mapper.set_enable(True)
    check(mapper.to_tool(0) == 7, "a mapping that is on")
    # A tool serves one g-code tool: the one that it served has none now
    check(mapper.to_tool(7) is None, "the tool that lost its tool")
    check(mapper.to_gcode(7) == 0 and mapper.to_gcode(0) is None, "to_gcode")
    check(mapper.gcode_to_tool == [7, 1, 2, 3, 4, 5, 6, None], "the table")
    check(mapper.set_mapping(7, 0) and mapper.to_tool(7) == 0, "a swap")
    check(mapper.set_mapping(1, 0), "set_mapping")
    check(mapper.gcode_to_tool == [7, 0, 2, 3, 4, 5, 6, None],
          "a tool that is taken away from a g-code tool")
    for gcode_tool, tool in ((8, 0), (0, 8), (-1, 0), (0, -1)):
        check(not mapper.set_mapping(gcode_tool, tool), "an invalid mapping")
    mapper.set_unassigned(2)
    check(mapper.to_tool(2) is None, "set_unassigned")
    mapper.set_all_unassigned()
    check(mapper.gcode_to_tool == [None] * 8, "set_all_unassigned")
    mapper.reset()
    check(not mapper.is_enabled()
          and mapper.gcode_to_tool == list(range(8)), "reset")

def test_joins():
    joins = tm.SpoolJoin(8)
    check(joins.get_spool_2(0) is None, "no joins")
    check(joins.add_join(0, 1) and joins.joins == [(0, 1)], "a join")
    check(joins.get_spool_2(0) == 1 and joins.get_spool_2(1) is None,
          "get_spool_2")
    # A join goes to the end of the chain of its first spool
    check(joins.add_join(0, 2) and joins.joins == [(0, 1), (1, 2)],
          "a join to a chain")
    check(joins.get_last_spool_2_from_chain(0) == 2
          and joins.get_first_spool_1_from_chain(2) == 0
          and joins.get_first_spool_1_from_chain(5) == 5, "the ends")
    # What is refused: loops, a spool that is joined to twice, a spool
    # to itself, tools that are not there
    for spool_1, spool_2 in ((2, 0), (1, 0), (0, 0), (3, 3), (3, 1), (3, 2),
                             (8, 0), (0, 8), (-1, 2)):
        check(not joins.add_join(spool_1, spool_2),
              "the join %d -> %d is refused" % (spool_1, spool_2))
    check(joins.joins == [(0, 1), (1, 2)], "refused joins change nothing")
    # A second chain, that then goes on with the first one
    check(joins.add_join(4, 5) and joins.add_join(5, 0), "a second chain")
    check(joins.get_first_spool_1_from_chain(2) == 4
          and joins.get_last_spool_2_from_chain(4) == 2, "the joined chain")
    # No more joins than tools less one
    check(joins.add_join(2, 3) and joins.add_join(3, 6)
          and joins.add_join(6, 7), "a chain of all tools")
    check(len(joins.joins) == 7 and not joins.add_join(7, 4), "a loop")
    # A spool is taken out: the chain goes on around it
    check(joins.reroute_joins_containing(1), "reroute")
    check(joins.get_spool_2(0) == 2 and joins.get_spool_2(1) is None
          and len(joins.joins) == 6, "the chain around a spool")
    check(joins.reroute_joins_containing(4) and joins.get_spool_2(4) is None
          and joins.get_first_spool_1_from_chain(7) == 5,
          "the first spool is taken out")
    check(joins.reroute_joins_containing(7) and joins.get_spool_2(6) is None,
          "the last spool is taken out")
    check(not joins.reroute_joins_containing(1), "a spool without joins")
    # A chain is removed, the others stay
    joins.reset()
    for spool_1, spool_2 in ((0, 1), (1, 2), (4, 5)):
        check(joins.add_join(spool_1, spool_2), "add_join")
    check(joins.remove_join_chain_containing(1) and joins.joins == [(4, 5)],
          "a chain is removed")
    check(not joins.remove_join_chain_containing(1), "no chain to remove")
    check(joins.remove_join_chain_containing(5) and joins.joins == [],
          "the last chain")

# INDX_TOOL_MAPPING KEEP=1 / RESTORE=1: what a print that starts later was
# set with comes back, whatever was mapped in between
class Refused(Exception):
    pass

# (which print there is: print_bound_test.py)
class NoPrint:
    from_host = None
    def current_job(self, fresh=True):
        return 0, None, "none"
    is_same_job = indx_toolchanger.IndxToolchanger.is_same_job

class FakeCommand:
    error = Refused
    def __init__(self, **params):
        self.params = params
    def get_int(self, name, default=None, minval=None, maxval=None):
        return self.params.get(name, default)
    get = get_float = get_int

def test_kept():
    mapping = tm.IndxToolMapping.__new__(tm.IndxToolMapping)
    mapping.mapper = tm.ToolMapper(8)
    mapping.joins = tm.SpoolJoin(8)
    mapping.join_count = 0
    mapping.kept = mapping.kept_id = mapping.job = None
    mapping.changer = NoPrint()
    run = lambda **params: mapping.cmd_INDX_TOOL_MAPPING(FakeCommand(**params))
    state = lambda: mapping.get_status(0.)
    kept = lambda: [state()['kept' + n] for n in ("", "_id", "_tools",
                                                 "_joins")]
    nothing = [False, None, None, None]
    check(kept() == nothing, "nothing is kept: %s" % (kept(),))
    for params in ({}, {'RESTORE': 1}):
        try:
            run(**params)
        except Refused:
            pass
        else:
            check(False, "%s without anything noted is refused" % (params,))
    # A table that M863 could not say again: g-code tool 1 has no tool,
    # and nobody else has tool 1
    mapper = mapping.mapper
    check(mapper.set_mapping(0, 1) and mapper.set_mapping(0, 2), "mappings")
    mapper.set_enable(True)
    check(mapping.joins.add_join(3, 4), "a join")
    table = [2, -1, -1, 3, 4, 5, 6, 7]
    check(state()['gcode_to_tool'] == table and not state()['kept'],
          "before: %s" % (state(),))
    run(KEEP=1, ID=12)
    check(kept() == [True, 12, table, [[3, 4]]], "kept: %s" % (kept(),))
    check(not state()['enabled']
          and state()['gcode_to_tool'] == list(range(8))
          and not state()['joins'], "put away: %s" % (state(),))
    # Somebody maps for another print meanwhile
    check(mapper.set_mapping(5, 0) and mapping.joins.add_join(6, 7),
          "other mappings")
    run(RESTORE=1)
    now = state()
    check(now['enabled'] and now['gcode_to_tool'] == table
          and now['joins'] == [[3, 4]] and kept() == nothing,
          "put back: %s" % (now,))
    # ... and what is put back is not tied to what was noted
    check(mapper.set_mapping(1, 1), "a mapping after it")
    try:
        run(RESTORE=1)
    except Refused:
        pass
    else:
        check(False, "it is put back once")
    # A printer that maps nothing: noted and put back as that
    mapper.reset()
    mapping.joins.reset()
    run(KEEP=1)
    check(kept() == [True, None, list(range(8)), []], "kept: %s" % (kept(),))
    check(mapper.set_mapping(0, 7), "a mapping")
    mapper.set_enable(True)
    run(RESTORE=1)
    check(not state()['enabled']
          and state()['gcode_to_tool'] == list(range(8)), "nothing mapped")
    # A mapping that is switched off changes no tool of that print either
    check(mapper.set_mapping(0, 7), "a mapping")
    run(KEEP=1, ID=13)
    check(kept() == [True, 13, list(range(8)), []], "kept: %s" % (kept(),))
    run(DROP=1)
    check(kept() == nothing, "dropped: %s" % (kept(),))

# A spool join (do_join) that fails on its way: the mapping and the
# targets say which tool is in the head
class Failed(Exception):
    pass

class FakeTemplate:
    def __init__(self, script):
        self.script = script
    def create_template_context(self):
        return {}
    def render(self, context):
        return self.script

class FakeKinematics:
    def get_status(self, eventtime):
        return {'axis_maximum': [250., 220., 270.]}

class FakeToolhead:
    def __init__(self, test):
        self.test = test
        self.position = [100., 80., 5., 12.]
    def wait_moves(self):
        pass
    def get_status(self, eventtime):
        return {'homed_axes': "xyz"}
    def get_kinematics(self):
        return FakeKinematics()
    def get_position(self):
        return list(self.position)
    def manual_move(self, coord, speed):
        self.test.ran.append("lift")
        if self.test.fail == "lift":
            raise Failed("lift")
        self.position[2] = coord[2]

class FakeGcodeMove:
    # (the file has called X100 X90 with a G92)
    last_position = [97., 97., 97., 12.]
    def get_status(self, eventtime=None):
        return {'gcode_position': [90., 80., 5., 12.],
                'position': [100., 80., 5., 12.]}
    def reset_last_position(self):
        pass

class FakeHeaters:
    def set_temperature(self, heater, temp, wait=False):
        heater.target = temp

class FakeHeater:
    min_extrude_temp = 170.
    target = 0.
    # (what the nozzle has, None: its target, as if it took no time)
    temp = None
    def get_temp(self, eventtime):
        return (self.target if self.temp is None else self.temp), self.target

class FakeReactor:
    def monotonic(self):
        return 0.

# (a pause is told of the tool that a join gave its print)
class FakePause:
    def __init__(self, test):
        self.test = test
    def note_tool(self):
        mapping = self.test.mapping
        self.test.noted.append((mapping.changer.tool, mapping.get_tool(0)))
    # (nobody has canceled the print, see soft_cancel.py)
    def is_cancel_asked(self):
        return False

class FakePrinter:
    command_error = Failed
    def __init__(self, test):
        self.objects = {'toolhead': FakeToolhead(test),
                        'pause_resume': FakePause(test),
                        'gcode_move': FakeGcodeMove(),
                        'heaters': FakeHeaters()}
    def register_event_handler(self, event, callback):
        pass
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def get_reactor(self):
        return FakeReactor()
    shutdown = False
    def is_shutdown(self):
        return self.shutdown
    def send_event(self, event):
        self.lookup_object('toolhead').test.ran.append(event)

class FakeGcode:
    def __init__(self, test):
        self.test = test
    def respond_info(self, msg, log=True):
        pass
    def run_script_from_command(self, script):
        self.test.ran.append(script.split()[0])
        if script.split()[0] == self.test.fail:
            raise Failed(script)

# What a failed change leaves in the head (indx_toolchanger.py: _park,
# _pickup), the tool and whether that is known
CHANGE_FAILS = {
    "park": lambda old, new: (old, True),
    "pickup": lambda old, new: (None, True),
    "lost": lambda old, new: (None, False),
    "after_pickup": lambda old, new: (new, True),
}

class FakeChanger(NoPrint):
    print_tool = None
    def __init__(self, test, count):
        self.test = test
        self.tool_count = count
        self.tool = 0
        self.verified = True
        self.heater = FakeHeater()
        self.targets = [0.] * count
        self.hands_on = None
        # (where a failed change leaves the head)
        self.out_of_docks = self.xy_homed = True
    def is_out_of_docks(self):
        return self.out_of_docks and self.xy_homed
    def is_xy_homed(self):
        return self.xy_homed
    def _check_usable(self):
        pass
    def get_hands_on(self):
        return self.hands_on
    def _get_dock(self, tool):
        return (tool * 10., 200.)
    def _change_tool(self, new_tool, xy_return=True, lift=True,
                     z_return=True):
        self.test.ran.append("change")
        fail = CHANGE_FAILS.get(self.test.fail)
        if fail is not None:
            self.tool, self.verified = fail(self.tool, new_tool)
            raise Failed("change")
        self.tool = new_tool
    def note_print_tool(self):
        self.print_tool = self.tool

class JoinTest:
    def __init__(self, fail=None, enabled=False):
        self.fail = fail
        self.ran, self.noted = [], []
        mapping = tm.IndxToolMapping.__new__(tm.IndxToolMapping)
        mapping.printer = FakePrinter(self)
        mapping.name = "indx_tool_mapping"
        mapping.gcode = FakeGcode(self)
        mapping.changer = FakeChanger(self, 8)
        mapping.mapper = tm.ToolMapper(8)
        mapping.joins = tm.SpoolJoin(8)
        mapping.z_hop, mapping.z_hop_speed = 2., 10.
        mapping.travel_speed = 300.
        mapping.unload_gcode = FakeTemplate("UNLOAD")
        mapping.purge_gcode = FakeTemplate("PURGE")
        mapping.has_purge_gcode = True
        mapping.no_join_gcode = FakeTemplate("")
        mapping.join_count = 0
        mapping.kept = None
        # Tool 0 prints at 205, tool 1 has its own target in its dock
        mapping.changer.targets[:2] = [205., 170.]
        check(mapping.joins.add_join(0, 1), "the join")
        mapper = mapping.mapper
        if enabled:
            # g-code tool 3 prints with tool 0, g-code tool 5 with tool 1
            check(mapper.set_mapping(3, 0) and mapper.set_mapping(5, 1),
                  "the mapping")
        else:
            # A mapping that is stored but switched off (T0 is tool 7)
            check(mapper.set_mapping(0, 7), "the mapping")
        mapper.set_enable(enabled)
        self.mapping = mapping
        self.before = self.state()
    def state(self):
        return (self.mapping.mapper.is_enabled(),
                list(self.mapping.mapper.gcode_to_tool),
                list(self.mapping.changer.targets))
    def join(self):
        try:
            return self.mapping.do_join()
        except Failed:
            return "failed"

# INDX_SPOOL_JOIN while somebody has a hand at the tool in the head: an
# error that says what waits, and nothing has moved or changed (#353).
# (What waits is the tool changer's to say: hands_on_test.py)
def test_join_hands_on():
    gcmd = FakeCommand()
    for what, hands_on, taken in (
            ("a load that waits", "a load waits", False),
            ("nothing that waits", None, True)):
        test = JoinTest()
        changer = test.mapping.changer
        changer.hands_on = hands_on
        said = None
        try:
            test.mapping.cmd_INDX_SPOOL_JOIN(gcmd)
        except Failed as e:
            said = str(e)
        if taken:
            # (and the print uses the new tool: its runout counts)
            check(said is None and changer.tool == 1
                  and changer.print_tool == 1
                  and test.mapping.join_count == 1,
                  "%s: %s, ran %s" % (what, said, test.ran))
            continue
        check(said is not None and hands_on in said
              and not test.ran and test.state() == test.before
              and changer.tool == 0 and test.mapping.join_count == 0,
              "%s: %s, ran %s" % (what, said, test.ran))

def test_join_failures():
    # Nothing has been exchanged: tool 0 is still in the head, or in its
    # dock and the head is empty, or it is not known what the head holds.
    # The head goes back to the print, before it is paused
    back = ["G90", "G0", "RESTORE_GCODE_STATE"]
    for fail, ran in (
            ("lift", ["SAVE_GCODE_STATE", "lift"]),
            ("UNLOAD", ["SAVE_GCODE_STATE", "lift", "UNLOAD"]),
            ("park", ["SAVE_GCODE_STATE", "lift", "UNLOAD", "change"]),
            ("pickup", ["SAVE_GCODE_STATE", "lift", "UNLOAD", "change"]),
            ("lost", ["SAVE_GCODE_STATE", "lift", "UNLOAD", "change"])):
        for enabled in (False, True):
            test = JoinTest(fail, enabled)
            what = "a join whose %s fails (mapping on: %s)" % (fail, enabled)
            check(test.join() == "failed", what)
            check(test.ran == ran + back, "%s ran %s" % (what, test.ran))
            check(test.state() == test.before, "%s: %s, was %s"
                  % (what, test.state(), test.before))
            check(test.mapping.join_count == 0, what + ": counted")
            check(not test.noted, "%s: a pause noted %s"
                  % (what, test.noted))
            # X and Y are not homed any more: no move, but the pause keeps
            # the place of the print.  In a dock: nothing.
            for name, more, place in (
                    ("xy_homed", back[-1:], [100., 80., 5.]),
                    ("out_of_docks", [], [97., 97., 97.])):
                test = JoinTest(fail, enabled)
                setattr(test.mapping.changer, name, False)
                move = test.mapping.printer.objects['gcode_move']
                move.last_position = list(move.last_position)
                check(test.join() == "failed" and test.ran == ran + more
                      and move.last_position == place + [12.],
                      "%s, not %s: ran %s, then at %s"
                      % (what, name, test.ran, move.last_position))
    # What fails on the way back is not what the user reads
    test = JoinTest("park")
    run = test.mapping.gcode.run_script_from_command
    def failing(script):
        run(script)
        if script.startswith("G90"):
            raise Failed("the way back")
    test.mapping.gcode.run_script_from_command = failing
    logging.disable(logging.CRITICAL)
    try:
        test.mapping.do_join()
        check(False, "a join whose park fails is done")
    except Failed as e:
        check(str(e) == "change", "a failed way back: %s" % (e,))
    logging.disable(logging.NOTSET)
    # A head that holds a nozzle of the old tool can not be mapped away
    # from it: T0 is still tool 0
    test = JoinTest("UNLOAD")
    test.join()
    check(test.mapping.map_tool(0) == 0 and test.mapping.map_tool(1) == 1,
          "the tools after a failed unload")

# The print of a file comes to its end while the tools are exchanged, as it
# needs no g-code for that: the new tool stays in the head, and neither the
# next print nor one that begins right then gets the mapping of the join
def test_join_after_its_print():
    for after, joined in (((1, "file", "printing"), True),
                          ((1, "file", "paused"), True),
                          ((1, None, "none"), False),
                          ((2, "file", "printing"), False)):
        for enabled in (False, True):
            test = JoinTest(enabled=enabled)
            changer = test.mapping.changer
            jobs = {'now': (1, "file", "printing")}
            changer.current_job = lambda fresh=True: jobs['now']
            change = changer._change_tool
            def change_tool(*args, **kwargs):
                change(*args, **kwargs)
                jobs['now'] = after
            changer._change_tool = change_tool
            check(test.join() is not False and changer.tool == 1,
                  "a join, then %s: tool %s" % (after, changer.tool))
            what = "a join, then %s (mapping on: %s): %s, was %s" % (
                after, enabled, test.state(), test.before)
            if joined:
                check(test.state()[0] and test.mapping.map_tool(
                    3 if enabled else 0) == 1, what)
            else:
                check(test.state()[:2] == test.before[:2], what)

def test_join_exchanged():
    # Done: T0 prints with tool 1, at the target of tool 0
    joined = (True, [1, None, 2, 3, 4, 5, 6, 7], [0., 205.] + [0.] * 6)
    test = JoinTest()
    check(test.join() is True, "a join")
    check(test.ran == ["SAVE_GCODE_STATE", "lift", "UNLOAD", "change",
                       "PURGE", "G90", "G0", "RESTORE_GCODE_STATE"],
          "a join ran %s" % (test.ran,))
    check(test.state() == joined, "after a join: %s" % (test.state(),))
    check(test.mapping.join_count == 1, "the join is counted")
    check(test.noted == [(1, 1)], "a pause noted %s" % (test.noted,))
    check(test.mapping.get_gcode_tool(1) == 0
          and test.mapping.get_gcode_tool(0) is None,
          "the g-code tools after a join")
    check(test.mapping.changer.tool == 1 and test.mapping.map_tool(0) == 1,
          "T0 after a join")
    # A mapping that is on: only the g-code tool of tool 0 changes
    test = JoinTest(enabled=True)
    check(test.join() is True, "a join with a mapping")
    check(test.state() == (True, [None, None, 2, 1, 4, None, 6, 7],
                           [0., 205.] + [0.] * 6),
          "after a join with a mapping: %s" % (test.state(),))
    # The new tool is in the head when what follows fails: the state is
    # that of the join
    for fail in ("after_pickup", "PURGE"):
        test = JoinTest(fail)
        check(test.join() == "failed", "a join whose %s fails" % (fail,))
        check(test.state() == joined and test.mapping.map_tool(0) == 1,
              "after a join whose %s fails: %s" % (fail, test.state()))
        check(test.mapping.join_count == 0, "a join that failed is counted")
    # No join for the tool in the head: nothing changes
    test = JoinTest()
    test.mapping.changer.tool = 2
    check(test.join() is False and test.state() == test.before
          and not test.ran, "a tool without a join")

# A purge_gcode is run once, with the new tool at its temperature: it can
# ask for the temperature, and what it does while it is rendered (a call
# of a python object) is done once (#339).  Without one the waste bin is
# where the new tool purges.
class PurgeTemplate(FakeTemplate):
    def __init__(self, test, script="PURGE"):
        self.test, self.script = test, script
        self.renders = []
    def render(self, context):
        self.renders.append((context['temperature'], context['new_tool'],
                             list(self.test.ran)))
        return self.script if "heated" in self.test.ran else ""

class FakeCleaner:
    def __init__(self, test):
        self.test = test
        self.filament = self.probing_temp = self.probes_at = None
    default_cleaning_temp = 215.
    def get_place(self):
        return "place"
    def return_to_place(self, place):
        check(place == "place", "back to %s" % (place,))
        self.test.ran.append("return")
    def get_status(self, eventtime):
        return {'probing_temp': self.probing_temp}
    def _filament_params(self, tool):
        check(tool == 1, "the filament of tool %s" % (tool,))
        return self.filament
    def _run(self, name):
        # (a sequence or a cleaning: what was set for a probe is over)
        self.probing_temp = None
        self.test.ran.append(name)
        if name == self.test.fail:
            raise Failed(name)
    def run_sequence(self, name):
        self._run(name)
    def prepare_for_probing(self, tool):
        check(tool == 1, "tool %s is cleaned" % (tool,))
        # (two tools with one filament are probed with at one temperature)
        probing = self.probes_at or self.probing_temp or 150.
        self._run("prepare")
        self.test.mapping.changer.heater.target = probing

PURGES = "indx_nozzle_cleaner:purge_position"
CHANGED = ["SAVE_GCODE_STATE", "lift", "UNLOAD", "change"]
BACK = ["return", "G90", "G0", "RESTORE_GCODE_STATE"]

# A join at another temperature than that of the print: what the heater is
# set to, in between what runs ("+": and waited for)
def cold_join(temp, nozzle=215., probing=None, purge=None, fail=None,
              off=False, probes_at=None):
    test = JoinTest(fail)
    mapping = test.mapping
    objects, changer = mapping.printer.objects, mapping.changer
    objects['indx_nozzle_cleaner'] = cleaner = FakeCleaner(test)
    if nozzle is not None:
        cleaner.filament = {'nozzle': nozzle}
    cleaner.probing_temp, cleaner.probes_at = probing, probes_at
    changer.targets[0] = changer.heater.target = temp
    def set_temperature(heater, target, wait=False):
        test.ran.append("%g%s" % (target, "+" * wait))
        heater.target = target
        if wait:
            heater.temp = None
    objects['heaters'].set_temperature = set_temperature
    if off:
        # (switched off by somebody while the nozzle is wiped)
        run_sequence = cleaner.run_sequence
        def switched_off(name):
            run_sequence(name)
            if name == "clean":
                changer.heater.target = 0.
        cleaner.run_sequence = switched_off
    mapping.has_purge_gcode = purge is not None
    mapping.purge_gcode = purge
    if isinstance(purge, OwnTarget):
        purge.changer = changer
    return test, test.join()

# A script of the printer's own that sets a temperature itself: by M104 (the
# heater and what is stored for the tool in the head), or the heater alone
# (SET_HEATER_TEMPERATURE, or TURN_OFF_HEATERS)
# nozzle: what that has when the script is done, if not that.
class OwnTarget(FakeTemplate):
    def __init__(self, script, temp, stored=True, nozzle=None):
        self.script, self.temp, self.stored = script, temp, stored
        self.nozzle = nozzle
    def render(self, context):
        self.changer.heater.target = self.temp
        self.changer.heater.temp = self.nozzle
        if self.stored:
            self.changer.targets[self.changer.tool] = self.temp
        return self.script

# The print has its own temperature after a join, whatever a script of the
# printer has set, and also if it fails then (#487): the heater, and what the
# tool gets at its next pick.  Nothing waits for the nozzle to cool down
# where nothing did before (a colder one: test_cold_nozzle).  One that was
# turned off stays off.
def test_own_temperature():
    for temp, nozzle, heat in (
            (215., 215., "215"), (200., 215., "200"), (175., 215., "175"),
            (120., 240., "120+"), (0., 215., "0")):
        for own in (245., 100.):
            for stored in (True, False):
                for fail in (None, "PURGE"):
                    test, res = cold_join(temp, nozzle, fail=fail,
                                          purge=OwnTarget("PURGE", own,
                                                          stored))
                    what = "%g in the purge_gcode of a print at %g, %s" % (
                        own, temp, fail)
                    changer = test.mapping.changer
                    ran = test.ran[test.ran.index("PURGE") + 1:]
                    check(res == ("failed" if fail else True)
                          and changer.heater.target == temp
                          and changer.targets[1] == temp,
                          "%s: %s, heater %g, stored %s" % (
                              what, res, changer.heater.target,
                              changer.targets[:2]))
                    want = heat.strip("+")
                    if not fail and ("+" in heat or own < temp):
                        want += "+"
                    check(ran == [want] + BACK, "%s: then ran %s"
                          % (what, ran))
        for stored in (True, False):
            for fail in (None, "PURGE"):
                test, res = cold_join(temp, nozzle, fail=fail,
                                      purge=OwnTarget("PURGE", 0., stored))
                changer = test.mapping.changer
                check(res == ("failed" if fail else True)
                      and changer.heater.target == 0.
                      and changer.targets[1] == (0. if stored else temp)
                      and test.ran[-4:] == BACK
                      and test.ran[-5] == "PURGE",
                      "turned off in the purge_gcode of a print at %g, %s:"
                      " heater %g, stored %s, ran %s" % (
                          temp, fail, changer.heater.target,
                          changer.targets[:2], test.ran))
    # The unload_gcode of a join that fails: the old tool prints on after
    # the pause, if it is still in the head.  (In its dock it is off.)
    for fail in ("UNLOAD", "park", "pickup", "lost"):
        for own in (245., 0.):
            test = JoinTest(fail)
            changer = test.mapping.changer
            changer.heater.target = 205.
            unload = test.mapping.unload_gcode = OwnTarget("UNLOAD", own)
            unload.changer = changer
            change_tool = changer._change_tool
            def parks_cold(*args, **params):
                changer.heater.target = 0.
                change_tool(*args, **params)
            changer._change_tool = parks_cold
            check(test.join() == "failed" and test.state() == test.before
                  and changer.heater.target == (
                      205. if fail == "UNLOAD" and own else 0.),
                  "%g in the unload_gcode, %s fails: heater %g, %s"
                  % (own, fail, changer.heater.target, test.state()))
    # Everything is to stop: no heater is set any more
    before = FakePrinter.shutdown, tm.soft_cancel.is_aborting
    for what in ("shutdown", "stop"):
        try:
            if what == "shutdown":
                FakePrinter.shutdown = True
            else:
                tm.soft_cancel.is_aborting = lambda printer: True
            test, res = cold_join(215., purge=OwnTarget("PURGE", 245.),
                                  fail="PURGE")
        finally:
            FakePrinter.shutdown, tm.soft_cancel.is_aborting = before
        check(res == "failed" and test.ran[-1] == "PURGE", "%s: ran %s"
              % (what, test.ran))

# A print does not go on with a nozzle that is clearly colder than it was, as
# a script that wipes without oozing leaves it: its next line would not
# extrude, or too cold.  That is waited for before the way back, whatever the
# heater is set to by then.  A failed join waits for nothing: it is paused.
def test_cold_nozzle():
    for temp, own, nozzle, heat in (
            (215., 120., 120., ["215+"]), (215., 160., 160., ["215+"]),
            (215., 180., 180., ["215+"]), (175., 120., 120., ["175+"]),
            # (the script has put the target back itself, or heats: too late)
            (215., 215., 120., ["215+"]), (215., 245., 150., ["215+"]),
            (215., 215., 211., ["215+"]),
            # (as near as an M109 takes it for there)
            (215., 215., 213., []), (215., 200., 213., ["215"]),
            (215., 215., 230., []), (215., 120., 230., ["215"]),
            # (a print whose nozzle is off)
            (0., 120., 30., ["0"])):
        for fail in (None, "PURGE"):
            test, res = cold_join(temp, fail=fail, purge=OwnTarget(
                "PURGE", own, nozzle=nozzle))
            heater = test.mapping.changer.heater
            what = ("a print at %g whose purge_gcode ends at %g, set to %g"
                    " (%s fails)" % (temp, nozzle, own, fail))
            ran = test.ran[test.ran.index("PURGE") + 1:]
            want = [h.strip("+") for h in heat if h != "%g+" % own]
            check(ran == (want if fail else heat) + BACK
                  and heater.target == temp, "%s: then ran %s, heater %g"
                  % (what, ran, heater.target))
            check(fail or nozzle >= temp - 3.
                  or heater.get_temp(0.)[0] == temp,
                  "%s: goes on at %g" % (what, heater.get_temp(0.)[0]))
    # The same for a sequence of the cleaner that somebody has changed
    for fail in (None, "exit_cleaner"):
        run = FakeCleaner.run_sequence
        def cools(cleaner, name):
            if name == "clean":
                cleaner.test.mapping.changer.heater.temp = 150.
            run(cleaner, name)
        FakeCleaner.run_sequence = cools
        try:
            test, res = cold_join(215., fail=fail)
        finally:
            FakeCleaner.run_sequence = run
        ran = test.ran[test.ran.index("exit_cleaner") + 1:]
        check(ran == ([] if fail else ["215+"]) + BACK,
              "a wipe that cools the nozzle, %s: then ran %s" % (fail, ran))

def test_join_temperatures():
    def purged(*heats):
        return (CHANGED + ["enter_cleaner", heats[0], PURGES, "purge_clean",
                           "clean", "exit_cleaner"] + list(heats[1:]) + BACK)
    for what, params, want in (
            ("at the print temperature", {'temp': 215.}, purged("215+")),
            # (up to 15 C less is a print that is meant to be cooler)
            ("a cooler print", {'temp': 200.}, purged("200+")),
            # After a pick, before the file heats its nozzle
            ("after a pick", {'temp': 175.}, purged("215+", "175")),
            ("after a pick, no known filament",
             {'temp': 175., 'nozzle': None}, purged("175+")),
            # A heater that somebody turned off meanwhile stays off
            ("turned off", {'temp': 175., 'off': True}, purged("215+")),
            # Before the first layer: cleaned as for the probe, and the
            # target of the print again
            ("the bed heats", {'temp': 120.},
             CHANGED + ["prepare", "120"] + BACK),
            ("the bed heats, no known filament",
             {'temp': 120., 'nozzle': None},
             CHANGED + ["prepare", "120"] + BACK),
            ("the bed is probed", {'temp': 180., 'probing': 180.},
             CHANGED + ["prepare", "180"] + BACK),
            ("the bed is probed, the new filament with a colder nozzle",
             {'temp': 180., 'probing': 180., 'probes_at': 150.},
             CHANGED + ["prepare", "180+"] + BACK),
            # (off, as the idle timeout leaves it in a pause)
            ("the nozzle is off", {'temp': 0.},
             CHANGED + ["prepare", "0"] + BACK)):
        test, res = cold_join(**params)
        check(res is True and test.ran == want,
              "%s: %s, ran %s" % (what, res, test.ran))
        check(test.mapping.changer.targets[1] == params['temp'],
              "%s: targets %s" % (what, test.mapping.changer.targets))
    # A purge_gcode of the printer's own gets the temperature that it has
    class Purge(FakeTemplate):
        def render(self, context):
            self.temperature = context['temperature']
            return self.script
    for temp, nozzle, want, after in (
            (215., 215., 215., []), (175., 215., 215., ["175"]),
            (120., 240., 240., ["120+"]), (120., None, 215., ["120+"]),
            (0., 215., 215., ["0"])):
        purge = Purge("PURGE")
        test, res = cold_join(temp, nozzle, purge=purge)
        check(res is True and purge.temperature == want
              and test.ran == CHANGED + ["%g+" % want, "PURGE"] + after + BACK,
              "purge_gcode at %g: %s, ran %s"
              % (temp, purge.temperature, test.ran))
        # (M104 S{temperature} in it sets the target of the tool as well)
        class Heats(Purge):
            def render(self, context):
                changer = self.changer
                changer.targets[changer.tool] = context['temperature']
                return Purge.render(self, context)
        for fail in (None, "PURGE"):
            purge = Heats("PURGE")
            real = tm.IndxToolMapping.do_join
            def do_join(mapping):
                purge.changer = mapping.changer
                return real(mapping)
            tm.IndxToolMapping.do_join = do_join
            try:
                test, res = cold_join(temp, nozzle, purge=purge, fail=fail)
            finally:
                tm.IndxToolMapping.do_join = real
            check(res == ("failed" if fail else True)
                  and test.mapping.changer.targets[1] == temp,
                  "an M104 in the purge_gcode at %g, %s: targets %s"
                  % (temp, fail, test.mapping.changer.targets))

# A purge that fails after the change: first back to the place of the
# print, because the pause that follows takes where the nozzle is for the
# place to go on from.  Not after a shutdown, nor when all is to stop.
def test_join_purge_fails():
    purge = FakeTemplate("PURGE")
    for fail, params, heat in (
            ("enter_cleaner", {'temp': 215.}, []),
            ("purge_clean", {'temp': 215.}, []),
            ("purge_clean", {'temp': 175.}, ["175"]),
            ("exit_cleaner", {'temp': 175.}, ["175"]),
            ("exit_cleaner", {'temp': 215.}, []),
            ("prepare", {'temp': 120.}, ["120"]),
            ("PURGE", {'temp': 215., 'purge': purge}, []),
            ("PURGE", {'temp': 175., 'purge': purge}, ["175"]),
            ("PURGE", {'temp': 120., 'purge': purge}, ["120"])):
        test, res = cold_join(fail=fail, **params)
        ran = test.ran[test.ran.index(fail) + 1:]
        # (the print has its temperature again, before it is paused)
        check(res == "failed" and ran == heat + BACK
              and test.mapping.changer.heater.target == params['temp'],
              "%s fails: %s, then ran %s" % (fail, res, ran))
        check(test.mapping.join_count == 0 and test.mapping.changer.tool == 1
              and test.mapping.map_tool(0) == 1, "%s fails: state" % (fail,))
    before = FakePrinter.shutdown, tm.soft_cancel.is_aborting
    for what in ("shutdown", "stop"):
        try:
            if what == "shutdown":
                FakePrinter.shutdown = True
            else:
                tm.soft_cancel.is_aborting = lambda printer: True
            test, res = cold_join(215., fail="purge_clean")
        finally:
            FakePrinter.shutdown, tm.soft_cancel.is_aborting = before
        check(res == "failed" and test.ran[-1] == "purge_clean",
              "%s: ran %s" % (what, test.ran))

def test_join_purge():
    start = ["SAVE_GCODE_STATE", "lift", "UNLOAD", "change"]
    end = ["G90", "G0", "RESTORE_GCODE_STATE"]
    def make(script, cleaner, configured=True):
        test = JoinTest()
        objects = test.mapping.printer.objects
        objects['heaters'].set_temperature = (
            lambda heater, temp, wait=False: test.ran.append(
                "heated" if wait and temp == 205. else "?"))
        if cleaner:
            objects['indx_nozzle_cleaner'] = FakeCleaner(test)
        test.mapping.purge_gcode = PurgeTemplate(test, script)
        test.mapping.has_purge_gcode = configured
        check(test.join() is True, "a join")
        return test, test.mapping.purge_gcode.renders
    for cleaner in (False, True):
        back = ["return"] if cleaner else []
        for script in ("PURGE", ""):
            # (one that has nothing to do this time is still the printer's
            # own: the waste bin does not take its place)
            what = "purge_gcode '%s', cleaner %s" % (script, cleaner)
            test, renders = make(script, cleaner)
            check(renders == [(205., 1, start + ["heated"])],
                  "%s: rendered %s" % (what, renders))
            check(test.ran == start + ["heated"] + [script] * bool(script)
                  + back + end, "%s: ran %s" % (what, test.ran))
    test, renders = make("", True, configured=False)
    check(not renders and test.ran == start + [
        "enter_cleaner", "heated", PURGES, "purge_clean", "clean",
        "exit_cleaner", "return"] + end,
          "no purge_gcode, with a cleaner: %s" % (test.ran,))
    test, renders = make("", False, configured=False)
    check(not renders and test.ran == start + ["heated"] + end,
          "no purge_gcode, no cleaner: %s" % (test.ran,))

# Whether there is one is read from the configuration
def test_purge_configured():
    class Config:
        def __init__(self, options):
            self.options = options
            self.printer = FakePrinter(None)
            changer = FakeChanger(None, 8)
            changer.set_tool_mapping = lambda mapping: None
            macros = type('Macros', (), {
                'load_template': lambda self, config, option, default:
                FakeTemplate(config.get(option, default))})()
            loaded = {'indx_toolchanger': changer, 'gcode_macro': macros}
            self.printer.load_object = lambda config, name: loaded[name]
            self.printer.objects['gcode'] = type('Gcode', (), {
                'register_command': lambda *args, **params: None})()
        def get_printer(self):
            return self.printer
        def get_name(self):
            return "indx_tool_mapping"
        def get(self, option, default=None):
            return self.options.get(option, default)
        def getfloat(self, option, default, **limits):
            return default
    for text, want in ((None, False), ("", False), ("\n  \n", False),
                       ("{% if False %}G1{% endif %}", True)):
        options = {} if text is None else {'purge_gcode': text}
        mapping = tm.IndxToolMapping(Config(options))
        check(mapping.has_purge_gcode is want, "purge_gcode %r" % (text,))

# A join and the nozzles that the file asked for (M862.1,
# klippy/extras/indx_nozzles.py): the tool that takes over is held
# against what its tool of the file needs
import nozzles_test

def join_with_nozzles(options=None, enabled=False, fail=None):
    printer, nozzles, changer = nozzles_test.make(options)
    test = JoinTest(fail, enabled)
    # M862.1 maps through the mapping of the join
    changer.mapping = test.mapping
    test.mapping.printer.objects['indx_nozzles'] = nozzles
    test.nozzle_printer = printer
    test.run = lambda command, **params: nozzles_test.run(
        printer, command, **params)
    # (the offsets are of these nozzles: no warnings about them)
    test.set_nozzle = lambda tool, **params: test.run(
        "SET_NOZZLE", TOOL=tool, KEEP_OFFSET=1, **params)
    return test

def said(test):
    return "\n".join(test.nozzle_printer.objects['gcode'].messages)

def check_declined(test, what, text):
    check(test.join() is False, what + ": not declined")
    check(test.ran == [], "%s: ran %s" % (what, test.ran))
    check(test.state() == test.before, "%s: %s, was %s"
          % (what, test.state(), test.before))
    check(test.mapping.join_count == 0 and test.mapping.changer.tool == 0,
          what + ": counted, or tool %s" % (test.mapping.changer.tool,))
    check(text in said(test), "%s said '%s'" % (what, said(test)))

def test_join_nozzles():
    joined = (True, [1, None, 2, 3, 4, 5, 6, 7], [0., 205.] + [0.] * 6)
    mismatch = ("Tool 1 nozzle mismatch: the file needs 0.40 mm, but 0.25"
                " mm is installed. It can't take over for tool 0.")
    # Tool 0 has a 0.40 mm nozzle, tool 1 a 0.25 mm one: the file that
    # T0 is checked for at its start does not go on with tool 1.  Nothing
    # moves, nothing is heated, T0 is still tool 0.
    test = join_with_nozzles()
    test.set_nozzle(1, DIAMETER=0.25)
    check(test.run("M862.1", T=0, P=0.4) == "", "the start of the file")
    check_declined(test, "a join to a 0.25 mm nozzle", mismatch)
    check(test.mapping.map_tool(0) == 0, "T0 after a declined join")
    # ... and the runout is left to no_join_gcode, or it is an error (and
    # the runout pauses)
    gcmd = nozzles_test.FakeGcmd("INDX_SPOOL_JOIN")
    try:
        test.mapping.cmd_INDX_SPOOL_JOIN(gcmd)
        check(False, "a declined join is no error")
    except nozzles_test.CommandError as e:
        check(str(e) == "Tool 1 can't take over for tool 0", str(e))
    check(test.ran == [], "a declined INDX_SPOOL_JOIN ran %s" % (test.ran,))
    test.mapping.no_join_gcode = FakeTemplate("M600")
    test.mapping.cmd_INDX_SPOOL_JOIN(gcmd)
    check(test.ran == ["M600"] and gcmd.messages
          == ["Tool 1 can't take over for tool 0"],
          "no_join_gcode: %s, %s" % (test.ran, gcmd.messages))
    check(test.state() == test.before, "after no_join_gcode")
    # With "check: warn" it goes on, and says so; "off" says nothing
    for options, text in (({'check': 'warn'}, "Warning: Tool 1 nozzle"
                           " mismatch: the file needs 0.40 mm, but 0.25 mm is"
                           " installed. It's taking over for tool 0 anyway."),
                          ({'check': 'off'}, "")):
        test = join_with_nozzles(options)
        test.set_nozzle(1, DIAMETER=0.25)
        test.run("M862.1", T=0, P=0.4)
        check(test.join() is True and test.state() == joined,
              "a join with %s: %s" % (options, test.state()))
        check(said(test).endswith(text) and (text or "mismatch"
                                             not in said(test)),
              "a join with %s said '%s'" % (options, said(test)))
    # High flow and an abrasive filament, as the diameter
    test = join_with_nozzles()
    test.set_nozzle(0, HIGH_FLOW=1, HARDENED=1)
    test.run("M862.1", T=0, P=0.4, F=1, A=1)
    check_declined(test, "a join to a plain nozzle", "Tool 1 nozzle mismatch:"
                   " the file needs high flow, hardened (abrasive"
                   " filament), but 0.40 mm is installed.")
    # A spare that fits takes over; so does any tool when the file did not
    # say what it needs, or when a new file is loaded
    for setup in ("fits", "not asked", "new file"):
        test = join_with_nozzles()
        if setup == "fits":
            test.set_nozzle(0, DIAMETER=0.6, HARDENED=1)
            test.set_nozzle(1, DIAMETER=0.6, HARDENED=1, HIGH_FLOW=1)
            test.run("M862.1", T=0, P=0.6, A=1)
        else:
            test.set_nozzle(1, DIAMETER=0.25)
            # (what the file asked of tool 1 is not what T0 needs)
            test.run("M862.1", T=1, P=0.25)
        if setup == "new file":
            test.run("M862.1", T=0, P=0.4)
            test.nozzle_printer.send_event("virtual_sdcard:reset_file")
        check(test.join() is True and test.state() == joined
              and "mismatch" not in said(test),
              "a join (%s): %s, '%s'" % (setup, test.state(), said(test)))
    # A chain 0 -> 1 -> 2: tool 1 fits, tool 2 does not.  T0 goes on with
    # tool 1, and when that runs out as well what T0 needs holds for 2.
    test = join_with_nozzles()
    check(test.mapping.joins.add_join(1, 2), "the second join")
    test.set_nozzle(2, DIAMETER=0.6)
    test.run("M862.1", T=0, P=0.4)
    check(test.join() is True and test.state() == joined, "the first join")
    ran = list(test.ran)
    check(test.join() is False and test.ran == ran
          and test.state() == joined and test.mapping.join_count == 1
          and test.mapping.changer.tool == 1, "the second join: %s, %s"
          % (test.state(), test.ran[len(ran):]))
    check("Tool 2 nozzle mismatch: the file needs 0.40 mm, but 0.60 mm is"
          " installed. It can't take over for tool 1." in said(test),
          "the second join said '%s'" % (said(test),))
    # A mapping that was there before: g-code tool 3 prints with tool 0,
    # 5 with tool 1.  What the file asked of T3, not of T5, holds for
    # tool 1 when it takes over for T3.
    test = join_with_nozzles(enabled=True)
    test.set_nozzle(1, DIAMETER=0.25)
    check(test.run("M862.1", T=3, P=0.4) == ""
          and test.run("M862.1", T=5, P=0.25) == "", "a mapped file")
    check_declined(test, "a join with a mapping", mismatch)
    test = join_with_nozzles(enabled=True)
    test.set_nozzle(0, DIAMETER=0.25)
    test.set_nozzle(1, DIAMETER=0.25)
    test.run("M862.1", T=3, P=0.25)
    test.run("M862.1", T=5, P=0.25)
    check(test.join() is True and test.state()
          == (True, [None, None, 2, 1, 4, None, 6, 7], [0., 205.] + [0.] * 6)
          and "mismatch" not in said(test),
          "a join with a mapping: %s, '%s'" % (test.state(), said(test)))

# A tool whose nozzle was changed since its offsets were measured does not
# take over without a word either: stale_offsets holds for a join as it
# does for the file's M862.1 (#263)
def test_join_stale_offsets():
    joined = (True, [1, None, 2, 3, 4, 5, 6, 7], [0., 205.] + [0.] * 6)
    why = ("Tool 1: its nozzle has been changed since its offsets were"
           " measured.")
    for options, declined, text in (
            ({'stale_offsets': 'error'}, True,
             why + " It can't take over for tool 0. Measure them again"),
            ({}, False, "Warning: " + why + " It's taking over for tool"
             " 0 anyway."),
            ({'stale_offsets': 'off'}, False, "")):
        test = join_with_nozzles(options)
        # (a new nozzle of the same size: its offsets are of the old one)
        test.run("SET_NOZZLE", TOOL=1, DIAMETER=0.4)
        check(test.run("M862.1", T=0, P=0.4) == "", "the start of the file")
        if declined:
            check_declined(test, "a join to a stale tool, %s" % (options,),
                           text)
            continue
        check(test.join() is True and test.state() == joined,
              "a join to a stale tool, %s: %s" % (options, test.state()))
        check((text in said(test)) if text else
              "offsets were measured" not in said(test),
              "%s said '%s'" % (options, said(test)))
    # A nozzle that does not fit (error) on a tool that is stale as well
    # (warn): declined, and the warning does not say that it takes over
    # anyway (#283)
    test = join_with_nozzles()
    test.run("SET_NOZZLE", TOOL=1, DIAMETER=0.25)
    test.run("M862.1", T=0, P=0.4)
    check_declined(test, "a join to a stale tool that does not fit",
                   "Warning: " + why + " Measure them again")
    check("It can't take over for tool 0" in said(test)
          and "anyway" not in said(test),
          "a stale tool that does not fit said '%s'" % (said(test),))
    # A file that asked nothing of its tool (no M862.1): nothing is held
    # against the tool that takes over
    test = join_with_nozzles({'stale_offsets': 'error'})
    test.run("SET_NOZZLE", TOOL=1, DIAMETER=0.4)
    check(test.join() is True and test.state() == joined,
          "a stale tool for a file that asked nothing: %s" % (test.state(),))

# The filament of the next tool: what its sensor sees, and its material held
# against that of the tool that ran out.  Declined as a nozzle that does not
# fit is, before anything moves, and with the reason
class FakeSensors:
    state = "ok"
    def __init__(self):
        self.gcode = types.SimpleNamespace(
            register_mux_command=lambda *args, **kwargs: None)
        self.sensors = [indx_filament_sensors.ToolSensor(self, i)
                        for i in range(8)]
        for sensor in self.sensors:
            sensor.note_raw(indx_filament_sensors.RAW_HAS_FILAMENT, False)
    is_empty = indx_filament_sensors.IndxFilamentSensors.is_empty

def with_filament(loaded=(), raw=None, fail=None, **settings):
    test = JoinTest(fail)
    material = object.__new__(filaments.Filaments)
    material.tools, material.old_names = 8, {}
    material.overrides = {name: values for name, values in settings.items()}
    material.loaded = [filaments.NONE] * 8
    material.loaded[:len(loaded)] = loaded
    sensors = FakeSensors()
    if raw is not None:
        for i in range(indx_filament_sensors.DEBOUNCE):
            sensors.sensors[1].note_raw(raw, False)
    test.mapping.printer.objects.update({
        'filaments': material, 'indx_filament_sensors': sensors})
    return test, sensors

def test_join_filament():
    raws = indx_filament_sensors
    none, other = "its sensor sees no filament", "it has %s, and tool 0 had %s"
    def declined(what, test, why):
        test.mapping.cmd_INDX_SPOOL_JOIN = types.MethodType(
            tm.IndxToolMapping.cmd_INDX_SPOOL_JOIN, test.mapping)
        want = "Tool 1 can't take over for tool 0: " + why
        for script in ("", "M600"):
            test.mapping.no_join_gcode = FakeTemplate(script)
            gcmd = nozzles_test.FakeGcmd("INDX_SPOOL_JOIN")
            said = gcmd.messages
            try:
                test.mapping.cmd_INDX_SPOOL_JOIN(gcmd)
            except nozzles_test.CommandError as e:
                said = [str(e)]
            check(said == [want], "%s, '%s': said %s" % (what, script, said))
            check(test.ran == [script] * bool(script)
                  and test.state() == test.before
                  and test.mapping.join_count == 0
                  and test.mapping.changer.tool == 0,
                  "%s, '%s': ran %s" % (what, script, test.ran))
    def taken(what, test):
        test.mapping.cmd_INDX_SPOOL_JOIN(
            nozzles_test.FakeGcmd("INDX_SPOOL_JOIN"))
        check(test.mapping.changer.tool == 1 and test.mapping.join_count == 1,
              "%s: ran %s" % (what, test.ran))
    # What the sensor of the next tool says
    declined("no filament", with_filament(
        ("PLA", "PLA"), raws.RAW_NO_FILAMENT)[0], none)
    declined("no filament, and nothing is known of it", with_filament(
        (), raws.RAW_NO_FILAMENT)[0], none)
    test, sensors = with_filament(("PLA", "PLA"), raws.RAW_NO_FILAMENT)
    sensors.sensors[1].enabled = False
    taken("a sensor that is off", test)
    # (what it said before it was not read any more)
    for state in ("startup", "startup_only", "no_answer"):
        test, sensors = with_filament(("PLA", "PLA"), raws.RAW_NO_FILAMENT)
        sensors.state = state
        taken("sensors that are not read (%s)" % (state,), test)
    # (a printer that knows of fewer tools than it has docks)
    test, sensors = with_filament(("PLA", "PETG"), raws.RAW_NO_FILAMENT)
    del sensors.sensors[1:]
    test.mapping.printer.objects['filaments'].tools = 1
    taken("a tool without a sensor or a material", test)
    for raw in set(raws.stock_extension.FILAMENT_SENSOR_STATES) - {
            raws.RAW_NO_FILAMENT, raws.RAW_HAS_FILAMENT}:
        # (also one that saw none the last time that it was read)
        test, sensors = with_filament(("PLA", "PLA"), raws.RAW_NO_FILAMENT)
        sensors.sensors[1].note_raw(raw, False)
        taken("a sensor without a reading (%s)"
              % (sensors.sensors[1].state,), test)
    test, sensors = with_filament(("PLA", "PLA"), raws.RAW_NO_FILAMENT)
    sensors.sensors[1].note_raw(raws.RAW_NO_FILAMENT, None)
    taken("a sensor that is not calibrated", test)
    # Its material
    for ran_out, following in (("PLA", "PETG"), ("PLA", "PLA-CF"),
                               ("TPU", "PETG"), ("PC", "PCTG"),
                               ("MINE", "PLA")):
        declined("%s for %s" % (following, ran_out), with_filament(
            (ran_out, following))[0], other % (following, ran_out))
    for loaded in (("PLA", "PLA"), ("MINE", "MINE"), ("PLA", "---"),
                   ("---", "PETG"), ("---", "---"), ("TPU", "FLEX"),
                   ("FLEX", "TPE"), ("TPU", "TPE"), ("NYLON", "PA")):
        taken("%s for %s" % (loaded[1], loaded[0]), with_filament(loaded)[0])
    # (another name, and this printer has another temperature for it)
    for field in ("nozzle", "bed"):
        test = with_filament(("FLEX", "TPU"), TPU={field: 111})[0]
        declined("TPU with a %s of its own" % (field,), test,
                 other % ("TPU", "FLEX"))
    taken("TPU with a fan of its own",
          with_filament(("FLEX", "TPU"), TPU={'mvs': 1.})[0])
    # A chain 0 -> 1 -> 2: held against the tool that ran out, and not
    # against the one that the file names
    for third, why in (("PETG", None), ("PLA", "it has PLA, and tool 1 had"
                                               " PETG")):
        test = with_filament(("---", "PETG", third))[0]
        check(test.mapping.joins.add_join(1, 2), "the second join")
        taken("the first of two", test)
        ran = list(test.ran)
        check(test.join() is (why is None) and test.mapping.declined_for == why
              and (why is None or test.ran == ran), "the second of two: %s"
              % (test.mapping.declined_for,))
    # A nozzle that is only warned of: it does not take over, and nothing
    # says that it does
    for options, params in (({}, {'DIAMETER': .4}),
                            ({'check': "warn"}, {'DIAMETER': .25})):
        for loaded, raw in ((("PLA", "PETG"), None),
                            (("PLA", "PLA"), raws.RAW_NO_FILAMENT),
                            (("PLA", "PLA"), None)):
            test = join_with_nozzles(options)
            test.run("SET_NOZZLE", TOOL=1, **params)
            test.run("M862.1", T=0, P=0.4)
            test.mapping.printer.objects.update({
                name: o for name, o in with_filament(loaded, raw)[
                    0].mapping.printer.objects.items()
                if name in ("filaments", "indx_filament_sensors")})
            joins = test.join()
            check(joins == (loaded[0] == loaded[1] and raw is None)
                  and "Warning: Tool 1" in said(test)
                  and ("anyway" in said(test)) == joins
                  and "can't take over" not in said(test), "%s, %s: %s, %s"
                  % (options, loaded, joins, said(test)))
    # A nozzle that does not fit is what is said, and the reason before is
    # not that of a join that comes later
    test = with_filament(("PLA", "PETG"))[0]
    printer, nozzles, changer = nozzles_test.make(None)
    nozzles.check_join = lambda *args: False
    test.mapping.printer.objects['indx_nozzles'] = nozzles
    check(test.join() is False and test.mapping.declined_for is None,
          "a nozzle: %s" % (test.mapping.declined_for,))
    nozzles.check_join = lambda *args: True
    check(test.join() is False and test.mapping.declined_for, "its filament")
    test.mapping.joins.reset()
    check(test.join() is False and test.mapping.declined is None
          and test.mapping.declined_for is None, "no join at all")
    # A printer without these sections
    test = JoinTest()
    check(test.join() is True, "without sensors and [filaments]")

if __name__ == "__main__":
    test_mapper()
    print("ok   tool mapping")
    test_joins()
    print("ok   spool joins")
    test_kept()
    print("ok   the mapping of a print that starts later")
    test_join_hands_on()
    print("ok   no spool join while somebody has a hand at the tool")
    test_join_failures()
    print("ok   a spool join that fails before the new tool is in the head")
    test_join_after_its_print()
    test_join_exchanged()
    print("ok   a spool join, and one that fails after the exchange")
    test_join_purge()
    test_purge_configured()
    print("ok   the purge of a spool join runs once, at its temperature")
    test_join_temperatures()
    print("ok   a spool join before the first layer, and right after a pick")
    test_own_temperature()
    print("ok   the temperature after a script that has set its own")
    test_cold_nozzle()
    print("ok   a print goes on once its nozzle is as hot as it was")
    test_join_purge_fails()
    print("ok   a spool join whose purge fails goes back to the print")
    test_join_nozzles()
    print("ok   a spool join holds the new tool against the file's nozzles")
    test_join_stale_offsets()
    print("ok   a spool join holds the new tool against stale offsets")
    test_join_filament()
    print("ok   a spool join looks at the filament of the new tool")
