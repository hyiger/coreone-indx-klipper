#!/usr/bin/env python3
# A blob on a nozzle of the simulated machine (machine_sim.py) that is
# pressed onto the bed while it is soft: it is squeezed away, and the
# nozzle that cools down there is not pushed into the bed by it (#275:
# Z homed with a hot nozzle that cooled below the soft temperature of
# its filament while it was on the bed, and a whole blob set below its
# tip).  A blob that set in the air is still what the bed feels, and the
# report of a nozzle that is pushed into the bed tells the load cell
# samples of the approach and the blob.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, re, shutil, sys, tempfile, time

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TEST_DIR)
import machine_sim

MELT_TEMP = 170.
SOFT_TEMP = 120.

def check(cond, what):
    if not cond:
        raise SystemExit("FAIL %s" % (what,))

# What of head_sim.py the machine looks at
class FakeHead:
    def __init__(self):
        self.temp = SOFT_TEMP + 5.
        self.nozzle = False
        self.sample_time = None

class Machine:
    def __init__(self, workdir):
        self.head = FakeHead()
        self.sim = machine_sim.MachineSim(
            os.path.join(workdir, "state"), self.head,
            [(0., 0.)] * len(machine_sim.NOMINAL_DOCK_X))
        sim = self.sim
        sim.insert_nozzle(0)
        sim.set_filament(0, MELT_TEMP, SOFT_TEMP)
        sim.get_filament(0).blob = machine_sim.BLOB_MAX
        # (pulled back: nothing oozes)
        sim.get_filament(0).retracted = 1.
    # The nozzle this far above the bed (mm, without what has set on it)
    def put(self, height):
        sim = self.sim
        x, y = sim.position()
        z = sim.bed_floor(x, y) + height
        sim.mem[machine_sim.STEPS_Z] = int(round(z * machine_sim.Z_STEPS))
    def bare_height(self):
        return self.sim.nozzle_position()[2] + self.sim.blob_height()
    def update(self):
        with self.sim.lock:
            self.sim._update()
    def close(self):
        self.sim.mem.release()
        self.sim.map.close()
        self.sim.file.close()

def test_cooled_on_the_bed(workdir):
    m = Machine(workdir)
    sim = m.sim
    # A probe has stopped the hot nozzle a little way into the bed
    m.put(-0.03)
    check(-0.05 < m.bare_height() < 0., "the nozzle is %.3fmm above the bed"
          % (m.bare_height(),))
    sim.nozzle_force()
    m.update()
    check(not sim.take_violations(), "a probe with a hot nozzle")
    # ... and it cools down below the soft temperature of its filament
    m.head.temp = SOFT_TEMP - 5.
    sim.nozzle_force()
    violations = sim.take_violations()
    check(not violations, "a nozzle that cooled on the bed: %s"
          % (violations,))
    check(sim.get_filament(0).blob == 0.,
          "a blob of %.2fmm is left" % (sim.get_filament(0).blob,))
    m.close()
    print("ok   a soft blob that is pressed onto the bed is squeezed away")

def test_soft_above_the_bed(workdir):
    m = Machine(workdir)
    sim = m.sim
    m.put(0.2)
    sim.nozzle_force()
    m.update()
    check(sim.get_filament(0).blob == machine_sim.BLOB_MAX,
          "a blob of %.2fmm, above the bed" % (sim.get_filament(0).blob,))
    # It sets in the air: what the bed is probed with
    m.head.temp = SOFT_TEMP - 5.
    height = machine_sim.BLOB_MAX * machine_sim.BLOB_HEIGHT
    check(abs(sim.blob_height() - height) < 1e-9,
          "the blob is %.3fmm high" % (sim.blob_height(),))
    m.put(height - 0.01)
    m.update()
    force = sim.nozzle_force()
    check(force > 0. and sim.get_filament(0).blob == machine_sim.BLOB_MAX,
          "a set blob on the bed: force %.0f, blob %.2fmm"
          % (force, sim.get_filament(0).blob))
    check(not sim.take_violations(), "a set blob on the bed")
    m.close()
    print("ok   a blob that sets in the air is what the bed feels")

# How late the report has the latest sample (ms)
def late_ms(report):
    m = re.search(r"made up to ([0-9.]+)ms late", report)
    return float(m.group(1)) if m else -1.

def test_report(workdir):
    m = Machine(workdir)
    sim, head = m.sim, m.head
    m.head.temp = SOFT_TEMP - 5.
    # The approach: a sample that comes after a wait and one that is
    # made late, the last of them after the nozzle was pushed too far
    for height, wait, late in ((2., 0., 0.), (0.9, 0., 0.),
                               (0.7, 0.01, 0.), (0.5, 0., 0.004),
                               (-machine_sim.MAX_NOZZLE_PUSH - 0.7, 0., 0.)):
        time.sleep(wait)
        m.put(height)
        head.sample_time = time.monotonic() - late
        sim.nozzle_force()
    violations = sim.take_violations()
    report = violations[0] if violations else ""
    gap = re.search(r"samples up to ([0-9.]+)ms apart", report)
    check(len(violations) == 1 and "into the bed" in report
          and gap is not None and float(gap.group(1)) >= 10.
          and late_ms(report) >= 4.
          and "nozzle %.0fC, a blob of %.2fmm, set"
          % (SOFT_TEMP - 5., machine_sim.BLOB_MAX) in report,
          "the report: %s" % (violations,))
    m.close()
    print("ok   the report of a nozzle in the bed: %s" % (violations[0],))

def main():
    workdir = tempfile.mkdtemp(prefix="machine_sim_blob_")
    try:
        for test in (test_cooled_on_the_bed, test_soft_above_the_bed,
                     test_report):
            test(workdir)
    finally:
        shutil.rmtree(workdir)
    print("PASSED")

if __name__ == "__main__":
    main()
