"""Unit tests for cobalto.messages: the error object of the JSON outputs,
muted warnings, the line of a compile error, and fields that quote a
source that is not UTF-8."""
import contextlib
import io
import unittest

import support  # noqa: F401  (puts src/ on sys.path)

from cobalto.messages import CobaltoError, compile_error_line, msg, muted_warnings, text_of, warn


class CobaltoErrorTest(unittest.TestCase):
    def test_error_object_has_the_code_and_the_message(self):
        e = CobaltoError("E202", rc=1)
        self.assertEqual(e.as_json(), {"code": "CBLT-E202", "message": "the build failed (exit 1)"})

    def test_extra_fields_go_only_to_the_error_object(self):
        e = CobaltoError("E202", extra={"output": "cobc: error\n"}, rc=1)
        self.assertEqual(e.as_json(), {"code": "CBLT-E202", "message": "the build failed (exit 1)",
                                       "output": "cobc: error\n"})
        self.assertEqual(str(e), "CBLT-E202: the build failed (exit 1)")

    def test_extra_is_a_copy(self):
        extra = {"details": []}
        e = CobaltoError("E202", extra=extra, rc=1)
        extra["output"] = "later"
        self.assertNotIn("output", e.as_json())


class MutedWarningsTest(unittest.TestCase):
    def warn_to_text(self, body):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            body()
        return err.getvalue()

    def test_a_warning_inside_is_not_printed_and_one_after_it_is(self):
        def body():
            with muted_warnings():
                warn("W309", program="src/A.cbl", interface="SQL", tool="precompiler", field="exec_sql")
            warn("W309", program="src/B.cbl", interface="SQL", tool="precompiler", field="exec_sql")
        self.assertEqual(self.warn_to_text(body), msg("W309", program="src/B.cbl", interface="SQL", tool="precompiler", field="exec_sql") + "\n")

    def test_the_mute_ends_when_an_error_leaves_it(self):
        def body():
            with self.assertRaises(CobaltoError):
                with muted_warnings():
                    raise CobaltoError("E100", patterns=["tests/*.cblt"])
            warn("W309", program="src/B.cbl", interface="SQL", tool="precompiler", field="exec_sql")
        self.assertIn("src/B.cbl", self.warn_to_text(body))

    def test_mutes_nest(self):
        def body():
            with muted_warnings():
                with muted_warnings():
                    pass
                warn("W309", program="src/A.cbl", interface="SQL", tool="precompiler", field="exec_sql")
        self.assertEqual(self.warn_to_text(body), "")


class CompileErrorLineTest(unittest.TestCase):
    def test_error_mapped_back_from_the_generated_cobol(self):
        line = compile_error_line({"code": "CBLT-E201", "file": "tests/CALC.cblt", "line": 12,
                                   "generated": "build/TSTCALC.cbl:40", "message": "'WS-NOSUCH' is not defined"})
        self.assertEqual(line, "CBLT-E201: compile error in tests/CALC.cblt:12 "
                               "(generated at build/TSTCALC.cbl:40): 'WS-NOSUCH' is not defined")

    def test_error_in_a_file_that_is_not_generated(self):
        line = compile_error_line({"code": "CBLT-E201", "file": "src/CALC.cbl", "line": 7, "generated": None,
                                   "message": "syntax error"})
        self.assertEqual(line, "CBLT-E201: compile error in src/CALC.cbl:7: syntax error")



class SourceNotUtf8Test(unittest.TestCase):
    """A field that quotes a source saved in Latin-1 holds its bytes as lone
    surrogates (cobolgen.open_source). A message shows them as characters,
    so it can be printed and written to JSON as UTF-8."""

    DETAIL = "copybook 'LAT\udcd1COPY' not found"

    def test_the_message_shows_the_character(self):
        expected = "the program under test could not be parsed: copybook 'LATÑCOPY' not found"
        self.assertEqual(text_of("E404", detail=self.DETAIL), expected)
        self.assertEqual(msg("E404", detail=self.DETAIL), "CBLT-E404: " + expected)
        e = CobaltoError("E404", detail=self.DETAIL)
        self.assertEqual(e.message, expected)
        self.assertEqual(e.as_json()["message"].encode("utf-8"), expected.encode("utf-8"))

    def test_a_warning_can_be_printed(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            warn("W305", program="LATPROG.cbl", detail=self.DETAIL)
        self.assertIn("LATÑCOPY", err.getvalue())
        err.getvalue().encode("utf-8")


if __name__ == "__main__":
    unittest.main()
