#!/usr/bin/env python3
# Where the head goes with the lines of a host (OctoPrint and others), with the
# real moves of klippy: a line whose end comes only in a pause (#497), and a
# move that is refused on its way (#498).
#
# With klippy's own reactor (in a time of its own), g-code, reader, pause,
# moves and arcs, on the machine of wait_end_test.py, and a toolhead that has
# the travel of the printer and notes each move.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import wait_end_test as base
from wait_end_test import check
from extras import gcode_arcs, gcode_move

HEAT = base.HEAT
TARGET = 215.
PARK = (125., 190.)
LOW, HIGH = (0., -29., -5.), (262., 220., 270.)

class Toolhead(base.FakeToolhead):
    is_cold = False
    def __init__(self, m, pos):
        base.FakeToolhead.__init__(self, m.reactor)
        self.m, self.pos, self.moves = m, list(pos), []
    def get_position(self):
        return list(self.pos)
    def move(self, newpos, speed):
        for low, value, high in zip(LOW, newpos, HIGH):
            if not low <= value <= high:
                raise self.m.gcode.error("Move out of range")
        if self.is_cold and newpos[3] != self.pos[3]:
            raise self.m.gcode.error("Extrude below minimum temp")
        self.pos[:] = newpos
        self.moves.append((self.m.resume.is_paused, tuple(
            [round(p, 3) for p in newpos])))
    def get_extra_axes(self):
        return [None, None, None]

# A printer that prints what a host sends, from this place on
def make(pos):
    m, tc, peer = base.host_machine()
    for name in ("G1", "MARK"):
        m.gcode.register_command(name, None)
    m.gcode.register_command("MARK", lambda gcmd: m.moved.append(
        gcmd.get_commandline()))
    m.head = m.objects['toolhead'] = tc.toolhead = Toolhead(m, pos)
    config = base.FakeConfig(m.printer, "gcode_arcs", resolution=.1)
    m.objects['gcode_move'] = gcode_move.GCodeMove(config)
    m.arcs = gcode_arcs.ArcSupport(config)
    m.gcode.register_command("HOST_PRINT", tc.cmd_HOST_PRINT)
    # The macro of a client: it parks the head
    pause = m.gcode.ready_gcode_handlers["PAUSE"]
    def macro(gcmd):
        pause(gcmd)
        m.gcode.run_script_from_command(
            "SAVE_GCODE_STATE NAME=parks\nG90\nG1 X%.0f Y%.0f F9000\n"
            "RESTORE_GCODE_STATE NAME=parks" % PARK)
    m.gcode.ready_gcode_handlers["PAUSE"] = macro
    m.tc, m.peer = tc, peer
    return m

def write(m, when, data):
    m.at(when, lambda: m.peer.sock.sendall(data.encode()))
def said(m):
    return "\n".join(m.said).split("\n")
def screen(m, script):
    try:
        m.resume.run_sent(script)
    except base.klippy_gcode.CommandError:
        pass

######################################################################
# A line whose end comes late (#497)
######################################################################

# The end of a line that has begun comes while the pause waits for it: the
# line is one of those before the pause
def test_end_of_a_line():
    for when in (2.11, 2.35, 2.60, 4.0):
        for line in ("G1 X120 E1 F1200", "N7 G1 X120 E1 F1200 ; there"):
            what = "%s, its end at %.2f" % (line, when)
            m = make([100., 80., 5., 0.])
            write(m, 2.10, line[:9])
            write(m, 2.105, line[9:])
            m.at(2.30, lambda: screen(m, "PAUSE JOB=1"))
            write(m, when, "\n")
            m.at(6., lambda: screen(m, "RESUME JOB=1"))
            write(m, 7., "G1 X130 E2\n")
            m.run(8.)
            place = (120., 80., 5., 1.)
            check(m.head.moves == [
                (False, place), (True, PARK + place[2:]), (True, place),
                (False, (130., 80., 5., 2.))],
                  "%s: %s" % (what, m.head.moves))
            check(said(m).count("ok") == 2 and "ok" not in m.said[:1]
                  and m.tc.current_job() == (1, "host", "printing")
                  and not [s for s in said(m) if s.startswith("!!")],
                  "%s: said %s" % (what, said(m)))
    print("ok   a pause waits for the end of a line that has begun")

