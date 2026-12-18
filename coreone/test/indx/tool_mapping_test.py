#!/usr/bin/env python3
# Tests of the tool mapping and of the spool joins
# (klippy/extras/indx_tool_mapping.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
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

class FakeCommand:
    error = Refused
    def __init__(self, **params):
        self.params = params
    def get_int(self, name, default=None, minval=None, maxval=None):
        return self.params.get(name, default)

def test_kept():
    mapping = tm.IndxToolMapping.__new__(tm.IndxToolMapping)
    mapping.mapper = tm.ToolMapper(8)
    mapping.joins = tm.SpoolJoin(8)
    mapping.join_count = 0
    mapping.kept = None
    run = lambda **params: mapping.cmd_INDX_TOOL_MAPPING(FakeCommand(**params))
    state = lambda: mapping.get_status(0.)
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
    run(KEEP=1)
    check(state()['kept'], "noted")
    # Somebody maps for another print meanwhile
    mapper.reset()
    mapping.joins.reset()
    check(mapper.set_mapping(5, 0) and mapping.joins.add_join(6, 7),
          "other mappings")
    run(RESTORE=1)
    now = state()
    check(now['enabled'] and now['gcode_to_tool'] == table
          and now['joins'] == [[3, 4]] and not now['kept'],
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
    check(mapper.set_mapping(0, 7), "a mapping")
    mapper.set_enable(True)
    run(RESTORE=1)
    check(not state()['enabled']
          and state()['gcode_to_tool'] == list(range(8)), "nothing mapped")

if __name__ == "__main__":
    test_mapper()
    print("ok   tool mapping")
    test_joins()
    print("ok   spool joins")
    test_kept()
    print("ok   the mapping of a print that starts later")
