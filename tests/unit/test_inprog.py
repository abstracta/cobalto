"""Unit tests for cobalto.inprog: what the in-program copy does with
RETURN-CODE, how a stop reached from RUN leaves the copy, the VERIFY
counters it keeps, and embedded SQL with an SQL
precompiler ("exec_sql": "precompiler") and without one ("mock"), how
it fits text outside ASCII in 72 columns, which a compiler counts in
bytes, how it keeps the bytes of a program that is not UTF-8, and what the
copies do with a character in column 7 that is not an indicator.

The copies are generated from small synthetic programs and suites. No
compiler is needed: the tests read the generated lines.
"""
import contextlib
import io
import re
import unittest

import support
from support import TempDirTestCase, fixed, program_text

from cobalto import coverage, inprog
from cobalto.cobolgen import width
from cobalto.cobparse import Program
from cobalto.dsl import COUNTER_DIGITS, MAX_VERIFY_COUNT, RC_SAVE, parse_dsl
from cobalto.inprog import InProgramError
from test_cobparse import FREE_AMPERSAND, SORT_TABLE, SORTING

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
        # the test case goes on at CBLT-R-1, after the stop left the copy
        run = lines.index("CBLT-R-1.")
        self.assertEqual(lines[run + 2:run + 5], ["IF CBLT-STOPPED", f"MOVE {inprog.RC_STOP} TO RETURN-CODE", "END-IF"])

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


# A made-up batch step that stops in a paragraph it performed: the main
# paragraph has work of its own after the PERFORM, and a stop of its own.
ABEND_PROGRAM = program_text("""
    MAIN-PARA.
        PERFORM 2000-RECORD
        ADD 1 TO WS-A
        STOP RUN.
    2000-RECORD.
        IF WS-A > 5
            PERFORM 9999-ABEND
        END-IF
        ADD 10 TO WS-A.
    9999-ABEND.
        MOVE 16 TO WS-B
        STOP RUN.
""", data="""
    01  WS-A                      PIC 9(3).
    01  WS-B                      PIC 9(3).
""", program_id="ABENDPRG")

GUARDED_PROGRAM = program_text("""
    MAIN-PARA.
        PERFORM 9999-ABEND.
    9999-ABEND.
        IF WS-B = 0
            STOP RUN
        END-IF
        MOVE 16 TO WS-B.
""", data="""
    01  WS-B                      PIC 9(3).
""", program_id="GUARDED")

NO_STOP_PROGRAM = program_text("""
    MAIN-PARA.
        ADD 1 TO WS-A.
""", data="""
    01  WS-A                      PIC 9(3).
""", program_id="NOSTOP")


def cases_text(program, *cases):
    """A suite of program with one test case for each block of statements."""
    text = f"TESTSUITE TSTSTOP 'Stops (in-program)'\nPROGRAM {program}\n"
    for n, body in enumerate(cases, 1):
        head = "IGNORE\n" if body.startswith("IGNORE\n") else ""
        body = body[len(head):]
        text += f"\n{head}TESTCASE 'case {n}'\n" + "\n".join("    " + ln for ln in body.splitlines()) + "\n"
    return text


class StopLeavesTheCopyTest(TempDirTestCase):
    """A stop reached from RUN leaves the copy with EXIT PROGRAM, and the
    driver calls the copy again to go on after the RUN (#53)."""

    def generate(self, program, *cases):
        prog_path, _ = self.write_cobol(program, "PROG.cbl")
        name = re.search(r"PROGRAM-ID\. (\w+)", program).group(1)
        self.suite_path = self.write("SUITE.cblt", fixed(cases_text(name, *cases)))
        self.writer, _ = inprog.generate(parse_dsl(self.suite_path), prog_path, [])
        return [ln.strip() for ln in self.writer.lines]

    def test_each_stop_leaves_the_copy_when_a_run_is_in_progress(self):
        lines = self.generate(ABEND_PROGRAM, "RUN\nEXPECT WS-A TO BE NUMERIC 10")
        stops = [i for i, ln in enumerate(lines) if ln.startswith("SET CBLT-STOPPED TO TRUE")]
        self.assertEqual(len(stops), 2)
        for i in stops:
            self.assertEqual([ln.rstrip(".") for ln in lines[i + 1:i + 4]],
                             ["IF CBLT-RESUME NOT = ZERO", "EXIT PROGRAM", "END-IF"], lines[i:i + 4])

    def test_run_marks_where_the_case_goes_on(self):
        lines = self.generate(ABEND_PROGRAM, "RUN\nEXPECT WS-A TO BE NUMERIC 10")
        run = lines.index("PERFORM MAIN-PARA THRU CBLT-ORIGINAL-END.")
        self.assertEqual(lines[run - 1:run + 3],
                         ["MOVE 1 TO CBLT-RESUME", "PERFORM MAIN-PARA THRU CBLT-ORIGINAL-END.", "CBLT-R-1.",
                          "MOVE ZERO TO CBLT-RESUME"])

    def test_a_call_that_finds_a_run_in_progress_goes_on_after_it(self):
        lines = self.generate(ABEND_PROGRAM, "RUN\nEXPECT WS-A TO BE NUMERIC 10")
        main = lines.index("CBLT-MAIN.")
        self.assertEqual(lines[main + 1:main + 4], ["IF CBLT-RESUME NOT = ZERO", "GO TO CBLT-RESUME-AT", "END-IF"])
        at = lines.index("CBLT-RESUME-AT.")
        self.assertEqual(lines[at + 1], "GO TO CBLT-R-1.")

    def test_a_later_call_with_no_run_in_progress_ends_the_copy(self):
        # a GOBACK the copy does not rewrite (in a copybook the suite copies)
        # returns with no RUN in progress: called again, the copy ends instead
        # of running every case again forever, and the reader reports what did
        # not run (#80)
        lines = self.generate(ABEND_PROGRAM, "RUN\nEXPECT WS-A TO BE NUMERIC 10")
        self.assertIn("05  CBLT-CASE-NR          PIC 9(3) VALUE ZERO.", lines)
        main = lines.index("CBLT-MAIN.")
        self.assertEqual(lines[main + 4:main + 8],
                         ["IF CBLT-CASE-NR NOT = ZERO", "GO TO CBLT-DONE", "END-IF", "MOVE 1 TO CBLT-CASE-NR."])

    def test_a_copy_called_once_has_no_guard_for_a_later_call(self):
        lines = self.generate(ABEND_PROGRAM, "PERFORM 2000-RECORD")
        self.assertIn("05  CBLT-CASE-NR          PIC 9(3).", lines)
        self.assertNotIn("IF CBLT-CASE-NR NOT = ZERO", lines)
        main = lines.index("CBLT-MAIN.")
        self.assertEqual(lines[main + 1], "MOVE 1 TO CBLT-CASE-NR.")

    def test_several_runs_are_told_apart_by_number(self):
        lines = self.generate(ABEND_PROGRAM, "RUN\nMOVE 9 TO WS-A\nRUN", "RUN")
        at = lines.index("CBLT-RESUME-AT.")
        self.assertEqual(lines[at + 1:at + 4],
                         ["GO TO", "CBLT-R-1 CBLT-R-2 CBLT-R-3", "DEPENDING ON CBLT-RESUME."])
        for n in (1, 2, 3):
            self.assertEqual(lines.count(f"CBLT-R-{n}."), 1)
            self.assertEqual(lines.count(f"MOVE {n} TO CBLT-RESUME"), 1)

    def test_the_run_of_an_ignored_case_gets_no_paragraph(self):
        lines = self.generate(ABEND_PROGRAM, "IGNORE\nRUN", "RUN")
        at = lines.index("CBLT-RESUME-AT.")
        self.assertEqual(lines[at + 1], "GO TO CBLT-R-1.")
        self.assertNotIn("CBLT-R-2.", lines)

    def test_the_copy_tells_the_driver_when_it_has_finished(self):
        lines = self.generate(ABEND_PROGRAM, "RUN")
        self.assertTrue(self.writer.resumable)
        self.assertIn("PROCEDURE DIVISION USING CBLT-CTX CBLT-MORE.", lines)
        self.assertIn("01  CBLT-MORE                 PIC X.", lines)
        done = lines.index("CBLT-DONE.")
        self.assertEqual(lines[done + 1:done + 3], ['MOVE "N" TO CBLT-MORE', "EXIT PROGRAM."])

    def test_each_case_starts_with_no_run_in_progress(self):
        # a case that fell off the end inside a RUN never reached CBLT-R-n
        lines = self.generate(ABEND_PROGRAM, "RUN")
        self.assertIn("05  CBLT-RESUME           PIC 9(4) VALUE ZERO.", lines)
        reset = lines.index("CBLT-RESET.")
        self.assertIn("MOVE ZERO TO CBLT-RESUME", lines[reset:lines.index("CBLT-BEFORE.")])

    def test_a_stop_reached_with_a_perform_of_the_case_keeps_its_guard(self):
        # the statements after the PERFORM of 9999-ABEND are not guarded, in
        # 2000-RECORD or in MAIN-PARA: the documented limit, without RUN
        lines = self.generate(ABEND_PROGRAM, "PERFORM 2000-RECORD\nEXPECT WS-A TO BE NUMERIC 10")
        self.assertFalse(self.writer.resumable)
        text = "\n".join(lines)
        for word in ("CBLT-RESUME", "CBLT-MORE", "EXIT PROGRAM\n"):
            self.assertNotIn(word, text)
        self.assertIn("PROCEDURE DIVISION USING CBLT-CTX.", lines)
        self.assertEqual(lines.count("SET CBLT-STOPPED TO TRUE."), 2)

    def test_a_program_with_no_stop_is_not_called_again(self):
        lines = self.generate(NO_STOP_PROGRAM, "RUN\nEXPECT WS-A TO BE NUMERIC 1")
        self.assertFalse(self.writer.resumable)
        self.assertIn("PERFORM MAIN-PARA THRU CBLT-ORIGINAL-END", lines)
        self.assertNotIn("CBLT-RESUME", "\n".join(lines))

    def test_the_guards_of_the_paragraph_stay(self):
        # RUN and a PERFORM of the case can be in one suite: the guard after
        # a stop is what the second one relies on
        lines = self.generate(GUARDED_PROGRAM, "RUN", "PERFORM 9999-ABEND")
        stop = max(i for i, ln in enumerate(lines) if ln == "EXIT PROGRAM")
        self.assertEqual(lines[stop + 1:stop + 5], ["END-IF", "END-IF", "IF CBLT-NOT-STOPPED", "MOVE 16 TO WS-B"])

    def assert_nested(self, case, line_of_run):
        with self.assertRaises(inprog.DslError) as raised:
            self.generate(ABEND_PROGRAM, case)
        self.assertEqual(raised.exception.code, "E200")
        self.assertEqual(raised.exception.kw["line"], line_of_run)
        self.assertIn("RUN inside another statement of the test case", raised.exception.message)

    def test_a_run_inside_a_statement_of_the_case_is_an_error(self):
        # the case starts at line 4 of the suite, and its body at line 5
        for name, case, line in (
                ("IF with END-IF", "IF WS-A = 0\n    RUN\nEND-IF", 6),
                ("ELSE", "IF WS-A = 0\n    CONTINUE\nELSE\n    RUN\nEND-IF", 8),
                ("IF closed by the period", "IF WS-A = 0\n    RUN.", 6),
                ("an IF above with no END-IF", "IF WS-A = 0\n    MOVE 1 TO WS-B\nRUN", 7),
                ("inline PERFORM", "PERFORM 2 TIMES\n    RUN\nEND-PERFORM", 6),
                ("EVALUATE", "EVALUATE WS-A\n    WHEN 0\n        RUN\nEND-EVALUATE", 7),
                ("the second RUN", "RUN\nIF WS-A = 0\n    RUN\nEND-IF", 7)):
            with self.subTest(name):
                self.assert_nested(case, line)

    def test_a_run_at_the_top_level_of_the_case_is_not(self):
        for name, case in (
                ("after a closed IF", "IF WS-A = 0\n    MOVE 1 TO WS-B\nEND-IF\nRUN"),
                ("after a period", "IF WS-A = 0\n    MOVE 1 TO WS-B.\nRUN"),
                ("after a statement in two lines", "MOVE 1\n    TO WS-B\nRUN\nEXPECT WS-B TO BE NUMERIC 16"),
                ("after a MOCK and an EXPECT", "MOCK PARAGRAPH 2000-RECORD\n    CONTINUE\nEND-MOCK\n"
                                               "EXPECT WS-B TO BE NUMERIC 0\nRUN"),
                ("before an IF", "RUN\nIF WS-A = 0\n    MOVE 1 TO WS-B\nEND-IF")):
            with self.subTest(name):
                self.assertIn("CBLT-R-1.", self.generate(ABEND_PROGRAM, case))

    def test_a_run_inside_a_statement_is_fine_when_the_program_never_stops(self):
        lines = self.generate(NO_STOP_PROGRAM, "IF WS-A = 0\n    RUN\nEND-IF")
        self.assertIn("PERFORM MAIN-PARA THRU CBLT-ORIGINAL-END", lines)

    def test_nested_run_reads_a_case_of_a_free_format_program(self):
        stmts = parse_dsl(self.write("FREE.cblt", fixed(cases_text(
            "ABENDPRG", "IF WS-A = 0\n    RUN\nEND-IF\nRUN")))).cases[0].stmts
        self.assertEqual(inprog.nested_run(stmts, "free"), 6)
        self.assertIsNone(inprog.nested_run(stmts[3:], "free"))