# An end that doesn't come in time holds up no pause.  In the pause that line
# would run where the head is parked: the print can't go on without it
def test_late_end():
    after = ("G1 X130 E2", "MARK")
    m = make([100., 80., 5., 0.])
    write(m, 2.05, HEAT + "\n")
    write(m, 2.10, "G1 X120 E1 F1200")
    m.at(2.30, lambda: screen(m, "PAUSE JOB=1"))
    paused = []
    m.at(5.6, lambda: paused.append((m.resume.is_paused, m.tc.current_job(),
                                     list(m.head.moves))))
    write(m, 7., "\n" + "\n".join(after) + "\n")
    m.at(8., lambda: screen(m, "RESUME JOB=1"))
    m.run(9.)
    parked = [(True, PARK + (5., 0.))]
    check(paused == [(True, (1, "host", "paused"), parked)],
          "a pause with a line that has no end: %s" % (paused,))
    check(m.head.moves == parked and not m.moved
          and m.tc.current_job()[2] == "none" and not m.nozzle.target_temp,
          "a line that ends in a pause: %s, ran %s, %s, target %.0f"
          % (m.head.moves, m.moved, m.tc.current_job(), m.nozzle.target_temp))
    # (each line has its answer, and the host is told why, and once)
    text = said(m)
    check(text.count("ok") == 4
          and len([s for s in text if s.startswith("!!")
                   and "'G1 X120 E1 F1200'" in s]) == 1
          and len([s for s in text if "action:cancel" in s]) == 1,
          "a line that ends in a pause: said %s" % (text,))
    # Resumed by then, it runs at its place in the print
    m = make([100., 80., 5., 0.])
    write(m, 2.10, "G1 X120 E1 F1200")
    m.at(2.30, lambda: screen(m, "PAUSE JOB=1"))
    m.at(6., lambda: screen(m, "RESUME JOB=1"))
    write(m, 7., "\nG1 X130 E2\n")
    m.run(8.)
    check(m.head.moves == parked + [
        (True, (100., 80., 5., 0.)), (False, (120., 80., 5., 1.)),
        (False, (130., 80., 5., 2.))]
          and m.tc.current_job() == (1, "host", "printing"),
          "its end after the pause: %s, %s" % (m.head.moves, said(m)))
    # What a host says about the pause, or asks for, runs whenever it ends.
    # So does what somebody types at a printer that prints nothing
    for line, state in (("M105", "paused"), ("HOST_PRINT STATE=end", "none"),
                        ("N5 HOST_PRINT STATE=pause", "paused"),
                        ("MARK", "none")):
        m = make([100., 80., 5., 0.])
        if line == "MARK":
            m.tc._end_host_print()
        write(m, 2.10, line)
        m.at(2.30, lambda: screen(m, "PAUSE"))
        write(m, 7., "\n")
        m.run(8.)
        check(said(m).count("ok") == 1 and m.tc.current_job()[2] == state
              and m.moved == [l for l in (line,) if "HOST" not in l]
              and not [s for s in said(m) if s.startswith("!!")],
              "%s ends in the pause: %s, %s, said %s"
              % (line, m.moved, m.tc.current_job(), said(m)))
    print("ok   a line that ends in a pause never runs from the park position")

######################################################################
# A move that is refused on its way (#498)
######################################################################

# The mesh of a bed: a move is cut into pieces
class Mesh:
    def __init__(self, head):
        self.head = head
    def get_position(self):
        return self.head.get_position()
    def move(self, newpos, speed):
        start = self.head.get_position()
        for i in range(1, 11):
            self.head.move([s + (n - s) * i / 10. for s, n
                            in zip(start, newpos)], speed)

def test_refused_move():
    behind = "G1 X175 F1200\nMARK\nM105\n"
    for line, start, mesh, stops in (
            # (at the edge, and back into the work area: its end is in there)
            ("G3 X245 Y120 I0 J20 F1200", (245., 80.), False, True),
            ("G2 X245 Y80 I0 J-20 F1200", (245., 120.), False, True),
            ("G3 X245 Y120 I0 J20 E2 F1200", (245., 80.), False, True),
            ("N3 g3 x245 y120 i0 j20", (245., 80.), False, True),
            # The first piece is refused, or all of it
            ("G3 X262 Y120 I0 J20 F1200", (262., 80.), False, False),
            ("G2 X245 Y120 R20", (245., 80.), False, False),
            ("G1 X264 F1200", (245., 80.), False, False),
            ("G1 X264 F1200", (262., 80.), True, False),
            ("G1 X1-2", (245., 80.), False, False),
            # A straight move, of which the mesh has made a part
            ("G1 X264 F1200", (245., 80.), True, True)):
        what = "%s from X%.0f%s" % (line, start[0], ", mesh" if mesh else "")
        m = make(list(start) + [5., 0.])
        if mesh:
            m.objects['gcode_move'].set_move_transform(Mesh(m.head))
        write(m, 2.1, HEAT + "\n")
        write(m, 2.2, line + "\n" + behind)
        m.run(4.)
        text, place = said(m), tuple(m.head.pos[:2])
        errors = [s for s in text if s.startswith("!!")]
        check(len(errors) == 1 and text.count("ok") == 5, "%s: said %s"
              % (what, text))
        if stops:
            check(m.head.moves and place != start and place[0] > 246.
                  and m.moved == ["M105"] and not m.nozzle.target_temp
                  and m.tc.current_job()[2] == "none"
                  and len([s for s in text if "action:cancel" in s]) == 1,
                  "%s: at %s, ran %s, target %.0f, %s, said %s"
                  % (what, place, m.moved, m.nozzle.target_temp,
                     m.tc.current_job(), text))
        else:
            check([move[:2] for paused, move in m.head.moves][-1:]
                  == [(175., start[1])] and m.moved == ["MARK", "M105"]
                  and m.nozzle.target_temp == TARGET
                  and m.tc.current_job() == (1, "host", "printing")
                  and not [s for s in text if "action:" in s],
                  "%s: moves %s, ran %s, %s, said %s" % (
                      what, m.head.moves[-2:], m.moved, m.tc.current_job(),
                      text))
    print("ok   a move that is refused on its way stops the print of a host")

