"""dli.py: the text of an EXEC DLI, the text of a MOCK DLI or VERIFY DLI,
and which commands the second covers. The status codes expected here are
those that IBM's "EXEC DLI Commands for CICS and IMS" (SC18-7811-04),
chapter 2, "Status Codes (DIBSTAT)", gives for each command."""
import unittest

import support  # noqa: F401  (puts src/ in the path)
from cobalto.dli import FUNCTIONS, parse_command, parse_pattern


def covers(pattern, command):
    return parse_pattern(f"'{pattern}'").covers(parse_command(command))


class CommandTest(unittest.TestCase):
    def test_the_long_names_are_the_short_ones(self):
        for text, function in (("GET NEXT IN PARENT SEGMENT(A)", "GNP"), ("GET NEXT SEGMENT(A)", "GN"),
                               ("GET  HOLD UNIQUE", "GHU"), ("CHECKPOINT ID('X')", "CHKP"), ("insert", "ISRT")):
            self.assertEqual(parse_command(text).function, function)

    def test_the_segment_of_a_path_is_the_last_one(self):
        self.assertEqual(parse_command("GU SEGMENT ( A ) WHERE ( K = V(1) ) SEGMENT ( B ) INTO ( X )").segment, "B")

    def test_a_segment_named_by_a_variable_is_none(self):
        self.assertIsNone(parse_command("GU SEGMENT(A) SEGMENT((NAME-VAR)) INTO(X)").segment)

    def test_the_options_are_words_with_their_parentheses(self):
        self.assertEqual(parse_command("GN USING PCB(2) SEGMENT(A) FIRST INTO(X(1:2))").words(),
                         ["PCB", "SEGMENT", "FIRST", "INTO"])

    def test_an_option_of_another_command_is_unknown(self):
        for text, option in (("GN SEGMENT(A) OFFSET(X)", "OFFSET"), ("GN AREA1(X)", "AREA1"),
                             ("CHKP ID('A') AREA1(X)", "AREA1"), ("SYMCHKP ID('A') MAXLENGTH(1)", "MAXLENGTH"),
                             ("SYMCHKP ID('A') AREA8(X)", "AREA8")):
            self.assertEqual(parse_command(text).unknown_option(), option)

    def test_symchkp_and_xrst_take_an_id_and_seven_areas(self):
        areas = " ".join(f"AREA{n}(A-{n}) LENGTH{n}({n})" for n in range(1, 8))
        self.assertIsNone(parse_command(f"SYMCHKP ID('A') {areas}").unknown_option())
        self.assertIsNone(parse_command(f"XRST MAXLENGTH(9) ID(X) {areas}").unknown_option())


class ReturnedTest(unittest.TestCase):
    def test_only_the_statuses_of_the_command_come_back(self):
        def codes(text):
            return parse_command(text).returned()
        self.assertNotIn("GB", codes("GU SEGMENT(ROOT) INTO(X)"))
        self.assertIn("GB", codes("GN SEGMENT(ROOT) INTO(X)"))
        self.assertNotIn("GK", codes("GN SEGMENT(ROOT) INTO(X)"))
        self.assertIn("GK", codes("GET NEXT INTO(X)"))
        self.assertEqual(codes("CHKP ID('A')"), ["FH"])
        self.assertEqual(codes("SYMCHKP ID('A')"), ["FH"])

    def test_xrst_only_comes_back_with_blanks(self):
        self.assertEqual(parse_command("XRST AREA1(X)").returned(), [])


