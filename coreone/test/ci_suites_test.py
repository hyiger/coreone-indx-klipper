#!/usr/bin/env python3
# Every suite of the simulated machine runs in CI, in exactly one job.
#
# run_tests.sh names its suites (ALL_SUITES); the workflow
# .github/workflows/coreone-test.yaml splits them over the jobs of its
# "sim" matrix (one "suites:" line each).  A suite that is in no job is a
# suite that CI stops running without anyone seeing it; one that is in two
# jobs costs a runner for nothing.  And run_tests.sh names every test of its
# folder: one that it leaves out runs only when somebody thinks of it.
#
# This file may be distributed under the terms of the GNU GPLv3 license
import os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))

def all_suites(text):
    names = []
    for value in re.findall(r'^ALL_SUITES="([^"]*)"', text, re.M):
        names.extend(w for w in value.replace("$ALL_SUITES", " ").split())
    return names

def workflow_suites(text):
    jobs = re.findall(r'^\s+suites:\s*(\S+)\s*$', text, re.M)
    return [job.split(",") for job in jobs]

def problems(suites, jobs):
    out = []
    seen = {}
    for i, job in enumerate(jobs):
        for name in job:
            seen.setdefault(name, []).append(i)
    for name in suites:
        n = len(seen.get(name, []))
        if n == 0:
            out.append("the suite %s is in no job of the workflow" % (name,))
        elif n > 1:
            out.append("the suite %s is in %d jobs" % (name, n))
    for name in seen:
        if name not in suites:
            out.append("the workflow names %s, which run_tests.sh does not have"
                       % (name,))
    return out

# The tests that no line of run_tests.sh runs
def left_out(text, tests):
    runs = re.findall(r'^\s*"\$PYTHON" "\$TEST_DIR/(\w+\.py)"', text, re.M)
    return ["run_tests.sh does not run %s" % (name,)
            for name in sorted(set(tests) - set(runs))]

def main():
    with open(os.path.join(HERE, "indx", "run_tests.sh")) as f:
        text = f.read()
    suites = all_suites(text)
    tests = [name for name in os.listdir(os.path.join(HERE, "indx"))
             if name.endswith("_test.py")]
    with open(os.path.join(REPO, ".github", "workflows",
                           "coreone-test.yaml")) as f:
        jobs = workflow_suites(f.read())
    # (the check itself: a list without a suite, and one with it twice)
    assert problems(["a", "b"], [["a"]]) == [
        "the suite b is in no job of the workflow"]
    assert problems(["a"], [["a"], ["a"]]) == ["the suite a is in 2 jobs"]
    assert left_out('"$PYTHON" "$TEST_DIR/a_test.py"\n# b_test.py\n',
                    ["a_test.py", "b_test.py"]) == [
        "run_tests.sh does not run b_test.py"]
    assert len(tests) >= 60, tests
    assert len(suites) >= 10 and len(jobs) >= 2, (suites, jobs)
    found = problems(suites, jobs) + left_out(text, tests)
    for p in found:
        print("FAIL " + p)
    if found:
        sys.exit(1)
    print("PASSED: %d suites in %d jobs, %d tests"
          % (len(suites), len(jobs), len(tests)))

if __name__ == "__main__":
    main()