# A made-up account step that calls a dispatcher. Activity 998 is the
# abend activity, from which the dispatcher does not return. The program
# has no stop of its own: only a mock can end it.
FEE_PROGRAM = program_text("""
    MAIN-PARA.
        PERFORM 1000-CHECK
        ADD 5 TO WS-FEE
        MOVE 202 TO WS-ACT
        CALL 'DSPTCH' USING WS-ACT.
    1000-CHECK.
        IF WS-TYPE NOT = 'SV'
            MOVE 998 TO WS-ACT
            CALL 'DSPTCH' USING WS-ACT
                NOT ON EXCEPTION
                    MOVE 'Y' TO WS-CALLED
            END-CALL
        END-IF
        MOVE 'Y' TO WS-CHECKED.
    9100-ABEND.
        MOVE 998 TO WS-ACT
        CALL 'DSPTCH' USING WS-ACT.
""", data="""
    01  WS-TYPE                   PIC XX.
    01  WS-FEE                    PIC 9(3).
    01  WS-ACT                    PIC 9(3).
    01  WS-CHECKED                PIC X VALUE 'N'.
    01  WS-CALLED                 PIC X VALUE 'N'.
""", program_id="FEEPROG")

ABEND_MOCK = "MOCK CALL 'DSPTCH'\n    IF WS-ACT = 998\n        STOP RUN\n    END-IF\nEND-MOCK"


ANY_LENGTH_PROGRAM = program_text("""
    MAIN-PARA.
        MOVE LENGTH OF LK-BUFFER TO LK-LEN
        GOBACK.
""", data="""
    01  WS-ANY                    PIC X(10).
    LINKAGE SECTION.
    01  LK-BUFFER                 PIC X ANY LENGTH.
    01  LK-LEN                    PIC 9(4).
""", program_id="ANYLEN", using="LK-BUFFER LK-LEN")


class AnyLengthTest(TempDirTestCase):
    """A LINKAGE item with ANY LENGTH or ANY NUMERIC takes its size from
    the argument of a CALL, which the in-program copy never gets."""

    def generate(self, program):
        prog_path, _ = self.write_cobol(program, "ANYLEN.cbl")
        suite_path = self.write("SUITE.cblt", fixed(cases_text("ANYLEN", "CONTINUE")))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return inprog.generate(parse_dsl(suite_path), prog_path, [])

    def test_any_length_in_linkage_is_error_e406(self):
        with self.assertRaises(InProgramError) as caught:
            self.generate(ANY_LENGTH_PROGRAM)
        self.assertEqual(caught.exception.code, "E406")
        self.assertIn("the LINKAGE item LK-BUFFER (ANYLEN.cbl:7) is ANY LENGTH", caught.exception.kw["detail"])
        self.assertIn("external suite", caught.exception.kw["detail"])

    def test_any_numeric_in_linkage_is_error_e406(self):
        program = ANY_LENGTH_PROGRAM.replace("PIC X ANY LENGTH", "PIC 9 ANY NUMERIC")
        with self.assertRaises(InProgramError) as caught:
            self.generate(program)
        self.assertIn("is ANY NUMERIC", caught.exception.kw["detail"])

    def test_the_words_outside_linkage_are_not_the_clause(self):
        program = (ANY_LENGTH_PROGRAM.replace("PIC X ANY LENGTH", "PIC X(8)")
                   .replace("MOVE LENGTH OF", "IF WS-ANY = SPACES OR ANY LENGTH OF LK-BUFFER > 0\n"
                            "        CONTINUE\n    END-IF\n    MOVE LENGTH OF"))
        writer, _ = self.generate(program)
        self.assertTrue(any("LK-BUFFER" in ln for ln in writer.lines))

    def test_the_coverage_copy_of_external_mode_keeps_the_item(self):
        prog_path, _ = self.write_cobol(ANY_LENGTH_PROGRAM, "ANYLEN.cbl")
        writer, _ = inprog.generate_coverage(prog_path, [])
        self.assertTrue(any("ANY LENGTH" in ln for ln in writer.lines))


FALL_PROGRAM = program_text("""
    INIT-PARA.
        MOVE 1 TO WS-STEP.
    WORK-PARA.
        MOVE 2 TO WS-STEP.
""", data="""
    01  WS-STEP                   PIC 9.
""", program_id="FALLPROG")


class RunToTheEndTest(TempDirTestCase):
    """RUN performs from the entry to the end of the program, as a CALL
    does: a flow that falls from one paragraph into the next goes on."""

    def generate(self, program, body="RUN"):
        prog_path, _ = self.write_cobol(program, "FALLPROG.cbl")
        suite_path = self.write("SUITE.cblt", fixed(cases_text("FALLPROG", body)))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            writer, _ = inprog.generate(parse_dsl(suite_path), prog_path, [])
        return [ln.strip() for ln in writer.lines]

    def test_run_goes_through_the_marker_after_the_last_statement(self):
        lines = self.generate(FALL_PROGRAM)
        self.assertIn("PERFORM INIT-PARA THRU CBLT-ORIGINAL-END", lines)
        at = lines.index("MOVE 2 TO WS-STEP.")
        self.assertEqual(lines[at + 1:at + 4], ["CBLT-ORIGINAL-END.", "EXIT.", "CBLT-FELL-OFF."])

    def test_with_sections_the_marker_is_a_section(self):
        program = FALL_PROGRAM.replace("INIT-PARA.", "INIT-PART SECTION.\n    INIT-PARA.")
        lines = self.generate(program)
        self.assertIn("PERFORM INIT-PART THRU CBLT-ORIGINAL-END", lines)
        at = lines.index("CBLT-ORIGINAL-END SECTION.")
        self.assertEqual(lines[at + 1:at + 5], ["CBLT-ORIGINAL-EXIT.", "EXIT.", "CBLT-END SECTION.", "CBLT-FELL-OFF."])

    def test_the_marker_is_there_without_a_run(self):
        self.assertIn("CBLT-ORIGINAL-END.", self.generate(FALL_PROGRAM, "PERFORM INIT-PARA"))


STATIC_PROGRAM = program_text("""
    MAIN-PARA.
        CALL STATIC "ROUND2" USING BY REFERENCE WS-FEE
        CALL STATIC "LOOK" & "UP" USING WS-FEE
        GOBACK.
""", data="""
    01  WS-FEE                    PIC 9(5).
""", program_id="STATPROG")


class CallStaticTest(TempDirTestCase):
    """CALL STATIC "NAME" (GnuCOBOL): the name is the literal after STATIC."""

    def generate(self, body, program=STATIC_PROGRAM):
        prog_path, _ = self.write_cobol(program, "STATPROG.cbl")
        suite_path = self.write("SUITE.cblt", fixed(cases_text("STATPROG", body)))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            writer, _ = inprog.generate(parse_dsl(suite_path), prog_path, [])
        return [ln.strip() for ln in writer.lines]

    def test_a_mock_call_replaces_the_call_static_to_that_name(self):
        program = STATIC_PROGRAM.replace('CALL STATIC "LOOK" & "UP" USING WS-FEE', "CONTINUE")
        lines = self.generate("MOCK CALL 'ROUND2'\n    MOVE 100 TO WS-FEE\nEND-MOCK\nRUN\n"
                              "VERIFY CALL 'ROUND2' HAPPENED ONCE", program)
        text = "\n".join(lines)
        self.assertIn("MOVE 100 TO WS-FEE", text)
        self.assertEqual(text.count("STATIC"), 1)   # the original CALL, where no mock is on

    def test_a_mock_of_a_name_the_program_does_not_call_is_e402(self):
        program = STATIC_PROGRAM.replace('CALL STATIC "LOOK" & "UP" USING WS-FEE', "CONTINUE")
        with self.assertRaises(InProgramError) as caught:
            self.generate("MOCK CALL 'STATIC'\n    CONTINUE\nEND-MOCK\nRUN", program)
        self.assertEqual(caught.exception.code, "E402")

    def test_a_name_joined_with_an_ampersand_after_static_is_e406(self):
        with self.assertRaises(InProgramError) as caught:
            self.generate("MOCK CALL 'ROUND2'\n    CONTINUE\nEND-MOCK\nRUN")
        self.assertEqual(caught.exception.code, "E406")


ENTRY_PROGRAM = program_text("""
    MAIN-PARA.
        ENTRY "ALTNAME1" USING LK-REPLY.
        PERFORM SET-REPLY.
        GOBACK.
    SET-REPLY.
        ENTRY "ALTNAME2"
            USING LK-REPLY
        MOVE 64 TO LK-REPLY.
""", data="""
    01  WS-CALLS                  PIC 9(3).
    LINKAGE SECTION.
    01  LK-REPLY                  PIC 99.
""", program_id="ENTPROG", using="LK-REPLY")


class EntryTest(TempDirTestCase):
    """An ENTRY of the program under test does nothing in the copy: its
    USING items are no longer in LINKAGE there, and the original program
    already defines that name."""

    def generate(self, body):
        prog_path, _ = self.write_cobol(ENTRY_PROGRAM, "ENTPROG.cbl")
        suite_path = self.write("SUITE.cblt", fixed(cases_text("ENTPROG", body)))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            writer, _ = inprog.generate(parse_dsl(suite_path), prog_path, [])
        return [ln.strip() for ln in writer.lines]

    def test_each_entry_becomes_continue(self):
        lines = self.generate("RUN USING LK-REPLY")
        self.assertEqual([ln for ln in lines if "ALTNAME" in ln or ln.startswith(("ENTRY", "USING"))], [])
        at = lines.index("PERFORM SET-REPLY.")
        self.assertEqual(lines[at - 1], "CONTINUE.")
        self.assertIn("MOVE 64 TO LK-REPLY.", lines)

    def test_entry_inside_a_mocked_paragraph(self):
        lines = self.generate("MOCK PARAGRAPH SET-REPLY\n    MOVE 1 TO LK-REPLY\nEND-MOCK\nRUN USING LK-REPLY")
        self.assertEqual([ln for ln in lines if "ALTNAME" in ln or ln.startswith("ENTRY")], [])
        self.assertIn("MOVE 64 TO LK-REPLY", lines)


