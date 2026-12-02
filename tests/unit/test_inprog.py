"""Unit tests for cobalto.inprog: what the in-program copy does with
RETURN-CODE, and the VERIFY counters it keeps.

The copies are generated from small synthetic programs and suites. No
compiler is needed: the tests read the generated lines.
"""
import re
import unittest

import support
from support import TempDirTestCase, fixed, program_text

from cobalto import coverage, inprog
from cobalto.cobparse import Program
from cobalto.dsl import COUNTER_DIGITS, MAX_VERIFY_COUNT, RC_SAVE, parse_dsl

RC_PROGRAM = program_text("""
    MAIN-PARA.
        IF LK-AMOUNT > 100
            MOVE 12 TO RETURN-CODE
            STOP RUN
        END-IF
        MOVE 0 TO RETURN-CODE
        STOP RUN.
""", data="""
    01  WS-A                      PIC 9(3).
    LINKAGE SECTION.
    01  LK-AMOUNT                 PIC 9(3).
""", program_id="RCPROG", using="LK-AMOUNT")

PLAIN_PROGRAM = program_text("""
    MAIN-PARA.
        ADD 1 TO WS-A
        MOVE WS-A TO WS-RETURN-CODE
        STOP RUN.
""", data="""
    01  WS-A                      PIC 9(3).
    01  WS-RETURN-CODE            PIC 9(3).
""", program_id="PLAIN")


STATUS_PROGRAM = program_text("""
    MAIN-PARA.
        EVALUATE LK-AMOUNT
            WHEN 1
                STOP RUN RETURNING WS-A
            WHEN 2
                STOP RUN GIVING 4
            WHEN 3
                STOP RUN WITH ERROR STATUS
            WHEN 4
                STOP RUN NORMAL
            WHEN 5
                STOP RUN ERROR STATUS 7
            WHEN 6
                GOBACK RETURNING WS-T OF WS-G (2)
            WHEN 7
                EXIT PROGRAM GIVING 5
            WHEN 8
                GOBACK
        END-EVALUATE
        STOP RUN.
""", data="""
    01  WS-A                      PIC 9(3).
    01  WS-G.
        05  WS-T                  PIC 99 OCCURS 3.
    LINKAGE SECTION.
    01  LK-AMOUNT                 PIC 9(3).
""", program_id="STATPROG", using="LK-AMOUNT")

# what each stop of STATUS_PROGRAM gives back, in order
STATUSES = [["WS-A"], ["4"], ["1"], ["0"], ["7"], ["WS-T", "OF", "WS-G", "(", "2", ")"], ["5"], None, None]


def suite_text(program, run, check):
    return f"""
        TESTSUITE TSTRC 'Return code (in-program)'
        PROGRAM {program}

        TESTCASE 'one case'
            {run}
            VERIFY STOP HAPPENED ONCE
            {check}
    """


