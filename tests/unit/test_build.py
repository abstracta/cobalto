"""Unit tests for cobalto.build: which programs under test turn on the
keeping of RETURN-CODE in the external suites, what a build with no SQL
precompiler compiles and that a program it leaves out does not turn it on, which external suites it leaves out of the run, the
encoding of the files it generates, and what it does with a program that
has a character in column 7 that is not an indicator.

The sources are small synthetic files; no compiler is needed.
"""
import contextlib
import io
import os
import subprocess
import sys
import unittest

import support
from support import TempDirTestCase, fixed

from cobalto import build
from cobalto.build import sources_use_return_code
from cobalto.cobolgen import width
from cobalto.config import load_config
from cobalto.dsl import parse_dsl
from cobalto.messages import CobaltoError


class SourcesUseReturnCodeTest(TempDirTestCase):
    def source(self, name, *lines):
        return self.write(name, "".join(line + "\n" for line in lines))

    def test_a_program_that_sets_it(self):
        self.assertTrue(sources_use_return_code([
            self.source("A.cbl", "       PROCEDURE DIVISION.", "           MOVE 12 TO RETURN-CODE", "           GOBACK."),
        ]))

    def test_a_latin1_line_is_measured_in_its_own_bytes(self):
        # RETURN-CODE ends at column 72 of a line saved in Latin-1; read with
        # the replacement character, each Ñ would take 3 bytes and the code
        # area would end at "RETURN-"
        line = '           MOVE "ÑÑ" TO'.ljust(61) + "RETURN-CODE"
        self.assertEqual(len(line.encode("latin-1")), 72)
        self.assertTrue(sources_use_return_code([self.write_bytes("A.cbl", (line + "\n").encode("latin-1"))]))

    def test_one_program_out_of_several_is_enough(self):
        self.assertTrue(sources_use_return_code([
            self.source("A.cbl", "           MOVE 1 TO WS-A."),
            self.source("B.cbl", "           IF RETURN-CODE NOT = 0"),
        ]))

    def test_fields_that_contain_the_name_do_not_count(self):
        self.assertFalse(sources_use_return_code([
            self.source("A.cbl", "       01  LN-RETURN-CODE        PIC XX.",
                        '           MOVE "30" TO LN-RETURN-CODE'),
        ]))

    def test_comments_and_literals_do_not_count(self):
        self.assertFalse(sources_use_return_code([
            self.source("A.cbl",
                        "      * sets RETURN-CODE for the job step",
                        "000100* RETURN-CODE in a numbered comment line",
                        "      / RETURN-CODE after a page break",
                        "           MOVE 1 TO WS-A *> not RETURN-CODE",
                        "           DISPLAY 'RETURN-CODE'"),
        ]))

    def test_a_goback_or_exit_program_that_gives_back_a_value(self):
        for stmt in ("GOBACK RETURNING 12.", "goback giving WS-RC.", "EXIT PROGRAM RETURNING 4.",
                     "EXIT  PROGRAM  GIVING 4."):
            with self.subTest(stmt=stmt):
                self.assertTrue(sources_use_return_code([
                    self.source("A.cbl", "       PROCEDURE DIVISION.", "           " + stmt),
                ]))

    def test_the_phrase_can_go_on_the_next_line(self):
        self.assertTrue(sources_use_return_code([
            self.source("A.cbl", "000100 PROCEDURE DIVISION.", "000200     GOBACK                                                       AREA-ID",
                        "000300* the return code", "000400         RETURNING WS-RC."),
        ]))

    def test_a_tab_before_the_statement(self):
        self.assertTrue(sources_use_return_code([
            self.source("A.cbl", "       PROCEDURE DIVISION.", "\t    GOBACK RETURNING 12."),
        ]))

    def test_in_free_format(self):
        self.assertTrue(sources_use_return_code([
            self.source("A.cbl", "IDENTIFICATION DIVISION.", "PROGRAM-ID. A.", "PROCEDURE DIVISION.",
                        "GOBACK *> ends here", "  RETURNING 12."),
        ]))

    def test_other_returning_and_giving_phrases_do_not_count(self):
        self.assertFalse(sources_use_return_code([
            self.source("A.cbl", "           ADD WS-A TO WS-B GIVING WS-C",
                        '           CALL "SUBPROG" RETURNING WS-D',
                        "           STOP RUN RETURNING 12",
                        "           STOP RUN WITH ERROR STATUS 8",
                        "           DISPLAY 'GOBACK RETURNING 4'",
                        "      *    GOBACK RETURNING 4",
                        "           GOBACK. RETURNING-PARA."),
        ]))

    def test_the_identification_area_after_text_outside_ascii_does_not_count(self):
        # six Ñ take two bytes each: GIVING is in columns 73-78, which the
        # compiler ignores, so the GOBACK gives nothing back
        code = '           DISPLAY "ÑÑÑÑÑÑ" GOBACK'
        line = code + " " * (72 - width(code)) + "GIVING"
        self.assertEqual(width(line), 78)
        self.assertFalse(sources_use_return_code([self.source("A.cbl", "       PROCEDURE DIVISION.", line)]))

    def test_the_indicator_after_a_sequence_area_outside_ascii(self):
        # AÑO26 takes columns 1-6, six bytes, so the asterisk is in column 7
        self.assertFalse(sources_use_return_code([
            self.source("A.cbl", "       PROCEDURE DIVISION.", "AÑO26*    MOVE 12 TO RETURN-CODE", "           GOBACK."),
        ]))
        self.assertTrue(sources_use_return_code([
            self.source("B.cbl", "       PROCEDURE DIVISION.", "AÑO26     MOVE 12 TO RETURN-CODE", "           GOBACK."),
        ]))

    def test_no_sources(self):
        self.assertFalse(sources_use_return_code([]))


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


