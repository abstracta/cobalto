#!/usr/bin/env python3
"""Regression of the example projects, kept apart from the demo.

The example project (examples/) is what a demo runs, and it fails on
purpose: two of its test cases show what a failure looks like, so
`cobalto test` ends with exit code 1 there. A build cannot tell that exit
code from a real regression. This script is what a build runs instead: it
copies the project to a temporary folder, runs it with each profile that
works on one machine and compares the outcome with expected.json: the exit
code, the totals, every test case that does not pass with its status, and
the coverage totals. It ends with 0 when the examples behave as recorded.

It does the same with examples/batch-step, a batch step with embedded SQL
kept in a project of its own: with a profile that has a precompiler, the
default, its program stays in the build and needs one, and the main
project is the reference a new compiler is verified with. Its outcomes
are recorded under "batch-step/<profile>".

    python3 tests/examples/selftest.py                 (every profile, in parallel)
    python3 tests/examples/selftest.py gnucobol-ibm    (only that one, in both projects)
    python3 tests/examples/selftest.py --update        (rewrites expected.json from this run)

After --update, read the diff of expected.json before committing it: it is
the statement of what the examples are supposed to do.

A profile that needs an option of cobc that an older GnuCOBOL lacks (NEEDS)
is skipped where cobc rejects it, with a SKIP line and a count in the
summary; its recorded outcome is neither compared nor rewritten.

Needs GnuCOBOL (cobc) and Python 3.9+. Standard library only.
"""
import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
EXAMPLES = os.path.join(ROOT, "examples")
EXPECTED = os.path.join(HERE, "expected.json")
# the CLI of this working copy, without installing it
ENV = dict(os.environ, PYTHONPATH=os.pathsep.join(
    x for x in (os.path.join(ROOT, "src"), os.environ.get("PYTHONPATH")) if x))

# Profile -> extra arguments. Portable coverage everywhere except with the
# gcov profile, which measures coverage its own way.
PROFILES = {
    "gnucobol": ["--coverage"],
    "gnucobol-ibm": ["--coverage"],
    "gnucobol-ibm-ebcdic": ["--coverage"],
    "gnucobol-mf": ["--coverage"],
    "gnucobol-coverage": [],
    "remote-sim": ["--coverage"],
}

# Profile -> an option of cobc that it needs and an older GnuCOBOL lacks.
# Where cobc rejects the option, the runs of that profile are skipped, and
# the summary says so: GnuCOBOL 3.1.2, the version CI runs on Ubuntu, has
# no -fdefault-colseq
NEEDS = {
    "gnucobol-ibm-ebcdic": "-fdefault-colseq=EBCDIC",
}

# Project -> folder. The key in expected.json is the profile for the main
# project and "<project>/<profile>" for the others.
PROJECTS = {
    "": EXAMPLES,
    "batch-step": os.path.join(EXAMPLES, "batch-step"),
}


def runs(profiles):
    """(key in expected.json, project, profile) for each run, main project first."""
    return [(f"{name}/{p}" if name else p, name, p) for name in PROJECTS for p in profiles]


def cobc_accepts(option):
    """Whether cobc checks a program of one statement with the option."""
    with tempfile.TemporaryDirectory(prefix="cobalto-probe-") as tmp:
        src = os.path.join(tmp, "PROBE.cbl")
        with open(src, "w", encoding="ascii") as fh:
            fh.write("       IDENTIFICATION DIVISION.\n       PROGRAM-ID. PROBE.\n"
                     "       PROCEDURE DIVISION.\n           STOP RUN.\n")
        try:
            r = subprocess.run(["cobc", "-fsyntax-only", option, src], capture_output=True, text=True)
        except OSError:
            return False
        return r.returncode == 0


