"""Unit tests for cobalto.inprog: what the in-program copy does with RETURN-CODE.

The copies are generated from small synthetic programs and suites. No
compiler is needed: the tests read the generated lines.
"""
import unittest

import support
from support import TempDirTestCase, fixed, program_text

from cobalto import coverage, inprog
from cobalto.cobparse import Program
from cobalto.dsl import RC_SAVE, parse_dsl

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

    def test_checking_it_after_run_is_an_interface_case(self):
        self.generate(RC_PROGRAM, "RUN USING 500", "EXPECT RETURN-CODE TO BE NUMERIC 12")
        self.assertEqual(self.suite.cases[0].kind, "interface")


if __name__ == "__main__":
    unittest.main()
