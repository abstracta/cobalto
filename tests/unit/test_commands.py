"""Unit tests for cobalto.commands: what 'test' and 'report' leave in build/
when they stop with an error before compiling or reading anything, how
'report' reads text outside ASCII, the errors of 'debug' before it
compiles, and what 'suggest' and 'parse' show of a program that is not
UTF-8. The compile-and-run cycle needs a COBOL compiler and is covered by
tests/cli/selftest.py."""
import argparse
import contextlib
import io
import json
import os
import unittest

import support
from support import TempDirTestCase, fixed

from cobalto import messages
from cobalto.commands import cmd_debug, cmd_parse, cmd_report, cmd_suggest, cmd_test, error_reports
from cobalto.messages import CobaltoError

OLD = "from an earlier run\n"
RESULTS = ("results.json", "junit.xml", "sonar-tests.xml")
COVERAGE = ("lcov.info", "coverage.xml", "sonar-coverage.xml")


class ErrorReportsTest(TempDirTestCase):
    def setUp(self):
        super().setUp()
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)

    def old_reports(self, build="build"):
        for name in RESULTS + COVERAGE:
            self.write(os.path.join(build, name), OLD)

    def read(self, name, build="build"):
        with open(os.path.join(self.tmp, build, name), encoding="utf-8") as fh:
            return fh.read()

    def results(self, build="build"):
        return json.loads(self.read("results.json", build))

    def fails(self, command, code, **args):
        with self.assertRaises(CobaltoError) as e:
            command(argparse.Namespace(config="cblt.json", **args))
        self.assertEqual(e.exception.code, code)
        return e.exception

    def test_test_that_stops_on_an_error_writes_it_to_the_reports(self):
        self.write("cblt.json", json.dumps({}))
        self.old_reports()
        self.fails(cmd_test, "E101", profile="nosuch")
        run = self.results()
        self.assertFalse(run["ok"])
        self.assertEqual((run["profile"], run["error"]["code"]), ("nosuch", "CBLT-E101"))
        self.assertIn("'nosuch' does not exist", run["error"]["message"])
        self.assertIn('<error message="CBLT-E101: profile', self.read("junit.xml"))
        self.assertNotIn(OLD, self.read("sonar-tests.xml"))

    def test_test_leaves_the_coverage_reports_as_they_were(self):
        self.write("cblt.json", json.dumps({}))
        self.old_reports()
        self.fails(cmd_test, "E101", profile="nosuch")
        self.assertEqual([self.read(n) for n in COVERAGE], [OLD] * len(COVERAGE))

    def test_the_error_model_goes_on_the_exception_for_json(self):
        self.write("cblt.json", json.dumps({}))
        e = self.fails(cmd_test, "E101", profile="nosuch")
        self.assertEqual(e.run, self.results())

    def test_the_details_of_a_build_failure_reach_results_json_and_junit(self):
        details = [{"code": "CBLT-E201", "file": "tests/CALC.cblt", "line": 12,
                    "generated": "build/TSTCALC.cbl:40", "message": "'WS-NOSUCH' is not defined"}]
        with self.assertRaises(CobaltoError) as e:
            with error_reports("build", "gnucobol"):
                raise CobaltoError("E202", extra={"details": details}, rc=1)
        run = self.results()
        self.assertEqual(run["error"], {"code": "CBLT-E202", "message": "the build failed (exit 1)",
                                        "details": details})
        self.assertEqual(e.exception.run, run)
        self.assertIn("CBLT-E201: compile error in tests/CALC.cblt:12", self.read("junit.xml"))

    def test_test_without_a_profile_reports_the_default_one(self):
        self.write("cblt.json", json.dumps({"tests": ["nosuch/*.cblt"]}))
        self.fails(cmd_test, "E100", profile=None, filter=None, coverage=False)
        self.assertEqual(self.results()["profile"], "gnucobol")

    def test_test_writes_the_reports_in_the_build_folder_of_the_project(self):
        self.write("cblt.json", json.dumps({"build": "out"}))
        self.old_reports("build")
        self.fails(cmd_test, "E101", profile="nosuch")
        self.assertEqual(self.results("out")["error"]["code"], "CBLT-E101")
        self.assertEqual([self.read(n, "build") for n in RESULTS], [OLD] * len(RESULTS))

    def test_test_without_cblt_json_does_not_know_the_build_folder_and_writes_nothing(self):
        self.old_reports()
        self.fails(cmd_test, "E103", profile=None)
        self.assertEqual([self.read(n) for n in RESULTS + COVERAGE], [OLD] * 6)

    def test_report_that_stops_on_an_error_writes_it_to_the_reports(self):
        self.write("cblt.json", json.dumps({}))
        self.old_reports()
        self.fails(cmd_report, "E106", manifest=None, results="CBLT_RESULTS.DAT", output=None, verbose=False)
        run = self.results()
        self.assertEqual((run["ok"], run["profile"], run["error"]["code"]), (False, None, "CBLT-E106"))
        self.assertIn('<error message="CBLT-E106: manifest', self.read("junit.xml"))
        self.assertEqual([self.read(n) for n in COVERAGE], [OLD] * len(COVERAGE))


