#!/usr/bin/env python3
"""Syntax check in the strict dialects of GnuCOBOL.

What runs inside the COBOL build is meant to be standard COBOL 85: the
core, the generated driver, the suites expanded from the DSL, the
in-program copies and the copies instrumented for coverage. Running only on
GnuCOBOL's default dialect would hide an extension that slipped in. This
script generates the example project with coverage and passes every one of
those sources, and the example programs themselves, through
`cobc -fsyntax-only -std=DIALECT` for each strict dialect. It expects no
errors and no warnings. The example program in free format, and its
copies, are not checked in the dialects that have no free format.

It does the same with the in-program copies of the programs with embedded
SQL in tests/fixtures/sql and in the example project examples/batch-step,
and with EXEC DLI in tests/fixtures/dli, generated with no precompiler and
no translator ("exec_sql" and "exec_dli": "mock"): the SQLCA, the DIB and
the rewritten statements in them are Cobalto's. The original programs of
those folders are not checked: they need a precompiler or a translator.

    python3 tests/dialects/selftest.py              (every dialect)
    python3 tests/dialects/selftest.py ibm-strict   (only that one)

It is a syntax check with one compiler, not a run on IBM, Micro Focus,
ACUCOBOL or RM/COBOL compilers.

Needs GnuCOBOL (cobc) and Python 3.9+. Standard library only.
"""
import concurrent.futures
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
EXAMPLES = os.path.join(ROOT, "examples")
SQL_FIXTURES = os.path.join(ROOT, "tests", "fixtures", "sql")
BATCH_STEP = os.path.join(EXAMPLES, "batch-step")
LIB = os.path.join(ROOT, "src", "cobalto", "lib")
ENV = dict(os.environ, PYTHONPATH=os.pathsep.join(
    x for x in (os.path.join(ROOT, "src"), os.environ.get("PYTHONPATH")) if x))

DIALECTS = ["default", "cobol85", "cobol2002", "cobol2014", "ibm-strict", "mf-strict", "acu-strict", "rm-strict"]

# What is known not to pass, with the message it fails with and the reason.
# A source listed here that passes cleanly is reported too, so that the
# list does not outlive its reason.
EXCEPTIONS = {
    # The example program DAYCLOSE uses FUNCTION LENGTH, an intrinsic
    # function RM/COBOL does not have. It is the program under test, not
    # something Cobalto generates: its copies carry the same statement.
    ("rm-strict", "src/DAYCLOSE.cbl"): "FUNCTION 'LENGTH' unknown",
    ("rm-strict", "build/cov/DAYCLOSE.cbl"): "FUNCTION 'LENGTH' unknown",
    ("rm-strict", "build/TSTCLOSE.cbl"): "FUNCTION 'LENGTH' unknown",
    # The example program POSTTXN, in examples/batch-step, hands its return
    # code to the job step through RETURN-CODE, which the standard dialects
    # do not have. Its in-program copy carries that statement, and keeps
    # RETURN-CODE across Cobalto's own calls because the program uses it.
    ("cobol85", "batch-step/build/TSTPOST.cbl"): "'RETURN-CODE' is not defined",
    ("cobol2002", "batch-step/build/TSTPOST.cbl"): "'RETURN-CODE' is not defined",
    ("cobol2014", "batch-step/build/TSTPOST.cbl"): "'RETURN-CODE' is not defined",
}

# Free format is COBOL 2002, and the dialects of COBOL 85, IBM and RM/COBOL
# have none, so a free-format source is not checked against them. The
# example program OVERDUE is in free format, and so are its copies, which
# keep the format of the program. The other five dialects check them in
# full, with the code Cobalto adds to them.
NO_FREE_FORMAT = ("cobol85", "ibm-strict", "rm-strict")
FREE_FORMAT_SOURCES = ("src/OVERDUE.cbl", "build/cov/OVERDUE.cbl", "build/TSTOVER.cbl")


def applies(dialect, source):
    return not (dialect in NO_FREE_FORMAT and source in FREE_FORMAT_SOURCES)


