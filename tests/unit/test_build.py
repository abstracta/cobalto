"""Unit tests for cobalto.build: what a build with no SQL precompiler
compiles, and which external suites it leaves out of the run. The programs
are small and synthetic. No compiler is needed."""
import contextlib
import io
import os
import unittest

import support
from support import TempDirTestCase, fixed

from cobalto import build
from cobalto.config import load_config
from cobalto.dsl import parse_dsl


class WithoutExecSqlTest(TempDirTestCase):
    def program(self, name, procedure):
        return self.write(f"src/{name}.cbl", fixed(support.program_text(procedure, program_id=name)))

    def test_program_with_exec_sql_is_left_out_with_w309(self):
        plain = self.program("PLAIN", "MAIN-PARA.\n    GOBACK.")
        sql = self.program("ACCT", "MAIN-PARA.\n    EXEC SQL COMMIT END-EXEC\n    GOBACK.")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            kept = build.without_exec_sql([plain, sql])
        self.assertEqual(kept, [plain])
        self.assertIn("CBLT-W309", err.getvalue())
        self.assertIn(sql, err.getvalue())

    def test_generate_leaves_it_out_only_without_a_precompiler(self):
        self.program("ACCT", "MAIN-PARA.\n    EXEC SQL COMMIT END-EXEC\n    GOBACK.")
        self.write("tests/T.cblt", "       TESTSUITE TSTT 'x'\n\n       TESTCASE 'x'\n           CONTINUE\n")
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        cfg = load_config("cblt.json", required=False)
        with contextlib.redirect_stderr(io.StringIO()):
            mock = build.generate(cfg, cfg["profiles"]["gnucobol"])
        self.assertEqual(mock.sources, [])
        with_precompiler = dict(cfg["profiles"]["gnucobol"], exec_sql="precompiler")
        self.assertEqual(build.generate(cfg, with_precompiler).sources, [os.path.join("src", "ACCT.cbl")])


def suite_text(cases, head="       TESTSUITE TSTEXT 'Calls through the interface'\n"):
    return head + "\n" + cases


class LiteralCallsTest(TempDirTestCase):
    def calls(self, cases, **kw):
        return build.literal_calls(parse_dsl(self.write("tests/T.cblt", suite_text(cases, **kw))))

    def test_call_with_a_literal_in_either_quote_style(self):
        found = self.calls("       TESTCASE 'x'\n"
                           "           CALL 'ACCTUPD' USING WS-A\n"
                           "           CALL \"Acctlist\"\n")
        self.assertEqual(found, [(4, "'ACCTUPD'", "ACCTUPD"), (5, '"Acctlist"', "ACCTLIST")])

    def test_literal_on_the_line_after_call_is_found_on_the_line_of_call(self):
        found = self.calls("       TESTCASE 'x'\n"
                           "           CALL\n"
                           "               'ACCTUPD' USING WS-A\n")
        self.assertEqual(found, [(4, "'ACCTUPD'", "ACCTUPD")])

    def test_call_identifier_is_not_resolved(self):
        self.assertEqual(self.calls("       TESTCASE 'x'\n           CALL WS-PROGRAM USING WS-A\n"), [])

    def test_call_inside_a_literal_or_a_comment_is_not_a_call(self):
        found = self.calls("       TESTCASE 'x'\n"
                           "           DISPLAY \"CALL 'ACCTUPD'\"\n"
                           "      *    CALL 'ACCTUPD'\n"
                           "           CONTINUE *> CALL 'ACCTUPD'\n")
        self.assertEqual(found, [])

    def test_calls_in_before_each_and_after_each_count(self):
        found = self.calls("       BEFORE-EACH\n"
                           "           CALL 'OPENER'\n"
                           "       END-BEFORE\n"
                           "       AFTER-EACH\n"
                           "           CALL 'CLOSER'\n"
                           "       END-AFTER\n"
                           "       TESTCASE 'x'\n"
                           "           CONTINUE\n")
        self.assertEqual([name for _, _, name in found], ["OPENER", "CLOSER"])

    def test_ignored_cases_never_run_their_calls(self):
        found = self.calls("       BEFORE-EACH\n"
                           "           CALL 'OPENER'\n"
                           "       END-BEFORE\n"
                           "       IGNORE\n"
                           "       TESTCASE 'x'\n"
                           "           CALL 'ACCTUPD'\n")
        self.assertEqual(found, [])