class MockStopTest(TempDirTestCase):
    """A STOP RUN on a line of its own in a MOCK CALL or MOCK PARAGRAPH block
    is one more stop of the program: the routine the block stands for does
    not return (#81)."""

    def generate(self, *cases):
        prog_path, _ = self.write_cobol(FEE_PROGRAM, "FEEPROG.cbl")
        self.suite_path = self.write("SUITE.cblt", fixed(cases_text("FEEPROG", *cases)))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.writer, _ = inprog.generate(parse_dsl(self.suite_path), prog_path, [])
        self.output = out.getvalue()
        return [ln.strip() for ln in self.writer.lines]

    def stop_at(self, lines, i):
        """The lines of the stop that ends at SET CBLT-STOPPED, line i."""
        return [ln.rstrip(".") for ln in lines[i - 3:i + 4]]

    def test_the_stop_run_of_a_mock_call_becomes_a_stop_that_leaves_the_copy(self):
        lines = self.generate(ABEND_MOCK + "\nRUN\nVERIFY STOP HAPPENED ONCE")
        self.assertTrue(self.writer.resumable)
        self.assertNotIn("STOP RUN", "\n".join(lines))
        sets = [i for i, ln in enumerate(lines) if ln == "SET CBLT-STOPPED TO TRUE"]
        # one for each CALL 'DSPTCH' of the program: the block goes in each one
        self.assertEqual(len(sets), 3)
        for i in sets:
            self.assertEqual(self.stop_at(lines, i)[1:],
                             ["ON SIZE ERROR CONTINUE", "END-ADD", "SET CBLT-STOPPED TO TRUE",
                              "IF CBLT-RESUME NOT = ZERO", "EXIT PROGRAM", "END-IF"])
            self.assertRegex(lines[i - 3], r"^ADD 1 TO CBLT-HIT\(\d+\)$")
        # the stop counts where VERIFY STOP reads
        counter = re.match(r"ADD 1 TO (CBLT-HIT\(\d+\))", lines[sets[0] - 3]).group(1)
        self.assertIn(f"MOVE {counter} TO CBLT-ACT-NUM", lines)

    def test_a_program_with_no_stop_of_its_own_gets_no_warning(self):
        self.generate(ABEND_MOCK + "\nRUN\nVERIFY STOP HAPPENED ONCE")
        self.assertNotIn("W304", self.output)

    def test_the_statements_after_a_call_that_can_stop_are_guarded(self):
        # without RUN, the stop sets the flag and the CALL returns: what
        # follows it in its paragraph does not run, as after any stop
        lines = self.generate(ABEND_MOCK + "\nPERFORM 1000-CHECK")
        self.assertFalse(self.writer.resumable)
        self.assertNotIn("EXIT PROGRAM", lines)
        checked = lines.index("MOVE 'Y' TO WS-CHECKED")
        self.assertEqual(lines[checked - 1:checked + 2], ["IF CBLT-NOT-STOPPED", "MOVE 'Y' TO WS-CHECKED", "END-IF."])

    def test_not_on_exception_does_not_run_after_the_stop(self):
        lines = self.generate(ABEND_MOCK + "\nPERFORM 1000-CHECK")
        called = [i for i, ln in enumerate(lines) if ln == "MOVE 'Y' TO WS-CALLED"]
        # in the mock it is guarded; in the original CALL, under WHEN OTHER, it is not
        self.assertEqual(len(called), 2)
        self.assertEqual(lines[called[0] - 1:called[0] + 2],
                         ["IF CBLT-NOT-STOPPED", "MOVE 'Y' TO WS-CALLED", "END-IF"])
        self.assertEqual(lines[called[1] - 1], "NOT ON EXCEPTION")

    def test_a_mock_with_no_stop_run_changes_nothing(self):
        lines = self.generate("MOCK CALL 'DSPTCH'\n    MOVE 1 TO WS-FEE\nEND-MOCK\nRUN")
        self.assertFalse(self.writer.resumable)
        text = "\n".join(lines)
        for word in ("CBLT-STOPPED TO TRUE", "IF CBLT-NOT-STOPPED", "CBLT-RESUME"):
            self.assertNotIn(word, text)

    def test_the_stop_run_of_a_mock_paragraph_is_a_stop_too(self):
        lines = self.generate("MOCK PARAGRAPH 9100-ABEND\n    MOVE 16 TO WS-FEE\n    STOP RUN.\nEND-MOCK\nRUN")
        self.assertTrue(self.writer.resumable)
        abend = lines.index("9100-ABEND.")
        stop = lines.index("SET CBLT-STOPPED TO TRUE", abend)
        self.assertEqual(lines[abend + 4:abend + 7], ["EVALUATE CBLT-MODE(1)", "WHEN 1", "MOVE 16 TO WS-FEE"])
        self.assertEqual(lines[stop + 1:stop + 4], ["IF CBLT-RESUME NOT = ZERO", "EXIT PROGRAM", "END-IF"])
        self.assertEqual(lines[stop + 4], "WHEN OTHER")

    def test_the_return_code_the_block_sets_is_the_one_at_the_stop(self):
        lines = self.generate("MOCK CALL 'DSPTCH'\n    MOVE 16 TO RETURN-CODE\n    STOP RUN\nEND-MOCK\nRUN\n"
                              "EXPECT RETURN-CODE TO BE NUMERIC 16")
        stop = lines.index("SET CBLT-STOPPED TO TRUE")
        self.assertEqual(lines[stop - 3:stop],
                         ["IF CBLT-NOT-STOPPED", "MOVE RETURN-CODE TO CBLT-RC-STOP", "END-IF"])
        self.assertEqual(lines[stop - 7], "MOVE 16 TO RETURN-CODE")

    def test_a_stop_run_far_to_the_right_still_fits_in_72_columns(self):
        deep = "MOCK CALL 'DSPTCH'\n" + " " * 48 + "STOP RUN\nEND-MOCK\nRUN"
        self.generate(deep)
        self.assertEqual([ln for ln in self.writer.lines if width(ln) > 72], [])

    def test_a_run_inside_a_statement_is_an_error_when_a_mock_can_stop(self):
        with self.assertRaises(inprog.DslError) as raised:
            self.generate(ABEND_MOCK + "\nIF WS-FEE = 0\n    RUN\nEND-IF")
        self.assertIn("RUN inside another statement of the test case", raised.exception.message)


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


# An I/O error procedure that ends the step when the input does not exist
# (status 35) and goes on otherwise. The body has no stop of its own.
DECL_PROGRAM = """
    IDENTIFICATION DIVISION.
    PROGRAM-ID. DECLPROG.
    ENVIRONMENT DIVISION.
    INPUT-OUTPUT SECTION.
    FILE-CONTROL.
        SELECT IN-FILE ASSIGN TO "in.dat"
            FILE STATUS IS WS-FS.
        SELECT OUT-FILE ASSIGN TO "out.dat".
    DATA DIVISION.
    FILE SECTION.
    FD  IN-FILE.
    01  IN-REC                    PIC X(10).
    FD  OUT-FILE.
    01  OUT-REC                   PIC X(10).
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
            GOBACK
        END-IF
        MOVE 91 TO WS-STEP.
    END DECLARATIVES.
    MAIN SECTION.
    0000-MAIN.
        MOVE 1 TO WS-STEP
        OPEN INPUT IN-FILE
        MOVE 2 TO WS-STEP
        PERFORM 1000-WRITE
        CLOSE IN-FILE.
    1000-WRITE.
        OPEN OUTPUT OUT-FILE
        WRITE OUT-REC FROM IN-REC
        MOVE 3 TO WS-STEP.
"""


class DeclarativesStopTest(TempDirTestCase):
    """A stop in DECLARATIVES is a stop of the program, as any other: it
    is counted, ends the test case, and the statements after it and after
    the file statement whose error ran it do not run (#85)."""

    def generate(self, *cases, program=DECL_PROGRAM):
        prog_path, self.source = self.write_cobol(program, "DECLPROG.cbl")
        self.suite_path = self.write("SUITE.cblt", fixed(cases_text("DECLPROG", *cases)))
        self.writer, _ = inprog.generate(parse_dsl(self.suite_path), prog_path, [])
        return [ln.strip() for ln in self.writer.lines]

    def declaratives(self, lines):
        return lines[lines.index("DECLARATIVES."):lines.index("END DECLARATIVES.") + 1]

    def after(self, lines, statement, n):
        i = lines.index(statement)
        return lines[i + 1:i + 1 + n]

    def test_the_stop_is_rewritten_and_leaves_the_copy_from_run(self):
        lines = self.generate("RUN\nVERIFY STOP HAPPENED ONCE")
        self.assertTrue(self.writer.resumable)
        decl = self.declaratives(lines)
        self.assertNotIn("GOBACK", decl)
        hit = next(ln for ln in decl if ln.startswith("ADD 1 TO CBLT-HIT("))
        self.assertEqual(self.after(decl, hit, 6), ["ON SIZE ERROR CONTINUE", "END-ADD", "SET CBLT-STOPPED TO TRUE",
                                                    "IF CBLT-RESUME NOT = ZERO", "EXIT PROGRAM", "END-IF"])
        counter = re.match(r"ADD 1 TO (CBLT-HIT\(\d+\))", hit).group(1)
        self.assertIn(f"MOVE {counter} TO CBLT-ACT-NUM", lines)

    def test_each_kind_of_stop_in_the_declaratives_is_rewritten(self):
        for stop, status in (("STOP RUN", None), ("STOP RUN RETURNING 16", "MOVE 16 TO RETURN-CODE"),
                             ("EXIT PROGRAM", None)):
            with self.subTest(stop=stop):
                program = DECL_PROGRAM.replace("            GOBACK\n", f"            {stop}\n")
                decl = self.declaratives(self.generate("RUN\nEXPECT RETURN-CODE TO BE NUMERIC 16", program=program))
                self.assertFalse([ln for ln in decl if ln.startswith(("STOP RUN", "EXIT PROGRAM"))
                                  and ln != "EXIT PROGRAM"], decl)
                self.assertIn("SET CBLT-STOPPED TO TRUE", decl)
                self.assertIn("MOVE RETURN-CODE TO CBLT-RC-STOP", decl)
                if status:
                    self.assertIn(status, decl)
                # the only EXIT PROGRAM left is the one that leaves the copy from RUN
                self.assertEqual(decl.count("EXIT PROGRAM"), 1)

    def test_a_perform_of_the_body_from_the_declaratives_guards_the_file_statements(self):
        # a declarative that reaches a paragraph of the body, which stops:
        # the runtime goes back after the OPEN, which is guarded as a stop
        for verb in ("PERFORM", "GO TO"):
            with self.subTest(verb=verb):
                program = DECL_PROGRAM.replace("            GOBACK\n", f"            {verb} 9000-END\n") + (
                    "    9000-END.\n"
                    "        GOBACK.\n")
                lines = self.generate("PERFORM 0000-MAIN", program=program)
                self.assertEqual(self.after(lines, "OPEN INPUT IN-FILE", 2),
                                 ["IF CBLT-NOT-STOPPED", "MOVE 2 TO WS-STEP"])
        # with no stop in the program, a PERFORM of the body guards nothing
        program = DECL_PROGRAM.replace("            GOBACK\n", "            PERFORM 1000-WRITE\n")
        self.assertNotIn("IF CBLT-NOT-STOPPED", self.generate("PERFORM 0000-MAIN", program=program))

    def test_what_follows_the_stop_in_its_paragraph_is_guarded(self):
        decl = self.declaratives(self.generate("PERFORM 0000-MAIN"))
        self.assertEqual(decl[-5:], ["END-IF", "IF CBLT-NOT-STOPPED", "MOVE 91 TO WS-STEP", "END-IF.",
                                     "END DECLARATIVES."])

    def test_each_file_statement_of_the_body_is_guarded_as_a_stop(self):
        lines = self.generate("PERFORM 0000-MAIN")
        self.assertEqual(self.after(lines, "OPEN INPUT IN-FILE", 4),
                         ["IF CBLT-NOT-STOPPED", "MOVE 2 TO WS-STEP", "END-IF", "IF CBLT-NOT-STOPPED"])
        self.assertEqual(self.after(lines, "OPEN OUTPUT OUT-FILE", 7),
                         ["IF CBLT-NOT-STOPPED", "WRITE OUT-REC FROM IN-REC", "END-IF",
                          "IF CBLT-NOT-STOPPED", "MOVE 3 TO WS-STEP", "END-IF.", "CBLT-ORIGINAL-END SECTION."])

    def test_declaratives_with_no_stop_are_copied_as_written(self):
        program = DECL_PROGRAM.replace("            GOBACK\n", "            DISPLAY 'NO INPUT'\n")
        lines = self.generate("PERFORM 0000-MAIN", program=program)
        self.assertNotIn("IF CBLT-NOT-STOPPED", lines)
        self.assertFalse(self.writer.resumable)
        source = [ln.strip() for ln in self.source.splitlines()]
        self.assertEqual(self.declaratives(lines), self.declaratives(source))