class InProgramReturnCodeTest(TempDirTestCase):
    def generate(self, program, run, check, coverage=False):
        """Lines of the in-program copy, stripped, and the parsed suite."""
        prog_path, _ = self.write_cobol(program, "PROG.cbl")
        self.suite = parse_dsl(self.write("SUITE.cblt", fixed(suite_text("PROG", run, check))))
        w, _ = inprog.generate(self.suite, prog_path, [], with_coverage=coverage)
        return [ln.strip() for ln in w.lines]

    def assert_kept_around(self, lines, call_prefix, save, step=1):
        """Every line that starts with call_prefix has RETURN-CODE saved right
        before it and restored right after it (step lines after, for a CALL
        that goes on in a continuation line)."""
        calls = [i for i, ln in enumerate(lines) if ln.startswith(call_prefix)]
        self.assertTrue(calls, f"no {call_prefix} in the copy")
        for i in calls:
            self.assertEqual(lines[i - 1], f"MOVE RETURN-CODE TO {save}", lines[i])
            self.assertEqual(lines[i + step], f"MOVE {save} TO RETURN-CODE", lines[i])

    def test_program_uses_return_code_only_by_its_own_name(self):
        for text, uses in ((RC_PROGRAM, True), (PLAIN_PROGRAM, False)):
            with self.subTest(uses=uses):
                prog, _ = self.parse(text)
                self.assertEqual(inprog.program_uses_return_code(prog), uses)

    def test_a_program_that_uses_it_keeps_it_across_every_library_call(self):
        lines = self.generate(RC_PROGRAM, "RUN USING 500", "EXPECT LK-AMOUNT TO BE NUMERIC 500")
        self.assertIn(f"01  {RC_SAVE}              PIC S9(9).", lines)
        library = [ln for ln in lines if ln.startswith('CALL "CBLT') and "CBLTCAS" not in ln]
        self.assertGreaterEqual(len(library), 2)
        for ln in library:
            self.assert_kept_around(lines, ln, RC_SAVE)

    def test_a_suite_that_uses_it_turns_it_on_for_a_program_that_does_not(self):
        lines = self.generate(PLAIN_PROGRAM, "RUN", "EXPECT RETURN-CODE TO BE NUMERIC 0")
        self.assert_kept_around(lines, 'CALL "CBLTEQN"', RC_SAVE)

    def test_neither_suite_nor_program_uses_it_so_nothing_is_generated(self):
        lines = self.generate(PLAIN_PROGRAM, "RUN", "EXPECT WS-A TO BE NUMERIC 1")
        self.assertFalse([ln for ln in lines if "RETURN-CODE" in ln and "WS-RETURN-CODE" not in ln])
        self.assertNotIn(RC_SAVE, "\n".join(lines))

    def test_each_case_starts_with_zero(self):
        lines = self.generate(RC_PROGRAM, "RUN USING 500", "EXPECT RETURN-CODE TO BE NUMERIC 12")
        reset = lines.index("CBLT-RESET.")
        end = lines.index("CBLT-BEFORE.")
        # and forgets the return code of the stop of the case before
        self.assertIn(f"MOVE ZERO TO RETURN-CODE {inprog.RC_STOP}", lines[reset:end])

    def test_the_suite_returns_zero_to_the_driver(self):
        lines = self.generate(RC_PROGRAM, "RUN USING 500", "EXPECT RETURN-CODE TO BE NUMERIC 12")
        done = lines.index("CBLT-DONE.")
        leave = lines.index("EXIT PROGRAM.", done)
        self.assertEqual(lines[leave - 1], "MOVE ZERO TO RETURN-CODE")

    def test_with_coverage_the_collector_keeps_it_too(self):
        lines = self.generate(RC_PROGRAM, "RUN USING 500", "EXPECT RETURN-CODE TO BE NUMERIC 12", coverage=True)
        self.assert_kept_around(lines, 'CALL "CBLTCOV"', coverage.RC_ITEM, step=2)

    def test_the_first_stop_of_the_case_keeps_the_return_code(self):
        lines = self.generate(RC_PROGRAM, "RUN USING 500", "EXPECT RETURN-CODE TO BE NUMERIC 12")
        self.assertIn(f"01  {inprog.RC_STOP}              PIC S9(9).", lines)
        stops = [i for i, ln in enumerate(lines) if ln.startswith("SET CBLT-STOPPED TO TRUE")]
        self.assertEqual(len(stops), 2)
        for i in stops:
            self.assertEqual(lines[i - 3:i], ["IF CBLT-NOT-STOPPED", f"MOVE RETURN-CODE TO {inprog.RC_STOP}", "END-IF"])

    def test_run_gives_back_the_return_code_of_the_first_stop(self):
        lines = self.generate(RC_PROGRAM, "RUN USING 500", "EXPECT RETURN-CODE TO BE NUMERIC 12")
        run = lines.index("PERFORM MAIN-PARA")
        self.assertEqual(lines[run + 1:run + 4], ["IF CBLT-STOPPED", f"MOVE {inprog.RC_STOP} TO RETURN-CODE", "END-IF"])

    def test_without_return_code_a_stop_only_ends_the_case(self):
        lines = self.generate(PLAIN_PROGRAM, "RUN", "EXPECT WS-A TO BE NUMERIC 1")
        self.assertNotIn(inprog.RC_STOP, "\n".join(lines))
        stops = [i for i, ln in enumerate(lines) if ln.startswith("SET CBLT-STOPPED TO TRUE")]
        self.assertEqual(len(stops), 1)
        self.assertNotEqual(lines[stops[0] - 1], "END-IF")

    def test_the_return_code_each_stop_gives_back(self):
        prog, _ = self.parse(STATUS_PROGRAM)
        stops = [st for st in prog.statements if inprog.is_stop(prog, st)]
        self.assertEqual([inprog.stop_status(prog, st) for st in stops], STATUSES)

    def test_a_stop_that_gives_back_a_value_sets_it_before_keeping_it(self):
        lines = self.generate(STATUS_PROGRAM, "RUN USING 1", "EXPECT RETURN-CODE TO BE NUMERIC 0")
        keeps = [i for i, ln in enumerate(lines) if ln == f"MOVE RETURN-CODE TO {inprog.RC_STOP}"]
        # only at the first stop of the case: inside IF CBLT-NOT-STOPPED, right before it is kept
        sets = [lines[i - 2:i] if lines[i - 1] != "IF CBLT-NOT-STOPPED" else lines[i - 1:i] for i in keeps]
        expected = [["IF CBLT-NOT-STOPPED", f"MOVE {' '.join(v)} TO RETURN-CODE"] if v else ["IF CBLT-NOT-STOPPED"]
                    for v in STATUSES]
        expected[5][1] = "MOVE WS-T OF WS-G (2) TO RETURN-CODE"
        self.assertEqual(sets, expected)

    def test_without_return_code_the_value_of_a_stop_is_not_set(self):
        lines = self.generate(STATUS_PROGRAM, "RUN USING 1", "EXPECT WS-A TO BE NUMERIC 0")
        self.assertFalse([ln for ln in lines if "RETURN-CODE" in ln])

    def test_checking_it_after_run_is_an_interface_case(self):
        self.generate(RC_PROGRAM, "RUN USING 500", "EXPECT RETURN-CODE TO BE NUMERIC 12")
        self.assertEqual(self.suite.cases[0].kind, "interface")


# A made-up program with one target of each kind that a VERIFY counts
# without a mock: a paragraph, a CALL, file statements and a stop.
TICKER_PROGRAM = """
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

TICKER_SUITE = """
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
        prog = self.write("TICKER.cbl", fixed(TICKER_PROGRAM))
        suite = parse_dsl(self.write("TICKER.cblt", fixed(TICKER_SUITE.format(max=MAX_VERIFY_COUNT))))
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
