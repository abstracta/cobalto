"""Unit tests for cobalto.suggest: the changes it makes to a suite without a
model (fill_expected) and the check of its lines (lint_suite), with text
outside ASCII, which the generated COBOL counts in bytes."""
import unittest

import support  # noqa: F401  (puts src/ on sys.path)

from cobalto.cobolgen import cut, width
from cobalto.suggest import SYSTEM, fill_expected, lint_suite

MESSAGE = "EXPECT WS-NAME TO BE 'MUÑOS'"


def suite(case):
    return ("       TESTSUITE TSTENC 'Outside ASCII'\n"
            "       PROGRAM ENCNAME\n\n"
            f"       TESTCASE '{case}'\n"
            "           RUN\n"
            f"           {MESSAGE}\n")


def run_with(case, actual):
    """The model of a run where the EXPECT of the case failed, with the
    name of the case as the results file gives it back (60 bytes at most)."""
    failed = {"status": "failed", "kind": "EQUALS", "expected": "MUÑOS", "actual": actual, "message": MESSAGE}
    return {"suites": [{"cases": [{"name": cut(case, 60), "asserts": [failed]}]}]}


class FillExpectedTest(unittest.TestCase):
    def test_a_failed_expect_takes_the_actual_value(self):
        text, n = fill_expected(suite("same name"), run_with("same name", "MUÑOZ"))
        self.assertEqual(n, 1)
        self.assertIn("           EXPECT WS-NAME TO BE 'MUÑOZ'", text.splitlines())

    def test_a_case_whose_name_was_cut_in_bytes_is_found(self):
        # 59 characters and 70 bytes: the results give back its first 60 bytes
        case = "señal, ñandú, über, çà, Ωμέγα: a long name " + "A" * 16
        self.assertGreater(width(case), 60)
        self.assertLessEqual(len(case), 60)
        self.assertEqual(fill_expected(suite(case), run_with(case, "MUÑOZ"))[1], 1)

    def test_a_value_that_only_fits_in_characters_is_not_used(self):
        # EXPECT WS-NAME TO BE '...' would take 64 characters and 94 bytes
        text, n = fill_expected(suite("same name"), run_with("same name", "Ñ" * 30))
        self.assertEqual((n, text), (0, suite("same name")))


class SystemPromptTest(unittest.TestCase):
    def test_it_gives_the_rule_on_stops_in_a_suite_with_its_exception(self):
        # the parser rejects every stop in a suite (#80) but the STOP RUN that
        # ends a MOCK CALL or MOCK PARAGRAPH of a routine that does not return (#81)
        text = " ".join(SYSTEM.split())
        self.assertIn("no GOBACK, EXIT PROGRAM or STOP RUN in the suite (except the one in a MOCK below)", text)
        self.assertIn("a STOP RUN alone on its line in the block, or in a MOCK PARAGRAPH, ends the program", text)

    def test_it_gives_the_mock_and_the_verify_of_a_call_by_condition(self):
        # one MOCK CALL per activity of a dispatcher (#79)
        text = " ".join(SYSTEM.split())
        self.assertIn("MOCK CALL 'PROG' WHEN cond ... END-MOCK only the CALLs in which the COBOL condition holds",
                      text)
        self.assertIn("with no such MOCK an unmatched CALL fails the case", text)
        self.assertIn("VERIFY CALL 'PROG' WHEN cond NEVER HAPPENED counts the CALLs where cond holds", text)


class LintSuiteTest(unittest.TestCase):
    def test_a_line_of_72_characters_and_more_bytes_goes_past_column_72(self):
        line = "           MOVE 'ÑÑ" + "B" * 41 + "' TO WS-NAME"
        self.assertEqual((len(line), width(line)), (72, 74))
        self.assertIn("1 line(s) go past column 72", lint_suite(line + "\n"))

    def test_a_line_of_72_bytes_is_fine(self):
        line = "           MOVE 'Ñ" + "B" * 41 + "' TO WS-NAME"
        self.assertEqual(width(line), 72)
        self.assertEqual(lint_suite(line + "\n"), "")


if __name__ == "__main__":
    unittest.main()