def check(project, dialect, source):
    """(dialect, source, problem or None) for one source in one dialect."""
    path = source if os.path.isabs(source) else os.path.join(project, source)
    r = subprocess.run(["cobc", "-fsyntax-only", f"-std={dialect}", "-I", LIB, "-I", "src", path],
                       cwd=project, capture_output=True, text=True)
    output = (r.stdout + r.stderr).strip()
    known = EXCEPTIONS.get((dialect, source))
    if known:
        if known in output:
            return dialect, source, None
        return dialect, source, f"listed as an exception ({known}) but " + ("it passes" if not output else output)
    return dialect, source, output or None


def main():
    wanted = sys.argv[1:] or DIALECTS
    unknown = [d for d in wanted if d not in DIALECTS]
    if unknown:
        print(f"unknown dialect(s): {', '.join(unknown)}; available: {', '.join(DIALECTS)}")
        return 2
    with tempfile.TemporaryDirectory(prefix="cobalto-dialects-") as tmp:
        project = os.path.join(tmp, "examples")
        shutil.copytree(EXAMPLES, project, ignore=shutil.ignore_patterns("build", ".vscode"))
        r = subprocess.run([sys.executable, "-m", "cobalto", "test", "--coverage", "--generate-only"],
                           cwd=project, env=ENV, capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stdout + r.stderr)
            return 2
        sources = [os.path.join(LIB, "CBLTLIB.cbl")]
        for pattern in ("build/*.cbl", "build/cov/*.cbl", "src/*.cbl", "tests/*.cbl"):
            sources += sorted(os.path.relpath(f, project) for f in glob.glob(os.path.join(project, pattern)))
        # the projects with embedded SQL: only what Cobalto generates (sources
        # relative to tmp). The SQL fixture has no cblt.json of its own.
        sql_sources = []
        for name, folder, config in (
                ("sql", SQL_FIXTURES, {"profile": "gnucobol", "sources": ["src/*.cbl"],
                                       "tests": ["tests/*.cblt"], "copybooks": ["src"]}),
                ("dli", os.path.join(ROOT, "tests", "fixtures", "dli"),
                 {"profile": "gnucobol", "sources": ["src/*.cbl"], "tests": ["tests/*.cblt"]}),
                ("batch-step", BATCH_STEP, None)):
            sql_project = os.path.join(tmp, name)
            shutil.copytree(folder, sql_project, ignore=shutil.ignore_patterns("build", ".vscode"))
            if config:
                with open(os.path.join(sql_project, "cblt.json"), "w", encoding="utf-8") as fh:
                    json.dump(config, fh)
            r = subprocess.run([sys.executable, "-m", "cobalto", "test", "--coverage", "--generate-only"],
                               cwd=sql_project, env=ENV, capture_output=True, text=True)
            if r.returncode != 0:
                print(r.stdout + r.stderr)
                return 2
            for pattern in ("build/*.cbl", "build/cov/*.cbl"):
                sql_sources += sorted(os.path.relpath(f, tmp)
                                      for f in glob.glob(os.path.join(sql_project, pattern)))
        jobs = [(project, d, s) for d in wanted for s in sources if applies(d, s)] + \
               [(tmp, d, s) for d in wanted for s in sql_sources]
        sources += sql_sources
        with concurrent.futures.ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
            results = list(pool.map(lambda j: check(*j), jobs))
    failed = 0
    for dialect in wanted:
        problems = [(s, p) for d, s, p in results if d == dialect and p]
        excepted = sum(1 for d, s in EXCEPTIONS if d == dialect)
        skipped = sum(1 for s in sources if not applies(dialect, s))
        notes = ([f"{excepted} known exception(s)"] if excepted else []) + \
                ([f"{skipped} free-format source(s) not checked"] if skipped else [])
        note = f" ({', '.join(notes)})" if notes else ""
        print(f"  {'OK  ' if not problems else 'FAIL'} {dialect:12s} {len(sources)} sources{note}")
        for source, problem in problems:
            print(f"         {os.path.basename(source) if os.path.isabs(source) else source}:")
            for line in problem.splitlines()[:6]:
                print(f"           {line}")
        failed += bool(problems)
    print(f"\n{len(wanted) - failed} of {len(wanted)} dialects with no errors and no warnings")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