# A dispatcher: one program name, and the control block says what to do.
# The other CALLs pass first arguments that a failure does not show.
DISP_PROGRAM = program_text("""
    MAIN-PARA.
        MOVE 0101 TO CTL-ACTIVITY
        CALL 'DSPTCH' USING CTL-BLOCK
        MOVE 0202 TO CTL-ACTIVITY
        CALL 'DSPTCH' USING BY CONTENT CTL-BLOCK
            NOT ON EXCEPTION
                MOVE 'Y' TO WS-DONE
        END-CALL
        CALL 'DSPNUM' USING WS-NUM
        CALL 'DSPBIN' USING BIN-BLOCK
        CALL 'DSPLIT' USING 'GU  '
        CALL 'DSPSUB' USING CTL-FUNC OF CTL-BLOCK
        STOP RUN.
""", data="""
    01  CTL-BLOCK.
        05  CTL-ACTIVITY          PIC 9(4).
        05  CTL-FUNC              PIC X(4).
    01  BIN-BLOCK.
        05  BIN-ACT               PIC S9(4) COMP.
        05  BIN-FUNC              PIC X(4).
    01  WS-NUM                    PIC 9(4).
    01  WS-DONE                   PIC X.
""", program_id="DISPPROG")


class MockWhenTest(TempDirTestCase):
    """MOCK CALL ... WHEN and VERIFY CALL ... WHEN: the variants of one
    target that a condition on the arguments chooses (#79)."""

    def generate(self, *cases):
        prog_path, _ = self.write_cobol(DISP_PROGRAM, "DISPPROG.cbl")
        self.suite_path = self.write("SUITE.cblt", fixed(cases_text("DISPPROG", *cases)))
        self.suite = parse_dsl(self.suite_path)
        self.writer, _ = inprog.generate(self.suite, prog_path, [])
        return [ln.strip() for ln in self.writer.lines]

    def site(self, lines, k=0):
        """The lines of the k-th EVALUATE TRUE of the copy, up to its END-EVALUATE."""
        starts = [i for i, ln in enumerate(lines) if ln == "EVALUATE TRUE"]
        i = starts[k]
        return lines[i:lines.index("END-EVALUATE", i) + 1]

    WHEN_CASE = ("MOCK CALL 'DSPTCH' WHEN CTL-ACTIVITY = 0101\n    MOVE 'A' TO WS-DONE\nEND-MOCK\n"
                 "MOCK CALL 'DSPTCH'\n    MOVE 'P' TO WS-DONE\nEND-MOCK\n"
                 "MOCK CALL 'DSPTCH' WHEN CTL-FUNC = 'GU  '\n    MOVE 'B' TO WS-DONE\nEND-MOCK\nRUN")

    def test_the_variants_with_when_go_first_in_their_order_then_the_one_without(self):
        site = self.site(self.generate(self.WHEN_CASE))
        whens = [ln for ln in site if ln.startswith("WHEN ")]
        self.assertRegex(whens[0], r"^WHEN CBLT-MODE\((\d+)\) = 1 AND \(CTL-ACTIVITY = 0101\)$")
        self.assertRegex(whens[1], r"^WHEN CBLT-MODE\((\d+)\) = 1 AND \(CTL-FUNC = 'GU  '\)$")
        self.assertRegex(whens[2], r"^WHEN CBLT-MODE\((\d+)\) = 1$")
        self.assertRegex(whens[3], r"^WHEN CBLT-MODE\((\d+)\) = 1$")
        self.assertEqual(whens[4], "WHEN OTHER")
        self.assertEqual(len(whens), 5)
        # each branch has its own block, and the last one before OTHER fails the case
        self.assertEqual([ln for ln in site if ln.startswith("MOVE '")],
                         ["MOVE 'A' TO WS-DONE", "MOVE 'B' TO WS-DONE", "MOVE 'P' TO WS-DONE"])
        branch = site[site.index(whens[3]):site.index("WHEN OTHER")]
        self.assertEqual(branch[-1], "GO TO CBLT-CALL-NO-MOCK")
        self.assertIn("CALL 'DSPTCH' USING CTL-BLOCK", site[site.index("WHEN OTHER"):])

    def test_a_case_turns_on_each_variant_and_the_check_for_a_call_with_no_match(self):
        lines = self.generate(self.WHEN_CASE)
        whens = [ln for ln in self.site(lines) if ln.startswith("WHEN CBLT-MODE")]
        slot_a, slot_b, plain, flag = (re.search(r"CBLT-MODE\((\d+)\)", ln).group(1) for ln in whens)
        case = lines[lines.index("PERFORM CBLT-BEFORE"):lines.index("MOVE 1 TO CBLT-RESUME")]
        self.assertEqual(case[1:], [f"MOVE 1 TO CBLT-MODE({slot_a})", f"MOVE 1 TO CBLT-MODE({flag})",
                                    f"MOVE 1 TO CBLT-MODE({plain})",
                                    f"MOVE 1 TO CBLT-MODE({slot_b})", f"MOVE 1 TO CBLT-MODE({flag})"])
        self.assertEqual(len({slot_a, slot_b, plain, flag}), 4)

    def test_each_variant_counts_its_own_calls_and_the_target_counts_them_all(self):
        site = self.site(self.generate(self.WHEN_CASE))
        adds = [ln for ln in site if ln.startswith("ADD 1 TO CBLT-HIT(")]
        moves = [ln for ln in site if ln.endswith("TO CBLT-CALL-COUNT")]
        self.assertEqual(len(adds), 2)
        self.assertEqual([m.split()[1] for m in moves[:2]], [a.split()[3] for a in adds])
        self.assertNotIn(moves[2].split()[1], [a.split()[3] for a in adds])

    def test_a_call_with_no_match_fails_with_the_first_60_bytes_of_its_argument(self):
        lines = self.generate(self.WHEN_CASE)
        site = self.site(lines)
        self.assertIn("MOVE CTL-BLOCK TO CBLT-ACT(1:60)", site)
        self.assertIn('MOVE "CALL with no matching WHEN at " TO CBLT-MSG(1:30)', site)
        self.assertIn('MOVE "DISPPROG.cbl:', " ".join(site))
        # BY CONTENT does not hide the argument
        self.assertIn("MOVE CTL-BLOCK TO CBLT-ACT(1:60)", self.site(lines, 1))
        paragraph = lines[lines.index("CBLT-CALL-NO-MOCK."):]
        self.assertEqual([ln for ln in paragraph[:6] if not ln.startswith("*>")],
                         ["CBLT-CALL-NO-MOCK.", 'CALL "CBLTEQ" USING CBLT-CTX', "ADD 1 TO CBLT-CASE-NR",
                          "GO TO CBLT-DISPATCH."])

    def test_an_argument_that_a_move_does_not_show_gives_the_call(self):
        for target in ("DSPNUM", "DSPBIN", "DSPLIT", "DSPSUB"):
            with self.subTest(target):
                site = self.site(self.generate(f"MOCK CALL '{target}' WHEN WS-NUM = 1\nEND-MOCK\nRUN"))
                self.assertFalse([ln for ln in site if "CBLT-ACT(1:60)" in ln])
                self.assertIn(f"MOVE \"CALL '{target}'\" TO CBLT-ACT(1:{len(target) + 7})", site)

    def test_a_verify_with_when_counts_before_any_mock_with_or_without_one(self):
        lines = self.generate("MOCK CALL 'DSPTCH' WHEN CTL-ACTIVITY = 0101\nEND-MOCK\nRUN\n"
                              "VERIFY CALL 'DSPTCH' WHEN CTL-ACTIVITY = 0202 HAPPENED ONCE\n"
                              "VERIFY CALL 'DSPNUM' WHEN WS-NUM = 0 NEVER HAPPENED")
        for cond, call in (("CTL-ACTIVITY = 0202", "EVALUATE TRUE"), ("WS-NUM = 0", "CALL 'DSPNUM' USING WS-NUM")):
            with self.subTest(cond):
                at = lines.index(f"IF ({cond})")
                counter = re.match(r"ADD 1 TO (CBLT-HIT\(\d+\))$", lines[at + 1]).group(1)
                self.assertEqual(lines[at + 2:at + 5], ["ON SIZE ERROR CONTINUE", "END-ADD", "END-IF"])
                self.assertEqual(lines[at + 5], call)
                self.assertIn(f"MOVE {counter} TO CBLT-ACT-NUM", lines)

    def test_a_variant_that_does_not_return_skips_the_not_on_exception(self):
        site = self.site(self.generate("MOCK CALL 'DSPTCH' WHEN CTL-ACTIVITY = 0202\n    STOP RUN\nEND-MOCK\nRUN"), 1)
        stop = site.index("SET CBLT-STOPPED TO TRUE")
        self.assertEqual(site[stop + 4:stop + 7], ["IF CBLT-NOT-STOPPED", "MOVE 'Y' TO WS-DONE", "END-IF"])

    def test_a_long_condition_is_split_within_72_columns(self):
        self.generate("MOCK CALL 'DSPTCH' WHEN CTL-ACTIVITY > 0 AND CTL-FUNC = 'GU'\nEND-MOCK\nRUN")
        self.assertTrue(all(width(ln) <= 72 for ln in self.writer.lines))
        text = "\n".join(self.writer.lines)
        self.assertIn("AND (CTL-ACTIVITY > 0 AND CTL-FUNC =\n", text)
        self.assertRegex(text, r"\n {15}'GU'\)\n")

    def test_a_mock_with_no_when_in_before_each_answers_what_the_case_does_not(self):
        prog_path, _ = self.write_cobol(DISP_PROGRAM, "DISPPROG.cbl")
        suite = parse_dsl(self.write("SUITE.cblt", fixed("""
            TESTSUITE TSTDISP 'dispatcher'
            PROGRAM DISPPROG
            BEFORE-EACH
                MOCK CALL 'DSPTCH'
                    MOVE 'P' TO WS-DONE
                END-MOCK
            END-BEFORE
            TESTCASE 'one activity'
                MOCK CALL 'DSPTCH' WHEN CTL-ACTIVITY = 0101
                    MOVE 'A' TO WS-DONE
                END-MOCK
                RUN
        """)))
        writer, _ = inprog.generate(suite, prog_path, [])
        lines = [ln.strip() for ln in writer.lines]
        whens = [ln for ln in self.site(lines) if ln.startswith("WHEN ")]
        self.assertRegex(whens[0], r"AND \(CTL-ACTIVITY = 0101\)$")
        plain = re.match(r"WHEN (CBLT-MODE\(\d+\)) = 1$", whens[1]).group(1)
        before = lines[lines.index("CBLT-BEFORE."):lines.index("CBLT-AFTER.")]
        self.assertIn(f"MOVE 1 TO {plain}", before)

    def test_a_suite_with_no_when_has_no_evaluate_true(self):
        lines = self.generate("MOCK CALL 'DSPTCH'\nEND-MOCK\nRUN\nVERIFY CALL 'DSPTCH' HAPPENED 2 TIMES")
        self.assertNotIn("EVALUATE TRUE", lines)
        self.assertFalse([ln for ln in lines if "CBLT-CALL-NO-MOCK" in ln])

    def test_a_condition_on_the_arguments_keeps_the_case_an_interface_case(self):
        self.generate("MOCK CALL 'DSPTCH' WHEN CTL-ACTIVITY = 0101\nEND-MOCK\nRUN\n"
                      "VERIFY CALL 'DSPTCH' WHEN CTL-FUNC = 'GU  ' NEVER HAPPENED")
        self.assertEqual(self.suite.cases[0].kind, "interface")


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


DATA = """
        EXEC SQL INCLUDE SQLCA END-EXEC.
    01  WS-ID                     PIC X(10).
    01  WS-RC                     PIC 9(2).
"""

ACCOUNT = """
    0000-MAIN.
        EXEC SQL UPDATE ACCOUNT SET ACC_BAL = 0
                 WHERE ACC_ID = :WS-ID END-EXEC
        IF SQLCODE = 0
            EXEC SQL COMMIT END-EXEC
        ELSE
            EXEC SQL ROLLBACK END-EXEC
            MOVE 12 TO WS-RC
        END-IF
        GOBACK.
"""


class SqlCopyTestCase(TempDirTestCase):
    def copy(self, cases, procedure=ACCOUNT, data=DATA, exec_sql="mock"):
        """The generated copy of a program with embedded SQL and a suite
        with those test cases, as a list of its lines."""
        prog = self.write("src/ACCT.cbl", fixed(support.program_text(procedure, data=data, program_id="ACCT")))
        suite = self.write("tests/ACCT.cblt", "       TESTSUITE TSTACCT 'x'\n       PROGRAM ACCT\n\n" + cases)
        w, _ = inprog.generate(parse_dsl(suite), prog, [], exec_sql=exec_sql)
        return w.lines

    @staticmethod
    def code(lines):
        """The lines that are not comments."""
        return [ln for ln in lines if len(ln) < 7 or ln[6] != "*"]

    @staticmethod
    def find(lines, text):
        found = [i for i, ln in enumerate(lines) if text in ln]
        if not found:
            raise AssertionError(f"{text!r} is not in the copy")
        return found[0]