# What else a line that fails may leave behind: the next lines would go
# somewhere else, though the head is where it was.  And a relative move that
# is refused is missing from the way
def test_modes_of_a_failed_line():
    for line, before, stops in (
            ("MODES S=G91", "", True), ("MODES S=G90", "G91", True),
            ("MODES S=M83", "", True), ('MODES S="G92 X0"', "", True),
            ('MODES S="G92 E5"', "", True),
            ('MODES S="SET_GCODE_OFFSET Z=1"', "", True),
            ("MODES S=G90", "", False), ("MODES S=M82", "", False),
            # (E is a length then, and its zero is of no account)
            ('MODES S="G92 E5"', "M83", False),
            # (filament that was fed in between, and a flow: the number of E
            # stays what it was)
            ('MODES S="SAVE_GCODE_STATE NAME=x|M83|G1 E3|'
             'RESTORE_GCODE_STATE NAME=x"', "G92 E9.9", False),
            ('MODES S="M221 S95"', "G1 X199 E9.9", False),
            ('MODES S="M221 S95|G92 E0"', "G1 X199 E9.9", True),
            # (both, one after the other: that is no G92 either)
            ('MODES S="M221 S95|M83|G1 E-1|M82"', "G1 X199 E9.9", False),
            ('MODES S="SAVE_GCODE_STATE NAME=x|M83|G1 E3|'
             'RESTORE_GCODE_STATE NAME=x|M83|G1 E-1|M82"', "G92 E9.9", False),
            ('MODES S="M83|G1 E-1|M82|G92 E5"', "G1 X199 E9.9", True),
            # (refused as a whole, as a jog too far is)
            ("G1 X264 F1200", "G91\nG1 X-1", False),
            ("N4 g1 x-400", "G91\nG1 X-1", False),
            ("G1 X264 F1200", "G91\nG1 X-1\nG90", False),
            ("NOSUCH", "G91\nG1 X-1", False)):
        what = "%s after '%s'" % (line, before)
        m = make([200., 80., 5., 0.])
        def modes(gcmd):
            m.gcode.run_script_from_command(
                gcmd.get('S').replace("|", "\n"))
            raise gcmd.error("a step that fails")
        m.gcode.register_command("MODES", modes)
        write(m, 2.1, HEAT + "\n" + (before and before + "\n"))
        write(m, 2.2, line + "\nG1 X5 F1200\nMARK\nM105\n")
        moves = []
        m.at(2.15, lambda: moves.extend(m.head.moves))
        m.run(4.)
        text = said(m)
        check(text.count("ok") == 5 + len(before.splitlines()),
              "%s: said %s" % (what, text))
        if stops:
            check(len(m.head.moves) == len(moves) + line.count("G1 E")
                  and m.moved == ["M105"]
                  and m.tc.current_job()[2] == "none"
                  and not m.nozzle.target_temp
                  and len([s for s in text if "action:cancel" in s]) == 1,
                  "%s: moves %s, ran %s, %s, said %s" % (
                      what, m.head.moves, m.moved, m.tc.current_job(), text))
        else:
            check(len(m.head.moves) == len(moves) + 1 + line.count("G1 E")
                  and m.moved == ["MARK", "M105"]
                  and m.tc.current_job() == (1, "host", "printing"),
                  "%s: moves %s, ran %s, %s, said %s" % (
                      what, m.head.moves, m.moved, m.tc.current_job(), text))
    print("ok   a line that fails and leaves another mode stops the print")

