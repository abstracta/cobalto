"""Unit tests for cobalto.inprog: the VERIFY counters of the in-program copy."""
import re
import unittest

import support
from support import TempDirTestCase, fixed

from cobalto import inprog
from cobalto.dsl import COUNTER_DIGITS, MAX_VERIFY_COUNT, parse_dsl

# A made-up program with one target of each kind that a VERIFY counts
# without a mock: a paragraph, a CALL, file statements and a stop.
PROGRAM = """
    IDENTIFICATION DIVISION.
    PROGRAM-ID. TICKER.
    ENVIRONMENT DIVISION.
    INPUT-OUTPUT SECTION.
    FILE-CONTROL.
        SELECT TICK-FILE ASSIGN TO "ticks.dat"
            ORGANIZATION IS LINE SEQUENTIAL.
    DATA DIVISION.
    FILE SECTION.
    FD  TICK-FILE.
    01  TICK-REC                  PIC X(10).
    WORKING-STORAGE SECTION.
    01  WS-N                      PIC 9(9) VALUE 0.
    01  WS-LIMIT                  PIC 9(9) VALUE 0.
    PROCEDURE DIVISION.
    0000-MAIN.
        PERFORM 1000-TICK WS-LIMIT TIMES
        OPEN INPUT TICK-FILE
        READ TICK-FILE
            AT END MOVE 0 TO WS-N
        END-READ
        CLOSE TICK-FILE
        IF WS-N > 0
            CALL "TOCK"
            GOBACK.
        GOBACK.
    1000-TICK.
        ADD 1 TO WS-N.
"""

SUITE = """
    TESTSUITE TSTTICK 'Hit counters'
    PROGRAM TICKER

    TESTCASE 'every kind of counter'
        MOCK FILE TICK-FILE
            ON READ
                MOVE CBLT-READ-COUNT TO TICK-REC
        END-MOCK
        MOCK CALL 'TOCK'
            MOVE CBLT-CALL-COUNT TO WS-N
        END-MOCK
        RUN
        VERIFY PARAGRAPH 1000-TICK NEVER HAPPENED
        VERIFY CALL 'TOCK' HAPPENED AT LEAST 1 TIME
        VERIFY READ TICK-FILE HAPPENED {max} TIMES
        VERIFY OPEN TICK-FILE HAPPENED NO MORE THAN {max} TIMES
        VERIFY STOP HAPPENED ONCE
"""


class CounterTest(TempDirTestCase):
    def setUp(self):
        super().setUp()
        prog = self.write("TICKER.cbl", fixed(PROGRAM))
        suite = parse_dsl(self.write("TICKER.cblt", fixed(SUITE.format(max=MAX_VERIFY_COUNT))))
        w, _ = inprog.generate(suite, prog, [])
        self.lines = [line.rstrip() for line in w.lines]
        self.text = "\n".join(self.lines)

    def adds(self):
        """Indexes of the lines that count a hit for VERIFY."""
        return [i for i, line in enumerate(self.lines) if re.search(r"\bADD 1 TO CBLT-HIT\(\d+\)", line)]

    def test_counters_hold_nine_digits(self):
        pic = f"PIC 9({COUNTER_DIGITS})"
        for item in ("CBLT-READ-COUNT", "CBLT-WRITE-COUNT", "CBLT-CALL-COUNT", "CBLT-HIT"):
            with self.subTest(item=item):
                decl = [line for line in self.lines if re.search(rf"\b(05|10)\s+{item}\s+PIC\b", line)]
                self.assertEqual(len(decl), 1, decl)
                self.assertIn(pic, decl[0])
        self.assertEqual(COUNTER_DIGITS, 9)

    def test_no_control_item_is_five_digits_any_more(self):
        self.assertNotIn("PIC 9(5)", self.text)

    def test_every_hit_keeps_a_full_counter_instead_of_wrapping(self):
        adds = self.adds()
        # paragraph, OPEN, READ, CLOSE, CALL and the two GOBACKs
        self.assertEqual(len(adds), 7, adds)
        for i in adds:
            with self.subTest(line=self.lines[i]):
                indent = len(self.lines[i]) - len(self.lines[i].lstrip())
                self.assertEqual(self.lines[i + 1].strip(), "ON SIZE ERROR CONTINUE")
                self.assertEqual(len(self.lines[i + 1]) - len(self.lines[i + 1].lstrip()), indent + 4)
                self.assertIn(self.lines[i + 2].strip(), ("END-ADD", "END-ADD."))
                self.assertEqual(len(self.lines[i + 2]) - len(self.lines[i + 2].lstrip()), indent)

    def test_period_of_a_counted_paragraph_closes_after_end_add(self):
        head = self.lines.index("       1000-TICK.")
        body = [line.strip() for line in self.lines[head + 1:head + 5]]
        self.assertRegex(body[0], r"^ADD 1 TO CBLT-HIT\(\d+\)$")
        self.assertEqual(body[1:], ["ON SIZE ERROR CONTINUE", "END-ADD.", "ADD 1 TO WS-N."])

    def test_stop_still_ends_the_case_after_its_count(self):
        for i in self.adds():
            if self.lines[i + 3].strip().startswith("SET CBLT-STOPPED"):
                break
        else:
            self.fail("no counted stop found")

    def test_largest_count_fits_the_numeric_assert(self):
        # CBLT-EXP-NUM is S9(15)V9(3): n and n + 1 have to fit in 15 digits
        self.assertIn(f"MOVE {MAX_VERIFY_COUNT} TO CBLT-EXP-NUM", self.text)
        self.assertIn(f"COMPUTE CBLT-EXP-NUM = {MAX_VERIFY_COUNT} + 1", self.text)
        self.assertLessEqual(len(str(MAX_VERIFY_COUNT + 1)), 15)

    def test_no_line_goes_past_column_72(self):
        self.assertEqual([line for line in self.lines if len(line) > 72], [])


if __name__ == "__main__":
    unittest.main()