class WithoutPrecompilerTest(SqlCopyTestCase):
    CASE = """\
       TESTCASE 'deadlock'
           MOCK SQL 'UPDATE ACCOUNT'
               MOVE -911 TO SQLCODE
           END-MOCK
           PERFORM 0000-MAIN
"""

    def test_no_exec_sql_is_left_in_the_copy(self):
        lines = self.copy(self.CASE)
        self.assertFalse([ln for ln in self.code(lines) if re.search(r"EXEC\s+SQL", ln)])

    def test_sqlca_is_supplied_by_cobalto(self):
        lines = self.copy(self.CASE)
        self.assertTrue(any(re.match(r"^\s+05\s+SQLCODE\s+PIC S9\(9\) COMP", ln) for ln in lines))

    def test_statement_without_any_mock_fails_the_case_and_ends_it(self):
        lines = self.copy(self.CASE)
        commit = self.find(lines, '"COMMIT" TO CBLT-ACT')
        self.assertIn("GO TO CBLT-SQL-NO-MOCK", lines[commit + 1])
        self.assertIn('"a MOCK SQL for this statement" TO CBLT-EXP', "\n".join(lines[commit - 6:commit]))
        para = self.find(lines, "       CBLT-SQL-NO-MOCK.")
        self.assertEqual([ln.strip() for ln in self.code(lines[para + 1:])][:3],
                         ['CALL "CBLTEQ" USING CBLT-CTX', "ADD 1 TO CBLT-CASE-NR", "GO TO CBLT-DISPATCH."])

    def test_failure_says_where_the_statement_is(self):
        lines = self.copy(self.CASE)
        msg = "".join(re.findall(r'MOVE "([^"]*)" TO CBLT-MSG\(', "\n".join(lines[self.find(lines, "WHEN OTHER"):])))
        self.assertTrue(msg.startswith("SQL without a MOCK at ACCT.cbl:"), msg)

    def test_mocked_statement_starts_from_a_successful_sqlca(self):
        lines = self.copy(self.CASE)
        when = self.find(lines, "WHEN 1")
        self.assertEqual([ln.strip() for ln in lines[when + 1:when + 5]],
                         ["MOVE ZERO TO SQLCODE", 'MOVE "00000" TO SQLSTATE', "MOVE SPACES TO SQLWARN",
                          "MOVE -911 TO SQLCODE"])

    def test_unmocked_branch_of_a_mocked_statement_fails_too(self):
        lines = self.copy(self.CASE)
        other = self.find(lines, "WHEN OTHER")
        end = self.find(lines[other:], "END-EVALUATE") + other
        self.assertIn("GO TO CBLT-SQL-NO-MOCK", "\n".join(lines[other:end]))

    def test_verify_alone_counts_and_still_fails_without_a_mock(self):
        lines = self.copy("""\
       TESTCASE 'counts'
           PERFORM 0000-MAIN
           VERIFY SQL 'COMMIT' NEVER HAPPENED
""")
        commit = self.find(lines, '"COMMIT" TO CBLT-ACT')
        before = "\n".join(lines[commit - 10:commit])
        self.assertIn("ADD 1 TO CBLT-HIT(", before)
        self.assertIn("ON SIZE ERROR CONTINUE", before)
        self.assertIn("GO TO CBLT-SQL-NO-MOCK", lines[commit + 1])

    def test_declarations_of_the_procedure_division_become_continue(self):
        lines = self.copy(self.CASE, procedure="""
            0000-MAIN.
                EXEC SQL DECLARE C1 CURSOR FOR SELECT X FROM T END-EXEC.
                EXEC SQL WHENEVER NOT FOUND CONTINUE END-EXEC.
                GOBACK.
        """)
        main = self.find(lines, "       0000-MAIN.")
        self.assertEqual([ln.strip() for ln in lines[main + 1:main + 3]], ["CONTINUE.", "CONTINUE."])

    def test_a_mock_of_any_text_does_not_match_a_declaration(self):
        lines = self.copy("""\
       TESTCASE 'all'
           MOCK SQL
           END-MOCK
           PERFORM 0000-MAIN
""", procedure="""
            0000-MAIN.
                EXEC SQL DECLARE C1 CURSOR FOR SELECT X FROM T END-EXEC
                EXEC SQL OPEN C1 END-EXEC
                GOBACK.
        """)
        self.assertEqual(sum(1 for ln in lines if "EVALUATE CBLT-MODE(1)" in ln), 1)

    def test_no_failure_paragraph_when_every_statement_is_a_declaration(self):
        lines = self.copy(self.CASE.replace("'UPDATE ACCOUNT'", "'NOTHING'"), procedure="""
            0000-MAIN.
                EXEC SQL WHENEVER SQLERROR CONTINUE END-EXEC
                GOBACK.
        """)
        self.assertFalse(any("CBLT-SQL-NO-MOCK" in ln for ln in lines))

    def test_statement_in_declaratives_is_error_e406(self):
        data = DATA
        procedure = """
            DECLARATIVES.
            ERR-SECTION SECTION.
                USE AFTER STANDARD ERROR PROCEDURE ON INPUT.
            ERR-PARA.
                EXEC SQL ROLLBACK END-EXEC.
            END DECLARATIVES.
            MAIN-SECTION SECTION.
            0000-MAIN.
                GOBACK.
        """
        with self.assertRaises(InProgramError) as caught:
            self.copy(self.CASE, procedure=procedure, data=data)
        self.assertEqual(caught.exception.code, "E406")
        self.assertIn("DECLARATIVES (ACCT.cbl:", caught.exception.kw["detail"])
        self.copy(self.CASE, procedure=procedure, data=data, exec_sql="precompiler")


class OverlappingTargetsTest(SqlCopyTestCase):
    """A statement whose text matches several MOCK SQL / VERIFY SQL."""

    CASES = """\
       TESTCASE 'all statements answered, commit counted'
           MOCK SQL
           END-MOCK
           MOCK SQL 'UPDATE ACCOUNT'
               MOVE -911 TO SQLCODE
           END-MOCK
           PERFORM 0000-MAIN
           VERIFY SQL 'COMMIT' NEVER HAPPENED
"""

    def test_every_matching_target_counts_the_statement(self):
        # targets in order: the catch-all MOCK SQL (counter 1), the UPDATE
        # mock (2) and the COMMIT of the VERIFY (3); the COMMIT counts for 1 and 3
        for exec_sql in ("mock", "precompiler"):
            with self.subTest(exec_sql=exec_sql):
                lines = self.copy(self.CASES, exec_sql=exec_sql)
                commit = self.find(lines, "EXEC SQL COMMIT" if exec_sql == "precompiler" else '"COMMIT" TO CBLT-ACT')
                evaluate = max(i for i in range(commit) if "EVALUATE CBLT-MODE(1)" in lines[i])
                self.assertEqual([ln.strip() for ln in lines[evaluate - 6:evaluate]],
                                 ["ADD 1 TO CBLT-HIT(1)", "ON SIZE ERROR CONTINUE", "END-ADD",
                                  "ADD 1 TO CBLT-HIT(3)", "ON SIZE ERROR CONTINUE", "END-ADD"])

    def test_most_specific_mock_is_tried_first(self):
        lines = self.copy(self.CASES)
        update = self.find(lines, "MOVE -911 TO SQLCODE")
        evaluate = max(i for i in range(update) if "EVALUATE TRUE" in lines[i])
        whens = [ln.strip() for ln in lines[evaluate:update] if ln.strip().startswith("WHEN")]
        self.assertEqual(whens, ["WHEN CBLT-MODE(2) = 1"])
        rest = [ln.strip() for ln in lines[update:] if ln.strip().startswith("WHEN")]
        self.assertEqual(rest[:2], ["WHEN CBLT-MODE(1) = 1", "WHEN OTHER"])

    def test_single_target_keeps_the_plain_evaluate(self):
        lines = self.copy(WithoutPrecompilerTest.CASE)
        self.assertTrue(any(ln.strip() == "EVALUATE CBLT-MODE(1)" for ln in lines))
        self.assertFalse(any("EVALUATE TRUE" in ln for ln in lines))


class WheneverTest(SqlCopyTestCase):
    PROCEDURE = """
        0000-MAIN.
            EXEC SQL OPEN C1 END-EXEC
            EXEC SQL WHENEVER SQLERROR GO TO 9000-ERR END-EXEC
            EXEC SQL WHENEVER NOT FOUND GOTO :8000-END END-EXEC
            EXEC SQL FETCH C1 INTO :WS-ID END-EXEC
            EXEC SQL WHENEVER SQLERROR CONTINUE END-EXEC
            EXEC SQL CLOSE C1 END-EXEC
            GOBACK.
        8000-END.
            GOBACK.
        9000-ERR.
            GOBACK.
    """
    CASE = """\
       TESTCASE 'all'
           MOCK SQL
           END-MOCK
           PERFORM 0000-MAIN
"""

    def checks_after(self, lines, statement):
        """The IF ... GO TO lines between the END-EVALUATE of a statement and
        the next statement."""
        i = self.find(lines, f'"{statement}')
        end = i + self.find(lines[i:], "END-EVALUATE")
        out = []
        k = end + 1
        while lines[k].strip().startswith(("IF SQL", "GO TO", "END-IF")):
            out.append(lines[k].strip())
            k += 1
        return out

    def test_checks_follow_the_whenever_above_each_statement(self):
        lines = self.copy(self.CASE, procedure=self.PROCEDURE)
        self.assertEqual(self.checks_after(lines, "OPEN C1"), [])
        self.assertEqual(self.checks_after(lines, "FETCH C1"),
                         ["IF SQLCODE < 0", "GO TO 9000-ERR", "END-IF",
                          "IF SQLCODE = 100", "GO TO 8000-END", "END-IF"])
        self.assertEqual(self.checks_after(lines, "CLOSE C1"), ["IF SQLCODE = 100", "GO TO 8000-END", "END-IF"])

    def test_sqlwarning_checks_the_warning_flag_and_positive_codes(self):
        lines = self.copy(self.CASE, procedure="""
            0000-MAIN.
                EXEC SQL WHENEVER SQLWARNING GO TO 9000-ERR END-EXEC
                EXEC SQL COMMIT END-EXEC
                GOBACK.
            9000-ERR.
                GOBACK.
        """)
        self.assertEqual(self.checks_after(lines, "COMMIT")[0],
                         'IF SQLWARN0 = "W" OR (SQLCODE > 0 AND SQLCODE NOT = 100)')

    def test_whenever_is_not_emulated_with_a_precompiler(self):
        lines = self.copy(self.CASE, procedure=self.PROCEDURE, exec_sql="precompiler")
        self.assertFalse(any(ln.strip() == "GO TO 9000-ERR" for ln in lines))
        self.assertTrue(any("EXEC SQL WHENEVER SQLERROR GO TO 9000-ERR END-EXEC" in ln for ln in lines))

    def test_unsupported_action_is_error_e406(self):
        with self.assertRaises(InProgramError) as caught:
            self.copy(self.CASE, procedure="""
                0000-MAIN.
                    EXEC SQL WHENEVER SQLERROR DO CALL ERRPROC END-EXEC
                    GOBACK.
            """)
        err = caught.exception
        self.assertEqual(err.code, "E406")
        self.assertIn("WHENEVER SQLERROR DO CALL ERRPROC", err.kw["detail"])


class WithPrecompilerTest(SqlCopyTestCase):
    def test_original_statement_stays_in_the_unmocked_branch(self):
        lines = self.copy(WithoutPrecompilerTest.CASE, exec_sql="precompiler")
        other = self.find(lines, "WHEN OTHER")
        self.assertIn("EXEC SQL UPDATE ACCOUNT", lines[other + 1])
        self.assertTrue(any("EXEC SQL COMMIT END-EXEC" in ln for ln in lines))
        self.assertTrue(any("EXEC SQL INCLUDE SQLCA END-EXEC" in ln for ln in lines))

    def test_sqlca_is_not_touched_before_a_mock(self):
        lines = self.copy(WithoutPrecompilerTest.CASE, exec_sql="precompiler")
        when = self.find(lines, "WHEN 1")
        self.assertEqual(lines[when + 1].strip(), "MOVE -911 TO SQLCODE")
        self.assertFalse(any("CBLT-SQL-NO-MOCK" in ln for ln in lines))


