#!/usr/bin/env python3
"""selftest - regression suite for the error and warning catalog of the Cobalto CLI.

Each scenario builds a minimal project (cobalto init plus a synthetic program
and a suite), breaks it the way a CBLT-Exxx / CBLT-Wxxx code describes, runs
the CLI and checks the exit code and the message. It also checks the happy
path of the minimal project (external, in-program, coverage) and the
behaviors that have no code of their own: the ERROR of a suite that aborts,
E201 mapped to the line of the .cblt.

    python3 tests/cli/selftest.py              (all scenarios, in parallel)
    python3 tests/cli/selftest.py E401 W305    (only those)
    python3 tests/cli/selftest.py --keep       (keeps the projects in the temp folder)
    python3 tests/cli/selftest.py --list

Needs GnuCOBOL (cobc) and Python 3.9+. Standard library only. The suggest
scenarios use a fake command that returns a fixed text: no AI provider is
contacted.
"""
import argparse
import concurrent.futures
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
# The CLI of this working copy, without installing it: every process this
# script starts finds the package through PYTHONPATH.
os.environ["PYTHONPATH"] = os.pathsep.join(
    x for x in (os.path.join(os.path.dirname(os.path.dirname(HERE)), "src"), os.environ.get("PYTHONPATH")) if x)
CLI = [sys.executable, "-m", "cobalto"]

# ------------------------------------------------------------- sources
CALC = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. CALC.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT CUST-FILE ASSIGN TO "cust.dat"
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD  CUST-FILE.
       01  CUST-REC                  PIC X(20).
       WORKING-STORAGE SECTION.
       01  WS-EOF                    PIC X VALUE "N".
       01  WS-COUNT                  PIC 9(3) VALUE 0.
       LINKAGE SECTION.
       01  LN-A                      PIC 9(4).
       01  LN-B                      PIC 9(4).
       01  LN-SUM                    PIC 9(5).
       PROCEDURE DIVISION USING LN-A LN-B LN-SUM.
       0000-MAIN.
           PERFORM 1000-ADD
           GOBACK.
       1000-ADD.
           ADD LN-A TO LN-B GIVING LN-SUM.
       2000-COUNT.
           OPEN INPUT CUST-FILE
           PERFORM UNTIL WS-EOF = "Y"
               READ CUST-FILE
                   AT END MOVE "Y" TO WS-EOF
                   NOT AT END ADD 1 TO WS-COUNT
               END-READ
           END-PERFORM
           CLOSE CUST-FILE.
       3000-SKIP.
           IF WS-COUNT > 0
               NEXT SENTENCE
           ELSE
               MOVE 0 TO WS-COUNT.
           MOVE 1 TO WS-COUNT.
       4000-INC.
           ADD 1 TO WS-COUNT.
       5000-JUMP.
           GO TO 9000-LAST.
       9000-LAST.
           EXIT.
"""

SUITE_EXT = """\
       TESTSUITE TSTCALC 'Addition'

       WORKING-STORAGE SECTION.
       01  WS-A                      PIC 9(4).
       01  WS-B                      PIC 9(4).
       01  WS-SUM                    PIC 9(5).

       TESTCASE 'two plus three is five'
           MOVE 2 TO WS-A
           MOVE 3 TO WS-B
           CALL "CALC" USING WS-A WS-B WS-SUM
           EXPECT WS-SUM TO BE NUMERIC 5
"""

SUITE_IN = """\
       TESTSUITE TSTCALCI 'Addition from the inside'
       PROGRAM CALC

       TESTCASE 'the counter goes up by one'
           PERFORM 4000-INC
           EXPECT WS-COUNT TO BE NUMERIC 1
"""

NOPROC = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. NOPROC.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-X                      PIC X.
"""

MISSCOPY = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. MISSCOPY.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       COPY NOSUCH.
       PROCEDURE DIVISION.
       0000-MAIN.
           GOBACK.
"""

TWOPROG = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ONE.
       PROCEDURE DIVISION.
       0000-MAIN.
           GOBACK.
       END PROGRAM ONE.
       IDENTIFICATION DIVISION.
       PROGRAM-ID. TWO.
       PROCEDURE DIVISION.
       0000-MAIN.
           GOBACK.
       END PROGRAM TWO.
"""


READONLY = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. READONLY.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT IN-FILE ASSIGN TO "INFILE"
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD  IN-FILE.
       01  IN-REC                    PIC X(4).
       WORKING-STORAGE SECTION.
       01  WS-EOF                    PIC X VALUE "N".
           88  WS-AT-END             VALUE "Y".
       01  WS-COUNT                  PIC 9(4) VALUE ZERO.
       01  WS-LAST                   PIC X(4).
       PROCEDURE DIVISION.
       0000-MAIN.
           OPEN INPUT IN-FILE
           PERFORM 1000-READ
           PERFORM UNTIL WS-AT-END
               ADD 1 TO WS-COUNT
               MOVE IN-REC TO WS-LAST
               PERFORM 1000-READ
           END-PERFORM
           CLOSE IN-FILE
           STOP RUN.
       1000-READ.
           READ IN-FILE
               AT END SET WS-AT-END TO TRUE
           END-READ.
       2000-PLAIN.
           READ IN-FILE.
"""

SUITE_READONLY = """\
       TESTSUITE TSTREADO 'READ without NOT AT END and a plain READ'
       PROGRAM READONLY

       BEFORE-EACH
           MOVE "N" TO WS-EOF
           MOVE ZERO TO WS-COUNT
       END-BEFORE

       TESTCASE 'two records and end of file'
           MOCK FILE IN-FILE
               ON READ
                   EVALUATE CBLT-READ-COUNT
                       WHEN 1 MOVE "AAAA" TO IN-REC
                       WHEN 2 MOVE "BBBB" TO IN-REC
                       WHEN OTHER SET CBLT-AT-END TO TRUE
                   END-EVALUATE
           END-MOCK
           RUN
           EXPECT WS-COUNT TO BE NUMERIC 2
           EXPECT WS-LAST TO BE 'BBBB'
           VERIFY READ IN-FILE HAPPENED 3 TIMES

       TESTCASE 'mocked file without blocks'
           MOCK FILE IN-FILE
           END-MOCK
           RUN
           EXPECT WS-COUNT TO BE NUMERIC 0

       TESTCASE 'READ without phrases'
           MOCK FILE IN-FILE
               ON READ
                   MOVE "CCCC" TO IN-REC
           END-MOCK
           PERFORM 2000-PLAIN
           EXPECT IN-REC TO BE 'CCCC'
"""


# Performs a paragraph WS-LIMIT times, for the VERIFY counters.
TICKER = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. TICKER.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-N                      PIC 9(9) VALUE 0.
       01  WS-LIMIT                  PIC 9(9) VALUE 0.
       PROCEDURE DIVISION.
       0000-MAIN.
           PERFORM 1000-TICK WS-LIMIT TIMES
           GOBACK.
       1000-TICK.
           ADD 1 TO WS-N.
"""

# CBLT-HIT(1) is the counter of 1000-TICK, the only target the suite
# verifies; a test of Cobalto may set it, a suite of a program should not.
SUITE_TICKER = """\
       TESTSUITE TSTTICK 'VERIFY counters'
       PROGRAM TICKER

       TESTCASE '100,000 ticks: NEVER HAPPENED fails'
           MOVE 100000 TO WS-LIMIT
           RUN
           VERIFY PARAGRAPH 1000-TICK NEVER HAPPENED

       TESTCASE '100,001 ticks: HAPPENED 100001 TIMES passes'
           MOVE 100001 TO WS-LIMIT
           RUN
           VERIFY PARAGRAPH 1000-TICK HAPPENED 100001 TIMES

       TESTCASE 'full counter: the largest exact count fails'
           MOVE 999999998 TO CBLT-HIT(1)
           MOVE 2 TO WS-LIMIT
           RUN
           VERIFY PARAGRAPH 1000-TICK HAPPENED 999999998 TIMES

       TESTCASE 'full counter: AT LEAST the largest count passes'
           MOVE 999999998 TO CBLT-HIT(1)
           MOVE 2 TO WS-LIMIT
           RUN
           VERIFY PARAGRAPH 1000-TICK HAPPENED AT LEAST 999999998 TIMES
"""


def suite_in(cases, head="       PROGRAM CALC\n"):
    return "       TESTSUITE TSTCALCI 'Addition from the inside'\n" + head + "\n" + cases


def long_line(n):
    """Valid COBOL line in area B, padded with filler text up to column n
    (73-80 is the identification area, which the compiler ignores)."""
    base = "           ADD 1 TO WS-COUNT."
    return base.ljust(72) + "X" * (n - 72) + "\n"


# ------------------------------------------------------------- scenarios
class Project:
    def __init__(self, root):
        self.root = root

    def write(self, rel, text, encoding="utf-8"):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding=encoding) as fh:
            fh.write(text)
        return path

    def read_bytes(self, rel):
        with open(os.path.join(self.root, rel), "rb") as fh:
            return fh.read()

    def config(self, mutate):
        path = os.path.join(self.root, "cblt.json")
        cfg = json.load(open(path, encoding="utf-8"))
        mutate(cfg)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2)

    def profile_from(self, name, base, **changes):
        def mutate(cfg):
            cfg.setdefault("profiles", {})[name] = dict(changes, extends=base)
        self.config(mutate)

    def fake_ai(self, answer):
        """Fake command for suggest: ignores the prompt and returns a fixed text."""
        self.write("answer.txt", answer)
        path = self.write("ai.sh", "#!/bin/sh\ncat \"$(dirname \"$0\")/answer.txt\"\n")
        os.chmod(path, 0o755)
        return path


def base_project(p):
    p.write("src/CALC.cbl", CALC)
    p.write("tests/CALC.cblt", SUITE_EXT)


SCENARIOS = {}


def scenario(code, title, args=("test",), rc=None, expect=(), absent=(), env=None, timeout=600):
    """Registers a scenario: `setup(p)` prepares the project; then the CLI runs
    with `args`, and `rc` and every text in `expect` are required. A run that
    takes more than `timeout` seconds fails the scenario."""
    def deco(setup):
        SCENARIOS[code] = dict(code=code, title=title, setup=setup, args=list(args), rc=rc,
                               expect=list(expect), absent=list(absent), env=env or {}, timeout=timeout)
        return setup
    return deco


# --- happy path ----------------------------------------------------------
@scenario("OK-EXT", "minimal project, external suite", rc=0,
          expect=("Cases: 1  Asserts: 1  Failures: 0  Skipped: 0  Errors: 0", "PASS  two plus three is five"))
def ok_ext(p):
    base_project(p)


@scenario("OK-IN", "in-program suite on a paragraph", rc=0,
          expect=("Cases: 2  Asserts: 2  Failures: 0", "PASS  the counter goes up by one"))
def ok_in(p):
    base_project(p)
    p.write("tests/CALCIN.cblt", SUITE_IN)


@scenario("OK-COV", "portable coverage of the minimal project", args=("test", "--coverage"), rc=0,
          expect=("portable coverage", "src/CALC.cbl  (CALC)", "1000-ADD", "LCOV: build/lcov.info"))
def ok_cov(p):
    """The map the reports are built from says which format it is in, like
    the other JSON files the CLI leaves in build/."""
    base_project(p)
    p.write("tests/CALCIN.cblt", SUITE_IN)
    subprocess.run([*CLI, "test", "--coverage"], cwd=p.root, capture_output=True, text=True, timeout=600)
    with open(os.path.join(p.root, "build", "cov", "map.json"), encoding="utf-8") as fh:
        doc = json.load(fh)
    assert doc["schema"] == 1 and doc["cobalto"], {k: doc[k] for k in doc if k != "programs"}
    assert list(doc["programs"]) == ["CALC"] and doc["programs"]["CALC"]["units"], list(doc["programs"])


FREE_PROGRAM = """\
       >>SOURCE FORMAT IS FREE
*> Synthetic program in free format.
IDENTIFICATION DIVISION.
PROGRAM-ID. FREEPRG.
DATA DIVISION.
WORKING-STORAGE SECTION.
01  WS-TOTAL                  PIC 9(5).
PROCEDURE DIVISION.
MAIN-PARA.
    PERFORM ADD-TWO *> an inline comment
    STOP RUN.
ADD-TWO.
    ADD 2 TO WS-TOTAL.
"""

SUITE_FREE = """\
       TESTSUITE TSTFREE 'A program in free format'
       PROGRAM FREEPRG

       TESTCASE 'the whole flow'
           MOVE ZERO TO WS-TOTAL
           RUN
           EXPECT WS-TOTAL TO BE NUMERIC 2

       TESTCASE 'a mocked paragraph'
           MOCK PARAGRAPH ADD-TWO
               MOVE 7 TO WS-TOTAL
           END-MOCK
           RUN
           EXPECT WS-TOTAL TO BE NUMERIC 7
"""


@scenario("OK-FREE", "in-program suite on a free-format program, with coverage: the copy keeps the free format",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 2  Asserts: 2  Failures: 0  Skipped: 0  Errors: 0", "PASS  a mocked paragraph",
                  "src/FREEPRG.cbl  (FREEPRG)"))
def ok_free(p):
    p.write("src/FREEPRG.cbl", FREE_PROGRAM)
    p.write("tests/FREEPRG.cblt", SUITE_FREE)


# A data item with no name is an implicit FILLER: valid COBOL 85, common in
# record layouts and report lines.
UNNAMED_PROGRAM = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. NONAME.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-LINE.
           05  WS-CODE             PIC X(4).
           05                      PIC X(2) VALUE SPACES.
           05  WS-TEXT             PIC X(10).
       LINKAGE SECTION.
       01  LK-CODE                 PIC X(4).
       PROCEDURE DIVISION USING LK-CODE.
       MAIN-PARA.
           MOVE LK-CODE TO WS-CODE
           GOBACK.
"""

SUITE_UNNAMED = """\
       TESTSUITE TSTNONAME 'A data item with no name'
       PROGRAM NONAME

       TESTCASE 'the code is copied to the line'
           MOVE 'AB12' TO LK-CODE
           RUN USING LK-CODE
           EXPECT WS-CODE TO BE 'AB12'
"""


@scenario("UNNAMED", "in-program suite on a program with a data item with no name, with coverage",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 1  Asserts: 1  Failures: 0  Skipped: 0  Errors: 0",
                  "PASS  the code is copied to the line", "src/NONAME.cbl  (NONAME)"),
          absent=("Traceback",))
def unnamed(p):
    p.write("src/NONAME.cbl", UNNAMED_PROGRAM)
    p.write("tests/NONAME.cblt", SUITE_UNNAMED)


# A comment after *> on the lines of a COPY statement: after the name with
# the REPLACING on the next lines, after the period that closes a REPLACING,
# and a REPLACING that is itself inside the comment.
COPY_COMMENT_PROGRAM = """\
       >>SOURCE FORMAT IS FREE
*> Synthetic program in free format: comments on COPY statements.
IDENTIFICATION DIVISION.
PROGRAM-ID. COPYCMT.
DATA DIVISION.
WORKING-STORAGE SECTION.
COPY "CUSTREC.cpy"            *> the record of the customer
         REPLACING CUST-RECORD BY WS-CUST
                   CUST-ID     BY WS-ID.
COPY "ORDLINE.cpy" REPLACING ORDER-LINE BY ORDER-LINES. *> avoids a duplicate
COPY "TAXREC.cpy".  *>   REPLACING TAX-CODE BY WS-TAX-CODE.
LINKAGE SECTION.
01  LK-ID                     PIC 9(4).
PROCEDURE DIVISION USING LK-ID.
MAIN-PARA.
    MOVE LK-ID TO WS-ID
    MOVE 3 TO LINE-QTY (1)
    MOVE "VAT" TO TAX-CODE
    GOBACK.
"""

SUITE_COPY_COMMENT = """\
       TESTSUITE TSTCOPYCMT 'Comments on COPY statements'
       PROGRAM COPYCMT

       TESTCASE 'each copybook is expanded as written'
           MOVE 7 TO LK-ID
           RUN USING LK-ID
           EXPECT WS-ID TO BE NUMERIC 7
           EXPECT LINE-QTY(1) TO BE NUMERIC 3
           EXPECT TAX-CODE TO BE 'VAT'
"""


@scenario("COPY-COMMENT", "a comment after *> on a COPY statement is not part of it: the program parses "
          "whole, the period closes the REPLACING and a REPLACING in the comment is not applied",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 1  Asserts: 3  Failures: 0  Skipped: 0  Errors: 0", "src/COPYCMT.cbl  (COPYCMT)"),
          absent=("CBLT-E",))
def copy_comment(p):
    p.write("src/COPYCMT.cbl", COPY_COMMENT_PROGRAM)
    p.write("src/CUSTREC.cpy", " 01  CUST-RECORD.\n     03  CUST-ID         PIC 9(4).\n"
                               "     03  CUST-NAME       PIC X(20).\n")
    p.write("src/ORDLINE.cpy", " 01  ORDER-BODY.\n     03  ORDER-LINE                    OCCURS 4.\n"
                               "         05  LINE-QTY    PIC 9(3).\n")
    p.write("src/TAXREC.cpy", " 01  TAX-RECORD.\n     03  TAX-CODE        PIC X(3).\n"
                              "     03  TAX-RATE        PIC 99V99.\n")
    p.write("tests/COPYCMT.cblt", SUITE_COPY_COMMENT)


# COPY ... REPLACING LEADING: the same copybook as written and with the start
# of its names replaced, which gives two records with different names.
COPY_LEADING_PROGRAM = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. COPYLEAD.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       COPY ACCREC.
       COPY ACCREC REPLACING LEADING ==ACC== BY ==SAVED-ACC==.
       LINKAGE SECTION.
       01  LK-NUMBER                 PIC 9(6).
       PROCEDURE DIVISION USING LK-NUMBER.
       MAIN-PARA.
           MOVE LK-NUMBER TO ACC-NUMBER
           MOVE ACC-RECORD TO SAVED-ACC-RECORD
           GOBACK.
"""

SUITE_COPY_LEADING = """\
       TESTSUITE TSTCOPYLEAD 'COPY REPLACING LEADING'
       PROGRAM COPYLEAD

       TESTCASE 'the second record has the replaced names'
           MOVE 123 TO LK-NUMBER
           RUN USING LK-NUMBER
           EXPECT SAVED-ACC-NUMBER TO BE NUMERIC 123
           EXPECT SAVED-ACC-NAME TO BE 'ACC'
"""


@scenario("COPY-LEADING", "COPY ... REPLACING LEADING replaces the start of each name of the copybook, "
          "and leaves its literals as they are",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 1  Asserts: 2  Failures: 0  Skipped: 0  Errors: 0", "src/COPYLEAD.cbl  (COPYLEAD)"),
          absent=("CBLT-E",))
def copy_leading(p):
    p.write("src/COPYLEAD.cbl", COPY_LEADING_PROGRAM)
    p.write("src/ACCREC.cpy", "       01  ACC-RECORD.\n           03  ACC-NUMBER            PIC 9(6).\n"
                              "           03  ACC-NAME              PIC X(3) VALUE 'ACC'.\n")
    p.write("tests/COPYLEAD.cblt", SUITE_COPY_LEADING)


# PERFORM FOREVER after a GOBACK in the same paragraph: the in-program copy
# guards the statements that follow the stop, so it has to know where the
# loop ends.
FOREVER_PROGRAM = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. FOREVER1.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-COUNT                  PIC 9(3).
       01  WS-SUM                    PIC 9(5).
       LINKAGE SECTION.
       01  LK-LIMIT                  PIC 9(3).
       01  LK-SUM                    PIC 9(5).
       PROCEDURE DIVISION USING LK-LIMIT LK-SUM.
       MAIN-PARA.
           MOVE ZERO TO WS-COUNT WS-SUM
           IF LK-LIMIT = ZERO
               MOVE 99999 TO LK-SUM
               GOBACK
           END-IF
           PERFORM FOREVER
               ADD 1 TO WS-COUNT
               IF WS-COUNT > LK-LIMIT
                   EXIT PERFORM
               END-IF
               ADD WS-COUNT TO WS-SUM
           END-PERFORM
           MOVE WS-SUM TO LK-SUM
           GOBACK.
"""

SUITE_FOREVER = """\
       TESTSUITE TSTFOREVER 'PERFORM FOREVER'
       PROGRAM FOREVER1

       WORKING-STORAGE SECTION.
       01  T-LIMIT                   PIC 9(3).
       01  T-SUM                     PIC 9(5).

       TESTCASE 'the loop runs until EXIT PERFORM'
           MOVE 3 TO T-LIMIT
           RUN USING T-LIMIT T-SUM
           EXPECT T-SUM TO BE NUMERIC 6

       TESTCASE 'the stop before the loop ends the program'
           MOVE ZERO TO T-LIMIT
           RUN USING T-LIMIT T-SUM
           EXPECT T-SUM TO BE NUMERIC 99999
           EXPECT WS-COUNT TO BE NUMERIC 0
"""


@scenario("PERFORM-FOREVER", "PERFORM FOREVER is an inline PERFORM: after a stop in the same paragraph, "
          "the copy compiles and the loop is measured",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 2  Asserts: 3  Failures: 0  Skipped: 0  Errors: 0", "src/FOREVER1.cbl  (FOREVER1)",
                  "statements 11/11"),
          absent=("CBLT-E",))
def perform_forever(p):
    p.write("src/FOREVER1.cbl", FOREVER_PROGRAM)
    p.write("tests/FOREVER1.cblt", SUITE_FOREVER)


# PERFORM UNTIL EXIT with a PERFORM as the first statement of the loop: EXIT
# is the condition, not the start of an EXIT PERFORM.
UNTIL_EXIT_PROGRAM = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. UNTILEX.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-COUNT                  PIC 9(3).
       LINKAGE SECTION.
       01  LK-LIMIT                  PIC 9(3).
       01  LK-COUNT                  PIC 9(3).
       PROCEDURE DIVISION USING LK-LIMIT LK-COUNT.
       MAIN-PARA.
           MOVE ZERO TO WS-COUNT
           PERFORM UNTIL EXIT
               PERFORM COUNT-ONE
               IF WS-COUNT NOT < LK-LIMIT
                   EXIT PERFORM
               END-IF
           END-PERFORM
           MOVE WS-COUNT TO LK-COUNT
           GOBACK.
       COUNT-ONE.
           ADD 1 TO WS-COUNT.
"""

