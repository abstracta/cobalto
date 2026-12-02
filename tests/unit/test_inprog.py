"""Unit tests for cobalto.inprog, the in-program copy, on embedded SQL: the
copy with an SQL precompiler ("exec_sql": "precompiler") and without one
("mock"). The programs and suites are small and synthetic, written inline.
No compiler is needed: these tests read the generated COBOL."""
import re
import unittest

import support
from support import TempDirTestCase, fixed

from cobalto import inprog
from cobalto.dsl import parse_dsl
from cobalto.inprog import InProgramError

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
        before = "\n".join(lines[commit - 8:commit])
        self.assertIn("ADD 1 TO CBLT-HIT(", before)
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
                self.assertEqual([ln.strip() for ln in lines[evaluate - 2:evaluate]],
                                 ["ADD 1 TO CBLT-HIT(1)", "ADD 1 TO CBLT-HIT(3)"])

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


if __name__ == "__main__":
    unittest.main()