class SortFilesTest(TempDirTestCase):
    """A SORT or MERGE with USING or GIVING opens its files itself, so a
    MOCK FILE or a VERIFY on one of them does not reach those reads and
    writes (CBLT-W312), and a MOCK FILE on a file with no statement to
    replace has no effect at all (CBLT-W304)."""

    def warnings(self, block, program=SORTING):
        prog_path, source = self.write_cobol(program, "PROG.cbl")
        self.sort_line = next((n for n, ln in enumerate(source.splitlines(), 1) if "SORT WORK-FILE" in ln), None)
        suite = parse_dsl(self.write("SUITE.cblt", fixed(f"""
            TESTSUITE TSTSORT 'Sort files'
            PROGRAM PROG

            TESTCASE 'one case'
            {block}
                RUN
        """)))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            inprog.generate(suite, prog_path, [], with_coverage=False)
        return [ln for ln in err.getvalue().splitlines() if ln.startswith("CBLT-W")]

    def test_a_mocked_using_file_warns_even_with_reads_of_its_own(self):
        out = self.warnings("    MOCK FILE IN-A\n    END-MOCK")
        self.assertEqual(len(out), 1, out)
        self.assertTrue(out[0].startswith("CBLT-W312: TSTSORT: IN-A is in the USING phrase of the SORT at "), out)
        self.assertIn(f"PROG.cbl:{self.sort_line}: the SORT opens the real file itself", out[0])

    def test_a_mocked_giving_file(self):
        out = self.warnings("    MOCK FILE OUT-FILE\n    END-MOCK")
        self.assertEqual(len(out), 1, out)
        self.assertIn("OUT-FILE is in the GIVING phrase of the SORT", out[0])

    def test_a_verify_on_a_using_file_warns_too(self):
        out = self.warnings("    VERIFY READ IN-A HAPPENED ONCE")
        self.assertEqual(len(out), 1, out)
        self.assertIn("IN-A is in the USING phrase of the SORT", out[0])

    def test_a_mocked_file_that_only_a_sort_opens_warns_with_w312_not_w304(self):
        out = self.warnings("    MOCK FILE IN-B\n    END-MOCK")
        self.assertEqual(len(out), 1, out)
        self.assertIn("CBLT-W312: TSTSORT: IN-B is in the USING phrase of the SORT", out[0])

    def test_a_verify_of_an_operation_only_a_sort_does_is_still_an_error(self):
        with self.assertRaises(InProgramError) as cm:
            self.warnings("    VERIFY OPEN IN-B NEVER HAPPENED")
        self.assertEqual(cm.exception.code, "E403")

    def test_the_file_of_an_input_procedure_does_not_warn(self):
        self.assertEqual(self.warnings("    MOCK FILE IN-C\n    END-MOCK"), [])

    def test_a_mocked_file_with_nothing_to_replace_has_no_effect(self):
        out = self.warnings("    MOCK FILE WORK-FILE\n    END-MOCK")
        self.assertEqual(out, ["CBLT-W304: there are no input-output (WORK-FILE) statements in SORTING; "
                               "the MOCK has no effect"])

    def test_a_sort_of_a_table_does_not_warn(self):
        self.assertEqual(self.warnings("    MOCK FILE TAB-FILE\n    END-MOCK", SORT_TABLE), [])


class LiteralPieceTest(unittest.TestCase):
    """literal_piece(): the start of a literal that a line continues on the
    next one. It has to reach the end of the room exactly: the compiler
    takes the line up to column 72 as part of the literal."""

    def test_an_ascii_piece_fills_the_room(self):
        self.assertEqual(inprog.literal_piece('"ABCDEFGH"', 5, '"'), ("", '"ABCD'))

    def test_a_character_that_does_not_fit_moves_the_piece_to_the_right(self):
        # the room ends inside "Ñ" (bytes 3 and 4): one space before the piece
        self.assertEqual(inprog.literal_piece('"AÑB"', 3, '"'), (" ", '"A'))

    def test_a_character_of_four_bytes_moves_it_up_to_three_columns(self):
        self.assertEqual(inprog.literal_piece('"😀😀"', 4, '"'), ("   ", '"'))

    def test_the_piece_never_ends_on_the_first_quote_of_a_doubled_quote(self):
        self.assertEqual(inprog.literal_piece('"AB""C"', 4, '"'), (" ", '"AB'))


class LiteralSplitTest(TempDirTestCase):
    """A literal too long for its line, split across continuation lines."""

    def split(self, literal):
        path, _ = self.write_cobol(program_text("""
            MAIN-PARA.
                GOBACK.
        """))
        gen = inprog.Generator(None, Program(path, []))
        gen.emit_pieces(" " * 11, ["DISPLAY", literal], None)
        return gen.w.lines[1:]

    def test_every_line_that_continues_the_literal_reaches_column_72_in_bytes(self):
        for literal in ('"' + "ÑA" * 30 + '"', '"' + "€x" * 25 + '"', '"' + "😀" * 20 + '"'):
            with self.subTest(literal=literal):
                lines = self.split(literal)
                self.assertGreater(len(lines), 1)
                self.assertEqual([width(line) for line in lines[:-1]], [72] * (len(lines) - 1))
                self.assertLessEqual(width(lines[-1]), 72)

    def test_a_doubled_quote_at_column_72_moves_the_literal_instead_of_ending_the_line_short(self):
        # the first line has 57 columns for the literal, and the 57th is the
        # first quote of "": ending the line at column 71 instead would make
        # the compiler pad it with a space, which the literal would gain
        literal = '"' + "A" * 55 + '""' + "B" * 5 + '"'
        lines = self.split(literal)
        self.assertEqual(lines, [" " * 16 + '"' + "A" * 55, '      -    """BBBBB"'])

    def test_the_pieces_add_up_to_the_literal(self):
        literal = '"' + "ÑA" * 30 + '"'
        lines = self.split(literal)
        rebuilt = lines[0].lstrip() + "".join(line[len("      -    "):].lstrip()[1:] for line in lines[1:])
        self.assertEqual(rebuilt, literal)

    def test_a_fixed_format_copy_never_gets_an_ampersand(self):
        # & is COBOL 2002: a fixed-format copy continues a literal in column 7
        lines = self.split('"' + "A" * 150 + '"')
        self.assertGreater(len(lines), 2)
        self.assertNotIn("&", "".join(lines))


def joined_value(lines):
    """The value of a literal split by joined_literal: the text between the
    quotes of each piece, put together."""
    value = ""
    for line in lines:
        piece = line.strip()
        if piece.endswith(" &"):
            piece = piece[:-2]
        value += piece[piece.index('"') + 1:piece.rindex('"')]
    return value


class JoinedLiteralTest(unittest.TestCase):
    """joined_literal(): a literal too long for a line of a free-format
    copy, split into literals joined with &. The pieces put together are
    the literal, byte for byte."""

    def test_a_literal_that_fits_stays_on_one_line(self):
        self.assertEqual(inprog.joined_literal('"ABC"', "    ", "        ", 20), ['    "ABC"'])

    def test_every_line_but_the_last_ends_with_an_ampersand(self):
        literal = '"' + "ABCDEFGHIJ" * 60 + '"'
        lines = inprog.joined_literal(literal, " " * 8, " " * 12, 250)
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(line.endswith('" &') for line in lines[:-1]))
        self.assertEqual(lines[-1][-1], '"')
        self.assertEqual([width(line) <= 250 for line in lines], [True] * 3)
        self.assertEqual(joined_value(lines), literal[1:-1])

    def test_a_doubled_quote_is_never_split(self):
        # 8 columns of room in the first piece: the 8th would be the first
        # quote of the doubled one, which goes whole to the next piece
        literal = '"' + "A" * 7 + '""' + "B" * 20 + '"'
        lines = inprog.joined_literal(literal, "", "", 12)
        self.assertEqual(lines[0], '"AAAAAAA" &')
        self.assertTrue(lines[1].startswith('"""B'))
        self.assertEqual(joined_value(lines), literal[1:-1])

    def test_a_character_outside_ascii_is_never_split(self):
        # the room of 8 bytes ends inside the second "Ñ" (bytes 8 and 9)
        literal = '"' + "AAAAAÑÑ" * 10 + '"'
        lines = inprog.joined_literal(literal, "", "", 12)
        self.assertEqual(lines[0], '"AAAAAÑ" &')
        self.assertEqual([width(line) <= 12 for line in lines], [True] * len(lines))
        self.assertEqual(joined_value(lines), literal[1:-1])

    def test_no_piece_is_empty(self):
        # everything but the parentheses after it fits in the first line
        lines = inprog.joined_literal('"' + "A" * 9 + '")))', "", "", 12)
        self.assertEqual(lines, ['"AAAAAAAA" &', '"A")))'])

    def test_the_parentheses_around_it_stay_outside_the_pieces(self):
        lines = inprog.joined_literal('("' + "A" * 30 + '")', "    ", "    ", 20)
        self.assertTrue(lines[0].startswith('    ("'))
        self.assertTrue(lines[-1].endswith('")'))
        self.assertEqual(joined_value(lines), "A" * 30)

    def test_a_literal_with_a_prefix_is_not_split(self):
        for literal in ('X"' + "41" * 20 + '"', 'Z"' + "A" * 40 + '"', 'N"' + "A" * 40 + '"'):
            with self.subTest(literal=literal):
                self.assertIsNone(inprog.joined_literal(literal, "", "", 20))


FREE_LONG = "\n".join([
    "       >>SOURCE FORMAT IS FREE",
    "*> Synthetic program in free format: literals in a mocked CALL.",
    "IDENTIFICATION DIVISION.",
    "PROGRAM-ID. AMPLONG.",
    "DATA DIVISION.",
    "WORKING-STORAGE SECTION.",
    "01  WS-RESULT                 PIC X(20).",
    "01  WS-NOTE                   PIC X(300).",
    "PROCEDURE DIVISION.",
    "MAIN-PARA.",
    '    CALL "LOOKUP" USING BY CONTENT "ALPHA" &',
    '                                   "BETA"',
    "                        BY REFERENCE WS-RESULT",
    '        NOT ON EXCEPTION MOVE {literal} TO WS-NOTE',
    "    END-CALL",
    "    GOBACK."]) + "\n"


class FreeFormatAmpersandTest(TempDirTestCase):
    """The in-program copy of a free-format program keeps the & of the
    program, and joins with & a literal it has to split."""

    MOCK_CALL = fixed("""
        TESTSUITE TSTAMP 'Literals joined with &'
        PROGRAM {program}

        TESTCASE 'the call is mocked'
            MOCK CALL 'LOOKUP'
                MOVE "MOCKED" TO WS-RESULT
            END-MOCK
            RUN
    """)

    def copy(self, program, name):
        prog = self.write(f"src/{name}.cbl", program)
        suite = parse_dsl(self.write("tests/AMP.cblt", self.MOCK_CALL.format(program=name)))
        w, _ = inprog.generate(suite, prog, [], with_coverage=True)
        return w.lines

    def test_a_long_literal_is_joined_with_ampersands(self):
        literal = '"' + "A" * 280 + '"'
        lines = self.copy(FREE_LONG.format(literal=literal), "AMPLONG")
        self.assertEqual([line for line in lines if width(line) > 250], [])
        # no fixed-format continuation, which free format does not read
        self.assertEqual([line for line in lines if line[:6].strip() == "" and line[6:7] == "-"], [])
        # the original statement in WHEN OTHER and the phrase in the mock, each joined
        starts = [i for i, line in enumerate(lines) if line.endswith('" &') and set(line.strip()[1:-3]) == {"A"}]
        self.assertEqual(len(starts), 2)
        for i in starts:
            self.assertTrue(lines[i + 1].endswith('" TO WS-NOTE'))
            self.assertEqual(joined_value([lines[i], lines[i + 1].split(" TO ")[0]]), "A" * 280)

    def test_the_ampersands_of_the_program_are_kept(self):
        lines = self.copy(FREE_LONG.format(literal='"SHORT"'), "AMPLONG")
        self.assertEqual(sum('"ALPHA" &' in line for line in lines), 1)
        self.assertEqual(sum(line.strip() == '"BETA"' for line in lines), 1)

    def test_a_long_literal_with_a_prefix_is_error_e406(self):
        with self.assertRaises(InProgramError) as caught:
            self.copy(FREE_LONG.format(literal='X"' + "41" * 130 + '"'), "AMPLONG")
        self.assertEqual(caught.exception.code, "E406")
        self.assertIn("in the statement at AMPLONG.cbl:14 does not fit in a line of the free-format copy "
                      "(250 columns)", caught.exception.kw["detail"])

    def test_a_call_whose_name_is_joined_is_error_e406(self):
        program = FREE_LONG.format(literal='"SHORT"').replace('CALL "LOOKUP"', 'CALL "LOOK" & "UP"')
        with self.assertRaises(InProgramError) as caught:
            self.copy(program, "AMPLONG")
        self.assertEqual(caught.exception.code, "E406")
        self.assertIn("the CALL at AMPLONG.cbl:11 joins the name", caught.exception.kw["detail"])

    def test_a_call_whose_name_is_joined_does_not_matter_without_mock_call(self):
        prog = self.write("src/AMPLONG.cbl", FREE_LONG.format(literal='"SHORT"').replace(
            'CALL "LOOKUP"', 'CALL "LOOK" & "UP"'))
        suite = parse_dsl(self.write("tests/AMP.cblt", fixed("""
            TESTSUITE TSTAMP 'Literals joined with &'
            PROGRAM AMPLONG

            TESTCASE 'the whole flow'
                RUN
        """)))
        w, _ = inprog.generate(suite, prog, [])
        self.assertIn('    CALL "LOOK" & "UP" USING BY CONTENT "ALPHA" &', w.lines)

    def test_write_from_a_joined_literal_under_mock_file(self):
        prog = self.write("src/AMPFREE.cbl", FREE_AMPERSAND)
        suite = parse_dsl(self.write("tests/AMP.cblt", fixed("""
            TESTSUITE TSTAMP 'Literals joined with &'
            PROGRAM AMPFREE

            TESTCASE 'the header is written'
                MOCK FILE OUT-FILE
                END-MOCK
                RUN
        """)))
        w, _ = inprog.generate(suite, prog, [])
        self.assertIn('MOVE "HEADER " & "LINE" TO OUT-REC', [line.strip() for line in w.lines])