class WarnStaticCallsTest(TempDirTestCase):
    CALLER = "MAIN-PARA.\n    CALL STATIC \"EXTROUND\" USING WS-A\n    CALL STATIC \"EXTROUND\" USING WS-A\n    GOBACK."

    def program(self, name, procedure):
        return self.write(f"src/{name}.cbl", fixed(support.program_text(procedure, program_id=name)))

    def warnings(self, sources, legacy=(), programs=()):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            build.warn_static_calls(sources, list(legacy), list(programs))
        return err.getvalue()

    def test_routine_that_no_source_defines_gets_one_w315(self):
        caller = self.program("CALLER", self.CALLER)
        out = self.warnings([caller])
        self.assertEqual(out.count("CBLT-W315"), 1)
        self.assertIn(f'{caller}:12 has CALL STATIC "EXTROUND" (and 1 more to the same routine)', out)

    def test_routine_defined_by_a_source_of_the_build(self):
        caller = self.program("CALLER", self.CALLER)
        self.assertEqual(self.warnings([caller, self.program("EXTROUND", "MAIN-PARA.\n    GOBACK.")]), "")
        entry = self.program("TOOLS", "MAIN-PARA.\n    GOBACK.\n    ENTRY \"EXTROUND\" USING WS-A.\n    GOBACK.")
        self.assertEqual(self.warnings([caller, entry]), "")

    def test_routine_named_by_its_file(self):
        caller = self.program("CALLER", self.CALLER)
        stub = self.write("src/EXTROUND.cbl", fixed(support.program_text("MAIN-PARA.\n    GOBACK.", program_id="OTHER")))
        self.assertEqual(self.warnings([caller, stub]), "")

    def test_program_under_test_outside_the_sources(self):
        # its in-program copy keeps the CALL, and it defines nothing: the
        # copy is compiled under the name of the suite
        caller = self.program("EXTROUND", "MAIN-PARA.\n    CALL STATIC \"EXTROUND\"\n    GOBACK.")
        out = self.warnings([], programs=[caller])
        self.assertIn("CBLT-W315", out)
        self.assertNotIn("more to the same routine", out)

    def test_program_under_test_that_is_a_source_is_read_once(self):
        caller = self.program("CALLER", "MAIN-PARA.\n    CALL STATIC \"EXTROUND\"\n    GOBACK.")
        self.assertNotIn("more to the same routine", self.warnings([caller], programs=[caller]))


