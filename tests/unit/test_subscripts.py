"""Subscripts of COBOL 85 in the core and in the COBOL Cobalto generates.

A subscript is an integer, or a name (qualified or not) with an optional
"+ integer" or "- integer". It is never subscripted itself, and never adds
two names. GnuCOBOL accepts both in every dialect, the strict ones
included, so tests/dialects cannot see them. Enterprise COBOL rejects a
subscripted subscript with IGYPS2081-S (issue #107).

No compiler is needed: the tests read the lines."""
import os
import re
import unittest

import support  # noqa: F401  (puts src/ on sys.path)
from support import TempDirTestCase, fixed

from cobalto import inprog
from cobalto.config import LIB_DIR
from cobalto.driver import driver_source
from cobalto.dsl import parse_dsl

NAME = r"(?:\d+-)*\d*[A-Z][A-Z0-9-]*"
SUBSCRIPT = rf"(?:{NAME}(?:\s+(?:OF|IN)\s+{NAME})*(?:\s+[+-]\s+\d+)?|\d+)"
SUBSCRIPTS = re.compile(rf"\s*{SUBSCRIPT}(?:(?:\s*,\s*|\s+){SUBSCRIPT})*\s*")
OPENING = re.compile(rf"(?<![A-Z0-9-])({NAME})\s*\(")
LITERAL = re.compile(r'"[^"]*"|\'[^\']*\'')
PICTURE = re.compile(r"\bPIC(?:TURE)?\s+(?:IS\s+)?\S+")
# words that can come right before the parenthesis of an expression
NOT_A_TABLE = {"IF", "AND", "OR", "NOT", "UNTIL", "WHEN", "THAN", "TO", "EQUAL", "EVALUATE", "BY", "FROM"}


def subscript_problems(lines):
    """(line number, reference) for each subscript outside COBOL 85.

    The parentheses of a reference modification, "(start:length)", take any
    arithmetic expression and are not checked."""
    code, starts = "", []
    for line in lines:
        starts.append(len(code))
        if line[6:7] not in ("*", "/"):
            code += PICTURE.sub("PIC", LITERAL.sub('""', line[6:]).split("*>")[0]).upper()
        code += "\n"
    problems = []
    for m in OPENING.finditer(code):
        if m.group(1) in NOT_A_TABLE:
            continue
        end, depth, modification = m.end(), 1, False
        while depth and end < len(code):
            modification = modification or (code[end] == ":" and depth == 1)
            depth += {"(": 1, ")": -1}.get(code[end], 0)
            end += 1
        if not modification and not SUBSCRIPTS.fullmatch(code[m.end():end - 1]):
            n = sum(1 for s in starts if s <= m.start())
            problems.append((n, " ".join(code[m.start():end].split())))
    return problems


class SubscriptProblemsTest(unittest.TestCase):
    def check(self, statement):
        return [ref for _, ref in subscript_problems(["           " + ln for ln in statement.splitlines()])]

    def test_what_cobol_85_allows(self):
        for statement in ("MOVE 1 TO WS-T(3)", "MOVE 1 TO WS-T(WS-I)", "MOVE 1 TO WS-T(WS-I + 1)",
                          "MOVE 1 TO WS-T(WS-I - 1, WS-J)", "MOVE 1 TO WS-T(WS-I WS-J 2)",
                          "MOVE 1 TO WS-T(WS-I OF WS-G + 1)", "MOVE WS-T(WS-I)(2:3) TO WS-X",
                          "MOVE WS-X(WS-T(WS-I) + WS-J:1) TO WS-Y", "IF (WS-A + WS-B) > 1",
                          'DISPLAY "*> WS-T(WS-B(1))" WS-T(1)', "01  WS-N PIC S9(5)V9(2) OCCURS 3 TIMES."):
            with self.subTest(statement=statement):
                self.assertEqual(self.check(statement), [])

    def test_what_it_does_not(self):
        for reference in ("WS-T(WS-B(WS-P))", "WS-T(WS-B(WS-P) + 1)", "WS-T(WS-B(WS-P) + WS-I)",
                          "WS-T(WS-B + WS-I)", "WS-T(WS-I, WS-B + WS-J)", "WS-T(WS-I * 2)", "WS-T(WS-X(1:2))"):
            with self.subTest(reference=reference):
                self.assertEqual(self.check(f"MOVE 1 TO {reference}"), [reference])

    def test_a_reference_cut_in_two_lines_is_reported_at_its_first_line(self):
        self.assertEqual(subscript_problems(["           MOVE 1", "             TO WS-T(WS-B",
                                             "             + WS-I)"]), [(2, "WS-T(WS-B + WS-I)")])


PROGRAM = """
 IDENTIFICATION DIVISION.
 PROGRAM-ID. SUBPRG.
 DATA DIVISION.
 WORKING-STORAGE SECTION.
 01  WS-I                      PIC 9(3) VALUE 1.
 01  WS-T.
     05  WS-N                  PIC 9(5) OCCURS 3 TIMES.
 PROCEDURE DIVISION.
 MAIN-PARA.
     PERFORM ADD-ONE.
     EVALUATE TRUE
         WHEN WS-N(WS-I) > 1 AND WS-I < 3
             MOVE ZERO TO WS-N(WS-I + 1)
         WHEN OTHER
             MOVE 1 TO WS-N(WS-I)
     END-EVALUATE.
     GOBACK.
 ADD-ONE.
     ADD 1 TO WS-N(WS-I).
"""

SUITE = """
    TESTSUITE TSTSUB 'Subscripts'
    PROGRAM SUBPRG

    TESTCASE 'a mocked paragraph'
        MOCK PARAGRAPH ADD-ONE
            MOVE 5 TO WS-N(1)
        END-MOCK
        RUN
        EXPECT WS-N(1) TO BE NUMERIC 5
        VERIFY PARAGRAPH ADD-ONE HAPPENED ONCE
"""


class Cobol85SubscriptsTest(TempDirTestCase):
    def test_the_core(self):
        with open(os.path.join(LIB_DIR, "CBLTLIB.cbl"), encoding="utf-8") as fh:
            self.assertEqual(subscript_problems(fh.read().splitlines()), [])

    def test_the_driver(self):
        for coverage in (False, True):
            with self.subTest(coverage=coverage):
                text = driver_source(["TSTONE", "TSTTWO"], "build/cblt-results.txt", "LINE SEQUENTIAL", coverage,
                                     again={"TSTTWO"})
                self.assertEqual(subscript_problems(text.splitlines()), [])

    def test_an_in_program_copy(self):
        prog_path = self.write("SUBPRG.cbl", fixed(PROGRAM))
        suite = parse_dsl(self.write("SUB.cblt", fixed(SUITE)))
        for coverage in (False, True):
            with self.subTest(coverage=coverage):
                w, _ = inprog.generate(suite, prog_path, [], with_coverage=coverage)
                self.assertTrue([ln for ln in w.lines if "CBLT-HIT(" in ln])
                self.assertEqual(subscript_problems(w.lines), [])


if __name__ == "__main__":
    unittest.main()