SUITE_UNTIL_EXIT = """\
       TESTSUITE TSTUNTILEX 'PERFORM UNTIL EXIT'
       PROGRAM UNTILEX

       WORKING-STORAGE SECTION.
       01  T-LIMIT                   PIC 9(3).
       01  T-COUNT                   PIC 9(3).

       TESTCASE 'the loop counts up to the limit'
           MOVE 3 TO T-LIMIT
           RUN USING T-LIMIT T-COUNT
           EXPECT T-COUNT TO BE NUMERIC 3
           VERIFY PARAGRAPH COUNT-ONE HAPPENED 3 TIMES
"""


@scenario("UNTIL-EXIT", "PERFORM UNTIL EXIT followed by a PERFORM: EXIT is the condition of the loop, "
          "the instrumented copy compiles and the performed paragraph is counted",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 1  Asserts: 2  Failures: 0  Skipped: 0  Errors: 0", "src/UNTILEX.cbl  (UNTILEX)",
                  "statements 8/8"),
          absent=("CBLT-E",))
def until_exit(p):
    p.write("src/UNTILEX.cbl", UNTIL_EXIT_PROGRAM)
    p.write("tests/UNTILEX.cblt", SUITE_UNTIL_EXIT)


# CALL STATIC "NAME" (GnuCOBOL): the name comes after STATIC. The routine is
# linked into the executable, so the project has a program with that name.
STATIC_CALLER = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. STATCALL.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-AMOUNT                 PIC 9(5).
       LINKAGE SECTION.
       01  LK-AMOUNT                 PIC 9(5).
       PROCEDURE DIVISION USING LK-AMOUNT.
       MAIN-PARA.
           MOVE LK-AMOUNT TO WS-AMOUNT
           CALL STATIC "EXTROUND" USING BY REFERENCE WS-AMOUNT
           MOVE WS-AMOUNT TO LK-AMOUNT
           GOBACK.
"""

STATIC_CALLED = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. EXTROUND.
       DATA DIVISION.
       LINKAGE SECTION.
       01  LK-AMOUNT                 PIC 9(5).
       PROCEDURE DIVISION USING LK-AMOUNT.
       MAIN-PARA.
           MOVE 77777 TO LK-AMOUNT
           GOBACK.
"""

SUITE_STATIC = """\
       TESTSUITE TSTSTATCALL 'CALL STATIC'
       PROGRAM STATCALL

       WORKING-STORAGE SECTION.
       01  T-AMOUNT                  PIC 9(5).

       TESTCASE 'the routine is mocked'
           MOCK CALL 'EXTROUND'
               MOVE 100 TO WS-AMOUNT
           END-MOCK
           MOVE 123 TO T-AMOUNT
           RUN USING T-AMOUNT
           EXPECT T-AMOUNT TO BE NUMERIC 100
           VERIFY CALL 'EXTROUND' HAPPENED ONCE

       TESTCASE 'the routine runs'
           MOVE 123 TO T-AMOUNT
           RUN USING T-AMOUNT
           EXPECT T-AMOUNT TO BE NUMERIC 77777
"""


@scenario("CALL-STATIC", "MOCK CALL and VERIFY CALL match a CALL STATIC by the name after STATIC; "
          "with no mock the routine of the project runs",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 2  Asserts: 3  Failures: 0  Skipped: 0  Errors: 0", "src/STATCALL.cbl  (STATCALL)"),
          absent=("CBLT-E", "CBLT-W315"))
def call_static(p):
    p.write("src/STATCALL.cbl", STATIC_CALLER)
    p.write("src/EXTROUND.cbl", STATIC_CALLED)
    p.write("tests/STATCALL.cblt", SUITE_STATIC)


# Literals joined with & (COBOL 2002) in every statement the in-program copy
# rebuilds instead of copying it line by line: a mocked CALL (its arguments
# and both phrases), the file statements under MOCK FILE (the AT END phrases
# of a READ, the FROM of a WRITE), OPEN and CLOSE of several files, and
# conditions measured per operand by --coverage. The FROM of the second WRITE
# is one literal too long for a line of the copy, which Cobalto joins with &.
AMP_LONG = "A" * 224 + "B" * 10
AMP_FREE = """\
       >>SOURCE FORMAT IS FREE
*> Synthetic program in free format: literals joined with &.
IDENTIFICATION DIVISION.
PROGRAM-ID. AMPFREE.
ENVIRONMENT DIVISION.
INPUT-OUTPUT SECTION.
FILE-CONTROL.
    SELECT IN-FILE ASSIGN TO "build/" & "ampin.dat"
        ORGANIZATION IS LINE SEQUENTIAL
        FILE STATUS IS WS-IN-STATUS.
    SELECT OUT-FILE ASSIGN TO "build/" &
                              "ampout.dat"
        ORGANIZATION IS LINE SEQUENTIAL
        FILE STATUS IS WS-OUT-STATUS.
DATA DIVISION.
FILE SECTION.
FD  IN-FILE.
01  IN-REC                    PIC X(20).
FD  OUT-FILE.
01  OUT-REC                   PIC X(240).
WORKING-STORAGE SECTION.
01  WS-IN-STATUS              PIC XX.
01  WS-OUT-STATUS             PIC XX.
01  WS-RESULT                 PIC X(20).
01  WS-CALLED                 PIC X(20).
01  WS-NOTE                   PIC X(20).
01  WS-CODE                   PIC X(4).
01  WS-FLAG                   PIC X.
01  WS-MATCH                  PIC X(12).
PROCEDURE DIVISION.
MAIN-PARA.
    OPEN INPUT IN-FILE OUTPUT OUT-FILE
    CALL "LOOKUP" USING BY CONTENT "ALPHA" &
                                   "BETA"
                        BY REFERENCE WS-RESULT
        ON EXCEPTION MOVE "NOT" & "FOUND" TO WS-CALLED
        NOT ON EXCEPTION MOVE "FOU" &
                              "ND" TO WS-CALLED
    END-CALL
    READ IN-FILE
        AT END MOVE "END OF " &
                    "INPUT" TO WS-NOTE
        NOT AT END MOVE "GOT " & "A RECORD" TO WS-NOTE
    END-READ
    WRITE OUT-REC FROM "HEADER " &
                       "LINE"
    WRITE OUT-REC FROM
    "{long}"
    CLOSE IN-FILE OUT-FILE
    STOP RUN.
CHECK-CODE.
    MOVE SPACES TO WS-MATCH
    IF WS-CODE = "AB" & "CD" OR WS-CODE = "EF" &
                                          "GH"
        MOVE "FULL" TO WS-MATCH
    END-IF
    IF WS-CODE = "AB" & "CD" OR "EF" & "GH"
        MOVE "SHORT" TO WS-MATCH(6:5)
    END-IF
    EVALUATE TRUE
        WHEN WS-CODE = "AB" & "CD" AND WS-FLAG = "Y"
            MOVE "W1" TO WS-MATCH(11:2)
        WHEN OTHER
            CONTINUE
    END-EVALUATE.
""".format(long=AMP_LONG)

SUITE_AMP_FREE = """\
       TESTSUITE TSTAMPF 'Literals joined with & (free format)'
       PROGRAM AMPFREE

       WORKING-STORAGE SECTION.
       01  T-LINES                   PIC 9.
       01  T-HEADER                  PIC X(20).
       01  T-LONG                    PIC X(240).

       BEFORE-EACH
           MOVE ZERO TO T-LINES
           MOVE SPACES TO T-HEADER T-LONG WS-CALLED WS-NOTE
           MOCK CALL 'LOOKUP'
               MOVE "MOCKED" TO WS-RESULT
           END-MOCK
           MOCK FILE OUT-FILE
               ON WRITE
                   ADD 1 TO T-LINES
                   IF T-LINES = 1
                       MOVE OUT-REC TO T-HEADER
                   ELSE
                       MOVE OUT-REC TO T-LONG
                   END-IF
           END-MOCK
       END-BEFORE

       TESTCASE 'the call, the read and the writes'
           MOCK FILE IN-FILE
               ON READ
                   MOVE "ONE" TO IN-REC
           END-MOCK
           RUN
           EXPECT WS-RESULT TO BE 'MOCKED'
           EXPECT WS-CALLED TO BE 'FOUND'
           EXPECT WS-NOTE TO BE 'GOT A RECORD'
           EXPECT T-HEADER TO BE 'HEADER LINE'
           EXPECT T-LONG(1:10) TO BE 'AAAAAAAAAA'
           EXPECT T-LONG(225:10) TO BE 'BBBBBBBBBB'
           EXPECT T-LONG(235:6) TO BE SPACES
           VERIFY CALL 'LOOKUP' HAPPENED ONCE
           VERIFY OPEN IN-FILE HAPPENED ONCE
           VERIFY WRITE OUT-FILE HAPPENED 2 TIMES
           VERIFY CLOSE OUT-FILE HAPPENED ONCE

       TESTCASE 'at the end of the input'
           MOCK FILE IN-FILE
           END-MOCK
           RUN
           EXPECT WS-NOTE TO BE 'END OF INPUT'

       TESTCASE 'a compound condition'
           MOVE "ABCD" TO WS-CODE
           MOVE "Y" TO WS-FLAG
           PERFORM CHECK-CODE
           EXPECT WS-MATCH TO BE 'FULL SHORTW1'

       TESTCASE 'an abbreviated condition'
           MOVE "EFGH" TO WS-CODE
           MOVE "N" TO WS-FLAG
           PERFORM CHECK-CODE
           EXPECT WS-MATCH TO BE 'FULL SHORT'
"""

AMP_FIXED = """\
      * Synthetic program in fixed format: a long FROM joined with &.
       IDENTIFICATION DIVISION.
       PROGRAM-ID. AMPFIXED.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT OUT-FILE ASSIGN TO "build/ampfixed.dat"
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD  OUT-FILE.
       01  OUT-REC                   PIC X(80).
       PROCEDURE DIVISION.
       MAIN-PARA.
           OPEN OUTPUT OUT-FILE
           WRITE OUT-REC FROM "THE FIRST PART OF THE REPORT HEADER " &
                              "AND THE SECOND PART OF IT"
           CLOSE OUT-FILE
           GOBACK.
"""

SUITE_AMP_FIXED = """\
       TESTSUITE TSTAMPX 'Literals joined with & (fixed format)'
       PROGRAM AMPFIXED

       WORKING-STORAGE SECTION.
       01  T-LINE                    PIC X(80).

       TESTCASE 'the header is written'
           MOCK FILE OUT-FILE
               ON WRITE
                   MOVE OUT-REC TO T-LINE
           END-MOCK
           RUN
           EXPECT T-LINE(1:36) TO BE 'THE FIRST PART OF THE REPORT HEADER'
           EXPECT T-LINE(37:25) TO BE 'AND THE SECOND PART OF IT'
"""


@scenario("OK-AMP", "literals joined with & in the statements the in-program copy rebuilds, with coverage",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 5  Asserts: 16  Failures: 0  Skipped: 0  Errors: 0", "PASS  the call, the read and the writes",
                  "PASS  an abbreviated condition", "PASS  the header is written",
                  'WS-CODE = "EF" & "GH" false', "src/AMPFREE.cbl  (AMPFREE)", "src/AMPFIXED.cbl  (AMPFIXED)"))