class FixedFormatWriteFromTest(TempDirTestCase):
    """A WRITE ... FROM under MOCK FILE moves FROM to the record in the
    copy. A FROM of literals joined with & over several lines is split by
    token, instead of a MOVE past column 72 that stopped the build."""

    def test_the_move_is_split_within_column_72(self):
        prog, _ = self.write_cobol("""
            IDENTIFICATION DIVISION.
            PROGRAM-ID. AMPWRT.
            ENVIRONMENT DIVISION.
            INPUT-OUTPUT SECTION.
            FILE-CONTROL.
                SELECT OUT-FILE ASSIGN TO "ampwrt.dat".
            DATA DIVISION.
            FILE SECTION.
            FD  OUT-FILE.
            01  OUT-REC                   PIC X(80).
            PROCEDURE DIVISION.
            MAIN-PARA.
                WRITE OUT-REC FROM "THE FIRST PART OF THE REPORT HEADER " &
                                   "AND THE SECOND PART OF IT"
                GOBACK.
        """, "AMPWRT.cbl")
        suite = parse_dsl(self.write("AMPWRT.cblt", fixed("""
            TESTSUITE TSTAWRT 'A long WRITE FROM'
            PROGRAM AMPWRT

            TESTCASE 'the header is written'
                MOCK FILE OUT-FILE
                END-MOCK
                RUN
        """)))
        w, _ = inprog.generate(suite, prog, [])
        self.assertEqual([line for line in w.lines if width(line) > 72], [])
        i = next(i for i, line in enumerate(w.lines) if 'MOVE "THE FIRST PART' in line)
        self.assertEqual(" ".join(line.strip() for line in w.lines[i:i + 2]),
                         'MOVE "THE FIRST PART OF THE REPORT HEADER " & "AND THE SECOND PART OF IT" TO OUT-REC')


class TextOutsideAsciiTest(TempDirTestCase):
    """A program line with text in columns 73-80 is copied up to the 72nd
    byte, which is what the compiler reads of it."""

    PROGRAM = "\n".join([
        "       IDENTIFICATION DIVISION.",
        "       PROGRAM-ID. ENCPROG.",
        "       DATA DIVISION.",
        "       WORKING-STORAGE SECTION.",
        "       01  WS-NAME                   PIC X(10).",
        "       PROCEDURE DIVISION.",
        "       MAIN-PARA.",
        # 69 characters and 77 bytes, then the identification area
        ("      * Señal, ñandú, Ωμέγα: a comment cut at the 72nd byte, not char".ljust(72) + "ENC00080"),
        ('           MOVE "MUÑOZ" TO WS-NAME.'.ljust(72) + "ENC00090"),
        "           GOBACK.",
        ""])

    def setUp(self):
        super().setUp()
        prog = self.write("ENCPROG.cbl", self.PROGRAM)
        suite = parse_dsl(self.write("ENC.cblt", fixed("""
            TESTSUITE TSTENC 'Text outside ASCII'
            PROGRAM ENCPROG

            TESTCASE 'the name'
                PERFORM MAIN-PARA
                EXPECT WS-NAME TO BE 'MUÑOZ'
        """)))
        w, _ = inprog.generate(suite, prog, [])
        self.lines = w.lines

    def test_no_line_of_the_copy_goes_past_72_bytes(self):
        self.assertEqual([line for line in self.lines if width(line) > 72], [])

    def test_a_line_is_cut_at_its_72nd_byte_and_loses_the_identification_area(self):
        comment = [line for line in self.lines if "Señal" in line]
        self.assertEqual(comment, ["      * Señal, ñandú, Ωμέγα: a comment cut at the 72nd byte, not"])
        self.assertIn('           MOVE "MUÑOZ" TO WS-NAME.', self.lines)
        self.assertNotIn("ENC000", "\n".join(self.lines))


def comment_box(text):
    """A comment line that fills columns 7 to 72 in characters, as editors
    draw boxes: with characters outside ASCII it takes more than 72 bytes,
    and the compiler drops what is past the 72nd."""
    return ("      * " + text).ljust(71) + "*"


class CommentBoxesTest(TempDirTestCase):
    """Comment boxes outside ASCII in every part of a program and in a
    copybook: the copies cut each one at its 72nd byte."""

    PROGRAM = "\n".join([
        "       IDENTIFICATION DIVISION.",
        "       PROGRAM-ID. BOXPROG.",
        comment_box("Programa de cálculo de señales"),
        "       ENVIRONMENT DIVISION.",
        comment_box("Configuración del entorno: Ωμέγα"),
        "       DATA DIVISION.",
        "       WORKING-STORAGE SECTION.",
        comment_box("Área de trabajo, año y mañana"),
        "       COPY BOXCOPY.",
        "       LINKAGE SECTION.",
        comment_box("Parámetros de la llamada"),
        "       01  LK-NAME                   PIC X(10).",
        "       PROCEDURE DIVISION USING LK-NAME.",
        comment_box("Lógica principal, con acentos"),
        "       MAIN-PARA.",
        '           MOVE "MUÑOZ" TO WS-NAME',
        "           MOVE WS-NAME TO LK-NAME",
        "           GOBACK.",
        ""])
    COPYBOOK = "\n".join([
        comment_box("Copia con campos de la señal"),
        "       01  WS-NAME                   PIC X(10).",
        ""])

    def setUp(self):
        super().setUp()
        self.prog = self.write("BOXPROG.cbl", self.PROGRAM)
        self.write("BOXCOPY.cpy", self.COPYBOOK)

    def assert_fits(self, lines):
        self.assertEqual([line for line in lines if width(line) > 72], [])
        boxes = [line for line in lines if line.startswith("      * ") and line.rstrip().endswith("*")]
        self.assertEqual(boxes, [], "a box kept the asterisk past its 72nd byte")

    def test_the_lines_of_a_program_are_longer_in_bytes_than_in_characters(self):
        lines = self.PROGRAM.splitlines() + self.COPYBOOK.splitlines()
        boxes = [line for line in lines if line.endswith("*")]
        self.assertEqual(len(boxes), 6)
        self.assertTrue(all(len(line) == 72 and width(line) > 72 for line in boxes))

    def test_the_in_program_copy(self):
        suite = parse_dsl(self.write("BOX.cblt", fixed("""
            TESTSUITE TSTBOX 'Comment boxes'
            PROGRAM BOXPROG

            TESTCASE 'the name'
                PERFORM MAIN-PARA
                EXPECT WS-NAME TO BE 'MUÑOZ'
        """)))
        for with_coverage in (False, True):
            with self.subTest(coverage=with_coverage):
                w, _ = inprog.generate(suite, self.prog, [], with_coverage=with_coverage)
                self.assert_fits(w.lines)

    def test_the_instrumented_copy_of_an_external_suite(self):
        w, _ = inprog.generate_coverage(self.prog, [])
        self.assert_fits(w.lines)



class SequenceAreaOutsideAsciiTest(TempDirTestCase):
    """A sequence area with a character outside ASCII: AÑO26 takes the six
    bytes of columns 1-6, and the compiler counts the columns of the rest
    of the line from there. The GOBACK that follows each statement is
    rewritten, so the copy emits the statement itself instead of the line."""

    PROGRAM = "\n".join([
        "       IDENTIFICATION DIVISION.",
        "       PROGRAM-ID. SEQPROG.",
        "       DATA DIVISION.",
        "       WORKING-STORAGE SECTION.",
        "       01  WS-A                      PIC 9 VALUE 0.",
        "       PROCEDURE DIVISION.",
        "       MAIN-PARA.",
        "AÑO26*    ADD 5 TO WS-A GOBACK.",
        "AÑO26     ADD 1 TO WS-A GOBACK.",
        ""])

    def copies(self):
        """The lines of the in-program copy, without and with coverage, and
        of the instrumented copy."""
        prog = self.write("SEQPROG.cbl", self.PROGRAM)
        suite = parse_dsl(self.write("SEQ.cblt", fixed("""
            TESTSUITE TSTSEQ 'Sequence area'
            PROGRAM SEQPROG

            TESTCASE 'one addition'
                PERFORM MAIN-PARA
                EXPECT WS-A TO BE NUMERIC 1
        """)))
        out = {}
        for with_coverage in (False, True):
            w, _ = inprog.generate(suite, prog, [], with_coverage=with_coverage)
            out[f"in-program, coverage {with_coverage}"] = w.lines
        w, _ = inprog.generate_coverage(prog, [])
        out["instrumented"] = w.lines
        return out

    def test_a_statement_keeps_its_column_in_bytes(self):
        self.assertEqual(width("AÑO26     "), 11)
        for name, lines in self.copies().items():
            with self.subTest(copy=name):
                adds = [line for line in lines if "ADD 1 TO WS-A" in line]
                self.assertEqual([width(line[:line.index("ADD")]) + 1 for line in adds], [12])

    def test_a_comment_after_the_sequence_area_stays_a_comment(self):
        for name, lines in self.copies().items():
            with self.subTest(copy=name):
                found = [line.encode("utf-8")[6:7] for line in lines if "ADD 5 TO WS-A" in line]
                self.assertEqual(found, [b"*"])