class ReportOutsideAsciiTest(TempDirTestCase):
    """report on a results file and a screen returned by hand, with a test
    case name and values saved as UTF-8 by the program."""

    def setUp(self):
        super().setUp()
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        self.write("cblt.json", json.dumps({}))
        self.write(os.path.join("build", "remote", "cblt-manifest.json"), json.dumps({
            "schema": 1, "cobalto": "0", "profile": "gnucobol", "results_format": "lines",
            "suites": [["TSTENC", os.path.join("tests", "ENC.cblt"), "Outside ASCII"]], "inprog": {},
            "case_kinds": [["TSTENC", "señal", "interface", []]], "left_out": []}))

        def field(text):
            return text.encode("utf-8").ljust(60)

        failed = b"A|F|00001|EQ      |" + field("MUÑOS") + b"|" + field("MUÑOZ") + b"|" + \
            "EXPECT WS-NAME TO BE 'MUÑOS'".encode("utf-8")
        with open(os.path.join(self.tmp, "returned.dat"), "wb") as fh:
            fh.write(b"\r\n".join([b"T|TSTENC", b"A|C|00000|CASE    |" + field("señal") + b"|" + field("") + b"|",
                                    failed, b"E|TSTENC|00001|00001", b"S|00001|00001|00001"]) + b"\r\n")
        with open(os.path.join(self.tmp, "screen.txt"), "wb") as fh:
            fh.write("CBLT-T|TSTENC\nCBLT-C|señal\nnombre: MUÑOZ\n".encode("utf-8")
                     + "apellido: PEÑA\n".encode("latin-1") + b"CBLT-RUN-OK\n")
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_report(argparse.Namespace(config="cblt.json", manifest=None, results="returned.dat",
                                          output="screen.txt", verbose=False))
        with open(os.path.join(self.tmp, "build", "results.json"), encoding="utf-8") as fh:
            self.case = json.load(fh)["suites"][0]["cases"][0]

    def test_the_name_and_the_values_are_decoded(self):
        found = self.case["asserts"][0]
        self.assertEqual((self.case["name"], found["expected"], found["actual"], found["message"]),
                         ("señal", "MUÑOS", "MUÑOZ", "EXPECT WS-NAME TO BE 'MUÑOS'"))

    def test_the_case_keeps_its_kind_and_its_screen_output(self):
        # each line of the screen is UTF-8 or Latin-1 on its own
        self.assertEqual((self.case["kind"], self.case["output"]),
                         ("interface", ["nombre: MUÑOZ", "apellido: PEÑA"]))