# A pause that a host has told nobody of: for klippy its print runs.  Its
# buttons for a jog and for filament send lines of their own, and one that is
# refused is no end of the print.  The next lines count as they did
def test_jog_in_a_pause_of_the_host():
    for mesh in (False, True):
        jog_in_a_pause_of_the_host(mesh)
    print("ok   a jog that is refused in a pause of the host ends no print")
def jog_in_a_pause_of_the_host(mesh):
    for button, told in ((["G91", "G0 X200 F6000", "G90"], "Move out"),
                         (["G91", "M83", "G1 E5 F300", "M82", "G90"],
                          "Extrude"),
                         (["G91", "G0 X-9", "G90"] * 2
                          + ["G91", "G0 X-99", "G90"], "Move out")):
        for at_once in (True, False):
            m = make([100., 80., 5., 0.])
            # (it makes a part of a jog that leads too far)
            if mesh:
                m.objects['gcode_move'].set_move_transform(Mesh(m.head))
            write(m, 2.1, HEAT + "\nG1 X110 E1 F3000\n")
            m.at(3., lambda: setattr(m.head, 'is_cold', True))
            if at_once:
                write(m, 3.1, "".join(line + "\n" for line in button))
            else:
                for i, line in enumerate(button):
                    write(m, 3.1 + i * .1, line + "\n")
            m.at(5., lambda: setattr(m.head, 'is_cold', False))
            write(m, 5.1, "G1 X129 Y80 E2 F3000\n")
            m.run(6.)
            text = said(m)
            check(len([s for s in text if s.startswith("!! " + told)]) == 1
                  and not [s for s in text if "action:" in s]
                  and m.tc.current_job() == (1, "host", "printing")
                  and m.nozzle.target_temp == TARGET
                  and m.head.pos == [129., 80., 5., 2.],
                  "%s, at once %s, mesh %s: %s, target %s, at %s, said %s" % (
                      button, at_once, mesh, m.tc.current_job(),
                      m.nozzle.target_temp, m.head.pos, text))

# What the host has sent behind it: to switch a heater off is right in every
# stop, and to switch one on is not
def test_heaters_off_behind_it():
    m = make([245., 80., 5., 0.])
    ran = []
    for name in ("M104", "M140"):
        handler = m.gcode.ready_gcode_handlers.get(name)
        m.gcode.register_command(name, None)
        m.gcode.register_command(name, lambda gcmd: ran.append(
            gcmd.get_commandline()))
    # (without a temperature it is one of 0)
    behind = ["M104 S0", "M140 S0", "N9 m104 t0 s0.0", "M104", "M104 S200",
              "M140 S60", "M104 S", "M104 S-5", "M104 S0 S200"]
    write(m, 2.1, "MARK\n")
    write(m, 2.2, "G3 X245 Y120 I0 J20 F1200\n" + "\n".join(behind) + "\n")
    m.run(4.)
    check(said(m).count("ok") == 2 + len(behind)
          and [l for l in behind if l in ran] == behind[:4],
          "behind a stop ran %s, said %s" % (ran, said(m)))
    print("ok   a heater is switched off behind a line that has failed")

# A line without a command, or one that is about the pause, may end as late as
# it likes: the print goes on
def test_late_end_of_no_step():
    for line in ("; a comment", "N7", "  ", "M601", "M105 ; there"):
        m = make([100., 80., 5., 0.])
        m.gcode.register_command("M601", lambda gcmd: None)
        write(m, 2.10, line)
        m.at(2.30, lambda: screen(m, "PAUSE JOB=1"))
        write(m, 7., "\n")
        m.at(8., lambda: screen(m, "RESUME JOB=1"))
        write(m, 9., "G1 X130 E2\n")
        m.run(10.)
        text = said(m)
        check(m.tc.current_job() == (1, "host", "printing")
              and m.head.moves[-1] == (False, (130., 80., 5., 2.))
              and not [s for s in text if s.startswith("!!")
                       or "action:cancel" in s],
              "'%s' ends in the pause: %s, %s, said %s"
              % (line, m.tc.current_job(), m.head.moves, text))
    # One that has begun long before the pause is not waited for: its host has
    # stopped to write
    m = make([100., 80., 5., 0.])
    write(m, 2.10, "G1 X120")
    begun = []
    m.at(9., lambda: screen(m, "PAUSE JOB=1"))
    m.at(9.3, lambda: begun.append(m.resume.is_paused))
    m.run(13.)
    check(begun == [True], "a line of 7s ago holds up the pause")
    print("ok   the late end of a line that is no step")

if __name__ == '__main__':
    base.logging.disable(base.logging.CRITICAL)
    test_end_of_a_line()
    test_late_end()
    test_late_end_of_no_step()
    test_refused_move()
    test_modes_of_a_failed_line()
    test_jog_in_a_pause_of_the_host()
    test_heaters_off_behind_it()
    print("PASSED")
