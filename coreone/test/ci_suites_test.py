#!/usr/bin/env python3
# Every suite of the simulated machine runs in CI, in exactly one job.
#
# run_tests.sh names its suites (ALL_SUITES); the workflow
# .github/workflows/coreone-test.yaml splits them over the jobs of its
# "sim" matrix (one "suites:" line each).  A suite that is in no job is a
# suite that CI stops running without anyone seeing it; one that is in two
# jobs costs a runner for nothing.  And run_tests.sh names every test of its
# folder: one that it leaves out runs only when somebody thinks of it.  And
# each test function of such a file is named again in it, by what runs it.
#
# This file may be distributed under the terms of the GNU GPLv3 license
import ast, os, re, sys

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

# The functions of a test that nothing in it runs: test_... is written there,
# or in a class of it, and nowhere used (a comment that names it is no use).
# One that is written twice is here as well: the first of them is lost
def never_run(text):
    tree = ast.parse(text)
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    used = names | {node.attr for node in ast.walk(tree)
                    if isinstance(node, ast.Attribute)}
    found = []
    for part in [tree] + [node for node in tree.body
                          if isinstance(node, ast.ClassDef)]:
        tests = [node.name for node in part.body
                 if isinstance(node, ast.FunctionDef)
                 and node.name.startswith("test_")]
        # (unittest and globals() find all that have such a name)
        by_name = ("globals" in names if part is tree
                   else "unittest" in names)
        found += [name for i, name in enumerate(tests)
                  if name in tests[:i] or not by_name and name not in used]
    return found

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
    assert never_run("def test_a(): pass\n# test_b\ndef test_b(): pass\n"
                     "def test_c(): pass\nfor t in [test_a]: t()\n"
                     "print('test_c')\n") == ["test_b", "test_c"]
    assert never_run("class A:\n  def test_a(self): pass\n"
                     "  def test_b(self): pass\n  def test_b(self): pass\n"
                     "  def test_c(self): return [self.test_b]\n") == [
        "test_a", "test_b", "test_c"]
    assert len(tests) >= 60, tests
    assert len(suites) >= 10 and len(jobs) >= 2, (suites, jobs)
    found = problems(suites, jobs) + left_out(text, tests)
    for name in sorted(tests):
        with open(os.path.join(HERE, "indx", name), encoding="utf-8") as f:
            found += ["%s has %s, and does not run it" % (name, test)
                      for test in never_run(f.read())]
    for p in found:
        print("FAIL " + p)
    if found:
        sys.exit(1)
    print("PASSED: %d suites in %d jobs, %d tests"
          % (len(suites), len(jobs), len(tests)))

if __name__ == "__main__":
    main()