class DebugSuiteLeftOutTest(TempDirTestCase):
    """debug of an external suite left out of the run (CBLT-W311) says so
    (CBLT-E502), instead of saying that the suite does not exist. Both
    errors are raised before anything is compiled. debug lists the suites
    with a first call to generate whose warnings are muted, so each
    warning comes out once."""

    def setUp(self):
        super().setUp()
        self.write("src/PLAIN.cbl", fixed(support.program_text("MAIN-PARA.\n    GOBACK.", program_id="PLAIN")))
        self.write("src/ACCTSRC.cbl", fixed(support.program_text(
            "MAIN-PARA.\n    EXEC SQL COMMIT END-EXEC\n    GOBACK.", program_id="ACCTUPD")))
        self.write("src/OTHERSQL.cbl", fixed(support.program_text(
            "MAIN-PARA.\n    EXEC SQL ROLLBACK END-EXEC\n    GOBACK.", program_id="OTHERSQL")))
        self.suite("TSTA", "           CALL 'ACCTUPD'\n           CALL 'OTHERSQL'\n")
        self.suite("TSTB", "           CALL 'PLAIN'\n")
        self.write("cblt.json", json.dumps({}))
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)

    def suite(self, name, body):
        self.write(f"tests/{name}.cblt", f"       TESTSUITE {name} 'x'\n\n       TESTCASE 'runs'\n{body}")

    def debug(self, suite, profile=None):
        err = io.StringIO()
        with self.assertRaises(CobaltoError) as e, contextlib.redirect_stderr(err):
            cmd_debug(argparse.Namespace(config="cblt.json", profile=profile, suite=suite, verbose=False))
        return e.exception, err.getvalue()

    def test_a_suite_left_out_gives_e502_with_every_program_it_calls(self):
        e, err = self.debug("tsta")
        self.assertEqual(e.code, "E502")
        self.assertEqual(str(e), "CBLT-E502: debug: suite 'TSTA' cannot be debugged with profile "
                                 f"'gnucobol-debug': it is left out of the run because the build does not include "
                                 f"{os.path.join('src', 'ACCTSRC.cbl')}, {os.path.join('src', 'OTHERSQL.cbl')}, "
                                 "which it calls (CBLT-W311); a program with EXEC SQL or EXEC DLI is tested "
                                 "with an in-program suite (PROGRAM and MOCK SQL or MOCK DLI)")
        # each warning once: W309 for each program left out of the build,
        # W311 for each program the suite calls
        self.assertEqual(err.count(f"CBLT-W309: {os.path.join('src', 'ACCTSRC.cbl')} "), 1)
        self.assertEqual(err.count(f"CBLT-W309: {os.path.join('src', 'OTHERSQL.cbl')} "), 1)
        self.assertEqual(err.count("CBLT-W311: TSTA is left out of the run"), 2)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, ".vscode")))

    def test_a_suite_that_does_not_exist_is_still_e500_and_the_list_has_only_suites_that_run(self):
        e, err = self.debug("nope")
        self.assertEqual(e.code, "E500")
        self.assertEqual(str(e), "CBLT-E500: debug: suite 'nope' does not exist; available: TSTB")
        self.assertEqual(err, "")   # nothing was built: the listing pass prints no warnings

    def test_with_a_precompiler_the_suite_is_not_left_out(self):
        self.write("cblt.json", json.dumps({"profiles": {"pre": {"extends": "gnucobol-debug",
                                                                 "exec_sql": "precompiler"}}}))
        e, err = self.debug("nope", profile="pre")
        self.assertEqual(str(e), "CBLT-E500: debug: suite 'nope' does not exist; available: TSTA, TSTB")
        self.assertNotIn("CBLT-W311", err)



LATIN1_PROGRAM = fixed(support.program_text("""
    MAIN-PARA.
        MOVE "MUÑOZ" TO WS-NAME
        GOBACK.
""", data="01  WS-NAME                   PIC X(5).", program_id="LATPROG")).encode("latin-1")


class SourceNotUtf8Test(TempDirTestCase):
    """A program saved in Latin-1 reaches a prompt and the JSON of 'parse'
    as text: its bytes outside UTF-8 show as their Latin-1 characters."""

    def setUp(self):
        super().setUp()
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        self.write("cblt.json", json.dumps({}))

    def test_suggest_writes_the_prompt_in_utf8(self):
        self.write_bytes(os.path.join("src", "LATPROG.cbl"), LATIN1_PROGRAM)
        args = argparse.Namespace(config="cblt.json", program="LATPROG", rounds=1, max_cases=None, backend=None,
                                  command=None, model=None, out=None, profile=None, mode=None,
                                  fill_expected=False, dry_run=True, verbose=False)
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_suggest(args)
        with open(os.path.join(self.tmp, "build", "ai", "LATPROG.round1.prompt.txt"), encoding="utf-8") as fh:
            prompt = fh.read()
        self.assertIn('MOVE "MUÑOZ" TO WS-NAME', prompt)

    def test_parse_json_shows_the_source_it_quotes(self):
        path = self.write_bytes("LATPROG.cbl", LATIN1_PROGRAM.replace(
            b"PROCEDURE DIVISION.", b'COPY "LAT\xd1COPY".\n       PROCEDURE DIVISION.'))
        out = io.StringIO()
        saved, messages.JSON_OUT = messages.JSON_OUT, out
        self.addCleanup(setattr, messages, "JSON_OUT", saved)
        with contextlib.redirect_stderr(io.StringIO()):
            rc = cmd_parse(argparse.Namespace(config="cblt.json", files=[path]))
        self.assertEqual(rc, 2)
        error = json.loads(out.getvalue())["errors"][0]
        self.assertEqual(error["code"], "CBLT-E404")
        self.assertIn("copybook 'LATÑCOPY' not found", error["message"])
        out.getvalue().encode("utf-8")


if __name__ == "__main__":
    unittest.main()
