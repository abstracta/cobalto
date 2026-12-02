"""Unit tests for cobalto.reports: junit.xml and sonar-tests.xml of a run
that stopped with an error, and the reports of a suite left out of the run."""
import os
import unittest
import xml.etree.ElementTree as ET

import support  # noqa: F401  (puts src/ on sys.path)
from support import TempDirTestCase

from cobalto.reports import render_console, write_junit, write_sonar_tests
from cobalto.results import error_run


class ErrorRunReportsTest(TempDirTestCase):
    def run_model(self):
        return error_run("gnucobol", {"code": "CBLT-E202", "message": 'the build failed (exit 1) & "quoted"'})

    def junit(self, run):
        path = os.path.join(self.tmp, "junit.xml")
        write_junit(run, path)
        return ET.parse(path).getroot()

    def test_junit_has_one_suite_with_one_error_named_after_the_code(self):
        root = self.junit(self.run_model())
        suites = root.findall("testsuite")
        self.assertEqual([(s.get("name"), s.get("tests"), s.get("errors"), s.get("failures")) for s in suites],
                         [("cobalto", "1", "1", "0")])
        case = suites[0].find("testcase")
        self.assertEqual((case.get("classname"), case.get("name")), ("cobalto", "CBLT-E202"))

    def test_junit_error_carries_the_code_and_the_message(self):
        error = self.junit(self.run_model()).find("testsuite/testcase/error")
        self.assertEqual(error.get("type"), "CBLT-E202")
        self.assertEqual(error.get("message"), 'CBLT-E202: the build failed (exit 1) & "quoted"')

    def test_junit_error_without_details_has_no_text(self):
        error = self.junit(self.run_model()).find("testsuite/testcase/error")
        self.assertIsNone(error.text)

    def test_junit_error_of_a_build_failure_lists_each_compile_error(self):
        run = self.run_model()
        run["error"]["details"] = [
            {"code": "CBLT-E201", "file": "tests/CALC.cblt", "line": 12, "generated": "build/TSTCALC.cbl:40",
             "message": "'WS-NOSUCH' is not defined"},
            {"code": "CBLT-E201", "file": "src/CALC.cbl", "line": 7, "generated": None,
             "message": "syntax error, unexpected ]]>"}]
        error = self.junit(run).find("testsuite/testcase/error")
        self.assertEqual(error.text.splitlines(), [
            "CBLT-E201: compile error in tests/CALC.cblt:12 (generated at build/TSTCALC.cbl:40): "
            "'WS-NOSUCH' is not defined",
            "CBLT-E201: compile error in src/CALC.cbl:7: syntax error, unexpected ]]>"])

    def test_junit_error_of_a_build_failure_without_details_holds_the_compiler_output(self):
        run = self.run_model()
        run["error"]["output"] = "cobc: error: something the profile could not map\n"
        error = self.junit(run).find("testsuite/testcase/error")
        self.assertEqual(error.text, "cobc: error: something the profile could not map\n")

    def test_junit_of_a_run_without_error_has_no_cobalto_suite(self):
        run = self.run_model()
        del run["error"]
        self.assertEqual(self.junit(run).findall("testsuite"), [])

    def test_sonar_report_of_an_error_has_no_files(self):
        path = os.path.join(self.tmp, "sonar-tests.xml")
        write_sonar_tests(self.run_model(), path)
        root = ET.parse(path).getroot()
        self.assertEqual((root.tag, root.get("version"), list(root)), ("testExecutions", "1", []))


W311 = ("TSTAEXT is left out of the run and counts as an error: tests/A.cblt:10 has CALL 'ACCTUPD', "
        "and src/ACCTUPD.cbl is not in the build (CBLT-W309)")


def left_out_run(cases):
    """A run with one suite that passed and one left out of the run
    (CBLT-W311) that declares the given cases."""
    warning = {"code": "CBLT-W311", "message": W311}
    passed = {"id": "TSTZ", "file": "tests/Z.cblt", "description": "", "in_program": False, "program": None,
              "ended": True, "unlogged_asserts": 0, "unlogged_failures": 0, "left_out": None,
              "cases": [{"name": "still runs", "status": "passed", "kind": "", "reasons": [], "implicit": False,
                         "asserts": [], "output": []}]}
    left = {"id": "TSTAEXT", "file": "tests/A.cblt", "description": "Calls the debit", "in_program": False,
            "program": None, "ended": False, "unlogged_asserts": 0, "unlogged_failures": 0,
            "left_out": {"warnings": [warning], "cases": cases}, "cases": []}
    return {"suites": [passed, left], "warnings": [warning], "stderr": [], "binary_exit": 0,
            "totals": {"cases": 1, "asserts": 0, "failed_asserts": 0, "failed_cases": 0, "skipped": 0,
                       "errors": 1, "interface": 0, "internal": 0}}


class LeftOutSuiteReportsTest(TempDirTestCase):
    CASES = [{"name": "the debit returns zero", "ignored": False}, {"name": "an ignored case", "ignored": True}]

    def junit_suite(self, cases):
        path = os.path.join(self.tmp, "junit.xml")
        write_junit(left_out_run(cases), path)
        return ET.parse(path).getroot().findall("testsuite")[1]

    def sonar_cases(self, cases):
        path = os.path.join(self.tmp, "sonar-tests.xml")
        write_sonar_tests(left_out_run(cases), path)
        return ET.parse(path).getroot().find("file[@path='tests/A.cblt']").findall("testCase")

    def test_junit_lists_each_declared_case_and_none_passes(self):
        suite = self.junit_suite(self.CASES)
        self.assertEqual((suite.get("name"), suite.get("tests"), suite.get("errors"), suite.get("skipped"),
                          suite.get("failures")), ("TSTAEXT", "2", "1", "1", "0"))
        first, ignored = suite.findall("testcase")
        self.assertEqual((first.get("name"), first.get("classname")), ("the debit returns zero", "TSTAEXT"))
        self.assertEqual((first.find("error").get("message"), first.find("error").get("type")),
                         ("CBLT-W311: " + W311, "CBLT-W311"))
        self.assertIsNotNone(ignored.find("skipped"))
        self.assertIsNone(ignored.find("error"))

    def test_junit_of_a_suite_whose_cases_are_all_ignored_still_has_an_error(self):
        suite = self.junit_suite([{"name": "an ignored case", "ignored": True}])
        cases = suite.findall("testcase")
        self.assertEqual([(c.get("name"), c.find("error") is not None) for c in cases],
                         [("an ignored case", False), ("TSTAEXT", True)])

    def test_sonar_lists_each_declared_case_with_an_error_or_skipped(self):
        first, ignored = self.sonar_cases(self.CASES)
        self.assertEqual((first.get("name"), first.find("error").get("message")),
                         ("the debit returns zero", "CBLT-W311: " + W311))
        self.assertEqual(ignored.find("skipped").get("message"), "IGNORE")

    def test_console_shows_the_suite_as_an_error_and_the_warning(self):
        lines = render_console(left_out_run(self.CASES), verbose=False)
        at = lines.index("  TSTAEXT  Calls the debit")
        self.assertEqual(lines[at + 1],
                         "    ERROR left out of the run: it calls a program that is not in the build (CBLT-W311)")
        self.assertIn("  CBLT-W311: " + W311, lines)
        self.assertNotIn("    ERROR the suite aborted before finishing", lines)


if __name__ == "__main__":
    unittest.main()