class GeneratedFilesTest(TempDirTestCase):
    def test_generated_sources_are_utf8_whatever_the_locale(self):
        """The widths of the generated lines are counted in UTF-8 bytes
        (cobolgen.width), so the files are written in UTF-8 even when the
        locale says ASCII."""
        self.write("tests/ENC.cblt", "       TESTSUITE TSTENC 'Outside ASCII'\n\n"
                                     "       WORKING-STORAGE SECTION.\n"
                                     "       01  WS-NAME                   PIC X(10).\n\n"
                                     "       TESTCASE 'señal'\n"
                                     "           MOVE \"MUÑOZ\" TO WS-NAME\n"
                                     "           EXPECT WS-NAME TO BE 'MUÑOZ'\n")
        script = ("import sys; sys.path.insert(0, sys.argv[1]); from cobalto.build import generate; "
                  "from cobalto.config import load_config; cfg = load_config('cblt.json', required=False); "
                  "generate(cfg, cfg['profiles']['gnucobol'])")
        env = dict(os.environ, LC_ALL="C", LANG="C", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
        r = subprocess.run([sys.executable, "-c", script, support.SRC], cwd=self.tmp, env=env,
                           capture_output=True, text=True, errors="replace")
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(self.tmp, "build", "TSTENC.cbl"), "rb") as fh:
            lines = fh.read().decode("utf-8").splitlines()
        self.assertIn('           MOVE "señal" TO CBLT-CASE-NAME(1:6)', lines)
        self.assertIn('           MOVE "EXPECT WS-NAME TO BE \'MUÑOZ\'" TO CBLT-MSG(1:29)', lines)

    def test_a_program_that_is_not_utf8_keeps_its_bytes_in_both_copies(self):
        """The in-program copy (build/<suite>.cbl) and the instrumented copy
        (build/cov/) of a program saved in Latin-1 hold its bytes, with or
        without UTF-8 in the locale."""
        self.write_bytes("src/LATPROG.cbl", fixed(support.program_text("""
            MAIN-PARA.
                MOVE "MUÑOZ" TO WS-NAME
                GOBACK.
        """, data="01  WS-NAME                   PIC X(5).", program_id="LATPROG")).encode("latin-1"))
        self.write("tests/LAT.cblt", fixed("""
            TESTSUITE TSTLAT 'Latin-1 program'
            PROGRAM LATPROG

            TESTCASE 'the name'
                PERFORM MAIN-PARA
                EXPECT WS-NAME(4:2) TO BE 'OZ'
        """))
        script = ("import sys; sys.path.insert(0, sys.argv[1]); from cobalto.build import generate; "
                  "from cobalto.config import load_config; cfg = load_config('cblt.json', required=False); "
                  "generate(cfg, cfg['profiles']['gnucobol'], coverage=True)")
        for locale in ("C", "en_US.UTF-8"):
            with self.subTest(locale=locale):
                env = dict(os.environ, LC_ALL=locale, LANG=locale, PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
                r = subprocess.run([sys.executable, "-c", script, support.SRC], cwd=self.tmp, env=env,
                                   capture_output=True, text=True, errors="replace")
                self.assertEqual(r.returncode, 0, r.stderr)
                for copy in ("build/TSTLAT.cbl", "build/cov/LATPROG.cbl"):
                    data = self.read_bytes(copy)
                    self.assertIn(b'           MOVE "MU\xd1OZ" TO WS-NAME\n', data, copy)
                    self.assertNotIn(b"\xef\xbf\xbd", data, copy)


class UnknownIndicatorTest(TempDirTestCase):
    """A program with a character in column 7 that is not an indicator
    Cobalto knows, which GnuCOBOL 3.2 rejects: the copies Cobalto rewrites
    do not keep that character, so the original is what has to be compiled."""

    BADIND = "\n".join([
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
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)

    def project(self, path, program="BADIND", text=None):
        self.write(path, text or self.BADIND)
        self.write("tests/BAD.cblt", fixed(f"""
            TESTSUITE TSTBAD 'A program the compiler rejects'
            PROGRAM {program}

            TESTCASE 'adds one'
                PERFORM MAIN-PARA
                EXPECT WS-A TO BE NUMERIC 1
        """))

    def generate(self, coverage=False, exec_sql="mock"):
        cfg = load_config("cblt.json", required=False)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            gen = build.generate(cfg, dict(cfg["profiles"]["gnucobol"], exec_sql=exec_sql), coverage=coverage)
        return gen, err.getvalue()

    def test_with_coverage_the_original_is_compiled_with_w305(self):
        self.project(os.path.join("src", "BADIND.cbl"))
        gen, err = self.generate(coverage=True)
        self.assertEqual(gen.sources, [os.path.join("src", "BADIND.cbl")])
        self.assertIn("CBLT-W305", err)
        self.assertIn(f"{os.path.join('src', 'BADIND.cbl')}:8 has 'X' in column 7", err)
        self.assertFalse(os.path.exists(os.path.join("build", "cov", "BADIND.cbl")))

    def test_without_coverage_the_original_is_compiled(self):
        self.project(os.path.join("src", "BADIND.cbl"))
        gen, err = self.generate()
        self.assertEqual(gen.sources, [os.path.join("src", "BADIND.cbl")])
        self.assertEqual(err, "")

    def test_a_program_outside_sources_stops_the_run_with_e406(self):
        path = os.path.join("other", "BADIND.cbl")
        self.project(path, program='"other/BADIND.cbl"')
        for coverage in (False, True):
            with self.subTest(coverage=coverage):
                with self.assertRaises(CobaltoError) as cm:
                    self.generate(coverage=coverage)
                self.assertEqual(cm.exception.code, "E406")
                self.assertIn(f"{path}:8 has 'X' in column 7", cm.exception.message)

    def test_a_program_outside_sources_without_one_is_tested(self):
        self.project(os.path.join("other", "BADIND.cbl"), program='"other/BADIND.cbl"',
                     text=self.BADIND.replace("      X   ADD", "          ADD"))
        gen, err = self.generate(coverage=True)
        self.assertEqual([s.id for s in gen.suites], ["TSTBAD"])
        self.assertNotIn("CBLT-", err)

    def test_a_program_that_w309_leaves_out_stops_the_run_with_e406(self):
        path = os.path.join("src", "BADIND.cbl")
        self.project(path, text=self.BADIND.replace("       MAIN-PARA.\n",
                                                    "       MAIN-PARA.\n           EXEC SQL COMMIT END-EXEC\n"))
        with self.assertRaises(CobaltoError) as cm:
            self.generate()
        self.assertEqual(cm.exception.code, "E406")
        self.assertIn(f"{path}:9 has 'X' in column 7", cm.exception.message)
        # with a precompiler the build compiles the original
        gen, _ = self.generate(exec_sql="precompiler")
        self.assertEqual(gen.sources, [path])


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


class ReturnCodeOfSourcesLeftOutTest(TempDirTestCase):
    """A program left out of the build (CBLT-W309) cannot be called, so it
    does not make the external suites keep RETURN-CODE, which a dialect
    without it would not compile. With a precompiler it is in the build,
    and it does."""

    def setUp(self):
        super().setUp()
        self.write("src/ADDONE.cbl", fixed(support.program_text("MAIN-PARA.\n    ADD 1 TO WS-A\n    GOBACK.",
                                                                program_id="ADDONE")))
        self.write("src/SQLRC.cbl", fixed(support.program_text(
            "MAIN-PARA.\n    EXEC SQL COMMIT END-EXEC\n    MOVE 12 TO RETURN-CODE\n    GOBACK.",
            program_id="SQLRC")))
        self.write("tests/TSTADD.cblt", "       TESTSUITE TSTADD 'x'\n\n       TESTCASE 'runs'\n"
                                        "           CALL 'ADDONE'\n           EXPECT 1 TO BE NUMERIC 1\n")
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        self.cfg = load_config("cblt.json", required=False)

    def generated(self, exec_sql):
        """The warnings and the lines of the generated suite that name RETURN-CODE."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            gen = build.generate(self.cfg, dict(self.cfg["profiles"]["gnucobol"], exec_sql=exec_sql))
        with open(gen.gen_files[0], encoding="utf-8") as fh:
            return err.getvalue(), [ln for ln in fh if "RETURN-CODE" in ln]

    def test_built_sources_are_those_the_build_compiles(self):
        plain, sql = os.path.join("src", "ADDONE.cbl"), os.path.join("src", "SQLRC.cbl")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(build.built_sources(self.cfg, "mock"), [plain])
            self.assertEqual(build.built_sources(self.cfg, "precompiler"), [plain, sql])
        self.assertEqual(err.getvalue(), "")

    def test_without_a_precompiler_the_suite_names_no_return_code(self):
        err, lines = self.generated("mock")
        self.assertEqual(lines, [])
        self.assertEqual(err.count("CBLT-W309:"), 1)

    def test_with_a_precompiler_the_suite_keeps_return_code(self):
        err, lines = self.generated("precompiler")
        self.assertIn("MOVE ZERO TO RETURN-CODE", "".join(lines))
        self.assertNotIn("CBLT-W309:", err)

    def test_a_program_in_the_build_still_turns_it_on_without_a_precompiler(self):
        self.write("src/PLAINRC.cbl", fixed(support.program_text("MAIN-PARA.\n    MOVE 4 TO RETURN-CODE\n    GOBACK.",
                                                                 program_id="PLAINRC")))
        _, lines = self.generated("mock")
        self.assertIn("MOVE ZERO TO RETURN-CODE", "".join(lines))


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
