#!/usr/bin/env python3
# Tests of _PRINT_CHECK (coreone/macros/screen.cfg): the first line of a
# script of a screen that is for one print.  With the real pause, virtual SD
# card and tool changer, in every state that waiting_states_test.py finds, and
# in what becomes of each of them when something else happens meanwhile: a
# script goes on only in the state that it names, and what is behind a line
# that is refused is not run.  A cancel that waits for its turn is in here
# too, and a heat break fan that stands still.  And which pause of a print it
# is, however that was paused and went on.
#
# Copyright (C) 2026  coreone-firmware contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections, itertools, logging, os, sys, tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import number_params_test as numbers
import waiting_states_test as waiting

check = waiting.check
STATES = ("PRINTING", "PAUSE", "M25")
OVER = "That print is already over, so nothing was done"
OTHER = "Another print has started since, so nothing was done"
BEGUN = "A print has started since, so nothing was done"
CANCELED = "The print is being canceled, so nothing was done"
PAUSED_AGAIN = ("The print went on and was paused again since, so nothing was"
                " done")
NO_PRINT = "No print is running or paused, so nothing was done"

# Sends the check with a command behind it.  Returns why it was refused
def ask(world, params):
    before = repr(world.save()[1:])
    error, sent = world.send("_PRINT_CHECK %s\nM104 S99" % (params,),
                             run=False)
    lines = [str(s) for s in sent]
    check(lines == ([] if error else ["M104 S99"]), "%s: %s, and sent %s"
          % (params, error, lines))
    if error:
        check(repr(world.save()[1:]) == before, "%s has changed something"
              % (params,))
    world.status['extruder']['target'] = 0.
    # (klippy puts the name of the macro in front)
    return error and error.split("CommandError: ")[-1].strip()

# How the print stands, by what the modules themselves have (the macro reads
# their status)
def find_state(world):
    m = world.machine
    job, state = world.changer.current_job(False)[1:]
    if state == "none":
        return None, "none"
    # (whose pause it is where there was no print yet is for the pause to say:
    # that of a host that tells of its print only now, or of nobody)
    gone = (world.is_print_gone() if world.state.paused is not None
            else m.pr.is_print_gone(look=False))
    if m.pr.is_paused and not gone:
        return state, "PAUSE"
    # (a file that M25 has stopped: open, and not read)
    if (m.sd.current_file is not None and not m.sd.is_active()
        and m.stats.state == "paused"):
        return state, "M25"
    return state, "PRINTING"

def says_state(state, now):
    if now == "PAUSE" or now == "M25":
        return "The print is paused with %s now, so nothing was done" % (now,)
    if state == "printing":
        return "The print isn't paused anymore, so nothing was done"
    return ("The print is paused by the computer that sends it, so nothing"
            " was done")

# The states that waiting_states_test.py has, and what each of them is after
# something else that may happen meanwhile (a host that pauses its print...)
def get_states(world, idle):
    states, seen = waiting.find_states(world, idle)[0], set()
    for state in list(states):
        for line, how in [(None, None)] + waiting.MEANWHILE:
            world.restore(state.saved)
            if line is not None:
                world.send(line, how)
            key = waiting.get_key(world) + find_state(world)
            if key not in seen:
                seen.add(key)
                yield " / ".join(state.way + (line,) * (line is not None)
                                 ), world.save()

def test_every_state(world, idle):
    found = collections.Counter()
    for way, saved in get_states(world, idle):
        world.restore(saved)
        job = world.changer.get_status(0.)['job']
        there, now = find_state(world)
        found[there, now] += 1
        def asks(params, want):
            world.restore(saved)
            world.status['extruder']['target'] = 0.
            got = ask(world, params)
            check(got == want, "%s: %s: '%s' and not '%s'"
                  % (way, params, got, want))
        asks("JOB=none", there and BEGUN)
        asks("job=NONE", there and BEGUN)
        asks("", None)
        asks("FAN=0", None)
        for other in (job - 1, job + 1, -1, "%d.0" % (job,), "''", "x",
                      "0%d" % (job,)):
            asks("JOB=%s" % (other,), OTHER if there else OVER)
        asks("JOB=%d" % (job,), None if there else OVER)
        for count in range(1, 4):
            for names in itertools.combinations(STATES, count):
                want = None
                if not there:
                    want = OVER
                elif now not in names:
                    want = says_state(there, now)
                asks("JOB=%d STATE=%s" % (job, ",".join(names)), want)
                asks('STATE=" %s "' % (" , ".join(names).lower(),),
                     want if there else "No print is running or paused, so"
                     " nothing was done")
        # (a word that this version does not know is no state that it has)
        for word in ("ELSE", "PAUSED", "PAUSE|M25", "M2", "PRINT"):
            asks("JOB=%d STATE=%s" % (job, word), OVER if not there
                 else says_state(there, now))
        asks("JOB=%d STATE=''" % (job,), OVER if not there
             else says_state(there, now))
        # Which pause it is
        pause = world.changer.get_status(0.)['pause']
        for other in (pause, pause - 1, pause + 1, "%d.0" % (pause,), "''",
                      "x", "0%d" % (pause,)):
            want = PAUSED_AGAIN if other != pause else None
            if there != "paused":
                want = says_state(there, now) if there else NO_PRINT
            asks("PAUSE=%s" % (other,), want)
            asks("JOB=%d PAUSE=%s" % (job, other), want if there else OVER)
            asks("STATE=PAUSE PAUSE=%s" % (other,), want if now == "PAUSE"
                 else says_state(there, now) if there else NO_PRINT)
    want = {(None, "none"), ("printing", "PRINTING"), ("paused", "PAUSE"),
            ("paused", "M25"), ("paused", "PRINTING")}
    check(set(found) == want, "the states that were found: %s" % (found,))
    print("ok   in %d states: %s" % (sum(found.values()), ", ".join(
        ["%d %s" % (n, now) for (there, now), n in sorted(
            found.items(), key=str)])))