class LeaveOutCallersTest(TempDirTestCase):
    """An external suite that calls a program left out of the build is
    left out of the run (CBLT-W311) instead of stopping it at that CALL."""

    def setUp(self):
        super().setUp()
        self.write("src/PLAIN.cbl", fixed(support.program_text("MAIN-PARA.\n    GOBACK.", program_id="PLAIN")))
        # the file name and the PROGRAM-ID differ: either one is a match
        self.write("src/ACCTSRC.cbl", fixed(support.program_text(
            "MAIN-PARA.\n    EXEC SQL COMMIT END-EXEC\n    GOBACK.", program_id="ACCTUPD")))
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)

    def suite(self, name, body):
        self.write(f"tests/{name}.cblt", f"       TESTSUITE {name} 'x'\n\n       TESTCASE 'runs'\n{body}")

    def generate(self, exec_sql="mock", suite_filter=None):
        cfg = load_config("cblt.json", required=False)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            gen = build.generate(cfg, dict(cfg["profiles"]["gnucobol"], exec_sql=exec_sql), suite_filter)
        return gen, err.getvalue()

    def test_suite_that_calls_it_by_program_id_is_left_out_with_w311(self):
        self.suite("TSTA", "           CALL 'ACCTUPD'\n")
        self.suite("TSTB", "           CALL 'PLAIN'\n")
        gen, err = self.generate()
        self.assertEqual([s.id for s in gen.suites], ["TSTB"])
        self.assertEqual([os.path.basename(f) for f in gen.gen_files], ["TSTB.cbl"])
        self.assertIn(f"CBLT-W311: TSTA is left out of the run and counts as an error: "
                      f"{os.path.join('tests', 'TSTA.cblt')}:4 has CALL 'ACCTUPD', and "
                      f"{os.path.join('src', 'ACCTSRC.cbl')} is not in the build (CBLT-W309)", err)
        self.assertEqual(gen.left_out, [{
            "id": "TSTA", "file": os.path.join("tests", "TSTA.cblt"), "description": "x",
            "calls": [{"where": f"{os.path.join('tests', 'TSTA.cblt')}:4", "call": "CALL 'ACCTUPD'",
                       "program": os.path.join("src", "ACCTSRC.cbl")}],
            "cases": [{"name": "runs", "ignored": False}]}])

    def test_suite_that_calls_it_by_file_name_is_left_out(self):
        self.suite("TSTA", "           CALL \"acctsrc\"\n")
        gen, err = self.generate()
        self.assertEqual(([s.id for s in gen.suites], [x["id"] for x in gen.left_out]), ([], ["TSTA"]))
        self.assertIn("CALL \"acctsrc\"", err)

    def test_each_program_left_out_is_reported_once_at_its_first_call(self):
        self.write("src/LISTSQL.cbl", fixed(support.program_text(
            "MAIN-PARA.\n    EXEC SQL COMMIT END-EXEC\n    GOBACK.", program_id="LISTSQL")))
        self.suite("TSTA", "           CALL 'ACCTUPD'\n           CALL 'LISTSQL'\n           CALL 'ACCTUPD'\n")
        gen, err = self.generate()
        self.assertEqual([c["call"] for c in gen.left_out[0]["calls"]], ["CALL 'ACCTUPD'", "CALL 'LISTSQL'"])
        self.assertEqual(err.count("CBLT-W311:"), 2)

    def test_a_source_still_in_the_build_that_defines_the_name_answers_the_call(self):
        self.write("stubs/ACCTSTUB.cbl", fixed(support.program_text("MAIN-PARA.\n    GOBACK.", program_id="ACCTUPD")))
        cfg = load_config("cblt.json", required=False)
        cfg["sources"] = cfg["sources"] + ["stubs/*.cbl"]
        self.suite("TSTA", "           CALL 'ACCTUPD'\n")
        with contextlib.redirect_stderr(io.StringIO()):
            gen = build.generate(cfg, cfg["profiles"]["gnucobol"])
        self.assertEqual(([s.id for s in gen.suites], gen.left_out), (["TSTA"], []))

    def test_dynamic_call_is_not_left_out(self):
        self.suite("TSTA", "           CALL WS-PROGRAM\n")
        gen, err = self.generate()
        self.assertEqual(([s.id for s in gen.suites], gen.left_out), (["TSTA"], []))
        self.assertNotIn("CBLT-W311:", err)

    def test_in_program_suites_are_not_checked(self):
        self.write("tests/TSTIN.cblt", "       TESTSUITE TSTIN 'x'\n       PROGRAM PLAIN\n\n"
                                       "       TESTCASE 'runs'\n           CALL 'ACCTUPD'\n")
        gen, _ = self.generate()
        self.assertEqual(([s.id for s in gen.suites], gen.left_out), (["TSTIN"], []))

    def test_with_a_precompiler_nothing_is_left_out(self):
        self.suite("TSTA", "           CALL 'ACCTUPD'\n")
        gen, err = self.generate(exec_sql="precompiler")
        self.assertEqual(([s.id for s in gen.suites], gen.left_out), (["TSTA"], []))
        self.assertNotIn("CBLT-W311:", err)

    def test_filter_on_the_left_out_suite_leaves_a_run_with_no_suites_and_no_e100(self):
        self.suite("TSTA", "           CALL 'ACCTUPD'\n")
        self.suite("TSTB", "           CALL 'PLAIN'\n")
        gen, _ = self.generate(suite_filter="TSTA")
        self.assertEqual(([s.id for s in gen.suites], [x["id"] for x in gen.left_out]), ([], ["TSTA"]))
        with open(gen.driver, encoding="utf-8") as fh:
            self.assertNotIn('CALL "TSTA"', fh.read())

    def test_suites_not_asked_for_are_not_reported(self):
        self.suite("TSTA", "           CALL 'ACCTUPD'\n")
        self.suite("TSTB", "           CALL 'PLAIN'\n")
        gen, err = self.generate(suite_filter="TSTB")
        self.assertEqual(([s.id for s in gen.suites], gen.left_out), (["TSTB"], []))
        self.assertNotIn("CBLT-W311:", err)


if __name__ == "__main__":
    unittest.main()