class SourceNotUtf8Test(TempDirTestCase):
    """A program saved in Latin-1: its in-program copy and its instrumented
    copy hold the bytes of the program, not the replacement character."""

    # the code of this line ends at column 72: 72 bytes in Latin-1, 74 if the
    # Á were read as the 3 bytes of U+FFFD, and the copy would cut it at "A".
    CITY = "       01  WS-CITY".ljust(48) + 'PIC X(6) VALUE "MÁLAGA".'
    PROGRAM = "\n".join([
        "       IDENTIFICATION DIVISION.",
        "       PROGRAM-ID. LATPROG.",
        "      * Programa guardado en Latin-1: año, señal.",
        "       DATA DIVISION.",
        "       WORKING-STORAGE SECTION.",
        "       01  WS-NAME                   PIC X(5).",
        "       01  WS-KIND                   PIC X(3).",
        CITY + "LAT00080",
        "       PROCEDURE DIVISION.",
        "       MAIN-PARA.",
        '           MOVE "MUÑOZ" TO WS-NAME',
        "           EVALUATE WS-NAME(3:1)",
        '               WHEN "Ñ"',
        '                   MOVE "ENE" TO WS-KIND',
        "               WHEN OTHER",
        '                   MOVE "OTR" TO WS-KIND',
        "           END-EVALUATE",
        '           IF WS-KIND = "ENE" OR WS-NAME(1:1) = "Ç"',
        "               CONTINUE",
        "           END-IF",
        "           GOBACK.",
        ""]).encode("latin-1")

    def setUp(self):
        super().setUp()
        self.prog = self.write_bytes("LATPROG.cbl", self.PROGRAM)
        self.suite = parse_dsl(self.write("LAT.cblt", fixed("""
            TESTSUITE TSTLAT 'Latin-1 program'
            PROGRAM LATPROG

            TESTCASE 'the kind'
                PERFORM MAIN-PARA
                EXPECT WS-KIND TO BE 'ENE'
        """)))

    def copies(self):
        """The bytes of the in-program copy, without and with coverage, and
        of the instrumented copy."""
        out = {}
        for with_coverage in (False, True):
            w, _ = inprog.generate(self.suite, self.prog, [], with_coverage=with_coverage)
            out[f"in-program, coverage {with_coverage}"] = w.text().encode("utf-8", "surrogateescape")
        w, _ = inprog.generate_coverage(self.prog, [])
        out["instrumented"] = w.text().encode("utf-8", "surrogateescape")
        return out

    def test_the_line_ends_at_column_72(self):
        self.assertEqual(len(self.CITY.encode("latin-1")), 72)

    def test_every_copy_holds_the_bytes_of_the_program(self):
        for name, data in self.copies().items():
            with self.subTest(copy=name):
                self.assertIn(b'           MOVE "MU\xd1OZ" TO WS-NAME\n', data)
                self.assertIn(b'               WHEN "\xd1"\n', data)
                self.assertIn(b"      * Programa guardado en Latin-1: a\xf1o, se\xf1al.\n", data)
                self.assertNotIn(b"\xef\xbf\xbd", data)

    def test_a_line_that_ends_at_column_72_is_copied_whole(self):
        for name, data in self.copies().items():
            with self.subTest(copy=name):
                self.assertIn(self.CITY.encode("latin-1") + b"\n", data)
                self.assertNotIn(b"LAT00080", data)

    def test_the_labels_of_the_branches_show_the_characters(self):
        _, plan = inprog.generate(self.suite, self.prog, [], with_coverage=True)
        labels = [b["label"] for b in plan.to_json("LATPROG.cbl")["branches"]]
        self.assertIn('WHEN "Ñ"', labels)
        self.assertIn('WS-NAME(1:1) = "Ç" true', labels)


class UnknownIndicatorTest(TempDirTestCase):
    """A character in column 7 that is not an indicator Cobalto knows.
    GnuCOBOL 3.2 rejects the line, and the copies indent a statement they
    rewrite with spaces, so that character would not reach the compiler."""

    PROGRAM = "\n".join([
        "       IDENTIFICATION DIVISION.",
        "       PROGRAM-ID. BADIND.",
        "       DATA DIVISION.",
        "       WORKING-STORAGE SECTION.",
        "       01  WS-A                      PIC 9(4) VALUE 0.",
        "       PROCEDURE DIVISION.",
        "       MAIN-PARA.",
        "      X   ADD 1 TO WS-A GOBACK.",
        ""])

    def setUp(self):
        super().setUp()
        self.prog = self.write("BADIND.cbl", self.PROGRAM)

    def test_the_instrumented_copy_is_not_made(self):
        """build.instrument_sources then compiles the original (CBLT-W305)."""
        with self.assertRaises(ValueError) as cm:
            inprog.generate_coverage(self.prog, [])
        self.assertIn(f"{self.prog}:8 has 'X' in column 7", str(cm.exception))

    def test_the_in_program_copy_is_made(self):
        """build.check_unknown_indicators decides: the compile of the
        original reports the line, when the build compiles it."""
        suite = parse_dsl(self.write("BAD.cblt", fixed("""
            TESTSUITE TSTBAD 'A program the compiler rejects'
            PROGRAM BADIND

            TESTCASE 'adds one'
                PERFORM MAIN-PARA
                EXPECT WS-A TO BE NUMERIC 1
        """)))
        for with_coverage in (False, True):
            with self.subTest(coverage=with_coverage):
                w, _ = inprog.generate(suite, self.prog, [], with_coverage=with_coverage)
                self.assertFalse([line for line in w.lines if line[6:7] == "X"])


UNNAMED_ITEM_PROGRAM = program_text("""
    MAIN-PARA.
        MOVE LK-CODE TO WS-CODE
        GOBACK.
""", data="""
    01  WS-LINE.
        05  WS-CODE               PIC X(4).
        05                        PIC X(2) VALUE SPACES.
        05  WS-TEXT               PIC X(10).
    LINKAGE SECTION.
    01  LK-CODE                   PIC X(4).
""", program_id="NONAME", using="LK-CODE")


class UnnamedItemTest(TempDirTestCase):
    """A program with a data item with no name (an implicit FILLER) gets its
    in-program copy, with and without coverage."""

    def generate(self, check, coverage=False):
        prog_path, _ = self.write_cobol(UNNAMED_ITEM_PROGRAM, "PROG.cbl")
        self.suite = parse_dsl(self.write("SUITE.cblt", fixed(f"""
            TESTSUITE TSTNONAME 'Item without a name'
            PROGRAM PROG

            TESTCASE 'one case'
                MOVE 'AB12' TO LK-CODE
                RUN USING LK-CODE
                {check}
        """)))
        w, _ = inprog.generate(self.suite, prog_path, [], with_coverage=coverage)
        return w.lines

    def test_the_copy_keeps_the_item_as_written(self):
        for cov in (False, True):
            with self.subTest(coverage=cov):
                lines = self.generate("EXPECT LK-CODE TO BE 'AB12'", coverage=cov)
                self.assertEqual(len([ln for ln in lines if ln.split() == "05 PIC X(2) VALUE SPACES.".split()]), 1)

    def test_a_case_on_the_parameters_is_an_interface_case(self):
        self.generate("EXPECT LK-CODE TO BE 'AB12'")
        self.assertEqual(self.suite.cases[0].kind, "interface")

    def test_a_case_on_a_named_field_is_still_internal(self):
        self.generate("EXPECT WS-CODE TO BE 'AB12'")
        self.assertEqual(self.suite.cases[0].kind, "internal")


class DliCopyTest(TempDirTestCase):
    """EXEC DLI in the in-program copy, "exec_dli": "mock" and "translator"."""

    DATA = """
    WORKING-STORAGE SECTION.
    01  WS-SEG                    PIC X(20).
"""
    PROCEDURE = """
    0000-MAIN.
        EXEC DLI GU USING PCB(1) SEGMENT(ROOT) INTO(WS-SEG) END-EXEC
        IF DIBSTAT = SPACES
            EXEC DLI REPL USING PCB(1) SEGMENT(ROOT) FROM(WS-SEG)
            END-EXEC
        END-IF
        GOBACK.
"""
    CASE = """\
       TESTCASE 'not found'
           MOCK DLI 'GU ROOT'
               MOVE "GE" TO DIBSTAT
           END-MOCK
           PERFORM 0000-MAIN
"""

    def copy(self, cases=None, procedure=None, exec_dli="mock"):
        prog = self.write("src/P.cbl", fixed(support.program_text(
            procedure or self.PROCEDURE, data=self.DATA, program_id="P")))
        suite = self.write("tests/P.cblt", "       TESTSUITE TSTP 'x'\n       PROGRAM P\n\n" + (cases or self.CASE))
        w, _ = inprog.generate(parse_dsl(suite), prog, [], exec_dli=exec_dli)
        return [ln for ln in w.lines if len(ln) < 7 or ln[6] != "*"]

    def test_no_exec_dli_is_left_in_the_copy(self):
        self.assertFalse([ln for ln in self.copy() if re.search(r"EXEC\s+DLI", ln)])

    def test_the_dib_is_supplied_by_cobalto(self):
        text = "\n".join(self.copy())
        for name in ("DIBSTAT", "DIBSEGM", "DIBSEGLV", "DIBKFBL", "DIBDBDNM"):
            self.assertRegex(text, rf"05\s+{name}\s+PIC")

    def test_the_most_specific_mock_applies(self):
        cases = """\
       TESTCASE 'two mocks'
           MOCK DLI
               MOVE "BA" TO DIBSTAT
           END-MOCK
           MOCK DLI 'GU ROOT'
               MOVE "GE" TO DIBSTAT
           END-MOCK
           PERFORM 0000-MAIN
"""
        text = "\n".join(self.copy(cases))
        self.assertLess(text.index('MOVE "GE" TO DIBSTAT'), text.index('MOVE "BA" TO DIBSTAT'))

    def test_a_mock_with_the_segment_goes_before_a_longer_one_without_it(self):
        cases = """\
       TESTCASE 'two mocks'
           MOCK DLI 'GU PCB(1) INTO(WS-SEG)'
               MOVE "BA" TO DIBSTAT
           END-MOCK
           MOCK DLI 'GU ROOT'
               MOVE "GE" TO DIBSTAT
           END-MOCK
           PERFORM 0000-MAIN
"""
        text = "\n".join(self.copy(cases))
        self.assertLess(text.index('MOVE "GE" TO DIBSTAT'), text.index('MOVE "BA" TO DIBSTAT'))

    def test_a_mock_starts_from_the_dib_of_a_successful_command(self):
        lines = [" ".join(ln.split()) for ln in self.copy()]
        i = lines.index("MOVE SPACES TO DIBSTAT DIBSEGLV")
        self.assertEqual(lines[i + 1:i + 4],
                         ['MOVE "ROOT" TO DIBSEGM', "MOVE ZERO TO DIBKFBL", 'MOVE "GE" TO DIBSTAT'])

    def test_dibsegm_is_blank_at_an_xrst(self):
        procedure = "\n    0000-MAIN.\n        EXEC DLI XRST AREA1(WS-SEG) LENGTH1(20) END-EXEC\n        GOBACK.\n"
        cases = "       TESTCASE 'x'\n           MOCK DLI 'XRST'\n           END-MOCK\n           PERFORM 0000-MAIN\n"
        lines = [" ".join(ln.split()) for ln in self.copy(cases, procedure)]
        self.assertIn("MOVE SPACES TO DIBSEGM", lines)

    def test_a_mock_that_covers_no_command_is_warning_w304_with_its_text(self):
        cases = self.CASE.replace("'GU ROOT'", "'GU ROOT WHERE(K = V)'")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.copy(cases)
        self.assertIn("CBLT-W304: there are no EXEC DLI (GU ROOT WHERE ( K = V )) statements in P", err.getvalue())

    def test_an_option_outside_the_first_version_stops_the_build(self):
        for option in ("OFFSET(X)", "MOVENEXT(X)", "SEGMNT(ROOT)"):
            procedure = (f"\n    0000-MAIN.\n        EXEC DLI GN USING PCB(1) SEGMENT(ROOT) {option}\n"
                         f"            INTO(WS-SEG) END-EXEC\n        GOBACK.\n")
            with self.assertRaises(inprog.InProgramError) as ctx:
                self.copy(procedure=procedure)
            self.assertIn(option.split("(")[0], str(ctx.exception))

    def test_with_a_translator_the_statement_stays_and_no_dib_is_written(self):
        text = "\n".join(self.copy(exec_dli="translator"))
        self.assertIn("EXEC DLI GU", text)
        self.assertNotRegex(text, r"05\s+DIBSTAT")

    def test_a_command_in_the_declaratives_stops_the_build(self):
        procedure = """
    DECLARATIVES.
    ERR-HANDLER SECTION.
        USE AFTER STANDARD ERROR PROCEDURE ON INPUT.
    ERR-PARA.
        EXEC DLI CHKP ID('ERR00001') END-EXEC.
    END DECLARATIVES.
    MAIN-LOGIC SECTION.
    0000-MAIN.
        GOBACK.
"""
        cases = "       TESTCASE 'main'\n           PERFORM 0000-MAIN\n"
        with self.assertRaises(inprog.InProgramError) as ctx:
            self.copy(cases, procedure)
        self.assertEqual(ctx.exception.code, "E406")
        self.assertIn("EXEC DLI inside DECLARATIVES (P.cbl:", ctx.exception.kw["detail"])

    def test_a_command_the_mock_mode_does_not_know_stops_the_build(self):
        procedure = "\n    0000-MAIN.\n        EXEC DLI STAT USING PCB(1) INTO(WS-SEG) END-EXEC\n        GOBACK.\n"
        with self.assertRaises(inprog.InProgramError) as ctx:
            self.copy(procedure=procedure)
        self.assertIn("STAT", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