# A cancel that a screen has sent, and that has not run yet: of that print,
# and of the one before
def test_cancel(world, idle):
    world.restore(idle)
    world.send("SDCARD_PRINT_FILE FILENAME=good.gcode", run=False)
    job = world.changer.get_status(0.)['job']
    requests = world.machine.pr.__dict__
    for canceled, want in ((job, CANCELED), (job - 1, None), (job + 8, None),
                           (None, None)):
        requests['requests'] = [("CANCEL_PRINT", canceled), ("PAUSE", job)]
        for params in ("JOB=%d", "JOB=%d STATE=PRINTING", "JOB=%d FAN=0"):
            got = ask(world, params % (job,))
            check(got == want, "a cancel of %s, %s: %s"
                  % (canceled, params % (job,), got))
    # (one for each: that of this print counts, whichever came first)
    for order in ((job - 1, job), (job, job - 1), (None, job)):
        requests['requests'] = [("CANCEL_PRINT", n) for n in order]
        check(ask(world, "JOB=%d" % (job,)) == CANCELED,
              "cancels of %s" % (order,))
    requests['requests'] = []
    check(ask(world, "JOB=%d" % (job,)) is None, "no cancel")
    print("ok   a print that is being canceled")

def test_fan(world, idle):
    says = ("The heat break fan isn't turning, so nothing was done. Check the"
            " fan first")
    world.restore(idle)
    before = world.status.get('indx_heatbreak_fan')
    for fan, want in (({'enabled': True, 'stalled': True}, says),
                      ({'enabled': True, 'stalled': False}, None),
                      ({'enabled': False, 'stalled': False}, None)):
        world.status['indx_heatbreak_fan'] = numbers.Status(fan)
        check(ask(world, "FAN=0") == want, "%s: FAN=0" % (fan,))
        check(ask(world, "JOB=none FAN=0") == want, "%s: JOB, FAN" % (fan,))
        check(ask(world, "JOB=none") is None, "%s: without FAN" % (fan,))
        # (the print first: the fan is no news to one that is over)
        check(ask(world, "JOB=1 FAN=0") == OVER, "%s: a print" % (fan,))
        # (and how it stands: that is what the script is about)
        check(ask(world, "STATE=PAUSE FAN=0")
              == "No print is running or paused, so nothing was done",
              "%s: a state" % (fan,))
        for value in ("1", "''", "no"):
            check("FAN has to be 0" in ask(world, "FAN=" + value),
                  "FAN=%s" % (value,))
    # (a printer without that section)
    dict.pop(world.status, 'indx_heatbreak_fan')
    world.objects.pop('indx_heatbreak_fan', None)
    check(ask(world, "FAN=0") is None, "no such fan")
    if before is not None:
        world.status['indx_heatbreak_fan'] = before
    print("ok   a heat break fan that stands still")

# The number of a pause: another one for each, by whatever a print was paused
# and by whatever it went on, and none more while it is paused already.  It
# is counted however seldom somebody looks: here only at the end
PAUSES = (("PAUSE", "console"), ("PAUSE", "host"), ("M25", "console"),
          ("M600", "console"), ("HOST_PRINT STATE=pause", "host"),
          ("PAUSE_BASE", "macro"))
RESUMES = (("RESUME", "console"), ("RESUME", "host"), ("M24", "console"),
           ("HOST_PRINT STATE=resume", "host"), ("RESUME_BASE", "macro"))

def test_pauses(world, idle):
    found, seen, look = collections.Counter(), set(), world.changer.get_status
    for way, saved in list(get_states(world, idle)):
        world.restore(saved)
        there, now = find_state(world)
        key = (there, now, world.changer.print_job.source,
               world.machine.pr.is_paused, world.state.asked is None,
               world.status['indx_nozzle_cleaner']['in_cleaner'])
        if there is None or key in seen:
            continue
        seen.add(key)
        for lines in itertools.product(((None, None),) + RESUMES, PAUSES,
                                       ((None, None),) + PAUSES):
            lines = [line for line in lines if line[0] is not None]
            # What happens, with a look after each line ...
            world.restore(saved)
            job, state = look(0.)['job'], there
            first = want = look(0.)['pause']
            for line, how in lines:
                world.send(line, how, run=False)
                st = look(0.)
                if st['job'] != job:
                    break
                want += st['job_state'] == "paused" and state != "paused"
                state = st['job_state']
                check(st['pause'] == want, "%s, %s: pause %d after '%s', not"
                      " %d" % (way, lines, st['pause'], line, want))
            else:
                # ... and without one
                world.restore(saved)
                world.is_watched = False
                for line, how in lines:
                    world.send(line, how, run=False)
                world.is_watched = True
                st = look(0.)
                check(st['pause'] == want and st['job_state'] == state,
                      "%s, %s: nobody looked, pause %d, not %d"
                      % (way, lines, st['pause'], want))
                found[want - first] += 1
    check(set(found) == {0, 1} and min(found.values()) > 20,
          "what was found: %s" % (found,))
    print("ok   the number of a pause: %s" % (sorted(found.items()),))

def main():
    logging.disable(logging.CRITICAL)
    with tempfile.TemporaryDirectory() as sd_dir:
        for name, text in waiting.FILES.items():
            with open(os.path.join(sd_dir, name), "w") as f:
                f.write(waiting.START + text)
        world = waiting.World(sd_dir)
        idle = world.save()
        test_every_state(world, idle)
        test_cancel(world, idle)
        test_fan(world, idle)
        test_pauses(world, idle)
    print("PASSED")

if __name__ == '__main__':
    main()