def run_profile(name, profile):
    """Runs an example project with a profile in a copy of its own. Returns
    what is compared: exit code, totals, test cases that do not pass, coverage."""
    with tempfile.TemporaryDirectory(prefix="cobalto-examples-") as tmp:
        project = os.path.join(tmp, os.path.basename(PROJECTS[name]))
        shutil.copytree(PROJECTS[name], project, ignore=shutil.ignore_patterns("build", ".vscode"))
        r = subprocess.run([sys.executable, "-m", "cobalto", "test", "--profile", profile, "--json",
                            *PROFILES[profile]], cwd=project, env=ENV, capture_output=True, text=True, timeout=900)
    try:
        run = json.loads(r.stdout)
    except ValueError:
        return {"exit": r.returncode, "error": (r.stderr or r.stdout).strip().splitlines()[-5:]}
    if "error" in run:
        return {"exit": r.returncode, "error": run["error"]}
    not_passed = {f"{s['id']} / {c['name']}": c["status"]
                  for s in run["suites"] for c in s["cases"] if c["status"] != "passed"}
    outcome = {"exit": r.returncode, "totals": run["totals"], "not_passed": not_passed,
               "missing_suites": run["missing_suites"]}
    programs = [p for p in run.get("coverage") or [] if "statements" in p]
    if programs:
        outcome["coverage"] = {k: [sum(p[k]["hit"] for p in programs), sum(p[k]["total"] for p in programs)]
                               for k in ("paragraphs", "statements", "branches")}
    return outcome


def differences(expected, actual, path=""):
    """Readable list of what differs between two outcomes."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        out = []
        for key in sorted(set(expected) | set(actual)):
            where = f"{path}{key}"
            if key not in actual:
                out.append(f"{where}: expected {expected[key]!r}, missing")
            elif key not in expected:
                out.append(f"{where}: not expected, got {actual[key]!r}")
            else:
                out += differences(expected[key], actual[key], where + " > ")
        return out
    return [] if expected == actual else [f"{path.rstrip(' >')}: expected {expected!r}, got {actual!r}"]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    update = "--update" in sys.argv
    unknown = [a for a in args if a not in PROFILES]
    if unknown:
        print(f"unknown profile(s): {', '.join(unknown)}; available: {', '.join(PROFILES)}")
        return 2
    profiles = args or list(PROFILES)
    # a profile this cobc cannot build is skipped, never compared: its
    # recorded outcome stays as it is, and the summary counts it
    lacking = {p: NEEDS[p] for p in profiles if p in NEEDS and not cobc_accepts(NEEDS[p])}
    skipped = runs([p for p in profiles if p in lacking])
    todo = runs([p for p in profiles if p not in lacking])
    outcomes = {}
    if todo:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(todo)) as pool:
            outcomes = dict(zip([key for key, _, _ in todo], pool.map(lambda r: run_profile(r[1], r[2]), todo)))
    expected = {}
    if os.path.exists(EXPECTED):
        with open(EXPECTED, encoding="utf-8") as fh:
            expected = json.load(fh)
    for key, _, profile in skipped:
        print(f"  SKIP {key:29s} cobc does not accept {lacking[profile]}")
    if update:
        expected.update(outcomes)
        with open(EXPECTED, "w", encoding="utf-8") as fh:
            json.dump({k: expected[k] for k, _, _ in runs(list(PROFILES)) if k in expected}, fh,
                      indent=2, ensure_ascii=False)
            fh.write("\n")
        print(f"{EXPECTED} rewritten for: {', '.join(key for key, _, _ in todo) or 'none'}"
              + (f"; not for the {len(skipped)} skipped" if skipped else ""))
        return 0
    failed = 0
    for key, _, _ in todo:
        diffs = differences(expected.get(key, {}), outcomes[key])
        t = outcomes[key].get("totals", {})
        summary = (f"{t.get('cases')} cases, {t.get('failed_cases')} failed, {t.get('skipped')} skipped, "
                   f"{t.get('errors')} errors, exit {outcomes[key]['exit']}") if t else "did not run"
        print(f"  {'OK  ' if not diffs else 'FAIL'} {key:29s} {summary}")
        for d in diffs:
            print(f"         {d}")
        failed += bool(diffs)
    print(f"\n{len(todo) - failed} of {len(todo)} runs as expected"
          + (f", {len(skipped)} skipped: this cobc lacks an option they need" if skipped else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