def ok_amp(p):
    """The copy of the free-format program joins with & the literal it
    splits, and no line of it continues a literal in column 7."""
    p.write("src/AMPFREE.cbl", AMP_FREE)
    p.write("tests/AMPFREE.cblt", SUITE_AMP_FREE)
    p.write("src/AMPFIXED.cbl", AMP_FIXED)
    p.write("tests/AMPFIXED.cblt", SUITE_AMP_FIXED)
    r = subprocess.run([*CLI, "test", "--generate-only"], cwd=p.root, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    with open(os.path.join(p.root, "build", "TSTAMPF.cbl"), encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    assert not [ln for ln in lines if ln[:6].strip() == "" and ln[6:7] == "-"], "a fixed-format continuation"
    i = next((k for k, ln in enumerate(lines) if ln.strip().startswith('"AAAA') and ln.endswith('" &')), None)
    assert i is not None, "the long literal is not joined with &"
    joined = lines[i].strip()[1:-3] + lines[i + 1].strip().split('" TO ')[0][1:]
    assert joined == AMP_LONG, joined


AMP_SQL = """\
       >>SOURCE FORMAT IS FREE
*> Synthetic program in free format: EXEC SQL among literals joined with &.
IDENTIFICATION DIVISION.
PROGRAM-ID. AMPSQL.
DATA DIVISION.
WORKING-STORAGE SECTION.
EXEC SQL INCLUDE SQLCA END-EXEC.
01  WS-CODE                   PIC X(8).
01  WS-NAME                   PIC X(20).
01  WS-NOTE                   PIC X(20).
PROCEDURE DIVISION.
MAIN-PARA.
    MOVE "CU" & "ST0001" TO WS-CODE
    EXEC SQL
        SELECT CUST_NAME INTO :WS-NAME
          FROM CUSTOMER
         WHERE CUST_CODE = :WS-CODE
    END-EXEC
    IF SQLCODE = 0
        MOVE "FOUND " & "IT" TO WS-NOTE
    ELSE
        MOVE "NOT " &
             "FOUND" TO WS-NOTE
    END-IF
    GOBACK.
"""

SUITE_AMP_SQL = """\
       TESTSUITE TSTAMPS 'EXEC SQL in a free-format program with &'
       PROGRAM AMPSQL

       TESTCASE 'the customer is found'
           MOCK SQL 'SELECT CUST_NAME'
               EXPECT WS-CODE TO BE 'CUST0001'
               MOVE "RIVERA" TO WS-NAME
           END-MOCK
           RUN
           EXPECT WS-NOTE TO BE 'FOUND IT'
           VERIFY SQL 'SELECT CUST_NAME' HAPPENED ONCE

       TESTCASE 'the customer is not found'
           MOCK SQL 'SELECT CUST_NAME'
               MOVE 100 TO SQLCODE
           END-MOCK
           RUN
           EXPECT WS-NOTE TO BE 'NOT FOUND'
"""


@scenario("OK-AMP-SQL", "EXEC SQL in a free-format program with literals joined with &, no precompiler",
          args=("test", "--coverage"), rc=0,
          expect=("CBLT-W309", "PASS  the customer is found", "PASS  the customer is not found",
                  "Cases: 2  Asserts: 4  Failures: 0  Skipped: 0  Errors: 0", "src/AMPSQL.cbl  (AMPSQL)"),
          absent=("CBLT-E",))
def ok_amp_sql(p):
    p.write("src/AMPSQL.cbl", AMP_SQL)
    p.write("tests/AMPSQL.cblt", SUITE_AMP_SQL)


@scenario("FAIL", "an EXPECT that fails: FAIL with expected and actual, exit 1", rc=1,
          expect=("FAIL  two plus three is five", "expected [6", "actual [5", "Failures: 1"))
def fail_case(p):
    base_project(p)
    p.write("tests/CALC.cblt", SUITE_EXT.replace("NUMERIC 5", "NUMERIC 6"))


@scenario("SPACES", "a program whose file name has a space compiles and runs, with and without coverage",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 1  Asserts: 1  Failures: 0  Skipped: 0  Errors: 0", "src/CALC V2.cbl  (CALC)"),
          absent=("CBLT-E", "CBLT-W305"))
def spaces(p):
    base_project(p)
    os.rename(os.path.join(p.root, "src", "CALC.cbl"), os.path.join(p.root, "src", "CALC V2.cbl"))


EDGE = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. EDGE.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-A                      PIC 9(4) VALUE 0.
       01  WS-N                      PIC 9(4) VALUE 0.
       01  WS-HITS                   PIC 9(4) VALUE 0.
       01  WS-TEXT                   PIC X(12) VALUE SPACES.
       PROCEDURE DIVISION.
       MAIN-PARA.
           PERFORM COPY-RECORD
           GOBACK.
       COPY-RECORD.
           MOVE "say ""hi"" x" TO WS-TEXT
           DISPLAY "SAVED. COPY IT"
           PERFORM UNTIL WS-N > 9
               IF WS-N = 3
                   EXIT PERFORM
               END-IF
               ADD 1 TO WS-N
           END-PERFORM
           IF WS-A = 1 OR ZERO
               ADD 1 TO WS-HITS.
           IF WS-A = 1 OR > 8 OR 5
               ADD 10 TO WS-HITS.
           IF NOT WS-A = 1 OR 2
               ADD 100 TO WS-HITS.
"""

EDGE_SUITE = """\
       TESTSUITE TSTEDGE 'Constructs the rewriter must leave compilable'
       PROGRAM EDGE

       TESTCASE 'with zero: the loop is left at 3 and two conditions hold'
           MOVE 0 TO WS-A
           PERFORM COPY-RECORD
           EXPECT WS-N TO BE NUMERIC 3
           EXPECT WS-HITS TO BE NUMERIC 101
           EXPECT WS-TEXT TO BE 'say "hi" x'

       TESTCASE 'with seven: only the relation with the last operator holds'
           MOVE 0 TO WS-N
           MOVE 0 TO WS-HITS
           MOVE 7 TO WS-A
           PERFORM COPY-RECORD
           EXPECT WS-HITS TO BE NUMERIC 110
"""


@scenario("EDGE", "EXIT PERFORM, a doubled quote, COPY inside a name and a literal, and abbreviated "
                  "conditions with ZERO, a changed operator and NOT: the instrumented copy compiles and counts them",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 2  Asserts: 4  Failures: 0  Skipped: 0  Errors: 0", "src/EDGE.cbl  (EDGE)"),
          absent=("CBLT-E", "CBLT-W305"))
def edge(p):
    p.write("src/EDGE.cbl", EDGE)
    p.write("tests/EDGE.cblt", EDGE_SUITE)


# A name saved as UTF-8: "Ñ" is two bytes. WS-LONG ends in "ÑZ" from byte 60,
# so the 60 bytes of the actual value that the results keep end inside "Ñ".
ENCNAME = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ENCNAME.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-NAME                   PIC X(10).
       01  WS-LONG                   PIC X(70).
       PROCEDURE DIVISION.
       0000-MAIN.
           MOVE "MUÑOZ" TO WS-NAME
           MOVE ALL "A" TO WS-LONG
           MOVE "ÑZ" TO WS-LONG(60:3)
           DISPLAY "señal: " WS-NAME
           STOP RUN.
       END PROGRAM ENCNAME.
"""

# The name of the third case takes 70 bytes: it is cut at 60, between two
# characters, and moved in pieces that end before a character that would not fit.
ENC_LONG_CASE = "año, señal, ñandú, über, çà, Ωμέγα: cut in bytes, 60 max"
ENC_SUITE = f"""\
       TESTSUITE TSTENC 'non-ASCII name'
       PROGRAM ENCNAME

       TESTCASE 'same bytes'
           RUN
           EXPECT WS-NAME TO BE 'MUÑOZ'

       TESTCASE 'different name, to see both values'
           RUN
           EXPECT WS-NAME TO BE 'MUÑOS'

       TESTCASE '{ENC_LONG_CASE}'
           RUN
           EXPECT WS-LONG TO BE SPACES
"""


@scenario("ENCODING", "text outside ASCII in values and descriptions, saved as UTF-8: the console, "
                      "results.json, junit.xml and sonar-tests.xml show it as written, and cuts fall "
                      "between characters",
          args=("test", "-v"), rc=1,
          expect=("PASS  same bytes", "FAIL  different name, to see both values",
                  "#2 EQUALS: expected [MUÑOS] actual [MUÑOZ]", "EXPECT WS-NAME TO BE 'MUÑOS'",
                  "FAIL  año, señal, ñandú, über, çà, Ωμέγα: cut in bytes  (1 of 1 asserts)",
                  "actual [" + "A" * 59 + "]", "> señal: MUÑOZ",
                  "Cases: 3  Asserts: 3  Failures: 2  Skipped: 0  Errors: 0"),
          absent=("Ã", "CBLT-E", "CBLT-W"))
def encoding(p):
    """The comparison works on bytes, so the verdict was always right; the
    reports decode each field of the results file as UTF-8 when it is valid
    UTF-8, and drop a character that the 60 bytes of a field cut in two."""
    p.write("src/ENCNAME.cbl", ENCNAME)
    p.write("tests/ENC.cblt", ENC_SUITE)
    r = subprocess.run([*CLI, "test"], cwd=p.root, capture_output=True, text=True, timeout=600)
    assert r.returncode == 1, r.stdout + r.stderr
    with open(os.path.join(p.root, "build", "results.json"), encoding="utf-8") as fh:
        cases = json.load(fh)["suites"][0]["cases"]
    long_name = "año, señal, ñandú, über, çà, Ωμέγα: cut in bytes"
    assert [c["name"] for c in cases] == ["same bytes", "different name, to see both values", long_name], cases
    assert [c["kind"] for c in cases] == ["internal"] * 3, cases
    assert all([x.rstrip() for x in c["output"]] == ["señal: MUÑOZ"] for c in cases), [c["output"] for c in cases]
    found = [(a["expected"], a["actual"], a["message"]) for c in cases for a in c["asserts"]]
    assert found == [("MUÑOZ", "MUÑOZ", "EXPECT WS-NAME TO BE 'MUÑOZ'"),
                     ("MUÑOS", "MUÑOZ", "EXPECT WS-NAME TO BE 'MUÑOS'"),
                     ("", "A" * 59, "EXPECT WS-LONG TO BE SPACES")], found
    junit = ET.parse(os.path.join(p.root, "build", "junit.xml")).getroot()
    names = [tc.get("name") for tc in junit.iter("testcase")]
    assert names == [c["name"] for c in cases], names
    failure = junit.find(".//testcase[@name='different name, to see both values']/failure")
    assert failure.get("message").endswith("(EXPECT WS-NAME TO BE 'MUÑOS')"), failure.get("message")
    sonar = ET.parse(os.path.join(p.root, "build", "sonar-tests.xml")).getroot()
    assert [tc.get("name") for tc in sonar.iter("testCase")] == names, list(sonar.iter("testCase"))
    failure = sonar.find(".//testCase[@name='different name, to see both values']/failure")
    assert failure.get("message") == "#2 EQUALS: expected [MUÑOS] actual [MUÑOZ]  (EXPECT WS-NAME TO BE 'MUÑOS')", \
        failure.get("message")


def to_column_72(code):
    """code padded with spaces up to column 72, counted in bytes as the
    compiler counts columns: a character outside ASCII takes two or more."""
    return code + " " * (72 - len(code.encode("utf-8")))


# The MOVE takes 72 bytes in 64 characters, so STOP RUN is in columns 73-80,
# which the compiler ignores; read by character, it was the 65th to 72nd.
IDAREA_MOVE = to_column_72('           MOVE "AÑO, ÑANDÚ, ÑOÑO, ÑU, ÑÑ" TO WS-NAME') + "STOP RUN"
IDAREA = f"""\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. IDAREA.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-NAME                   PIC X(32).
       01  WS-COUNT                  PIC 9(3) VALUE 0.
       PROCEDURE DIVISION.
       0000-MAIN.
{IDAREA_MOVE}
           ADD 1 TO WS-COUNT
           STOP RUN.
       END PROGRAM IDAREA.
"""

IDAREA_SUITE = """\
       TESTSUITE TSTIDA 'identification area'
       PROGRAM IDAREA

       TESTCASE 'columns 73-80 after text outside ASCII'
           RUN
           EXPECT WS-NAME TO BE 'AÑO, ÑANDÚ, ÑOÑO, ÑU, ÑÑ'
           EXPECT WS-COUNT TO BE NUMERIC 1
"""


@scenario("COLUMNS-BYTES", "in-program mode reads the code area of a fixed-format line up to its 72nd byte: "
                           "text in columns 73-80 after characters outside ASCII is not code",
          rc=0, expect=("Cases: 1  Asserts: 2  Failures: 0  Skipped: 0  Errors: 0",),
          absent=("CBLT-E", "CBLT-W"))
def columns_bytes(p):
    p.write("src/IDAREA.cbl", IDAREA)
    p.write("tests/IDAREA.cblt", IDAREA_SUITE)


# AÑO26 marks each line of the change in the sequence area: six bytes in five
# characters, so the indicator is the 6th character and Area A starts at the 7th.
SEQAREA = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. SEQAREA.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-A                      PIC 9 VALUE 0.
       PROCEDURE DIVISION.
AÑO26 MAIN-PARA.
AÑO26     PERFORM ADD-PARA
AÑO26     STOP RUN.
AÑO26 ADD-PARA.
AÑO26*    ADD 5 TO WS-A STOP RUN.
AÑO26     ADD 1 TO WS-A.
"""

SEQAREA_SUITE = """\
       TESTSUITE TSTSEQ 'sequence area outside ASCII'
       PROGRAM SEQAREA

       TESTCASE 'the program adds one'
           RUN
           EXPECT WS-A TO BE NUMERIC 1

       TESTCASE 'the paragraph adds one'
           MOVE 0 TO WS-A
           PERFORM ADD-PARA
           EXPECT WS-A TO BE NUMERIC 1
"""


@scenario("SEQUENCE-BYTES", "in-program mode reads columns 1-7 of a fixed-format line in bytes: after a "
                            "sequence area outside ASCII, a name in Area A and a comment line are read as the "
                            "compiler reads them",
          rc=0, expect=("Cases: 2  Asserts: 2  Failures: 0  Skipped: 0  Errors: 0",),
          absent=("CBLT-E", "CBLT-W"))
def sequence_bytes(p):
    assert len("AÑO26".encode("utf-8")) == 6
    p.write("src/SEQAREA.cbl", SEQAREA)
    p.write("tests/SEQAREA.cblt", SEQAREA_SUITE)


# A program saved in Latin-1: the Ñ is the byte D1. Its suites expect only
# ASCII, and pass only if the copies keep that byte: read as the replacement
# character, the Ñ takes 3 bytes, WS-NAME holds "MU" and 3 bytes, and the
# WHEN compares 1 byte with 3.
LATNAME = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. LATNAME.
      * Programa guardado en Latin-1: año, señal.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-NAME                   PIC X(5).
       01  WS-KIND                   PIC X(3).
       LINKAGE SECTION.
       01  LN-NAME                   PIC X(5).
       01  LN-KIND                   PIC X(3).
       PROCEDURE DIVISION USING LN-NAME LN-KIND.
       0000-MAIN.
           PERFORM 1000-SET
           MOVE WS-NAME TO LN-NAME
           MOVE WS-KIND TO LN-KIND
           GOBACK.
       1000-SET.
           MOVE "MUÑOZ" TO WS-NAME
           EVALUATE WS-NAME(3:1)
               WHEN "Ñ"
                   MOVE "ENE" TO WS-KIND
               WHEN OTHER
                   MOVE "OTR" TO WS-KIND
           END-EVALUATE
           IF WS-KIND = "ENE" OR WS-NAME(1:1) = "Ç"
               CONTINUE
           END-IF.
       END PROGRAM LATNAME.
"""
LAT_SUITE_IN = """\
       TESTSUITE TSTLATI 'Latin-1 program, in-program'
       PROGRAM LATNAME

       TESTCASE 'the in-program copy keeps the byte of the Ñ'
           PERFORM 1000-SET
           EXPECT WS-KIND TO BE 'ENE'
           EXPECT WS-NAME(4:2) TO BE 'OZ'
"""
LAT_SUITE_EXT = """\
       TESTSUITE TSTLATX 'Latin-1 program, through its interface'
       WORKING-STORAGE
       01  T-NAME                    PIC X(5).
       01  T-KIND                    PIC X(3).

       TESTCASE 'the instrumented copy keeps the byte of the Ñ'
           CALL "LATNAME" USING T-NAME T-KIND
           EXPECT T-KIND TO BE 'ENE'
           EXPECT T-NAME(4:2) TO BE 'OZ'
"""


@scenario("ENCODING-LATIN1", "a program saved in Latin-1: its in-program copy and its instrumented copy hold "
                             "its bytes, and the coverage report shows its characters",
          args=("test", "--coverage", "-v"), rc=0,
          expect=("PASS  the in-program copy keeps the byte of the Ñ",
                  "PASS  the instrumented copy keeps the byte of the Ñ",
                  "Cases: 2  Asserts: 4  Failures: 0  Skipped: 0  Errors: 0",
                  'branches not executed: 22 WHEN OTHER', '25 WS-NAME(1:1) = "Ç" true'),
          absent=("\ufffd", "CBLT-E", "CBLT-W", "Traceback"))
def encoding_latin1(p):
    """The copies are written with the bytes of the program, not with U+FFFD
    (EF BF BD) where a byte is not UTF-8; map.json and results.json carry
    the labels of the branches as UTF-8 text."""
    p.write("src/LATNAME.cbl", LATNAME, encoding="latin-1")
    p.write("tests/LATI.cblt", LAT_SUITE_IN)
    p.write("tests/LATX.cblt", LAT_SUITE_EXT)
    r = subprocess.run([*CLI, "test", "--coverage"], cwd=p.root, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    for copy in ("build/TSTLATI.cbl", "build/cov/LATNAME.cbl"):
        data = p.read_bytes(copy)
        assert b'           MOVE "MU\xd1OZ" TO WS-NAME\n' in data, copy
        assert b'               WHEN "\xd1"\n' in data, copy
        assert b"\xef\xbf\xbd" not in data, copy
    with open(os.path.join(p.root, "build", "cov", "map.json"), encoding="utf-8") as fh:
        labels = [b["label"] for b in json.load(fh)["programs"]["LATNAME"]["branches"]]
    assert 'WHEN "Ñ"' in labels, labels
    with open(os.path.join(p.root, "build", "results.json"), encoding="utf-8") as fh:
        rows = json.load(fh)["coverage"][0]["rows"]
    missed = [b for row in rows for b in row["missed_branches"]]
    assert '25 WS-NAME(1:1) = "Ç" true' in missed, missed


# A program saved in Latin-1: "Ñ" is the byte D1, which is not UTF-8. The
# external suite calls the program as it is (no copy), so the D1 reaches
# the output of the run; its own check is ASCII only, since a literal in a
# suite holds UTF-8 bytes.
LATIN1_NAME = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. LATNAME.
       DATA DIVISION.
       LINKAGE SECTION.
       01  LN-NAME                   PIC X(10).
       01  LN-STATUS                 PIC X(2).
       PROCEDURE DIVISION USING LN-NAME LN-STATUS.
       0000-MAIN.
           MOVE "MUÑOZ" TO LN-NAME
           DISPLAY "name: " LN-NAME
           DISPLAY "warning: AÑO" UPON SYSERR
           MOVE "OK" TO LN-STATUS
           GOBACK.
"""

LATIN1_SUITE = """\
       TESTSUITE TSTLATIN 'A program saved in Latin-1'

       WORKING-STORAGE SECTION.
       01  WS-NAME                   PIC X(10).
       01  WS-STATUS                 PIC X(2).

       TESTCASE 'the name it displays'
           CALL "LATNAME" USING WS-NAME WS-STATUS
           EXPECT WS-STATUS TO BE 'OK'
"""


@scenario("ENCODING-OUTPUT", "the output of a program saved in Latin-1: the console, results.json and "
                             "junit.xml show what it displays as its Latin-1 characters, with no U+FFFD",
          args=("test", "-v"), rc=0,
          expect=("PASS  the name it displays", "> name: MUÑOZ", "> warning: AÑO",
                  "Cases: 1  Asserts: 1  Failures: 0  Skipped: 0  Errors: 0"),
          absent=("\ufffd", "CBLT-E", "CBLT-W"))
def encoding_output(p):
    """The run step reads the bytes of the program's output and decodes
    each line on its own: as UTF-8 when it is valid UTF-8, as Latin-1
    otherwise. Its standard error too."""
    path = p.write("src/LATNAME.cbl", LATIN1_NAME, encoding="latin-1")
    with open(path, "rb") as fh:
        assert b"MU\xd1OZ" in fh.read()
    p.write("tests/LATIN.cblt", LATIN1_SUITE)
    r = subprocess.run([*CLI, "test"], cwd=p.root, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    with open(os.path.join(p.root, "build", "results.json"), encoding="utf-8") as fh:
        run = json.load(fh)
    case = run["suites"][0]["cases"][0]
    assert [x.rstrip() for x in case["output"]] == ["name: MUÑOZ"], case["output"]
    assert run["stderr"] == ["warning: AÑO"], run["stderr"]
    with open(os.path.join(p.root, "build", "junit.xml"), encoding="utf-8") as fh:
        junit = fh.read()
    assert "name: MUÑOZ" in junit and "\ufffd" not in junit, junit


# --- structured output: --json, results.json, --version ---------------------
@scenario("JSON", "test --json: the run model on standard output, equal to build/results.json",
          args=("test", "--json"), rc=1,
          expect=('"schema": 1', '"failed_asserts": 1', '"kind": "interface"', '"status": "failed"',
                  "FAIL  two plus three is five"))
def json_run(p):
    """Standard output is only the JSON (the console goes to stderr), it carries
    the expected and the actual value of the assert that failed, and it matches
    results.json."""
    fail_case(p)
    r = subprocess.run([*CLI, "test", "--json"], cwd=p.root, capture_output=True, text=True,
                       timeout=600)
    run = json.loads(r.stdout)
    case = run["suites"][0]["cases"][0]
    failed = [a for a in case["asserts"] if a["status"] == "failed"]
    assert run["ok"] is False and run["totals"]["cases"] == 1, run["totals"]
    assert failed and failed[0]["expected"].startswith("6") and failed[0]["actual"].startswith("5"), failed
    assert "FAIL  two plus three is five" in r.stderr and "FAIL" not in r.stdout
    with open(os.path.join(p.root, "build", "results.json"), encoding="utf-8") as fh:
        assert json.load(fh) == run, "results.json differs from the --json output"


@scenario("JSON-ERR", "test --json with a DSL error: the error also comes out as JSON, exit 2",
          args=("test", "--json"), rc=2,
          expect=('"code": "CBLT-E200"', '"schema": 1', "CBLT-E200: DSL syntax error"))
def json_error(p):
    base_project(p)
    p.write("tests/CALC.cblt", SUITE_EXT.replace("EXPECT WS-SUM TO BE NUMERIC 5", "EXPECT WS-SUM TO SMELL LIKE 5"))


@scenario("JSON-E201", "test --json with a compile error: each error with its file and line, or the compiler "
          "output when the profile cannot map it",
          args=("test", "--json"), rc=2,
          expect=('"code": "CBLT-E202"', '"details": [', '"code": "CBLT-E201"', '"file": "tests/CALC.cblt"',
                  '"line": 12', '"generated": "build/', "CBLT-E201: compile error in tests/CALC.cblt:12"))
def json_e201(p):
    """The location of a compile error reaches the JSON and the JUnit
    report, not only the console. With an error_regex that matches nothing,
    the compiler's own output takes its place, whichever stream it wrote:
    the stdout profile reports on standard output and leaves a notice on
    standard error."""
    e201(p)
    p.profile_from("unmapped", "gnucobol", error_regex="^NEVER$")
    p.profile_from("stdout", "gnucobol", compile="echo 'NOTICE: license checked' >&2; cobc -x -std=default "
                   "-I {lib} {incl} -o {exe} {driver} {lib}/CBLTLIB.cbl {tests} {sources} 2>&1")
    p.profile_from("stdout-unmapped", "stdout", error_regex="^NEVER$")

    def error_of(profile):
        r = subprocess.run([*CLI, "test", "--profile", profile, "--json"], cwd=p.root, capture_output=True,
                           text=True, timeout=600)
        assert r.returncode == 2, (profile, r.returncode, r.stderr)
        return json.loads(r.stdout)["error"], r.stderr

    error, console = error_of("unmapped")
    assert "details" not in error and "WS-NOSUCH" in error["output"] and "WS-NOSUCH" in console, error
    error, console = error_of("stdout")
    assert [(d["file"], d["line"]) for d in error["details"]] == [("tests/CALC.cblt", 12)], error
    error, console = error_of("stdout-unmapped")
    assert "WS-NOSUCH" in error["output"] and "NOTICE: license checked" in error["output"], error
    assert "WS-NOSUCH" in console and "NOTICE: license checked" in console, console
    r = subprocess.run([*CLI, "test"], cwd=p.root, capture_output=True, text=True, timeout=600)
    with open(os.path.join(p.root, "build", "junit.xml"), encoding="utf-8") as fh:
        junit = fh.read()
    assert r.returncode == 2 and "CBLT-E201: compile error in tests/CALC.cblt:12" in junit, junit


@scenario("JSON-COV", "test --coverage --json: the coverage of the program inside the model",
          args=("test", "--coverage", "--json"), rc=0,
          expect=('"coverage": [', '"program": "CALC"', '"statements": {', '"missed_lines": ['))
def json_coverage(p):
    base_project(p)


@scenario("PARSE-JSON", "parse --json: what the parser understands of the program, as data",
          args=("parse", "src/CALC.cbl", "--json"), rc=0,
          expect=('"program_ids": [', '"CALC"', '"paragraphs": [', '"schema": 1'))
def parse_json(p):
    base_project(p)


@scenario("PROFILES", "profiles --json: the built-in profiles plus the project's, which only state what changes",
          args=("test", "--profile", "strict"), rc=0,
          expect=("profile: strict", "Cases: 1  Asserts: 1  Failures: 0"))
def profiles_json(p):
    """A profile named like a built-in one overrides only the fields it
    states; one with "extends" starts from another; one with a field written
    as {"file": NAME} takes the text of a file next to cblt.json."""
    base_project(p)
    p.write("run.txt", "{exe}\n")
    p.config(lambda cfg: cfg.update(profiles={
        "gnucobol": {"description": "Site compiler"},
        "strict": {"extends": "gnucobol", "description": "Strict", "run": {"file": "run.txt"}}}))
    r = subprocess.run([*CLI, "profiles", "--json"], cwd=p.root, capture_output=True, text=True, timeout=600)
    doc = json.loads(r.stdout)
    by_name = {x["name"]: x for x in doc["profiles"]}
    assert doc["schema"] == 1 and doc["default"] == "gnucobol", doc
    assert by_name["gnucobol"]["description"] == "Site compiler", by_name["gnucobol"]
    assert by_name["strict"] == {"name": "strict", "kind": "local", "description": "Strict"}, by_name["strict"]
    assert by_name["vms-vsi-cobol"]["kind"] == "remote" and "gnucobol-ibm" in by_name, sorted(by_name)
    assert by_name["gnucobol-ibm-ebcdic"]["kind"] == "local", sorted(by_name)
    assert " * gnucobol" in r.stderr, r.stderr


@scenario("LIST", "list --json: suites and test cases as the CLI reads them; a broken file does not hide the others",
          args=("list",), rc=2, expect=("TSTCALC", "tests/CALC.cblt  (1 case(s))", "CBLT-E200", "BAD.cblt:4"))
def list_json(p):
    base_project(p)
    p.write("tests/BAD.cblt", "       TESTSUITE TSTBAD 'broken'\n\n\n           EXPECT T-SUM TO BE NUMERIC 5\n")
    p.write("tests/TSTOLD.cbl", "       IDENTIFICATION DIVISION.\n       PROGRAM-ID. TSTOLD.\n")
    r = subprocess.run([*CLI, "list", "--json"], cwd=p.root, capture_output=True, text=True, timeout=600)
    doc = json.loads(r.stdout)
    by_id = {s["id"]: s for s in doc["suites"]}
    assert doc["schema"] == 1 and sorted(by_id) == ["TSTCALC", "TSTOLD"], doc
    calc = by_id["TSTCALC"]
    assert calc["dsl"] and calc["line"] == 1 and calc["file"] == "tests/CALC.cblt", calc
    assert [c["name"] for c in calc["cases"]] == ["two plus three is five"] and calc["cases"][0]["ignored"] is False, calc
    assert calc["cases"][0]["line"] > 1, calc
    assert by_id["TSTOLD"] == {"id": "TSTOLD", "file": "tests/TSTOLD.cbl", "line": 2, "description": "",
                               "dsl": False, "program": None, "cases": []}, by_id["TSTOLD"]
    assert [(e["file"], e["line"], e["code"]) for e in doc["errors"]] == [("tests/BAD.cblt", 4, "CBLT-E200")], doc["errors"]


@scenario("VERSION", "--version shows the CLI version", args=("--version",), rc=0, expect=("Cobalto ",))
def version(p):
    pass


@scenario("FELL-OFF", "a GO TO takes the flow out of the executed paragraph: the test case fails, the next one still runs", rc=1,
          expect=("FAIL  jumps out of the paragraph", "actual [FELL OFF THE END OF THE PROGRAM]",
                  "PASS  the next test case still runs",
                  "Cases: 3  Asserts: 3  Failures: 1  Skipped: 0  Errors: 0"))
def fell_off(p):
    base_project(p)
    p.write("tests/CALCIN.cblt", suite_in("""\
       TESTCASE 'jumps out of the paragraph'
           PERFORM 5000-JUMP
           EXPECT WS-COUNT TO BE NUMERIC 0

       TESTCASE 'the next test case still runs'
           PERFORM 4000-INC
           EXPECT WS-COUNT TO BE NUMERIC 1
"""))


@scenario("MOCK-READ", "MOCK FILE on a READ without NOT AT END, without INTO and without FILE STATUS", rc=0,
          expect=("Cases: 3  Asserts: 5  Failures: 0  Skipped: 0  Errors: 0", "PASS  READ without phrases"))
def mock_read(p):
    p.write("src/READONLY.cbl", READONLY)
    p.write("tests/READONLY.cblt", SUITE_READONLY)


@scenario("VERIFY-COUNT", "a VERIFY counter goes past 99,999 without wrapping to zero, and a full counter "
          "stays full: only AT LEAST passes on it", rc=1,
          expect=("FAIL  100,000 ticks: NEVER HAPPENED fails", "expected [0.000] actual [100000.000]",
                  "PASS  100,001 ticks: HAPPENED 100001 TIMES passes",
                  "FAIL  full counter: the largest exact count fails",
                  "expected [999999998.000] actual [999999999.000]",
                  "PASS  full counter: AT LEAST the largest count passes",
                  "Cases: 4  Asserts: 4  Failures: 2  Skipped: 0  Errors: 0"))
def verify_count(p):
    p.write("src/TICKER.cbl", TICKER)
    p.write("tests/TICKER.cblt", SUITE_TICKER)


ACCTRC = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ACCTRC.
       DATA DIVISION.
       LINKAGE SECTION.
       01  LK-AMOUNT                 PIC S9(7)V99.
       01  LK-STATUS                 PIC X(8).
       PROCEDURE DIVISION USING LK-AMOUNT LK-STATUS.
       0000-MAIN.
           IF LK-AMOUNT < 0
               MOVE "REJECTED" TO LK-STATUS
               MOVE 12 TO RETURN-CODE
           ELSE
               MOVE "POSTED" TO LK-STATUS
               MOVE 0 TO RETURN-CODE
           END-IF
           GOBACK.
"""
SUITE_ACCTRC = """\
       TESTSUITE TSTACCRC 'Return code of a posting'

       WORKING-STORAGE SECTION.
       01  WS-AMOUNT                 PIC S9(7)V99.
       01  WS-STATUS                 PIC X(8).

       TESTCASE 'a negative amount is rejected with 12'
           MOVE -5 TO WS-AMOUNT
           CALL "ACCTRC" USING WS-AMOUNT WS-STATUS
           EXPECT WS-STATUS TO BE 'REJECTED'
           EXPECT RETURN-CODE TO BE NUMERIC 12
           EXPECT RETURN-CODE TO BE GREATER THAN 8

       TESTCASE 'each case starts with 0'
           EXPECT RETURN-CODE TO BE NUMERIC 0

       TESTCASE 'the last case leaves 12 behind'
           MOVE -5 TO WS-AMOUNT
           CALL "ACCTRC" USING WS-AMOUNT WS-STATUS
"""
POSTBTCH = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. POSTBTCH.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-ACCOUNT                PIC X(8) VALUE "AC000001".
       01  WS-AMOUNT                 PIC S9(7)V99 VALUE 100.
       PROCEDURE DIVISION.
       0000-MAIN.
           CALL "ACCTPOST" USING WS-ACCOUNT WS-AMOUNT
           IF RETURN-CODE NOT = 0
               MOVE 16 TO RETURN-CODE
               STOP RUN
           END-IF
           MOVE 0 TO RETURN-CODE
           STOP RUN.
"""
SUITE_POSTBTCH = """\
       TESTSUITE TSTPOSRC 'Return code of a batch step'
       PROGRAM POSTBTCH

       TESTCASE 'the posting fails: the step ends with 16'
           MOCK CALL 'ACCTPOST'
               MOVE 8 TO RETURN-CODE
               EXPECT WS-ACCOUNT TO BE 'AC000001'
           END-MOCK
           RUN
           VERIFY CALL 'ACCTPOST' HAPPENED ONCE
           VERIFY STOP HAPPENED ONCE
           EXPECT RETURN-CODE TO BE NUMERIC 16

       TESTCASE 'the posting works: the step ends with 0'
           MOCK CALL 'ACCTPOST'
           END-MOCK
           RUN
           VERIFY STOP HAPPENED ONCE
           EXPECT RETURN-CODE TO BE NUMERIC 0

       TESTCASE 'the last case leaves 16 behind'
           MOCK CALL 'ACCTPOST'
               MOVE 8 TO RETURN-CODE
           END-MOCK
           RUN
"""


def check_rc_run(p):
    """The same project without coverage: every case passes and the return
    code of the last case does not become the exit code of the binary."""
    r = subprocess.run([*CLI, "test", "--json"], cwd=p.root, capture_output=True, text=True, timeout=600)
    doc = json.loads(r.stdout)
    assert r.returncode == 0 and doc["ok"], (r.returncode, r.stderr[-2000:])
    assert doc["binary_exit"] == 0 and doc["totals"]["failed_asserts"] == 0, doc["totals"]


@scenario("RC-EXT", "RETURN-CODE after a CALL survives the asserts and coverage, and does not leak out of the suite",
          args=("test", "--coverage"), rc=0,
          expect=("PASS  a negative amount is rejected with 12", "PASS  each case starts with 0",
                  "Cases: 3  Asserts: 4  Failures: 0  Skipped: 0  Errors: 0  (binary exit: 0)"))
def rc_ext(p):
    p.write("src/ACCTRC.cbl", ACCTRC)
    p.write("tests/ACCTRC.cblt", SUITE_ACCTRC)
    check_rc_run(p)


@scenario("RC-LEAK", "a suite that never names RETURN-CODE: the return code of its last case does not become the exit code",
          rc=0, expect=("Cases: 1  Asserts: 1  Failures: 0  Skipped: 0  Errors: 0  (binary exit: 0)",))
def rc_leak(p):
    p.write("src/ACCTRC.cbl", ACCTRC)
    p.write("tests/ACCTRC.cblt", """\
       TESTSUITE TSTACCLK 'Posting without looking at the return code'

       WORKING-STORAGE SECTION.
       01  WS-AMOUNT                 PIC S9(7)V99.
       01  WS-STATUS                 PIC X(8).

       TESTCASE 'a negative amount is rejected'
           MOVE -5 TO WS-AMOUNT
           EXPECT WS-AMOUNT TO BE LESS THAN 0
           CALL "ACCTRC" USING WS-AMOUNT WS-STATUS
""")


ACCTRET = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ACCTRET.
       DATA DIVISION.
       LINKAGE SECTION.
       01  LK-AMOUNT                 PIC S9(7)V99.
       PROCEDURE DIVISION USING LK-AMOUNT.
       MAIN-PARA.
           IF LK-AMOUNT < 0
               GOBACK
                   RETURNING 12
           END-IF
           GOBACK.
"""


@scenario("RC-GOBACK", "a program that ends with GOBACK RETURNING and a suite that never names RETURN-CODE: no leak",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 1  Asserts: 1  Failures: 0  Skipped: 0  Errors: 0  (binary exit: 0)",))
def rc_goback(p):
    p.write("src/ACCTRET.cbl", ACCTRET)
    p.write("tests/ACCTRET.cblt", """\
       TESTSUITE TSTACCRT 'Posting without looking at the return code'

       WORKING-STORAGE SECTION.
       01  WS-AMOUNT                 PIC S9(7)V99.

       TESTCASE 'a negative amount is rejected'
           MOVE -5 TO WS-AMOUNT
           EXPECT WS-AMOUNT TO BE LESS THAN 0
           CALL "ACCTRET" USING WS-AMOUNT
""")
    check_rc_run(p)


ABNDBTCH = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ABNDBTCH.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-I                      PIC 9 VALUE 0.
       01  WS-BAD                    PIC 9 VALUE 2.
       PROCEDURE DIVISION.
       0000-MAIN.
           PERFORM 1000-RECORD 3 TIMES
           MOVE 0 TO RETURN-CODE
           STOP RUN.
       1000-RECORD.
           ADD 1 TO WS-I
           IF WS-I = WS-BAD
               PERFORM 9999-ABEND
           END-IF
           CALL "LOGREC".
       9999-ABEND.
           IF WS-I > 0
               MOVE 16 TO RETURN-CODE
               STOP RUN.
           MOVE 99 TO RETURN-CODE.
"""
SUITE_ABNDBTCH = """\
       TESTSUITE TSTABNRC 'Return code of a step that stops in a paragraph'
       PROGRAM ABNDBTCH

       BEFORE-EACH
           MOVE ZERO TO WS-I
           MOVE 2 TO WS-BAD
       END-BEFORE

       TESTCASE 'the second record abends with 16'
           MOCK CALL 'LOGREC'
           END-MOCK
           RUN
           VERIFY CALL 'LOGREC' HAPPENED AT LEAST 1 TIMES
           EXPECT RETURN-CODE TO BE NUMERIC 16

       TESTCASE 'with no bad record the step ends with 0'
           MOCK CALL 'LOGREC'
           END-MOCK
           MOVE 9 TO WS-BAD
           RUN
           EXPECT RETURN-CODE TO BE NUMERIC 0
"""


@scenario("RC-STOP", "after RUN, RETURN-CODE is the one at the first stop, even if the copy goes on running the caller",
          args=("test", "--coverage"), rc=0,
          expect=("PASS  the second record abends with 16", "PASS  with no bad record the step ends with 0",
                  "Cases: 2  Asserts: 3  Failures: 0  Skipped: 0  Errors: 0  (binary exit: 0)"))
def rc_stop(p):
    p.write("src/ABNDBTCH.cbl", ABNDBTCH)
    p.write("tests/ABNDBTCH.cblt", SUITE_ABNDBTCH)
    check_rc_run(p)


RETBTCH = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. RETBTCH.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-MODE                   PIC 9 VALUE 0.
       01  WS-RC                     PIC S9(4) VALUE 0.
       01  WS-CODES.
           05  WS-CODE               PIC 99 OCCURS 3.
       PROCEDURE DIVISION.
       0000-MAIN.
           MOVE 4 TO WS-CODE(1)
           MOVE 8 TO WS-CODE(2)
           MOVE 12 TO WS-CODE(3)
           EVALUATE WS-MODE
               WHEN 1
                   PERFORM 9000-FAIL
               WHEN 2
                   STOP RUN WITH ERROR STATUS
               WHEN 3
                   STOP RUN RETURNING WS-CODE OF WS-CODES (3)
               WHEN 4
                   GOBACK GIVING 6
               WHEN 5
                   MOVE 4 TO RETURN-CODE
                   STOP RUN WITH NORMAL STATUS
           END-EVALUATE
           MOVE 3 TO RETURN-CODE
           STOP RUN.
       9000-FAIL.
           MOVE 20 TO WS-RC
           STOP RUN RETURNING WS-RC.
"""
SUITE_RETBTCH = """\
       TESTSUITE TSTRETRC 'Return code given by the stop itself'
       PROGRAM RETBTCH

       TESTCASE 'RETURNING in a performed paragraph'
           MOVE 1 TO WS-MODE
           RUN
           EXPECT RETURN-CODE TO BE NUMERIC 20

       TESTCASE 'WITH ERROR STATUS and no value'
           MOVE 2 TO WS-MODE
           RUN
           EXPECT RETURN-CODE TO BE NUMERIC 1

       TESTCASE 'RETURNING a subscripted item'
           MOVE 3 TO WS-MODE
           RUN
           EXPECT RETURN-CODE TO BE NUMERIC 12

       TESTCASE 'GOBACK GIVING'
           MOVE 4 TO WS-MODE
           RUN
           EXPECT RETURN-CODE TO BE NUMERIC 6

       TESTCASE 'WITH NORMAL STATUS over a return code of 4'
           MOVE 5 TO WS-MODE
           RUN
           EXPECT RETURN-CODE TO BE NUMERIC 0

       TESTCASE 'a plain STOP RUN'
           MOVE 0 TO WS-MODE
           RUN
           EXPECT RETURN-CODE TO BE NUMERIC 3
"""


@scenario("RC-RET", "after RUN, RETURN-CODE is the value given by STOP RUN RETURNING, GOBACK GIVING or WITH STATUS",
          args=("test", "--coverage"), rc=0,
          expect=("PASS  RETURNING in a performed paragraph", "PASS  WITH ERROR STATUS and no value",
                  "PASS  RETURNING a subscripted item", "PASS  GOBACK GIVING",
                  "PASS  WITH NORMAL STATUS over a return code of 4", "PASS  a plain STOP RUN",
                  "Cases: 6  Asserts: 6  Failures: 0  Skipped: 0  Errors: 0  (binary exit: 0)"))
def rc_ret(p):
    p.write("src/RETBTCH.cbl", RETBTCH)
    p.write("tests/RETBTCH.cblt", SUITE_RETBTCH)
    check_rc_run(p)


@scenario("RC-IN", "RETURN-CODE after RUN, and set in a MOCK CALL, survives the asserts and coverage",
          args=("test", "--coverage"), rc=0,
          expect=("PASS  the posting fails: the step ends with 16", "PASS  the posting works: the step ends with 0",
                  "Cases: 3  Asserts: 6  Failures: 0  Skipped: 0  Errors: 0  (binary exit: 0)",
                  "Interface cases: 3  internal: 0"))
def rc_in(p):
    p.write("src/POSTBTCH.cbl", POSTBTCH)
    p.write("tests/POSTBTCH.cblt", SUITE_POSTBTCH)
    check_rc_run(p)


# A made-up batch step that stops in a paragraph it performed, the usual
# abend paragraph: production reads no record after the bad one (#53).
RCBATCH = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. RCBATCH.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT IN-FILE ASSIGN TO "INFILE"
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD  IN-FILE.
       01  IN-REC                    PIC X(10).
       WORKING-STORAGE SECTION.
       01  WS-EOF                    PIC X VALUE "N".
       01  WS-COUNT                  PIC 9(4) VALUE 0.
       01  WS-CALLS                  PIC 9(4) VALUE 0.
       PROCEDURE DIVISION.
       0000-MAIN.
           OPEN INPUT IN-FILE
           PERFORM UNTIL WS-EOF = "Y"
               READ IN-FILE
                   AT END MOVE "Y" TO WS-EOF
                   NOT AT END PERFORM 2000-RECORD
               END-READ
           END-PERFORM
           CLOSE IN-FILE
           STOP RUN.
       2000-RECORD.
           ADD 1 TO WS-COUNT
           IF IN-REC(1:3) = "BAD"
               PERFORM 9999-ABEND
           END-IF
           CALL "RCSUBP" USING WS-CALLS.
       9999-ABEND.
           MOVE 16 TO RETURN-CODE
           STOP RUN.
"""
RCSUBP = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. RCSUBP.
       DATA DIVISION.
       LINKAGE SECTION.
       01  LK-CALLS                  PIC 9(4).
       PROCEDURE DIVISION USING LK-CALLS.
           ADD 1 TO LK-CALLS
           EXIT PROGRAM.
"""
SUITE_RCBATCH = """\
       TESTSUITE TSTRCBAT 'A stop in a performed paragraph'
       PROGRAM RCBATCH

       WORKING-STORAGE SECTION.
       01  T-BAD                     PIC 9 VALUE 0.

       BEFORE-EACH
           MOVE "N" TO WS-EOF
           MOVE ZERO TO WS-COUNT WS-CALLS
           MOCK FILE IN-FILE
               ON READ
                   EVALUATE CBLT-READ-COUNT
                       WHEN 1 MOVE "GOOD1" TO IN-REC
                       WHEN 2 MOVE "GOOD2" TO IN-REC
                       WHEN 3 MOVE "GOOD3" TO IN-REC
                       WHEN OTHER SET CBLT-AT-END TO TRUE
                   END-EVALUATE
                   IF CBLT-READ-COUNT = T-BAD
                       MOVE "BAD" TO IN-REC(1:3)
                   END-IF
           END-MOCK
       END-BEFORE

       AFTER-EACH
           MOVE 0 TO T-BAD
       END-AFTER

       TESTCASE 'a bad second record ends the step with 16'
           MOVE 2 TO T-BAD
           RUN
           EXPECT RETURN-CODE TO BE NUMERIC 16
           EXPECT WS-COUNT TO BE NUMERIC 2
           EXPECT WS-CALLS TO BE NUMERIC 1
           VERIFY STOP HAPPENED ONCE
           VERIFY READ IN-FILE HAPPENED 2 TIMES
           VERIFY CLOSE IN-FILE NEVER HAPPENED

       TESTCASE 'three good records end the step with 0'
           RUN
           EXPECT RETURN-CODE TO BE NUMERIC 0
           EXPECT WS-COUNT TO BE NUMERIC 3
           EXPECT WS-CALLS TO BE NUMERIC 3
           VERIFY STOP HAPPENED ONCE
           VERIFY CLOSE IN-FILE HAPPENED ONCE

       TESTCASE 'two runs in one case: each one stops where it has to'
           MOVE 1 TO T-BAD
           RUN
           EXPECT WS-COUNT TO BE NUMERIC 1
           EXPECT WS-CALLS TO BE NUMERIC 0
           MOVE 3 TO T-BAD
           MOVE ZERO TO WS-COUNT CBLT-HIT-TAB
           RUN
           EXPECT WS-COUNT TO BE NUMERIC 3
           EXPECT WS-CALLS TO BE NUMERIC 2
           EXPECT RETURN-CODE TO BE NUMERIC 16

       TESTCASE 'the last case stops in the abend paragraph'
           MOVE 1 TO T-BAD
           RUN
           EXPECT WS-COUNT TO BE NUMERIC 1
"""


@scenario("STOP-PERF", "after a stop in a performed paragraph, reached from RUN, nothing of the program runs",
          args=("test", "--coverage"), rc=0,
          expect=("PASS  a bad second record ends the step with 16  (6 asserts)",
                  "PASS  three good records end the step with 0  (5 asserts)",
                  "PASS  two runs in one case: each one stops where it has to  (5 asserts)",
                  "PASS  the last case stops in the abend paragraph  (1 asserts)",
                  "Cases: 4  Asserts: 17  Failures: 0  Skipped: 0  Errors: 0  (binary exit: 0)"))
def stop_perf(p):
    p.write("src/RCBATCH.cbl", RCBATCH)
    p.write("src/RCSUBP.cbl", RCSUBP)
    p.write("tests/RCBATCH.cblt", SUITE_RCBATCH)
    check_rc_run(p)
    # the driver calls the suite until it has run its last case
    with open(os.path.join(p.root, "build", "CBLTDRV.cbl")) as fh:
        assert 'CALL "TSTRCBAT" USING CBLT-CTX WS-MORE' in fh.read()


@scenario("STOP-NEST", "a RUN inside a statement of the test case, in a program that stops, is an error", rc=2,
          expect=("CBLT-E200", "tests/RCBATCH.cblt:7", "RUN inside another statement of the test case"))
def stop_nest(p):
    p.write("src/RCBATCH.cbl", RCBATCH)
    p.write("src/RCSUBP.cbl", RCSUBP)
    p.write("tests/RCBATCH.cblt", """\
       TESTSUITE TSTRCBAT 'A stop in a performed paragraph'
       PROGRAM RCBATCH

       TESTCASE 'RUN inside an IF'
           MOVE "Y" TO WS-EOF
           IF WS-COUNT = 0
               RUN
           END-IF
           EXPECT WS-COUNT TO BE NUMERIC 0
""")


# A made-up program that stops from inside the input procedure and the
# output procedure of a SORT, through its abend paragraph.
SORTSTOP = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. SORTSTOP.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT SORT-WORK ASSIGN TO "SORTWK".
       DATA DIVISION.
       FILE SECTION.
       SD  SORT-WORK.
       01  SORT-REC.
           05  SORT-KEY              PIC 9(3).
       WORKING-STORAGE SECTION.
       01  WS-MODE                   PIC X VALUE "N".
       01  WS-I                      PIC 9(3) VALUE 0.
       01  WS-RELEASED               PIC 9(3) VALUE 0.
       01  WS-RETURNED               PIC 9(3) VALUE 0.
       01  WS-FIRST                  PIC 9(3) VALUE 0.
       01  WS-AFTER                  PIC 9(3) VALUE 0.
       01  WS-EOF                    PIC X VALUE "N".
       PROCEDURE DIVISION.
       0000-MAIN.
           SORT SORT-WORK ON ASCENDING KEY SORT-KEY
               INPUT PROCEDURE 1000-FEED
               OUTPUT PROCEDURE 2000-DRAIN
           ADD 1 TO WS-AFTER
           STOP RUN.
       1000-FEED.
           PERFORM VARYING WS-I FROM 5 BY -1 UNTIL WS-I < 1
               IF WS-MODE = "I" AND WS-I = 3
                   PERFORM 9999-ABEND
               END-IF
               MOVE WS-I TO SORT-KEY
               RELEASE SORT-REC
               ADD 1 TO WS-RELEASED
           END-PERFORM.
       2000-DRAIN.
           PERFORM UNTIL WS-EOF = "Y"
               RETURN SORT-WORK
                   AT END MOVE "Y" TO WS-EOF
                   NOT AT END
                       ADD 1 TO WS-RETURNED
                       IF WS-RETURNED = 1
                           MOVE SORT-KEY TO WS-FIRST
                       END-IF
                       IF WS-MODE = "O" AND WS-RETURNED = 2
                           PERFORM 9999-ABEND
                       END-IF
               END-RETURN
           END-PERFORM.
       9999-ABEND.
           MOVE 16 TO RETURN-CODE
           STOP RUN.
"""
SUITE_SORTSTOP = """\
       TESTSUITE TSTSORT 'A stop inside a SORT procedure'
       PROGRAM SORTSTOP

       BEFORE-EACH
           MOVE "N" TO WS-MODE WS-EOF
           MOVE ZERO TO WS-RELEASED WS-RETURNED WS-FIRST WS-AFTER
       END-BEFORE

       TESTCASE 'no stop: five records sorted'
           RUN
           EXPECT WS-RELEASED TO BE NUMERIC 5
           EXPECT WS-RETURNED TO BE NUMERIC 5
           EXPECT WS-FIRST TO BE NUMERIC 1
           EXPECT WS-AFTER TO BE NUMERIC 1
           EXPECT RETURN-CODE TO BE NUMERIC 0

       TESTCASE 'stop in the input procedure'
           MOVE "I" TO WS-MODE
           RUN
           EXPECT WS-RELEASED TO BE NUMERIC 2
           EXPECT WS-RETURNED TO BE NUMERIC 0
           EXPECT WS-AFTER TO BE NUMERIC 0
           EXPECT RETURN-CODE TO BE NUMERIC 16
           VERIFY STOP HAPPENED ONCE

       TESTCASE 'after it, a sort with no stop still works'
           RUN
           EXPECT WS-RELEASED TO BE NUMERIC 5
           EXPECT WS-RETURNED TO BE NUMERIC 5
           EXPECT WS-FIRST TO BE NUMERIC 1

       TESTCASE 'stop in the output procedure'
           MOVE "O" TO WS-MODE
           RUN
           EXPECT WS-RELEASED TO BE NUMERIC 5
           EXPECT WS-RETURNED TO BE NUMERIC 2
           EXPECT WS-AFTER TO BE NUMERIC 0
           EXPECT RETURN-CODE TO BE NUMERIC 16
           VERIFY STOP HAPPENED ONCE

       TESTCASE 'after it, a sort with no stop still works too'
           RUN
           EXPECT WS-RELEASED TO BE NUMERIC 5
           EXPECT WS-RETURNED TO BE NUMERIC 5
           EXPECT WS-FIRST TO BE NUMERIC 1
           EXPECT WS-AFTER TO BE NUMERIC 1
"""


@scenario("STOP-SORT", "a stop inside the input or the output procedure of a SORT, reached from RUN, ends it "
          "there, and the next SORT works",
          args=("test", "--coverage"), rc=0,
          expect=("PASS  stop in the input procedure  (5 asserts)",
                  "PASS  after it, a sort with no stop still works  (3 asserts)",
                  "PASS  stop in the output procedure  (5 asserts)",
                  "PASS  after it, a sort with no stop still works too  (4 asserts)",
                  "Cases: 5  Asserts: 22  Failures: 0  Skipped: 0  Errors: 0  (binary exit: 0)"))
def stop_sort(p):
    p.write("src/SORTSTOP.cbl", SORTSTOP)
    p.write("tests/SORTSTOP.cblt", SUITE_SORTSTOP)
    check_rc_run(p)


# --- E1xx: project and profiles -----------------------------------------
@scenario("E100", "no suite matches --filter", args=("test", "--filter", "ZZZ"), rc=2,
          expect=("CBLT-E100",))
def e100(p):
    base_project(p)


@scenario("E101", "profile that does not exist", args=("test", "--profile", "nosuch"), rc=2,
          expect=("CBLT-E101", "nosuch", "available: gnucobol"))
def e101(p):
    base_project(p)


@scenario("E102", "remote profile without a host", args=("test", "--profile", "vms-vsi-cobol"), rc=2,
          expect=("CBLT-E102", "vms-vsi-cobol"))
def e102(p):
    base_project(p)


@scenario("E103", "cblt.json is missing", args=("--config", "other.json", "test"), rc=2,
          expect=("CBLT-E103", "other.json"))
def e103(p):
    base_project(p)


@scenario("E104", "the upload to the host fails", args=("test", "--profile", "bad-upload"), rc=2,
          expect=("CBLT-E104",))
def e104(p):
    base_project(p)
    p.profile_from("bad-upload", "remote-sim", upload="false")


@scenario("E105", "the remote build does not leave the marker", args=("test", "--profile", "no-marker"), rc=2,
          expect=("CBLT-E105", "CBLT-BUILD-OK"))
def e105(p):
    base_project(p)
    p.profile_from("no-marker", "remote-sim", invoke="true")


@scenario("E106", "report without the --generate-only manifest", args=("report", "--results", "CBLT_RESULTS.DAT"), rc=2,
          expect=("CBLT-E106", "cblt-manifest.json"))
def e106(p):
    base_project(p)


# Screen of a VMS terminal: DCL echoes (SET VERIFY), a batch queue notice and
# a line with an indented '$' that is program output and must be kept.
VMS_SCREEN = """\
$ @CBLT_RUN.COM
$ DEFINE/USER_MODE CBLT_RESULTS CBLT_RESULTS.DAT
$ RUN CBLTDRV.EXE
CBLT-T|TSTCALC
CBLT-C|two plus three is five
   $5.00 edited total
Job CALC (queue SYS$BATCH, entry 7) completed
$ SET NOVERIFY
CBLT-RUN-OK
"""


def returned_records(p):
    """Runs the suite with remote-sim to get a manifest and results, and
    returns the records padded to 200, as the driver leaves them."""
    base_project(p)
    r = subprocess.run([*CLI, "test", "--profile", "remote-sim"], cwd=p.root,
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    raw = open(os.path.join(p.root, "build", "cblt-results.dat"), "rb").read().decode("latin-1")
    recs = [raw[i:i + 200] for i in range(0, len(raw), 200)] if "\n" not in raw else raw.splitlines()
    return [x.ljust(200) for x in recs if x.strip()]


def write_returned(p, rel, lines, final_newline=True):
    """Writes a file the way it ends up when copied by hand as text on Windows:
    CRLF line endings, with or without a final newline."""
    with open(os.path.join(p.root, rel), "w", encoding="latin-1", newline="") as fh:
        fh.write("\r\n".join(lines) + ("\r\n" if final_newline else ""))


@scenario("REPORT", "report reads results and screen output returned by hand from the host",
          args=("report", "--results", "returned.dat", "--output", "screen.txt", "-v"), rc=0,
          expect=("results returned from the host", "PASS  two plus three is five", "> " + "   $5.00 edited total",
                  "Cases: 1  Asserts: 1  Failures: 0  Skipped: 0  Errors: 0"),
          absent=("CBLT-E", "W301", "W307", "> $", "> Job "))
def report_ok(p):
    """The file comes back with one line per record, CRLF and without the
    trailing spaces; the screen has DCL echoes and a batch queue notice."""
    write_returned(p, "returned.dat", [x.rstrip() for x in returned_records(p)])
    p.write("screen.txt", VMS_SCREEN)


@scenario("REPORT-VMS", "report on content copied from an OpenVMS terminal (CRLF, padding up to 200, no final newline, last record of 199 bytes, padded markers)",
          args=("report", "--results", "returned.dat", "--output", "screen.txt", "-v"), rc=0,
          expect=("PASS  two plus three is five", "> result: 000000500",
                  "Cases: 1  Asserts: 1  Failures: 0  Skipped: 0  Errors: 0  (binary exit: 0)"),
          absent=("CBLT-E", "W301", "W307"))
def report_vms(p):
    """The way the content comes back from VSI COBOL on OpenVMS, reproduced
    with the data of this suite: the records keep the padding up to 200 except
    the last one, which is left at 199 and without a final newline; the screen
    markers carry the padding of the COBOL field, with no DCL echoes; and VSI
    COBOL displays a field with an implied decimal point without the point."""
    recs = returned_records(p)
    write_returned(p, "returned.dat", recs[:-1] + [recs[-1][:199]], final_newline=False)
    write_returned(p, "screen.txt", ["CBLT-T|" + "TSTCALC".ljust(30),
                                       "CBLT-C|" + "two plus three is five".ljust(60),
                                       "result: 000000500", "CBLT-RUN-OK"])


@scenario("W307", "report warns when the copy from the terminal cut the lines (column 109)",
          args=("report", "--results", "returned.dat"), rc=0,
          expect=("CBLT-W307: 2 assert record(s) arrived cut at column 109",
                  "PASS  two plus three is five",
                  "Cases: 1  Asserts: 1  Failures: 0  Skipped: 0  Errors: 0"),
          absent=("CBLT-E", "W301"))
def w307(p):
    """The other way the content comes back from that system: every line cut
    at column 109 and the last one without padding. The totals and the short
    values read fine, the description of each assert is lost and the report
    warns about it."""
    recs = returned_records(p)
    write_returned(p, "returned.dat", [x[:109] for x in recs[:-1]] + [recs[-1].rstrip()],
                   final_newline=False)


# --- E2xx: DSL, build, 80 columns ----------------------------------------
@scenario("E200", "unrecognized EXPECT, with file and line", rc=2,
          expect=("CBLT-E200", "tests/CALC.cblt:12", "unrecognized EXPECT"))
def e200(p):
    base_project(p)
    p.write("tests/CALC.cblt", SUITE_EXT.replace("EXPECT WS-SUM TO BE NUMERIC 5", "EXPECT WS-SUM TO SMELL LIKE 5"))


@scenario("E200-NOT", "EXPECT NOT with a numeric form is an error, not a check that always passes", rc=2,
          expect=("CBLT-E200", "tests/CALC.cblt:12", "NOT is only supported"))
def e200_not(p):
    base_project(p)
    p.write("tests/CALC.cblt", SUITE_EXT.replace("EXPECT WS-SUM TO BE NUMERIC 5", "EXPECT WS-SUM NOT TO BE NUMERIC 9"))


@scenario("E200-COUNT", "a VERIFY count above what a counter holds is an error, not a check that passes "
          "with the count cut to fit", rc=2,
          expect=("CBLT-E200", "tests/TICKER.cblt:6",
                  "the count 1000000000000001 is above 999999998, the largest count a VERIFY can check"))
def e200_count(p):
    p.write("src/TICKER.cbl", TICKER)
    p.write("tests/TICKER.cblt", """\
       TESTSUITE TSTTICK 'VERIFY counters'
       PROGRAM TICKER
       TESTCASE 'one tick'
           MOVE 1 TO WS-LIMIT
           RUN
           VERIFY PARAGRAPH 1000-TICK HAPPENED AT LEAST 1000000000000001 TIMES
""")


@scenario("E200-SUITE", "file without TESTSUITE", rc=2, expect=("CBLT-E200", "TESTSUITE is missing"))
def e200_suite(p):
    base_project(p)
    p.write("tests/CALC.cblt", "       TESTCASE 'no header'\n           EXPECT WS-X TO BE 'A'\n")


@scenario("E201", "compile error mapped to the line of the .cblt", rc=2,
          expect=("CBLT-E201", "tests/CALC.cblt:12", "CBLT-E202"))
def e201(p):
    base_project(p)
    p.write("tests/CALC.cblt", SUITE_EXT.replace("           EXPECT WS-SUM TO BE NUMERIC 5",
                                                "           MOVE 1 TO WS-NOSUCH\n           EXPECT WS-SUM TO BE NUMERIC 5"))


@scenario("E203", "source with a line longer than 80 columns in a profile with pad80",
          args=("test", "--profile", "remote-sim"), rc=2, expect=("CBLT-E203", "src/CALC.cbl:"))
def e203(p):
    base_project(p)
    p.write("src/CALC.cbl", CALC.replace("           ADD 1 TO WS-COUNT.\n", long_line(90)))


@scenario("W303", "text in columns 73-80: warns and continues", args=("test", "--profile", "remote-sim"), rc=0,
          expect=("CBLT-W303", "columns 73-80", "Cases: 1  Asserts: 1  Failures: 0"))
def w303(p):
    base_project(p)
    p.write("src/CALC.cbl", CALC.replace("           ADD 1 TO WS-COUNT.\n", long_line(78)))


@scenario("W303-BYTES", "columns 73-80 are counted in bytes: a comment line of 72 characters and 76 bytes "
                        "warns, and the build still passes", args=("test", "--profile", "remote-sim"), rc=0,
          expect=("CBLT-W303", "src/CALC.cbl:20: text in columns 73-80",
                  "Cases: 1  Asserts: 1  Failures: 0"),
          absent=("CBLT-E",))
def w303_bytes(p):
    base_project(p)
    comment = "      * " + "AÑO ÑOÑO ÑU".ljust(64, "-")
    assert (len(comment), len(comment.encode("utf-8"))) == (72, 76)
    p.write("src/CALC.cbl", CALC.replace("       0000-MAIN.\n", comment + "\n       0000-MAIN.\n"))


# --- E3xx / W30x: execution ----------------------------------------------
@scenario("E300", "the executable leaves no results file", args=("test", "--profile", "no-run"), rc=2,
          expect=("CBLT-E300",))
def e300(p):
    base_project(p)
    p.profile_from("no-run", "gnucobol", run="true")


@scenario("ERR-REPORT", "a run that stops with exit code 2 writes the error to junit.xml, sonar-tests.xml and "
          "results.json, and leaves the coverage reports as they were",
          args=("test", "--coverage"), rc=2, expect=("CBLT-E201", "CBLT-E202"))
def err_reports(p):
    """None of the reports a CI step or a script reads is left from an
    earlier run: after a compile error they hold the error, the same model
    --json writes. The coverage reports keep the last run with coverage, and
    --no-run, which is not a test run, does not touch any report."""
    build = os.path.join(p.root, "build")

    def run(*args, rc):
        r = subprocess.run([*CLI, *args], cwd=p.root, capture_output=True, text=True, timeout=600)
        assert r.returncode == rc, (args, r.returncode, r.stdout + r.stderr)
        return r

    def read(name):
        with open(os.path.join(build, name), encoding="utf-8") as fh:
            return fh.read()

    base_project(p)
    run("test", "--coverage", rc=0)
    passed = read("results.json")
    coverage = [read(n) for n in ("lcov.info", "coverage.xml", "sonar-coverage.xml")]
    run("test", "--no-run", rc=0)
    assert read("results.json") == passed, "--no-run changed results.json"
    good = SUITE_EXT
    e201(p)
    r = run("test", "--coverage", "--json", rc=2)
    doc = json.loads(read("results.json"))
    assert json.loads(r.stdout) == doc, "results.json differs from the --json output"
    assert doc["ok"] is False and doc["error"]["code"] == "CBLT-E202" and doc["suites"] == [], doc
    assert 'testcase name="CBLT-E202" classname="cobalto"' in read("junit.xml"), read("junit.xml")
    assert "<file" not in read("sonar-tests.xml"), read("sonar-tests.xml")
    assert [read(n) for n in ("lcov.info", "coverage.xml", "sonar-coverage.xml")] == coverage
    p.write("tests/CALC.cblt", good)
    run("test", rc=0)
    run("report", "--results", "CBLT_RESULTS.DAT", rc=2)
    assert json.loads(read("results.json"))["error"]["code"] == "CBLT-E106"
    e201(p)


@scenario("ABORT", "a suite aborts: ERROR, the next one never starts (W301), exit 1", rc=1,
          expect=("ERROR", "CBLT-W301", "1 test(s) never started", "Errors: 2"))
def abort(p):
    base_project(p)
    p.write("tests/A.cblt", """\
       TESTSUITE TSTABORT 'Aborts'

       TESTCASE 'calls a missing program without ON EXCEPTION'
           CALL "NOSUCH"
""")
    p.write("tests/Z.cblt", """\
       TESTSUITE TSTZ 'Never starts'

       TESTCASE 'never gets to run'
           CONTINUE
""")
    os.remove(os.path.join(p.root, "tests", "CALC.cblt"))


@scenario("W308", "a failure after the log of the suite is full is an error, not a pass", rc=1,
          expect=("PASS  more asserts than the log keeps  (499 asserts)",
                  "ERROR 1 failed assert(s) have no detail",
                  "CBLT-W308: TSTCALC ran 506 assert(s) and 1 failed, but the detail of only 499 arrived",
                  "Cases: 1  Asserts: 506  Failures: 1  Skipped: 0  Errors: 1"))
def w308(p):
    """The log of a suite keeps 500 entries: the test case and 499 asserts.
    The failure is the last of the asserts that did not fit."""
    base_project(p)
    p.write("tests/CALC.cblt", """\
       TESTSUITE TSTCALC 'More asserts than the log keeps'

       WORKING-STORAGE SECTION.
       01  WS-A                      PIC X(3) VALUE "ABC".

       TESTCASE 'more asserts than the log keeps'
""" + "           EXPECT WS-A TO BE 'ABC'\n" * 505 + "           EXPECT WS-A TO BE 'XYZ'\n")


@scenario("W302", "PROGRAM-ID of a legacy test repeated in a DSL suite", rc=0,
          expect=("CBLT-W302", "TSTCALC", "is not compiled", "Cases: 1  Asserts: 1  Failures: 0"))
def w302(p):
    base_project(p)
    p.write("tests/TSTCALC.cbl", """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. TSTCALC.
       PROCEDURE DIVISION.
       0000-MAIN.
           GOBACK.
""")


# --- E4xx / W30x: in-program mode ----------------------------------------
@scenario("E400", "PROGRAM that does not exist", rc=2, expect=("CBLT-E400", "NOSUCH", "tests/CALCIN.cblt"))
def e400(p):
    base_project(p)
    p.write("tests/CALCIN.cblt", suite_in("       TESTCASE 'x'\n           CONTINUE\n", head="       PROGRAM NOSUCH\n"))


@scenario("E401", "MOCK PARAGRAPH of a paragraph that does not exist", rc=2, expect=("CBLT-E401", "9999-NOPE", "CALC"))
def e401(p):
    base_project(p)
    p.write("tests/CALCIN.cblt", suite_in("""\
       TESTCASE 'paragraph that does not exist'
           MOCK PARAGRAPH 9999-NOPE
               CONTINUE
           END-MOCK
           PERFORM 4000-INC
"""))


@scenario("E402", "MOCK CALL of a program that the program does not call", rc=2, expect=("CBLT-E402", "NOPE", "CALC"))
def e402(p):
    base_project(p)
    p.write("tests/CALCIN.cblt", suite_in("""\
       TESTCASE 'call that does not exist'
           MOCK CALL 'NOPE'
               CONTINUE
           END-MOCK
           PERFORM 4000-INC
"""))


@scenario("E403", "MOCK FILE of an undeclared file", rc=2, expect=("CBLT-E403", "NOPE-FILE", "CALC"))
def e403(p):
    base_project(p)
    p.write("tests/CALCIN.cblt", suite_in("""\
       TESTCASE 'file that does not exist'
           MOCK FILE NOPE-FILE
               ON READ
                   SET CBLT-AT-END TO TRUE
           END-MOCK
           PERFORM 2000-COUNT
"""))


@scenario("E403-OP", "VERIFY of an operation that the program does not perform on the file", rc=2,
          expect=("CBLT-E403", "CUST-FILE"))
def e403_op(p):
    base_project(p)
    p.write("tests/CALCIN.cblt", suite_in("""\
       TESTCASE 'the program never writes'
           MOCK FILE CUST-FILE
               ON READ
                   SET CBLT-AT-END TO TRUE
           END-MOCK
           PERFORM 2000-COUNT
           VERIFY WRITE CUST-FILE NEVER HAPPENED
"""))


@scenario("E404", "program under test with a copybook that does not exist", rc=2,
          expect=("CBLT-E404", "NOSUCH"))
def e404(p):
    base_project(p)
    p.write("src/MISSCOPY.cbl", MISSCOPY)
    p.write("tests/MISS.cblt", "       TESTSUITE TSTMISS 'x'\n       PROGRAM MISSCOPY\n\n       TESTCASE 'x'\n           CONTINUE\n")


@scenario("E405", "MOCK PARAGRAPH of a paragraph with NEXT SENTENCE", rc=2, expect=("CBLT-E405", "3000-SKIP"))
def e405(p):
    base_project(p)
    p.write("tests/CALCIN.cblt", suite_in("""\
       TESTCASE 'cannot be mocked'
           MOCK PARAGRAPH 3000-SKIP
               CONTINUE
           END-MOCK
           PERFORM 4000-INC
"""))


RUN_FALLS = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. FALLTHRU.
       DATA DIVISION.
       LINKAGE SECTION.
       01  LK-TOTAL                  PIC 9(4).
       PROCEDURE DIVISION USING LK-TOTAL.
       INIT-PARA.
           MOVE 10 TO LK-TOTAL.
       WORK-PARA.
           ADD 5 TO LK-TOTAL.
       END-PARA.
           IF LK-TOTAL > 100
               GOBACK
           END-IF.
       LAST-PARA.
           ADD 1 TO LK-TOTAL.
"""


@scenario("RUN-FALLS", "RUN follows a flow that falls from one paragraph into the next, to the end of the "
          "program: the in-program suite gets what the external one gets",
          args=("test", "--coverage"), rc=0,
          expect=("PASS  in-program: the flow runs to the last statement",
                  "PASS  external: the flow runs to the last statement",
                  "Cases: 2  Asserts: 3  Failures: 0  Skipped: 0  Errors: 0",
                  "paragraphs 4/4  statements 4/5"),
          absent=("CBLT-E", "fell off the end"))
def run_falls(p):
    p.write("src/FALLTHRU.cbl", RUN_FALLS)
    p.write("tests/FALLIN.cblt", """\
       TESTSUITE TSTFALLIN 'A flow that falls through, in-program'
       PROGRAM FALLTHRU

       WORKING-STORAGE SECTION.
       01  T-TOTAL                   PIC 9(4).

       TESTCASE 'in-program: the flow runs to the last statement'
           MOVE ZERO TO T-TOTAL
           RUN USING T-TOTAL
           EXPECT T-TOTAL TO BE NUMERIC 16
           VERIFY STOP NEVER HAPPENED
""")
    p.write("tests/FALLEX.cblt", """\
       TESTSUITE TSTFALLEX 'The same program, called'

       WORKING-STORAGE SECTION.
       01  T-TOTAL                   PIC 9(4).

       TESTCASE 'external: the flow runs to the last statement'
           MOVE ZERO TO T-TOTAL
           CALL 'FALLTHRU' USING T-TOTAL
           EXPECT T-TOTAL TO BE NUMERIC 16
""")


@scenario("E406", "program without PROCEDURE DIVISION", rc=2, expect=("CBLT-E406", "NOPROC", "PROCEDURE DIVISION"))
def e406(p):
    base_project(p)
    p.write("src/NOPROC.cbl", NOPROC)
    p.write("tests/NOPROC.cblt", "       TESTSUITE TSTNOPROC 'x'\n       PROGRAM NOPROC\n\n       TESTCASE 'x'\n           CONTINUE\n")


ANY_LENGTH = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ANYLEN.
       DATA DIVISION.
       LINKAGE SECTION.
       01  LK-BUFFER                 PIC X ANY LENGTH.
       01  LK-LEN                    PIC 9(4).
       PROCEDURE DIVISION USING LK-BUFFER LK-LEN.
       MAIN-PARA.
           MOVE LENGTH OF LK-BUFFER TO LK-LEN
           GOBACK.
"""


@scenario("E406-ANY-LENGTH", "in-program suite on a program with a LINKAGE item of ANY LENGTH", rc=2,
          expect=("CBLT-E406", "the LINKAGE item LK-BUFFER (ANYLEN.cbl:5) is ANY LENGTH", "external suite"),
          absent=("CBLT-E201",))
def e406_any_length(p):
    p.write("src/ANYLEN.cbl", ANY_LENGTH)
    p.write("tests/ANYLEN.cblt", "       TESTSUITE TSTANYLEN 'x'\n       PROGRAM ANYLEN\n\n"
                                 "       TESTCASE 'x'\n           RUN\n")


@scenario("ANY-LENGTH", "an external suite tests a program with a LINKAGE item of ANY LENGTH: the size is the "
          "one of each argument, with coverage too",
          args=("test", "--coverage"), rc=0,
          expect=("Cases: 1  Asserts: 2  Failures: 0  Skipped: 0  Errors: 0", "src/ANYLEN.cbl  (ANYLEN)"),
          absent=("CBLT-E", "CBLT-W305"))
def any_length(p):
    p.write("src/ANYLEN.cbl", ANY_LENGTH)
    p.write("tests/ANYLEN.cblt", """\
       TESTSUITE TSTANYLEN 'A parameter of any length'

       WORKING-STORAGE SECTION.
       01  T-SHORT                   PIC X(3).
       01  T-LONG                    PIC X(40).
       01  T-LEN                     PIC 9(4).

       TESTCASE 'the length is the one of the argument'
           CALL 'ANYLEN' USING T-SHORT T-LEN
           EXPECT T-LEN TO BE NUMERIC 3
           CALL 'ANYLEN' USING T-LONG T-LEN
           EXPECT T-LEN TO BE NUMERIC 40
""")


AMP_CALL = """\
       >>SOURCE FORMAT IS FREE
*> Synthetic program in free format: the name of a CALL joined with &.
IDENTIFICATION DIVISION.
PROGRAM-ID. AMPCALL.
DATA DIVISION.
WORKING-STORAGE SECTION.
01  WS-RESULT                 PIC X(20).
PROCEDURE DIVISION.
MAIN-PARA.
    CALL "LOOK" & "UP" USING WS-RESULT
    GOBACK.
"""


@scenario("E406-AMP-CALL", "MOCK CALL on a program whose CALL joins the name of the program with &", rc=2,
          expect=("CBLT-E406", "AMPCALL", "the CALL at AMPCALL.cbl:10 joins the name of the program it calls with &"))
def e406_amp_call(p):
    p.write("src/AMPCALL.cbl", AMP_CALL)
    p.write("tests/AMPCALL.cblt", """\
       TESTSUITE TSTAMPC 'x'
       PROGRAM AMPCALL

       TESTCASE 'x'
           MOCK CALL 'LOOKUP'
           END-MOCK
           RUN
""")


@scenario("E406-AMP-LITERAL", "a literal with a prefix that does not fit in a line of the free-format copy", rc=2,
          expect=("CBLT-E406", "AMPHEX", "in the statement at AMPHEX.cbl:15 does not fit in a line of the free-format copy",
                  "split it with & in the program"))
def e406_amp_literal(p):
    """The FROM of a WRITE under MOCK FILE is moved to the record in the
    copy, where the literal starts further right than in the program and
    no longer fits in the line."""
    p.write("src/AMPHEX.cbl", "\n".join([
        "       >>SOURCE FORMAT IS FREE",
        "*> Synthetic program in free format: a long hexadecimal literal.",
        "IDENTIFICATION DIVISION.",
        "PROGRAM-ID. AMPHEX.",
        "ENVIRONMENT DIVISION.",
        "INPUT-OUTPUT SECTION.",
        "FILE-CONTROL.",
        '    SELECT OUT-FILE ASSIGN TO "build/amphex.dat".',
        "DATA DIVISION.",
        "FILE SECTION.",
        "FD  OUT-FILE.",
        "01  OUT-REC                   PIC X(120).",
        "PROCEDURE DIVISION.",
        "MAIN-PARA.",
        "    WRITE OUT-REC FROM",
        '    X"' + "41" * 115 + '"',
        "    GOBACK."]) + "\n")
    p.write("tests/AMPHEX.cblt", """\
       TESTSUITE TSTAMPH 'x'
       PROGRAM AMPHEX

       TESTCASE 'x'
           MOCK FILE OUT-FILE
           END-MOCK
           RUN
""")


@scenario("E407", "MOCK in a suite without PROGRAM", rc=2,
          expect=("CBLT-E200", "are only valid in a suite with PROGRAM"))
def e407(p):
    base_project(p)
    p.write("tests/CALC.cblt", SUITE_EXT.replace("           MOVE 2 TO WS-A\n",
                                                "           MOCK CALL 'CALC'\n               MOVE 9 TO WS-SUM\n           END-MOCK\n           MOVE 2 TO WS-A\n"))


@scenario("W304", "MOCK SQL in a program without EXEC SQL: warns and continues", rc=0,
          expect=("CBLT-W304", "EXEC SQL", "Cases: 2  Asserts: 2  Failures: 0"))
def w304(p):
    base_project(p)
    p.write("tests/CALCIN.cblt", suite_in("""\
       TESTCASE 'mocked sql without sql'
           MOCK SQL
               CONTINUE
           END-MOCK
           PERFORM 4000-INC
           EXPECT WS-COUNT TO BE NUMERIC 1
"""))


SORTUSE = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. SORTUSE.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT TXN-FILE ASSIGN TO "build/txn-in.dat"
               ORGANIZATION IS LINE SEQUENTIAL.
           SELECT OUT-FILE ASSIGN TO "build/txn-out.dat"
               ORGANIZATION IS LINE SEQUENTIAL.
           SELECT SORT-WORK ASSIGN TO "build/sortwk".
       DATA DIVISION.
       FILE SECTION.
       FD  TXN-FILE.
       01  TXN-REC                   PIC X(15).
       FD  OUT-FILE.
       01  OUT-REC                   PIC X(15).
       SD  SORT-WORK.
       01  SW-REC.
           05  SW-ACCOUNT            PIC X(8).
           05  SW-AMOUNT             PIC 9(7).
       PROCEDURE DIVISION.
       0000-MAIN.
           SORT SORT-WORK ON ASCENDING KEY SW-ACCOUNT
               USING TXN-FILE
               GIVING OUT-FILE
           STOP RUN.
"""


@scenario("W312", "MOCK FILE on the USING and GIVING files of a SORT: warns that the SORT uses the real files", rc=0,
          expect=("CBLT-W312: TSTSRTUS: TXN-FILE is in the USING phrase of the SORT at src/SORTUSE.cbl:23",
                  "CBLT-W312: TSTSRTUS: OUT-FILE is in the GIVING phrase of the SORT at src/SORTUSE.cbl:23",
                  "so MOCK FILE and VERIFY on TXN-FILE do not apply to it",
                  "Cases: 1  Asserts: 1  Failures: 0"))
def w312(p):
    p.write("src/SORTUSE.cbl", SORTUSE)
    p.write("tests/SORTUSE.cblt", """\
       TESTSUITE TSTSRTUS 'SORT with USING and GIVING'
       PROGRAM SORTUSE

       TESTCASE 'the step ends'
           MOCK FILE TXN-FILE
               ON READ
                   SET CBLT-AT-END TO TRUE
           END-MOCK
           MOCK FILE OUT-FILE
           END-MOCK
           RUN
           VERIFY STOP HAPPENED ONCE
""")


# A program whose DECLARATIVES end the step with GOBACK when the OPEN of its
# input fails because the file does not exist (status 35), and go on
# otherwise. The copy rewrites that GOBACK as any stop of the program (#85).
DECLRET = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. DECLRET.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT IN-FILE ASSIGN TO "no-such-input.dat"
               ORGANIZATION IS LINE SEQUENTIAL
               FILE STATUS IS WS-FS.
       DATA DIVISION.
       FILE SECTION.
       FD  IN-FILE.
       01  IN-REC                    PIC X(10).
       WORKING-STORAGE SECTION.
       01  WS-FS                     PIC XX.
       01  WS-STEP                   PIC 9(2) VALUE 0.
       PROCEDURE DIVISION.
       DECLARATIVES.
       IN-ERR SECTION.
           USE AFTER STANDARD ERROR PROCEDURE ON IN-FILE.
       IN-ERR-PARA.
           MOVE 90 TO WS-STEP
           IF WS-FS = '35'
               MOVE 16 TO RETURN-CODE
               GOBACK
           END-IF
           MOVE 91 TO WS-STEP.
       END DECLARATIVES.
       MAIN SECTION.
       0000-MAIN.
           MOVE 1 TO WS-STEP
           OPEN INPUT IN-FILE
           MOVE 2 TO WS-STEP
           CLOSE IN-FILE
           STOP RUN.
"""


@scenario("E200-STOP", "a GOBACK in the COBOL of a suite is an error: it would end the suite in the middle of "
          "its test cases", rc=2,
          expect=("CBLT-E200", "tests/CALLER.cblt:6:",
                  "GOBACK in the MOCK CALL block of test case 'the mock does not return' would return from the suite"))
def e200_stop(p):
    p.write("src/CALLER.cbl", """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. CALLER.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-STEP                   PIC 9(2) VALUE 0.
       PROCEDURE DIVISION.
       0000-MAIN.
           PERFORM 1000-WORK
           STOP RUN.
       1000-WORK.
           MOVE 1 TO WS-STEP
           CALL 'OTHER'
           MOVE 2 TO WS-STEP.
""")
    p.write("tests/CALLER.cblt", """\
       TESTSUITE TSTMSTOP 'GOBACK inside a MOCK CALL block'
       PROGRAM CALLER

       TESTCASE 'the mock does not return'
           MOCK CALL 'OTHER'
               GOBACK
           END-MOCK
           PERFORM 1000-WORK
           EXPECT WS-STEP TO BE NUMERIC 1

       TESTCASE 'the next case'
           EXPECT WS-STEP TO BE NUMERIC 1
""")


ENTRY_PROGRAM = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. MULTIENT.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-CALLS                  PIC 9(3) VALUE ZERO.
       LINKAGE SECTION.
       01  LK-REPLY                  PIC 99.
       PROCEDURE DIVISION USING LK-REPLY.
       MAIN-PARA.
           ENTRY "ALTNAME1" USING LK-REPLY.
           ADD 1 TO WS-CALLS.
           MOVE 64 TO LK-REPLY.
           GOBACK.
"""


@scenario("ENTRY-USING", "an in-program suite tests a program with ENTRY ... USING: the copy leaves the ENTRY "
          "out, and an external suite still calls the original by that name",
          args=("test", "--coverage"), rc=0,
          expect=("PASS  the main flow answers 64", "PASS  the entry answers 64",
                  "Cases: 2  Asserts: 3  Failures: 0  Skipped: 0  Errors: 0", "src/MULTIENT.cbl  (MULTIENT)"),
          absent=("CBLT-E", "CBLT-W305"))
def entry_using(p):
    p.write("src/MULTIENT.cbl", ENTRY_PROGRAM)
    p.write("tests/MULTIENT.cblt", """\
       TESTSUITE TSTMULTIENT 'A program with an ENTRY'
       PROGRAM MULTIENT

       WORKING-STORAGE SECTION.
       01  T-REPLY                   PIC 99.

       TESTCASE 'the main flow answers 64'
           MOVE ZERO TO T-REPLY
           RUN USING T-REPLY
           EXPECT T-REPLY TO BE NUMERIC 64
           EXPECT WS-CALLS TO BE NUMERIC 1
""")
    p.write("tests/ALTNAME.cblt", """\
       TESTSUITE TSTALTNAME 'The same program, called by its ENTRY'

       WORKING-STORAGE SECTION.
       01  T-REPLY                   PIC 99.

       TESTCASE 'the entry answers 64'
           MOVE ZERO TO T-REPLY
           CALL 'ALTNAME1' USING T-REPLY
           EXPECT T-REPLY TO BE NUMERIC 64
""")


@scenario("W313", "a GOBACK in a copybook that an in-program suite copies returns from the copy: the suite is an "
          "error that says where it stopped, not a pass", rc=1,
          expect=("CBLT-W313: TSTDECL stopped after starting 1 of the 2 test case(s) it declares, in or after "
                  "test case 'the copybook returns', and the rest did not run",
                  "ERROR the suite aborted before finishing",
                  "Cases: 1  Asserts: 0  Failures: 0  Skipped: 0  Errors: 1"))
def w313(p):
    p.write("src/DECLRET.cbl", DECLRET)
    p.write("src/LEAVE.cpy", "           GOBACK.\n")
    p.write("tests/DECLRET.cblt", """\
       TESTSUITE TSTDECL 'GOBACK in a copybook of the suite'
       PROGRAM DECLRET

       TESTCASE 'the copybook returns'
           COPY LEAVE.
           EXPECT WS-STEP TO BE NUMERIC 2

       TESTCASE 'never runs'
           EXPECT WS-STEP TO BE NUMERIC 2
""")


@scenario("W313-RUN", "the same return in a suite that also has RUN: the copy is called again and ends, instead "
          "of running its test cases again forever", rc=1, timeout=120,
          expect=("CBLT-W313: TSTDECLR stopped after starting 2 of the 4 test case(s) it declares, in or after "
                  "test case 'the copybook returns', and the rest did not run",
                  "PASS  RUN: the declarative stops the program  (1 asserts)",
                  "Cases: 2  Asserts: 1  Failures: 0  Skipped: 0  Errors: 1"))
def w313_run(p):
    p.write("src/DECLRET.cbl", DECLRET)
    p.write("src/LEAVE.cpy", "           GOBACK.\n")
    p.write("tests/DECLRET.cblt", """\
       TESTSUITE TSTDECLR 'GOBACK in a copybook of the suite, with RUN'
       PROGRAM DECLRET

       TESTCASE 'RUN: the declarative stops the program'
           RUN
           EXPECT WS-STEP TO BE NUMERIC 90

       TESTCASE 'the copybook returns'
           COPY LEAVE.
           EXPECT WS-STEP TO BE NUMERIC 90

       IGNORE
       TESTCASE 'ignored'
           EXPECT WS-STEP TO BE NUMERIC 90

       TESTCASE 'never runs'
           EXPECT WS-STEP TO BE NUMERIC 90
""")


@scenario("STOP-DECLARATIVES", "a GOBACK in DECLARATIVES is a stop of the program: it ends the test case from RUN "
          "and from PERFORM, and VERIFY STOP counts it", rc=0,
          expect=("PASS  RUN: the error procedure stops the program  (3 asserts)",
                  "PASS  RUN again: the error procedure runs again  (2 asserts)",
                  "PASS  PERFORM: nothing runs after the failed open  (3 asserts)",
                  "PASS  PERFORM, then RUN in the same case  (3 asserts)",
                  "PASS  the suite goes on  (3 asserts)",
                  "Cases: 5  Asserts: 14  Failures: 0  Skipped: 0  Errors: 0"),
          absent=("CBLT-W304", "CBLT-W313"))
def stop_declaratives(p):
    p.write("src/DECLRET.cbl", DECLRET)
    p.write("tests/DECLRET.cblt", """\
       TESTSUITE TSTDSTOP 'A stop in DECLARATIVES'
       PROGRAM DECLRET

       TESTCASE 'RUN: the error procedure stops the program'
           RUN
           EXPECT WS-STEP TO BE NUMERIC 90
           EXPECT RETURN-CODE TO BE NUMERIC 16
           VERIFY STOP HAPPENED ONCE

       TESTCASE 'RUN again: the error procedure runs again'
           MOVE 0 TO WS-STEP
           RUN
           EXPECT WS-STEP TO BE NUMERIC 90
           VERIFY STOP HAPPENED ONCE

      *> the statements after the OPEN and after the GOBACK do not run
       TESTCASE 'PERFORM: nothing runs after the failed open'
           MOVE 0 TO WS-STEP
           PERFORM 0000-MAIN
           EXPECT WS-STEP TO BE NUMERIC 90
           EXPECT RETURN-CODE TO BE NUMERIC 16
           VERIFY STOP HAPPENED ONCE

       TESTCASE 'PERFORM, then RUN in the same case'
           MOVE 0 TO WS-STEP
           PERFORM 0000-MAIN
           EXPECT WS-STEP TO BE NUMERIC 90
           RUN
           EXPECT WS-STEP TO BE NUMERIC 90
           VERIFY STOP HAPPENED 2 TIMES

       TESTCASE 'the suite goes on'
           MOCK FILE IN-FILE
           END-MOCK
           RUN
           EXPECT WS-STEP TO BE NUMERIC 2
           EXPECT RETURN-CODE TO BE NUMERIC 0
           VERIFY STOP HAPPENED ONCE
""")

@scenario("W313-COPY", "a GOBACK in a copybook that an external suite copies: the suite is an error, not a pass",
          rc=1,
          expect=("CBLT-W313: TSTCALC stopped after starting 1 of the 2 test case(s) it declares, in or after "
                  "test case 'the copybook returns'",
                  "Cases: 1  Asserts: 0  Failures: 0  Skipped: 0  Errors: 1"))
def w313_copy(p):
    p.write("src/CALC.cbl", CALC)
    p.write("src/LEAVE.cpy", "           GOBACK.\n")
    p.write("tests/CALC.cblt", """\
       TESTSUITE TSTCALC 'Addition'

       WORKING-STORAGE SECTION.
       01  WS-A                      PIC 9(4).
       01  WS-B                      PIC 9(4).
       01  WS-SUM                    PIC 9(5).

       TESTCASE 'the copybook returns'
           COPY LEAVE.
           EXPECT WS-SUM TO BE NUMERIC 5

       TESTCASE 'never runs'
           MOVE 2 TO WS-A
           MOVE 3 TO WS-B
           CALL "CALC" USING WS-A WS-B WS-SUM
           EXPECT WS-SUM TO BE NUMERIC 5
""")


# A made-up account step that calls a dispatcher. From activity 9998
# (abend) and 9999 (end) the dispatcher does not return: it ends the run
# unit. The paragraph 9100-ABEND has a statement after the CALL that
# production never runs.
FEESTEP = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. FEESTEP.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  CTL-BLOCK.
           05  CTL-ACTIVITY          PIC 9(4).
           05  CTL-USER-CC           PIC X(4).
       01  ACC-TYPE                  PIC XX.
       01  ACC-FEE                   PIC 9(3) VALUE 0.
       01  ACC-MSG                   PIC X(20) VALUE SPACES.
       PROCEDURE DIVISION.
       0000-MAIN.
           PERFORM 1000-CHECK
           PERFORM 2000-CALC-FEE
           MOVE 0202 TO CTL-ACTIVITY
           CALL 'DSPTCH' USING CTL-BLOCK
           PERFORM 9000-END.
       1000-CHECK.
           IF ACC-TYPE NOT = 'SV' AND ACC-TYPE NOT = 'CK'
               MOVE 'BT01' TO CTL-USER-CC
               PERFORM 9100-ABEND
           END-IF.
       2000-CALC-FEE.
           MOVE 12 TO ACC-FEE.
       9000-END.
           MOVE 9999 TO CTL-ACTIVITY
           CALL 'DSPTCH' USING CTL-BLOCK.
       9100-ABEND.
           MOVE 9998 TO CTL-ACTIVITY
           CALL 'DSPTCH' USING CTL-BLOCK
           MOVE 'ABEND RETURNED' TO ACC-MSG.
"""

DSPTCH_MOCK = """\
           MOCK CALL 'DSPTCH'
               IF CTL-ACTIVITY = 9998
                   MOVE 16 TO RETURN-CODE
                   STOP RUN
               END-IF
               IF CTL-ACTIVITY = 9999
                   STOP RUN
               END-IF
           END-MOCK
"""


@scenario("MOCK-STOP", "a STOP RUN in a MOCK CALL or MOCK PARAGRAPH block ends the program: a routine that does "
          "not return", rc=0,
          expect=("PASS  an unknown account type ends the step",
                  "PASS  a savings account pays its fee and ends",
                  "PASS  the abend paragraph, with PERFORM",
                  "PASS  a mocked abend paragraph ends the step",
                  "Cases: 4  Asserts: 16  Failures: 0  Skipped: 0  Errors: 0"),
          absent=("CBLT-W304", "CBLT-W313"))
def mock_stop(p):
    p.write("src/FEESTEP.cbl", FEESTEP)
    p.write("tests/FEESTEP.cblt", f"""\
       TESTSUITE TSTFEE 'A dispatcher that does not return'
       PROGRAM FEESTEP

       TESTCASE 'an unknown account type ends the step'
{DSPTCH_MOCK}           MOVE 'XX' TO ACC-TYPE
           RUN
           EXPECT ACC-FEE TO BE NUMERIC 0
           EXPECT CTL-USER-CC TO BE 'BT01'
           EXPECT RETURN-CODE TO BE NUMERIC 16
           VERIFY CALL 'DSPTCH' HAPPENED ONCE
           VERIFY STOP HAPPENED ONCE

       TESTCASE 'a savings account pays its fee and ends'
{DSPTCH_MOCK}           MOVE 'SV' TO ACC-TYPE
           RUN
           EXPECT ACC-FEE TO BE NUMERIC 12
           EXPECT RETURN-CODE TO BE NUMERIC 0
           VERIFY CALL 'DSPTCH' HAPPENED 2 TIMES
           VERIFY STOP HAPPENED ONCE

       TESTCASE 'the abend paragraph, with PERFORM'
{DSPTCH_MOCK}           PERFORM 9100-ABEND
           EXPECT ACC-MSG TO BE SPACES
           EXPECT RETURN-CODE TO BE NUMERIC 16
           VERIFY STOP HAPPENED ONCE

       TESTCASE 'a mocked abend paragraph ends the step'
           MOCK PARAGRAPH 9100-ABEND
               MOVE 20 TO RETURN-CODE
               STOP RUN.
           END-MOCK
           MOVE 'XX' TO ACC-TYPE
           MOVE 0 TO ACC-FEE
           RUN
           EXPECT ACC-FEE TO BE NUMERIC 0
           EXPECT RETURN-CODE TO BE NUMERIC 20
           VERIFY CALL 'DSPTCH' NEVER HAPPENED
           VERIFY STOP HAPPENED ONCE
""")


@scenario("E200-MOCK-STOP", "a STOP RUN with a phrase in a MOCK CALL block is an error: it goes on a line of its own",
          rc=2,
          expect=("CBLT-E200", "tests/FEESTEP.cblt:7:",
                  "STOP RUN in the MOCK CALL block of test case 'the dispatcher ends the step' goes on a line of "
                  "its own"))
def e200_mock_stop(p):
    p.write("src/FEESTEP.cbl", FEESTEP)
    p.write("tests/FEESTEP.cblt", """\
       TESTSUITE TSTFEE 'A dispatcher that does not return'
       PROGRAM FEESTEP

       TESTCASE 'the dispatcher ends the step'
           MOCK CALL 'DSPTCH'
               IF CTL-ACTIVITY = 9998
                   STOP RUN RETURNING 16
               END-IF
           END-MOCK
           MOVE 'XX' TO ACC-TYPE
           RUN
""")



@scenario("W315", "a CALL STATIC to a routine that no source of the build defines is reported before the "
          "build, which the link then fails", rc=2,
          expect=("CBLT-W315", 'src/STATCALL.cbl:11 has CALL STATIC "EXTROUND", and no source in the build',
                  "CBLT-E202"),
          absent=("more to the same routine",))
def w315(p):
    p.write("src/STATCALL.cbl", STATIC_CALLER)
    p.write("tests/STATCALL.cblt", SUITE_STATIC)


@scenario("W314", "MOCK CALL ... WHEN answers each activity of a dispatcher, from BEFORE-EACH or the test case; an "
          "activity that no WHEN matches fails its case with W314", rc=1,
          expect=("PASS  each activity has its own mock",
                  "FAIL  an activity with no mock fails the case",
                  "expected [a MOCK CALL WHEN for this call]",
                  "CBLT-W314", "TSTWHEN, test case 'an activity with no mock fails the case'", "FEESTEP.cbl:16",
                  "[0202AB12]",
                  "PASS  the next case starts clean",
                  "PASS  a mock with no WHEN answers the other activities",
                  "Cases: 4  Asserts: 14  Failures: 1  Skipped: 0  Errors: 0"),
          absent=("CBLT-W304", "CBLT-W313"))
def w314(p):
    p.write("src/FEESTEP.cbl", FEESTEP)
    p.write("tests/FEESTEP.cblt", """\
       TESTSUITE TSTWHEN 'A dispatcher mocked by activity'
       PROGRAM FEESTEP

      *> the end activity does not return, in every test case
       BEFORE-EACH
           MOVE 0 TO ACC-FEE
           MOCK CALL 'DSPTCH' WHEN CTL-ACTIVITY = 9999
               STOP RUN
           END-MOCK
       END-BEFORE

       TESTCASE 'each activity has its own mock'
           MOCK CALL 'DSPTCH' WHEN CTL-ACTIVITY = 0202
               MOVE 'OK' TO CTL-USER-CC
           END-MOCK
      *> 0202 and 9999 match this one too: the first one declared answers
           MOCK CALL 'DSPTCH' WHEN CTL-ACTIVITY > 0100
               MOVE 'LATE' TO CTL-USER-CC
           END-MOCK
           MOVE 'SV' TO ACC-TYPE
           RUN
           EXPECT ACC-FEE TO BE NUMERIC 12
           EXPECT CTL-USER-CC TO BE 'OK'
           VERIFY CALL 'DSPTCH' HAPPENED 2 TIMES
           VERIFY CALL 'DSPTCH' WHEN CTL-ACTIVITY = 0202 HAPPENED ONCE
           VERIFY CALL 'DSPTCH' WHEN CTL-ACTIVITY = 9998 NEVER HAPPENED
           VERIFY STOP HAPPENED ONCE

       TESTCASE 'an activity with no mock fails the case'
           MOVE 'SV' TO ACC-TYPE
           MOVE 'AB12' TO CTL-USER-CC
           RUN
           EXPECT ACC-FEE TO BE NUMERIC 99

       TESTCASE 'the next case starts clean'
           MOCK CALL 'DSPTCH' WHEN CTL-ACTIVITY = 9998
               MOVE 16 TO RETURN-CODE
               STOP RUN
           END-MOCK
           MOVE 'XX' TO ACC-TYPE
           RUN
           EXPECT ACC-FEE TO BE NUMERIC 0
           EXPECT CTL-USER-CC TO BE 'BT01'
           EXPECT RETURN-CODE TO BE NUMERIC 16
           VERIFY STOP HAPPENED ONCE

       TESTCASE 'a mock with no WHEN answers the other activities'
           MOCK CALL 'DSPTCH'
               MOVE 'ANY' TO CTL-USER-CC
           END-MOCK
           MOVE 'SV' TO ACC-TYPE
           RUN
           EXPECT CTL-USER-CC TO BE 'ANY'
           VERIFY CALL 'DSPTCH' WHEN CTL-ACTIVITY = 0202 HAPPENED ONCE
           VERIFY STOP HAPPENED ONCE
""")


@scenario("E200-MOCK-WHEN", "a WHEN on a MOCK other than MOCK CALL is an error: only a CALL is told apart by its "
          "arguments", rc=2,
          expect=("CBLT-E200", "tests/FEESTEP.cblt:5:", "MOCK PARAGRAPH takes no WHEN"))
def e200_mock_when(p):
    p.write("src/FEESTEP.cbl", FEESTEP)
    p.write("tests/FEESTEP.cblt", """\
       TESTSUITE TSTWHEN 'A dispatcher mocked by activity'
       PROGRAM FEESTEP

       TESTCASE 'the abend paragraph'
           MOCK PARAGRAPH 9100-ABEND WHEN CTL-ACTIVITY = 9998
           END-MOCK
           RUN
""")

@scenario("W304-FILE", "MOCK FILE on a file with no statement to replace: warns that the MOCK has no effect", rc=0,
          expect=("CBLT-W304: there are no input-output (SORT-WORK) statements in SORTUSE; the MOCK has no effect",
                  "Cases: 1  Asserts: 1  Failures: 0"))
def w304_file(p):
    p.write("src/SORTUSE.cbl", SORTUSE)
    p.write("tests/SORTUSE.cblt", """\
       TESTSUITE TSTSRTWK 'Mock of a sort work file'
       PROGRAM SORTUSE

       TESTCASE 'the step ends'
           MOCK FILE SORT-WORK
           END-MOCK
           RUN
           VERIFY STOP HAPPENED ONCE
""")


MERGE_FD = """\
       DATA DIVISION.
       FILE SECTION.
       FD  IN-A.
       01  A-REC                     PIC X(15).
       FD  IN-B.
       01  B-REC                     PIC X(15).
       FD  OUT-FILE.
       01  OUT-REC                   PIC X(15).
       SD  MERGE-WORK.
       01  MW-REC.
           05  MW-ACCOUNT            PIC X(8).
           05  MW-AMOUNT             PIC 9(7).
"""


def merge_program(name, out_path, tail):
    return f"""\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. {name}.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT IN-A ASSIGN TO "data/merge-a.dat"
               ORGANIZATION IS LINE SEQUENTIAL.
           SELECT IN-B ASSIGN TO "data/merge-b.dat"
               ORGANIZATION IS LINE SEQUENTIAL.
           SELECT OUT-FILE ASSIGN TO "{out_path}"
               ORGANIZATION IS LINE SEQUENTIAL.
           SELECT MERGE-WORK ASSIGN TO "build/mergewk".
""" + MERGE_FD + tail


@scenario("W312-MERGE", "MERGE with USING and GIVING warns as a SORT does; with an OUTPUT PROCEDURE, its WRITE is mocked",
          rc=0,
          expect=("CBLT-W312: TSTMRGUS: IN-A is in the USING phrase of the MERGE at src/MERGEUSE.cbl:27",
                  "CBLT-W312: TSTMRGUS: OUT-FILE is in the GIVING phrase of the MERGE at src/MERGEUSE.cbl:27",
                  "PASS  the report gets the merged records in order",
                  "Cases: 2  Asserts: 5  Failures: 0"),
          absent=("IN-B is in", "TSTMRGOU: OUT-FILE", "CBLT-W304", "CBLT-E"))
def w312_merge(p):
    p.write("data/merge-a.dat", "AC0000100000010\nAC0000300000030\n")
    p.write("data/merge-b.dat", "AC0000200000020\nAC0000400000040\n")
    p.write("src/MERGEUSE.cbl", merge_program("MERGEUSE", "build/merge-out.dat", """\
       PROCEDURE DIVISION.
       0000-MAIN.
           MERGE MERGE-WORK ON ASCENDING KEY MW-ACCOUNT
               USING IN-A IN-B
               GIVING OUT-FILE
           STOP RUN.
"""))
    p.write("src/MERGEOUT.cbl", merge_program("MERGEOUT", "build/merge-rpt.dat", """\
       WORKING-STORAGE SECTION.
       01  WS-EOF                    PIC X VALUE "N".
       01  WS-COUNT                  PIC 9(4) VALUE 0.
       PROCEDURE DIVISION.
       0000-MAIN.
           MERGE MERGE-WORK ON ASCENDING KEY MW-ACCOUNT
               USING IN-A IN-B
               OUTPUT PROCEDURE 2000-REPORT
           STOP RUN.
       2000-REPORT.
           OPEN OUTPUT OUT-FILE
           PERFORM UNTIL WS-EOF = "Y"
               RETURN MERGE-WORK
                   AT END MOVE "Y" TO WS-EOF
                   NOT AT END
                       ADD 1 TO WS-COUNT
                       WRITE OUT-REC FROM MW-REC
               END-RETURN
           END-PERFORM
           CLOSE OUT-FILE.
"""))
    p.write("tests/MERGEUSE.cblt", """\
       TESTSUITE TSTMRGUS 'MERGE with USING and GIVING'
       PROGRAM MERGEUSE

       TESTCASE 'the step ends'
           MOCK FILE IN-A
               ON READ
                   SET CBLT-AT-END TO TRUE
           END-MOCK
           MOCK FILE OUT-FILE
           END-MOCK
           RUN
           VERIFY STOP HAPPENED ONCE
""")
    p.write("tests/MERGEOUT.cblt", """\
       TESTSUITE TSTMRGOU 'MERGE with an OUTPUT PROCEDURE'
       PROGRAM MERGEOUT

       WORKING-STORAGE SECTION.
       01  T-FIRST                   PIC X(15) VALUE SPACES.
       01  T-LAST                    PIC X(15) VALUE SPACES.

       TESTCASE 'the report gets the merged records in order'
           MOCK FILE OUT-FILE
               ON WRITE
                   IF CBLT-WRITE-COUNT = 1
                       MOVE OUT-REC TO T-FIRST
                   END-IF
                   MOVE OUT-REC TO T-LAST
           END-MOCK
           RUN
           EXPECT WS-COUNT TO BE NUMERIC 4
           EXPECT T-FIRST TO BE 'AC0000100000010'
           EXPECT T-LAST TO BE 'AC0000400000040'
           VERIFY WRITE OUT-FILE HAPPENED 4 TIMES
""")


@scenario("SORT-TABLE", "SORT of a table: no files, so no warning, and the case runs", rc=0,
          expect=("PASS  the table comes out sorted by key", "Cases: 1  Asserts: 5  Failures: 0"),
          absent=("CBLT-W", "CBLT-E"))
def sort_table(p):
    p.write("src/SORTTAB.cbl", """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. SORTTAB.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT TAB-FILE ASSIGN TO "data/tab-in.dat"
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD  TAB-FILE.
       01  TAB-REC                   PIC X(7).
       WORKING-STORAGE SECTION.
       01  WS-EOF                    PIC X VALUE "N".
       01  WS-N                      PIC 9 VALUE 0.
       01  WS-TABLE.
           05  WS-ENTRY OCCURS 3 TIMES.
               10  WS-KEY            PIC X(4).
               10  WS-VAL            PIC 9(3).
       PROCEDURE DIVISION.
       0000-MAIN.
           OPEN INPUT TAB-FILE
           PERFORM UNTIL WS-EOF = "Y"
               READ TAB-FILE
                   AT END MOVE "Y" TO WS-EOF
                   NOT AT END
                       ADD 1 TO WS-N
                       MOVE TAB-REC TO WS-ENTRY(WS-N)
               END-READ
           END-PERFORM
           CLOSE TAB-FILE
           SORT WS-ENTRY ON ASCENDING KEY WS-KEY
           STOP RUN.
""")
    p.write("tests/SORTTAB.cblt", """\
       TESTSUITE TSTSRTTB 'SORT of a table'
       PROGRAM SORTTAB

       TESTCASE 'the table comes out sorted by key'
           MOCK FILE TAB-FILE
               ON READ
                   EVALUATE CBLT-READ-COUNT
                       WHEN 1
                           MOVE "CCCC003" TO TAB-REC
                       WHEN 2
                           MOVE "AAAA001" TO TAB-REC
                       WHEN 3
                           MOVE "BBBB002" TO TAB-REC
                       WHEN OTHER
                           SET CBLT-AT-END TO TRUE
                   END-EVALUATE
           END-MOCK
           RUN
           EXPECT WS-KEY(1) TO BE 'AAAA'
           EXPECT WS-KEY(2) TO BE 'BBBB'
           EXPECT WS-KEY(3) TO BE 'CCCC'
           EXPECT WS-VAL(3) TO BE NUMERIC 3
           VERIFY READ TAB-FILE HAPPENED 4 TIMES
""")


# --- EXEC DLI without a translator ("exec_dli": "mock") --------------------
# The programs and suites are in tests/fixtures/dli: ORDPURGE reads orders
# with GN and GNP, deletes with DLET and takes a CHKP; ORDCLOSE restarts with
# XRST and SYMCHKP and reads two databases.
DLI_FIXTURES = os.path.join(os.path.dirname(HERE), "fixtures", "dli")


def dli_fixture(p, program="ORDPURGE"):
    for rel in (f"src/{program}.cbl", f"tests/{program}.cblt"):
        with open(os.path.join(DLI_FIXTURES, rel), encoding="utf-8") as fh:
            p.write(rel, fh.read())


def dli_suite(p, old, new, program="ORDPURGE"):
    """A fixture with one edit of its suite."""
    dli_fixture(p, program)
    path = os.path.join(p.root, "tests", f"{program}.cblt")
    with open(path, encoding="utf-8") as fh:
        suite = fh.read()
    assert old in suite, old
    p.write(f"tests/{program}.cblt", suite.replace(old, new, 1))


@scenario("OK-DLI", "EXEC DLI with no translator and no database: GN, GNP, DLET, CHKP mocked",
          args=("test", "--coverage"), rc=0,
          expect=("CBLT-W309", "PASS  an empty database only checkpoints",
                  "PASS  only the cancelled item is deleted", "Failures: 0  Skipped: 0  Errors: 0"),
          absent=("CBLT-E", "CBLT-W316", "CBLT-W317"))
def ok_dli(p):
    dli_fixture(p)


@scenario("W316", "a DL/I command reached with no MOCK DLI fails the case and names the command", rc=1,
          expect=("CBLT-W316", "(CHKP ID(WS-CHKP-ID))", "ORDPURGE.cbl:", "a MOCK DLI for this command"))
def w316(p):
    dli_suite(p, "           MOCK DLI 'CHKP'\n           END-MOCK\n", "")


@scenario("W317", "a DIBSTAT that would end the program fails the case", rc=1,
          expect=("CBLT-W317", "(GN ORDROOT) left DIBSTAT 'AI'", "ORDPURGE.cbl:"))
def w317(p):
    dli_suite(p, 'MOVE "GB" TO DIBSTAT', 'MOVE "AI" TO DIBSTAT')


@scenario("OK-DLI-RESTART", "XRST and SYMCHKP mocked, and commands told apart by their WHERE and their PCB", rc=0,
          expect=("PASS  a normal start begins with the first order", "PASS  a restart goes on after the checkpoint",
                  "PASS  an order of a blocked customer stays open", "Failures: 0  Skipped: 0  Errors: 0"),
          absent=("CBLT-E", "CBLT-W304", "CBLT-W316", "CBLT-W317"))
def ok_dli_restart(p):
    dli_fixture(p, "ORDCLOSE")


@scenario("OK-DLI-ORDER", "a MOCK DLI of the case replaces the one of BEFORE-EACH, whatever the order of their options", rc=0,
          expect=("PASS  a normal start begins with the first order", "Failures: 0  Skipped: 0  Errors: 0"),
          absent=("CBLT-E", "CBLT-W304", "CBLT-W316", "CBLT-W317"))
def ok_dli_order(p):
    dli_suite(p, "           MOCK DLI 'GU ORDROOT LAST'\n               MOVE 3 TO ORDER-ID",
              "           MOCK DLI 'GU ORDROOT PCB(2) LAST'\n               MOVE 0 TO ORDER-ID", "ORDCLOSE")
    path = os.path.join(p.root, "tests", "ORDCLOSE.cblt")
    with open(path, encoding="utf-8") as fh:
        suite = fh.read()
    p.write("tests/ORDCLOSE.cblt", suite.replace(
        "           MOCK DLI 'XRST'\n",
        "           MOCK DLI 'GU ORDROOT LAST PCB(2)'\n               MOVE 3 TO ORDER-ID\n           END-MOCK\n"
        "           MOCK DLI 'XRST'\n"))


@scenario("W317-XRST", "a status other than blanks after an XRST fails the case", rc=1,
          expect=("CBLT-W317", "(XRST) left DIBSTAT 'GE'", "ORDCLOSE.cbl:"))
def w317_xrst(p):
    dli_suite(p, 'MOVE "00000003" TO DIBSEGM', 'MOVE "GE" TO DIBSTAT', "ORDCLOSE")


@scenario("E200-DLI-NAME", "a MOCK DLI whose text names no command says why", rc=2,
          expect=("CBLT-E200", "OFFSET is not an option of GN"))
def e200_dli_name(p):
    dli_suite(p, "MOCK DLI 'GN ORDROOT'", "MOCK DLI 'GN ORDROOT OFFSET(2)'")


@scenario("DLI-MIXED", "programs with and without EXEC DLI in one project: the others build and run as before", rc=0,
          expect=("PASS  one plus one", "PASS  only the cancelled item is deleted", "Failures: 0  Skipped: 0  Errors: 0"),
          absent=("CBLT-E",))
def dli_mixed(p):
    dli_fixture(p)
    p.write("src/PLUS.cbl", """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. PLUS.
       DATA DIVISION.
       LINKAGE SECTION.
       01  N                         PIC 9.
       PROCEDURE DIVISION USING N.
       0000-MAIN.
           ADD 1 TO N
           GOBACK.
""")
    p.write("tests/PLUS.cblt", """\
       TESTSUITE TSTPLUS 'plus'
       WORKING-STORAGE SECTION.
       01  T-N                       PIC 9 VALUE 1.
       TESTCASE 'one plus one'
           CALL 'PLUS' USING T-N
           EXPECT T-N TO BE NUMERIC 2
""")


@scenario("E107-DLI", "an unknown \"exec_dli\" in the profile", rc=2,
          expect=("CBLT-E107", '"exec_dli"', "'mok'", "translator, mock"))
def e107_dli(p):
    dli_fixture(p)
    p.profile_from("typo", "gnucobol", exec_dli="mok")
    p.config(lambda cfg: cfg.update(profile="typo"))


@scenario("E406-DLI", "a DL/I option outside the first version stops the build and is named", rc=2,
          expect=("CBLT-E406", "OFFSET", "ORDPURGE.cbl:"))
def e406_dli(p):
    dli_fixture(p)
    path = os.path.join(p.root, "src", "ORDPURGE.cbl")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    p.write("src/ORDPURGE.cbl", text.replace("INTO(ORDER-ITEM) SEGLENGTH(4)", "INTO(ORDER-ITEM) OFFSET(2)"))


@scenario("E200-DLI", "EXEC DLI in a suite, with no translator", rc=2,
          expect=("CBLT-E200", "needs a translator"))
def e200_dli(p):
    dli_suite(p, "           RUN USING SPACES SPACES",
              "           EXEC DLI CHKP ID('A') END-EXEC\n           RUN USING SPACES SPACES")


@scenario("DLI-TRANSL", "with \"exec_dli\": \"translator\" the copy keeps EXEC DLI for the site's translator",
          args=("test", "--generate-only"), rc=0, absent=("CBLT-W309", "CBLT-E"))
def dli_transl(p):
    dli_fixture(p)
    p.profile_from("ims", "gnucobol", exec_dli="translator")
    p.config(lambda cfg: cfg.update(profile="ims"))
    r = subprocess.run([*CLI, "test", "--generate-only"], cwd=p.root, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    with open(os.path.join(p.root, "build", "TSTPURGE.cbl"), encoding="utf-8") as fh:
        copy = fh.read()
    assert "EXEC DLI GN USING PCB(2)" in copy and "DIBBLK" not in copy, copy


# --- embedded SQL without a precompiler ("exec_sql": "mock") --------------
# The programs and suites are in tests/fixtures/sql: an account debit that
# commits or rolls back, and a cursor with EXEC SQL WHENEVER.
SQL_FIXTURES = os.path.join(os.path.dirname(HERE), "fixtures", "sql")


def sql_fixture(p, *names):
    for rel in names or ("src/ACCTUPD.cbl", "src/DCLACCT.cpy", "src/ACCTLIST.cbl",
                         "tests/ACCTUPD.cblt", "tests/ACCTLIST.cblt"):
        with open(os.path.join(SQL_FIXTURES, rel), encoding="utf-8") as fh:
            p.write(rel, fh.read())


def code_with_exec_sql(folder):
    """Lines of the COBOL generated in folder that still have EXEC SQL in
    their code (not in a comment)."""
    found = []
    for name in sorted(os.listdir(folder)):
        if name.endswith(".cbl"):
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                found += [f"{name}: {ln.strip()}" for ln in fh
                          if len(ln) > 7 and ln[6] not in "*/" and "EXEC SQL" in ln.upper()]
    return found


@scenario("OK-SQL", "embedded SQL with no precompiler and no database: rollback on -911, commit, cursor, WHENEVER",
          args=("test", "--coverage"), rc=0,
          expect=("CBLT-W309", "PASS  a deadlock on the update rolls back and returns 12",
                  "PASS  a successful update commits", "PASS  counts the rows of the cursor",
                  "PASS  an error on the fetch goes to the error routine", "src/ACCTUPD.cbl  (ACCTUPD)",
                  "Cases: 5  Asserts: 16  Failures: 0  Skipped: 0  Errors: 0"),
          absent=("CBLT-E", "CBLT-W310"))
def ok_sql(p):
    """The original programs are left out of the build (W309) and no
    generated source keeps an EXEC SQL: nothing needs a precompiler."""
    sql_fixture(p)
    r = subprocess.run([*CLI, "test", "--generate-only"], cwd=p.root, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    left = code_with_exec_sql(os.path.join(p.root, "build"))
    assert not left, left


@scenario("W309", "a program with EXEC SQL no longer breaks the build of the other suites, --filter included",
          args=("test", "--filter", "TSTCALC"), rc=0,
          expect=("CBLT-W309", "src/ACCTUPD.cbl", "Suites: TSTCALC\n",
                  "Cases: 1  Asserts: 1  Failures: 0  Skipped: 0  Errors: 0"))
def w309(p):
    base_project(p)
    sql_fixture(p, "src/ACCTUPD.cbl", "src/DCLACCT.cpy")


@scenario("W309-RC", "a program with EXEC SQL and RETURN-CODE left out of the build does not make the external "
          "suites keep RETURN-CODE, which COBOL 85 does not have",
          rc=0, expect=("CBLT-W309", "src/SQLRC.cbl", "PASS  one plus one",
                        "Cases: 1  Asserts: 1  Failures: 0  Skipped: 0  Errors: 0"),
          absent=("CBLT-E",))
def w309_rc(p):
    p.write("src/ADDONE.cbl", """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ADDONE.
       DATA DIVISION.
       LINKAGE SECTION.
       01  LK-N                      PIC 9(4).
       PROCEDURE DIVISION USING LK-N.
       0000-MAIN.
           ADD 1 TO LK-N
           EXIT PROGRAM.
""")
    p.write("src/SQLRC.cbl", """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. SQLRC.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
           EXEC SQL INCLUDE SQLCA END-EXEC.
       PROCEDURE DIVISION.
       0000-MAIN.
           EXEC SQL COMMIT END-EXEC
           IF SQLCODE NOT = 0
               MOVE 12 TO RETURN-CODE
           END-IF
           STOP RUN.
""")
    p.write("tests/ADDONE.cblt", """\
       TESTSUITE TSTADD 'Adds one'

       WORKING-STORAGE SECTION.
       01  WS-N                      PIC 9(4).

       TESTCASE 'one plus one'
           MOVE 1 TO WS-N
           CALL "ADDONE" USING WS-N
           EXPECT WS-N TO BE NUMERIC 2
""")
    # a dialect with no RETURN-CODE: the suite compiles only without it
    p.profile_from("gnucobol-strict", "gnucobol", compile="cobc -x -std=cobol85 -I {lib} {incl} -o {exe} {driver} "
                   "{lib}/CBLTLIB.cbl {tests} {sources}")
    p.config(lambda cfg: cfg.update(profile="gnucobol-strict"))


# An external suite that calls the debit program through its interface,
# which the build without a precompiler does not have (CBLT-W309).
SUITE_CALLS_SQL = """\
       TESTSUITE TSTAEXT 'Calls the debit through its interface'

       WORKING-STORAGE SECTION.
       01  T-ID                      PIC X(10) VALUE 'ACC0000001'.
       01  T-AMOUNT                  PIC S9(9)V99 PACKED-DECIMAL
                                     VALUE 100.
       01  T-RC                      PIC 9(2).

       TESTCASE 'the debit returns zero'
           CALL
               'ACCTUPD' USING T-ID T-AMOUNT T-RC
           EXPECT T-RC TO BE NUMERIC 0
"""


@scenario("W311", "an external suite that calls a program left out of the build is left out of the run, "
                  "and the suites after it still run",
          rc=1,
          expect=("CBLT-W311: TSTAEXT is left out of the run and counts as an error: tests/A.cblt:10 has "
                  "CALL 'ACCTUPD', and src/ACCTUPD.cbl is not in the build (CBLT-W309)",
                  "Suites: TSTCALC, TSTZ\n", "PASS  two plus three is five", "PASS  still runs",
                  "ERROR left out of the run: it calls a program that is not in the build (CBLT-W311)",
                  "Cases: 2  Asserts: 2  Failures: 0  Skipped: 0  Errors: 1"),
          absent=("CBLT-W301", "not found", "aborted"))
def w311(p):
    """The suite that calls the program comes first (tests/A.cblt): at run
    time its CALL would stop the process before the other two. The JUnit
    report lists its test case with the error, so no reader sees it pass."""
    base_project(p)
    sql_fixture(p, "src/ACCTUPD.cbl", "src/DCLACCT.cpy")
    p.write("tests/A.cblt", SUITE_CALLS_SQL)
    p.write("tests/Z.cblt", """\
       TESTSUITE TSTZ 'Runs after the suite left out'

       WORKING-STORAGE SECTION.
       01  WS-X                      PIC X VALUE "A".

       TESTCASE 'still runs'
           EXPECT WS-X TO BE 'A'
""")
    r = subprocess.run([*CLI, "test"], cwd=p.root, capture_output=True, text=True, timeout=600)
    assert r.returncode == 1, r.stdout + r.stderr
    junit = ET.parse(os.path.join(p.root, "build", "junit.xml")).getroot()
    case = junit.find("testsuite[@name='TSTAEXT']/testcase[@name='the debit returns zero']")
    assert case is not None and case.find("error").get("type") == "CBLT-W311", ET.tostring(junit)
    with open(os.path.join(p.root, "build", "results.json"), encoding="utf-8") as fh:
        run = json.load(fh)
    left = [s for s in run["suites"] if s["left_out"]]
    assert not run["ok"] and [s["id"] for s in left] == ["TSTAEXT"] and left[0]["cases"] == [], run


@scenario("W311-FILTER", "--filter on the one suite left out of the run: nothing runs, and it is still an error",
          args=("test", "--filter", "TSTAEXT"), rc=1,
          expect=("CBLT-W311: TSTAEXT", "Suites: none\n",
                  "ERROR left out of the run", "Cases: 0  Asserts: 0  Failures: 0  Skipped: 0  Errors: 1"),
          absent=("CBLT-E100", "CBLT-W301"))
def w311_filter(p):
    base_project(p)
    sql_fixture(p, "src/ACCTUPD.cbl", "src/DCLACCT.cpy")
    p.write("tests/A.cblt", SUITE_CALLS_SQL)


@scenario("W310", "an SQL statement reached with no MOCK SQL fails its case and ends it; a cursor loop does not hang",
          rc=1,
          expect=("CBLT-W310", "TSTLIST, test case 'the fetch has no mock'", "ACCTLIST.cbl:", "FETCH C1 INTO :WS-ID",
                  "FAIL  the fetch has no mock", "expected [a MOCK SQL for this statement]",
                  "PASS  the next case runs", "Cases: 2  Asserts: 2  Failures: 1  Skipped: 0  Errors: 0"))
def w310(p):
    sql_fixture(p, "src/ACCTLIST.cbl")
    p.write("tests/ACCTLIST.cblt", """\
       TESTSUITE TSTLIST 'A cursor with one mock missing'
       PROGRAM ACCTLIST

       TESTCASE 'the fetch has no mock'
           MOCK SQL 'OPEN C1'
           END-MOCK
           RUN
           EXPECT WS-COUNT TO BE NUMERIC 0

       TESTCASE 'the next case runs'
           MOCK SQL
           END-MOCK
           MOCK SQL 'FETCH'
               MOVE 100 TO SQLCODE
           END-MOCK
           RUN
           VERIFY SQL 'CLOSE C1' HAPPENED ONCE
""")


@scenario("E107", "a profile whose exec_sql is neither precompiler nor mock", rc=2,
          expect=("CBLT-E107", "'typo'", "'mok'", "precompiler, mock"))
def e107(p):
    base_project(p)
    p.profile_from("typo", "gnucobol", exec_sql="mok")
    p.config(lambda cfg: cfg.update(profile="typo"))


@scenario("SQL-PRECOMP", "with \"exec_sql\": \"precompiler\" the copy keeps EXEC SQL for the site's precompiler",
          args=("test", "--generate-only"), rc=0, absent=("CBLT-W309", "CBLT-E"))
def sql_precomp(p):
    sql_fixture(p, "src/ACCTUPD.cbl", "src/DCLACCT.cpy", "tests/ACCTUPD.cblt")
    p.profile_from("db2", "gnucobol", exec_sql="precompiler")
    p.config(lambda cfg: cfg.update(profile="db2"))
    r = subprocess.run([*CLI, "test", "--generate-only"], cwd=p.root, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    left = code_with_exec_sql(os.path.join(p.root, "build"))
    assert any("EXEC SQL INCLUDE SQLCA END-EXEC" in x for x in left), left
    assert any("EXEC SQL ROLLBACK END-EXEC" in x for x in left), left


@scenario("W305", "source with two programs: not instrumented for coverage", args=("test", "--coverage"), rc=0,
          expect=("CBLT-W305", "TWOPROG.cbl", "the original is compiled"))
def w305(p):
    base_project(p)
    p.write("src/TWOPROG.cbl", TWOPROG)


# A character in column 7 that is not an indicator: GnuCOBOL 3.2 rejects the
# line ("invalid indicator"). The copies rewrite the line, because of the
# GOBACK, and indent it with spaces, so the character would not reach the
# compiler. In BADSEQ, the Ñ that ends the sequence area takes bytes 6 and 7
# in UTF-8, and the compiler reads its second byte (91) as the indicator.
BADIND = """\
       IDENTIFICATION DIVISION.
       PROGRAM-ID. {name}.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  WS-A                      PIC 9(4) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-PARA.
{seq}   ADD 1 TO WS-A GOBACK.
"""

BADIND_SUITE = """\
       TESTSUITE {suite} 'A program the compiler rejects'
       PROGRAM {program}

       TESTCASE 'adds one'
           PERFORM MAIN-PARA
           EXPECT WS-A TO BE NUMERIC 1
"""


def run_cli(p, *args):
    r = subprocess.run([*CLI, *args], cwd=p.root, capture_output=True, text=True, timeout=600)
    return r.returncode, r.stdout + r.stderr


@scenario("INDICATOR-COV", "a character in column 7 that is not an indicator: with --coverage the original is "
                           "compiled (W305) and the compiler rejects it (E201), as without --coverage",
          args=("test", "--coverage"), rc=2,
          expect=("CBLT-W305: src/BADIND.cbl is not instrumented for coverage (src/BADIND.cbl:8 has 'X' in column 7",
                  "CBLT-W305: src/BADSEQ.cbl is not instrumented for coverage (src/BADSEQ.cbl:8 has X'91' in column 7",
                  "CBLT-E201: compile error in src/BADIND.cbl:8: invalid indicator",
                  "CBLT-E201: compile error in src/BADSEQ.cbl:8: invalid indicator"),
          absent=("Cases:", "build/cov/BAD"))
def indicator_cov(p):
    p.write("src/BADIND.cbl", BADIND.format(name="BADIND", seq="      X"))
    p.write("src/BADSEQ.cbl", BADIND.format(name="BADSEQ", seq="AAAAAÑ"))
    p.write("tests/BADIND.cblt", BADIND_SUITE.format(suite="TSTBAD", program="BADIND"))
    p.write("tests/BADSEQ.cblt", BADIND_SUITE.format(suite="TSTSEQ", program="BADSEQ"))
    rc, out = run_cli(p, "test")
    assert rc == 2 and "CBLT-E201: compile error in src/BADIND.cbl:8: invalid indicator" in out, out
    assert "CBLT-W305" not in out, out


@scenario("INDICATOR-OUTSIDE", "a character in column 7 that is not an indicator, in a program outside \"sources\": "
                               "no build compiles the original, so the in-program suite stops with E406",
          args=("test", "--coverage"), rc=2,
          expect=("CBLT-E406: program other/BADIND.cbl cannot be used in in-program mode: "
                  "other/BADIND.cbl:8 has 'X' in column 7",),
          absent=("Cases:",))
def indicator_outside(p):
    p.write("other/BADIND.cbl", BADIND.format(name="BADIND", seq="      X"))
    p.write("tests/BADIND.cblt", BADIND_SUITE.format(suite="TSTBAD", program='"other/BADIND.cbl"'))
    rc, out = run_cli(p, "test")
    assert rc == 2 and "CBLT-E406" in out, out


@scenario("W306", "coverage requested but no instrumented program ran", args=("test", "--coverage"), rc=0,
          expect=("CBLT-W306",))
def w306(p):
    base_project(p)
    p.write("tests/CALC.cblt", """\
       TESTSUITE TSTCALC 'Calls nothing'

       WORKING-STORAGE SECTION.
       01  WS-X                      PIC X VALUE "A".

       TESTCASE 'only checks its own field'
           EXPECT WS-X TO BE 'A'
""")


# --- E5xx: debug ---------------------------------------------------------
@scenario("E500", "debug of a suite that does not exist", args=("debug", "--suite", "NOPE"), rc=2,
          expect=("CBLT-E500", "NOPE", "available: TSTCALC"))
def e500(p):
    base_project(p)


@scenario("E501", "debug with a remote profile", args=("debug", "--suite", "TSTCALC", "--profile", "remote-sim"), rc=2,
          expect=("CBLT-E501", "remote-sim"))
def e501(p):
    base_project(p)


@scenario("E502", "debug of an external suite left out of the run because it calls a program left out of the build",
          args=("debug", "--suite", "tstaext"), rc=2,
          expect=("CBLT-W311: TSTAEXT is left out of the run",
                  "CBLT-E502: debug: suite 'TSTAEXT' cannot be debugged with profile 'gnucobol-debug': it is left "
                  "out of the run because the build does not include src/ACCTUPD.cbl, which it calls (CBLT-W311)"),
          absent=("CBLT-E500", "does not exist", "debugging TSTAEXT"))
def e502(p):
    """The suite exists, so the error is not E500: it is left out with this
    profile, and nothing is compiled for it. debug lists the suites with a
    pass whose warnings are muted, so each warning comes out once, and
    CBLT-W311 only for the suite it debugs."""
    base_project(p)
    sql_fixture(p, "src/ACCTUPD.cbl", "src/DCLACCT.cpy")
    p.write("tests/A.cblt", SUITE_CALLS_SQL)
    # an in-program suite whose MOCK SQL has nothing to mock (CBLT-W304)
    p.write("tests/NOSQL.cblt", suite_in("""\
       TESTCASE 'mocked sql without sql'
           MOCK SQL
               CONTINUE
           END-MOCK
           PERFORM 4000-INC
           EXPECT WS-COUNT TO BE NUMERIC 1
""").replace("TSTCALCI", "TSTNOSQL"))

    def debug(suite):
        return subprocess.run([*CLI, "debug", "--suite", suite], cwd=p.root, capture_output=True, text=True,
                              timeout=600)
    r = debug("TSTCALC")
    # with the colon: W309 names CBLT-W311 in its text, and W311 names CBLT-W309
    counts = [r.stderr.count(code) for code in ("CBLT-W309:", "CBLT-W304:", "CBLT-W311:")]
    assert r.returncode == 0 and "debugging TSTCALC" in r.stdout and counts == [1, 1, 0], r.stdout + r.stderr
    r = debug("TSTAEXT")
    counts = [r.stderr.count(code) for code in ("CBLT-W309:", "CBLT-W304:", "CBLT-W311:", "CBLT-E502:")]
    assert r.returncode == 2 and counts == [1, 1, 1, 1], r.stdout + r.stderr


# --- E6xx / W60x: suggest -------------------------------------------------
NO_KEY = {"ANTHROPIC_API_KEY": ""}


@scenario("E600", "suggest without a backend: no key and no command in the PATH",
          args=("suggest", "--program", "CALC", "--backend", "auto", "--command", "/nosuch/ai", "--rounds", "1"),
          rc=2, expect=("CBLT-E600",), env=NO_KEY)
def e600(p):
    base_project(p)


@scenario("E601", "suggest with a command that does not exist",
          args=("suggest", "--program", "CALC", "--backend", "command", "--command", "/nosuch/ai", "--rounds", "1"),
          rc=2, expect=("CBLT-E601", "not found"), env=NO_KEY)
def e601(p):
    base_project(p)


# Nothing listens on port 9 of this machine: a request that left by mistake
# would fail there, and no other host is named (#84)
@scenario("SUGGEST-GATEWAY", "suggest --dry-run with ANTHROPIC_BASE_URL: the console names the endpoint "
                             "of the api backend, and nothing is sent",
          args=("suggest", "--program", "CALC", "--backend", "api", "--dry-run"), rc=0,
          expect=("api endpoint: http://127.0.0.1:9/llm/v1/messages (ANTHROPIC_BASE_URL)", "nothing was sent"),
          env={"ANTHROPIC_API_KEY": "", "ANTHROPIC_BASE_URL": "http://127.0.0.1:9/llm/"})
def suggest_gateway(p):
    base_project(p)


@scenario("E601-BASE-URL", "suggest with an ANTHROPIC_BASE_URL that is not an http URL: E601 before anything is sent",
          args=("suggest", "--program", "CALC", "--backend", "api", "--dry-run"), rc=2,
          expect=("CBLT-E601", "ANTHROPIC_BASE_URL is not an http:// or https:// URL"),
          absent=("round 1",), env={"ANTHROPIC_API_KEY": "", "ANTHROPIC_BASE_URL": "gateway.example:8080"})
def e601_base_url(p):
    base_project(p)


@scenario("E602", "suggest with an answer that contains no suite", rc=2,
          expect=("CBLT-E602", "response.txt"), env=NO_KEY)
def e602(p):
    base_project(p)
    cmd = p.fake_ai("Sorry, I cannot help with that.\n")
    SCENARIOS["E602"]["args"] = ["suggest", "--program", "CALC", "--backend", "command", "--command", cmd, "--rounds", "1"]


@scenario("W601", "suggest: no round compiles, exit 1", rc=1,
          expect=("CBLT-W601", "no round compiled"), env=NO_KEY)
def w601(p):
    base_project(p)
    cmd = p.fake_ai("""\
       TESTSUITE CALCAI 'Proposal'

       WORKING-STORAGE SECTION.
       01  T-A                       PIC 9(4).

       TESTCASE 'with a broken EXPECT'
           MOVE 1 TO T-A
           EXPECT T-A TO SMELL LIKE 1
""")
    SCENARIOS["W601"]["args"] = ["suggest", "--program", "CALC", "--backend", "command", "--command", cmd, "--rounds", "1"]


@scenario("W602", "suggest: the best round has failures", rc=0,
          expect=("CBLT-W602", "1 failure(s)", "Draft:"), env=NO_KEY)
def w602(p):
    base_project(p)
    cmd = p.fake_ai("""\
       TESTSUITE CALCAI 'Proposal'

       WORKING-STORAGE SECTION.
       01  T-A                       PIC 9(4).
       01  T-B                       PIC 9(4).
       01  T-SUM                     PIC 9(5).

       TESTCASE 'wrong expected value'
           MOVE 2 TO T-A
           MOVE 2 TO T-B
           CALL "CALC" USING T-A T-B T-SUM
           EXPECT T-SUM TO BE NUMERIC 5
""")
    SCENARIOS["W602"]["args"] = ["suggest", "--program", "CALC", "--backend", "command", "--command", cmd, "--rounds", "1"]


# ---------------------------------------------------------------- runner
def run_scenario(sc, base_dir, keep):
    root = os.path.join(base_dir, sc["code"].lower().replace("-", "_"))
    r = subprocess.run([*CLI, "init", root], capture_output=True, text=True)
    if r.returncode != 0:
        return False, f"cobalto init failed: {r.stderr.strip()}"
    p = Project(root)
    sc["setup"](p)
    env = dict(os.environ)
    env.update(sc["env"])
    env = {k: v for k, v in env.items() if v != "" or k not in sc["env"]}
    # its own process group, so that a test binary that hangs dies with the CLI
    proc = subprocess.Popen(CLI + sc["args"], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=env, start_new_session=True)
    try:
        stdout, stderr = proc.communicate(timeout=sc["timeout"])
    except subprocess.TimeoutExpired:
        if hasattr(os, "killpg"):
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
        proc.communicate()
        return False, f"the run did not end within {sc['timeout']} seconds"
    out = stdout + stderr
    problems = []
    if sc["rc"] is not None and proc.returncode != sc["rc"]:
        problems.append(f"exit {proc.returncode}, expected {sc['rc']}")
    for text in sc["expect"]:
        if text not in out:
            problems.append(f"missing '{text}'")
    for text in sc["absent"]:
        if text in out:
            problems.append(f"unexpected '{text}'")
    if problems and not keep:
        pass
    detail = "; ".join(problems)
    if problems:
        tail = "\n".join("      | " + l for l in out.strip().splitlines()[-12:])
        detail += "\n" + tail
    return not problems, detail


def main():
    ap = argparse.ArgumentParser(description="regression suite for the error catalog of the Cobalto CLI")
    ap.add_argument("codes", nargs="*", help="codes to run (all by default)")
    ap.add_argument("--keep", action="store_true", help="do not delete the temporary projects")
    ap.add_argument("--list", action="store_true", help="list the scenarios")
    ap.add_argument("-j", type=int, default=4, help="scenarios in parallel (4)")
    a = ap.parse_args()
    if a.list:
        for code, sc in SCENARIOS.items():
            print(f"  {code:10s} {sc['title']}")
        return 0
    if shutil.which("cobc") is None:
        print("cobc (GnuCOBOL) is not in the PATH", file=sys.stderr)
        return 2
    wanted = [c.upper() for c in a.codes] or list(SCENARIOS)
    unknown = [c for c in wanted if c not in SCENARIOS]
    if unknown:
        print(f"unknown scenarios: {', '.join(unknown)} (see --list)", file=sys.stderr)
        return 2
    base_dir = tempfile.mkdtemp(prefix="cblt-selftest-")
    print(f"Cobalto selftest: {len(wanted)} scenarios in {base_dir}")
    failures = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, a.j)) as ex:
        futures = {ex.submit(run_scenario, SCENARIOS[c], base_dir, a.keep): c for c in wanted}
        results = {}
        for fut in concurrent.futures.as_completed(futures):
            results[futures[fut]] = fut.result()
    for c in wanted:
        ok, detail = results[c]
        print(f"  {'OK  ' if ok else 'FAIL'} {c:10s} {SCENARIOS[c]['title']}" + ("" if ok else f"\n      {detail}"))
        failures += 0 if ok else 1
    if not a.keep:
        shutil.rmtree(base_dir, ignore_errors=True)
    print(f"\n{len(wanted) - failures} of {len(wanted)} scenarios passed" + (f"; {failures} failed" if failures else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