class PatternTest(unittest.TestCase):
    GU = "GU USING PCB(2) SEGMENT(ORDROOT) INTO(ORDER-ROOT) WHERE(ORDKEY = WS-KEY)"

    def test_the_function_and_the_segment_are_whole_words(self):
        self.assertTrue(covers("GN", "GN SEGMENT(ORDROOT)"))
        self.assertTrue(covers("GN", "GN INTO(X)"))
        self.assertFalse(covers("GN", "GNP SEGMENT(ORDROOT)"))
        self.assertFalse(covers("GN ORDROO", "GN SEGMENT(ORDROOT)"))

    def test_no_text_covers_every_command(self):
        self.assertTrue(parse_pattern("").covers(parse_command(self.GU)))

    def test_the_options_ignore_spaces_and_capitals(self):
        for where in ("WHERE(ORDKEY=WS-KEY)", "WHERE ( ORDKEY = WS-KEY )", "where(ordkey = ws-key)"):
            self.assertTrue(covers(f"GU ORDROOT {where}", self.GU), where)

    def test_all_the_options_have_to_be_in_the_command(self):
        self.assertTrue(covers("GU WHERE(ORDKEY = WS-KEY) USING PCB(2)", self.GU))
        self.assertFalse(covers("GU ORDROOT PCB(2) WHERE(ORDKEY = WS-OTHER)", self.GU))
        self.assertFalse(covers("GU ORDROOT PCB(3)", self.GU))
        self.assertFalse(covers("GU ORDROOT FIRST", self.GU))

    def test_a_minus_sign_is_not_a_hyphen(self):
        self.assertFalse(covers("GU WHERE(K = A-B)", "GU SEGMENT(R) WHERE(K = A - B)"))

    def test_a_parent_is_told_apart_through_its_options(self):
        path = "GU SEGMENT(ORDROOT) WHERE(ORDKEY = WS-KEY) SEGMENT(ORDITEM) INTO(X)"
        self.assertTrue(covers("GU ORDITEM SEGMENT(ORDROOT) WHERE(ORDKEY = WS-KEY)", path))
        self.assertFalse(covers("GU ORDROOT", path))

    def test_a_literal_keeps_its_case_and_not_its_quotes(self):
        self.assertTrue(covers('CHKP ID("PURGE001")', "CHKP ID('PURGE001')"))
        self.assertFalse(covers('CHKP ID("purge001")', "CHKP ID('PURGE001')"))

    def test_the_order_is_the_segment_and_then_the_longest_text(self):
        texts = ["", "GU", "GU PCB(2) WHERE(ORDKEY = WS-KEY)", "GU ORDROOT", "GU ORDROOT PCB(2)"]
        ordered = sorted((parse_pattern(f"'{t}'") for t in texts), key=lambda p: p.order())
        self.assertEqual([p.text() for p in ordered],
                         ["GU ORDROOT PCB ( 2 )", "GU ORDROOT", "GU PCB ( 2 ) WHERE ( ORDKEY = WS-KEY )", "GU", ""])

    def test_the_order_of_the_options_does_not_make_another_mock(self):
        self.assertEqual(parse_pattern("'GU ORDROOT PCB(2) LAST'"), parse_pattern("'GU ORDROOT LAST USING PCB(2)'"))
        self.assertEqual(parse_pattern("'GU LAST LAST'"), parse_pattern("'GU LAST'"))
        self.assertNotEqual(parse_pattern("'GU ORDROOT PCB(2) LAST'"), parse_pattern("'GU ORDROOT PCB(3) LAST'"))

    def test_a_text_that_names_no_command_is_refused(self):
        for text, reason in (("GN ORDROOT", "quotes"), ("'READ ORDROOT'", "READ"), ("'GN LONGSEGMT'", "8 characters"),
                             ("'GN ORDROOT ORDITEM'", "ORDITEM"), ("'GN ORDROOT PCB(2'", "options"),
                             ("'GN ORDROOT = X'", "options"), ("'CHKP ORDROOT'", "ORDROOT"),
                             ("'GN ORDROOT OFFSET(2)'", "OFFSET")):
            with self.assertRaises(ValueError, msg=text) as ctx:
                parse_pattern(text)
            self.assertIn(reason, str(ctx.exception))

    def test_every_command_can_be_named(self):
        for function in FUNCTIONS:
            self.assertTrue(covers(function, function))


if __name__ == "__main__":
    unittest.main()
