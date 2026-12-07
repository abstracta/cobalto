"""Unit tests for cobalto.cobolgen and the COBOL that Cobalto ships and
writes.

The writer of the generated COBOL counts columns and field lengths in bytes
(a compiler does: GnuCOBOL 3.2 cuts a fixed-format line at its 72nd byte),
and a source that is not UTF-8 keeps its bytes on the way to the generated
COBOL.

The core in src/cobalto/lib/, the comments of CobolWriter and the generated
driver (cobalto.driver) have to read the same in fixed and in free format,
because an in-program copy keeps the format of the program under test and
copies the core into it. A line is valid in both formats when columns 1 to
6 are blank, column 7 is blank or holds "*>" (a comment line in fixed
format, a comment in free format), and nothing goes past column 72.

No compiler is needed: the tests read the lines."""
import glob
import os
import re
import unittest

import support  # noqa: F401  (puts src/ on sys.path)
from support import TempDirTestCase, fixed

from cobalto import inprog
from cobalto.cobolgen import SOURCE_ERRORS, CobolWriter, cut, open_source, shown, width
from cobalto.config import LIB_DIR
from cobalto.driver import driver_source
from cobalto.dsl import parse_dsl

MOVE_PIECE = re.compile(r'^\s+MOVE "(?P<part>[^"]*)" TO (?P<target>[A-Z-]+)\((?P<pos>\d+):(?P<len>\d+)\)$')


def pieces(w):
    """(text, position, length) of each MOVE of a literal piece."""
    found = [MOVE_PIECE.match(line) for line in w.lines]
    return [(m.group("part"), int(m.group("pos")), int(m.group("len"))) for m in found if m]


class WidthAndCutTest(unittest.TestCase):
    def test_width_is_the_bytes_in_utf8(self):
        self.assertEqual(width("MUÑOZ"), 6)
        self.assertEqual(width("EXPECT WS-NAME TO BE 'MUÑOZ'"), 29)
        self.assertEqual(width("ASCII only"), 10)

    def test_cut_keeps_a_text_that_fits(self):
        self.assertEqual(cut("MUÑOZ", 6), "MUÑOZ")

    def test_cut_never_splits_a_character(self):
        # "Ñ" takes the bytes 3 and 4: cutting at 3 leaves it out whole
        self.assertEqual(cut("MUÑOZ", 3), "MU")
        self.assertEqual(cut("MUÑOZ", 4), "MUÑ")

    def test_cut_of_characters_of_three_and_four_bytes(self):
        self.assertEqual(cut("€€", 5), "€")
        self.assertEqual(cut("a😀b", 4), "a")
        self.assertEqual(cut("a😀b", 5), "a😀")


class SourceBytesTest(TempDirTestCase):
    """A byte that is not part of a valid UTF-8 character, such as the D1 of
    an Ñ saved in Latin-1, is read as a lone surrogate and written back as
    the same byte."""

    # Latin-1 Ñ, a valid UTF-8 é, a UTF-8 lead byte with nothing after it, FF
    MIXED = b'MOVE "MU\xd1OZ" TO WS-NAME. \xc3\xa9 \xc3 \xff\n'

    def test_every_byte_survives_a_read_and_a_write(self):
        with open_source(self.write_bytes("IN.cbl", self.MIXED)) as fh:
            text = fh.read()
        self.assertIn("MU\udcd1OZ", text)
        with open_source(self.write_bytes("OUT.cbl", b""), "w") as fh:
            fh.write(text)
        self.assertEqual(self.read_bytes("OUT.cbl"), self.MIXED)

    def test_width_counts_a_kept_byte_as_one(self):
        self.assertEqual(width("MU\udcd1OZ"), 5)
        self.assertEqual(width("Ñ\udcd1"), 3)

    def test_cut_keeps_a_kept_byte_that_fits(self):
        self.assertEqual(cut("MU\udcd1OZ", 3), "MU\udcd1")
        self.assertEqual(cut("MU\udcd1OZ", 2), "MU")
        # cutting the UTF-8 of the text and decoding it again would drop
        # the D1, which is not UTF-8, from the middle of the piece
        self.assertEqual(cut("\udcd1O\udcd1Z", 3), "\udcd1O\udcd1")

    def test_cut_still_never_splits_a_character_next_to_a_kept_byte(self):
        self.assertEqual(cut("\udcd1Ñ", 2), "\udcd1")
        self.assertEqual(cut("\udcd1Ñ", 3), "\udcd1Ñ")

    def test_shown_reads_a_kept_byte_as_latin1(self):
        self.assertEqual(shown("MU\udcd1OZ"), "MUÑOZ")
        self.assertEqual(shown("año, \udcd1"), "año, Ñ")
        self.assertEqual(shown("MUÑOZ"), "MUÑOZ")
        self.assertEqual(shown("\udc80\udcff"), "\x80\xff")

    def test_a_line_of_72_columns_with_kept_bytes_fits(self):
        w = CobolWriter()
        line = '           MOVE "MU\udcd1OZ" TO WS-NAME'.ljust(72, ".")
        w.raw(line)
        self.assertEqual(w.lines, [line])

    def test_move_literal_counts_a_kept_byte_as_one(self):
        w = CobolWriter()
        w.move_literal("MU\udcd1OZ", "CBLT-ACT")
        self.assertEqual(pieces(w), [("MU\udcd1OZ", 1, 5)])


class MoveLiteralTest(unittest.TestCase):
    def move(self, text, target="CBLT-MSG"):
        w = CobolWriter()
        w.move_literal(text, target)
        return w

    def test_reference_modification_counts_bytes(self):
        w = self.move("EXPECT WS-NAME TO BE 'MUÑOZ'")
        self.assertEqual(pieces(w), [("EXPECT WS-NAME TO BE 'MUÑOZ'", 1, 29)])

    def test_the_field_is_cleared_first(self):
        self.assertEqual(self.move("MUÑOZ").lines[0].strip(), "MOVE SPACES TO CBLT-MSG")

    def test_empty_text_only_clears_the_field(self):
        self.assertEqual([line.strip() for line in self.move("").lines], ["MOVE SPACES TO CBLT-MSG"])

    def test_pieces_follow_each_other_and_add_up_to_every_byte(self):
        text = "año, señal, ñandú, über, çà, Ωμέγα: cut in bytes"
        found = pieces(self.move(text))
        self.assertGreater(len(found), 1)
        self.assertEqual("".join(part for part, _, _ in found), text)
        pos = 1
        for part, start, length in found:
            with self.subTest(part=part):
                self.assertEqual((start, length), (pos, width(part)))
                pos += length
        self.assertEqual(pos - 1, width(text))

    def test_a_piece_never_ends_inside_a_character(self):
        # 29 ASCII characters and then "Ñ" on the bytes 30 and 31: the first
        # piece of 30 bytes stops before it
        found = pieces(self.move("A" * 29 + "ÑB"))
        self.assertEqual(found, [("A" * 29, 1, 29), ("ÑB", 30, 3)])

    def test_every_line_fits_in_72_bytes(self):
        w = self.move("Ωμέγα " * 10, "CBLT-CASE-NAME")
        self.assertEqual([line for line in w.lines if width(line) > 72], [])

    def test_double_quotes_become_single_quotes(self):
        self.assertEqual(pieces(self.move('say "ñ"')), [("say 'ñ'", 1, 8)])


class LineLimitTest(unittest.TestCase):
    def test_a_line_of_72_characters_and_more_bytes_is_rejected(self):
        line = "           MOVE \"ÑÑ" + "B" * 43 + "\" TO WS-X."
        self.assertEqual((len(line), width(line)), (72, 74))
        with self.assertRaises(ValueError) as caught:
            CobolWriter().raw(line)
        self.assertIn("exceeds 72 columns, counted in bytes", str(caught.exception))

    def test_a_line_of_72_bytes_is_accepted(self):
        w = CobolWriter()
        w.raw("           MOVE \"Ñ" + "B" * 43 + "\" TO WS-X.")
        self.assertEqual(len(w.lines), 1)

    def test_a_comment_is_cut_in_bytes(self):
        w = CobolWriter()
        w.comment("GENERATED BY CBLT from " + "ñ" * 40 + ".cblt")
        self.assertLessEqual(width(w.lines[0]), 72)
        self.assertTrue(w.lines[0].endswith("ñ"))


FREE_PROGRAM = """\
       >>SOURCE FORMAT IS FREE
*> Synthetic program in free format.
IDENTIFICATION DIVISION.
PROGRAM-ID. FREEPRG.
DATA DIVISION.
WORKING-STORAGE SECTION.
01  WS-TOTAL                  PIC 9(5).
PROCEDURE DIVISION.
MAIN-PARA.
    PERFORM ADD-ONE *> inline comment
    STOP RUN.
ADD-ONE.
    ADD 1 TO WS-TOTAL.
"""

FREE_SUITE = """
    TESTSUITE TSTFREE 'Free format'
    PROGRAM FREEPRG

    TESTCASE 'the whole flow'
        RUN
        EXPECT WS-TOTAL TO BE NUMERIC 1

    TESTCASE 'a mocked paragraph'
        MOCK PARAGRAPH ADD-ONE
            MOVE 5 TO WS-TOTAL
        END-MOCK
        RUN
        EXPECT WS-TOTAL TO BE NUMERIC 5
"""


def columns(line):
    """The line as the compiler counts its columns: in bytes."""
    return line.encode("utf-8", SOURCE_ERRORS)


def fixed_comment(line):
    """A "*" in column 7 that is not followed by ">": a comment line only in
    fixed format."""
    return columns(line)[6:7] == b"*" and columns(line)[6:8] != b"*>"


def dual_format_problems(lines):
    """(line number, problem) for each line that is not valid in both
    fixed and free format."""
    problems = []
    for n, line in enumerate(lines, 1):
        if "\t" in line:
            problems.append((n, "tab"))
        if width(line) > 72:
            problems.append((n, f"{width(line)} columns, counted in bytes"))
        if columns(line)[:6].strip():
            problems.append((n, "text in columns 1 to 6"))
        indicator = columns(line)[6:7]
        if indicator not in (b"", b" ") and columns(line)[6:8] != b"*>":
            problems.append((n, f"indicator {indicator!r} in column 7 without '>'"))
    return problems


class CoreTest(unittest.TestCase):
    def test_the_core_is_valid_in_fixed_and_free_format(self):
        files = sorted(glob.glob(os.path.join(LIB_DIR, "*")))
        self.assertTrue(files)
        for path in files:
            with self.subTest(file=os.path.basename(path)):
                with open(path, encoding="utf-8") as fh:
                    self.assertEqual(dual_format_problems(fh.read().splitlines()), [])

    def test_the_core_has_comments(self):
        # the property above holds trivially for a core with no comments
        with open(os.path.join(LIB_DIR, "CBLTLIB.cbl"), encoding="utf-8") as fh:
            self.assertTrue([ln for ln in fh if ln.startswith("      *>")])


class CommentTest(unittest.TestCase):
    def test_a_comment_starts_with_star_greater_than_in_column_7(self):
        w = CobolWriter()
        w.comment("CBLT: a note")
        self.assertEqual(w.lines, ["      *> CBLT: a note"])

    def test_a_long_comment_is_cut_at_column_72(self):
        w = CobolWriter()
        w.comment("x" * 100)
        self.assertEqual(len(w.lines[0]), 72)
        self.assertEqual(dual_format_problems(w.lines), [])


class DriverTest(unittest.TestCase):
    def test_the_driver_is_valid_in_fixed_and_free_format(self):
        for coverage in (False, True):
            with self.subTest(coverage=coverage):
                text = driver_source(["TSTONE", "TSTTWO"], "build/cblt-results.txt", "LINE SEQUENTIAL", coverage)
                self.assertEqual(dual_format_problems(text.splitlines()), [])
                again = driver_source(["TSTONE", "TSTTWO"], "build/cblt-results.txt", "LINE SEQUENTIAL", coverage,
                                      again={"TSTTWO"})
                self.assertEqual(dual_format_problems(again.splitlines()), [])

    def test_the_driver_calls_a_suite_again_only_when_asked(self):
        plain = driver_source(["TSTONE", "TSTTWO"], "build/cblt-results.txt", "LINE SEQUENTIAL", False)
        self.assertNotIn("WS-MORE", plain)
        self.assertEqual(plain, driver_source(["TSTONE", "TSTTWO"], "build/cblt-results.txt", "LINE SEQUENTIAL",
                                              False, again={"TSTOTHER"}))
        lines = [ln.strip() for ln in driver_source(["TSTONE", "TSTTWO"], "build/cblt-results.txt",
                                                    "LINE SEQUENTIAL", False, again={"TSTTWO"}).splitlines()]
        self.assertIn("01  WS-MORE                   PIC X.", lines)
        self.assertIn('CALL "TSTONE" USING CBLT-CTX.', lines)
        call = lines.index('CALL "TSTTWO" USING CBLT-CTX WS-MORE')
        self.assertEqual(lines[call - 2:call + 3],
                         ['MOVE "Y" TO WS-MORE.', 'PERFORM UNTIL WS-MORE = "N"', lines[call], "END-PERFORM.",
                          "PERFORM RUN-END."])


class FreeFormatCopyTest(TempDirTestCase):
    def generate(self, coverage=False):
        prog_path = self.write("FREEPRG.cbl", FREE_PROGRAM)
        suite = parse_dsl(self.write("FREE.cblt", fixed(FREE_SUITE)))
        w, _ = inprog.generate(suite, prog_path, [], with_coverage=coverage)
        return w.lines

    def test_the_copy_keeps_the_free_format_of_the_program(self):
        lines = self.generate()
        self.assertEqual(lines[0], "       >>SOURCE FORMAT IS FREE")
        self.assertIn("IDENTIFICATION DIVISION.", lines)

    def test_what_cobalto_adds_to_the_copy_is_valid_in_free_format(self):
        for coverage in (False, True):
            with self.subTest(coverage=coverage):
                lines = self.generate(coverage)
                self.assertTrue([ln for ln in lines if ln.strip() == "COPY CBLTCTX."])
                # a "*" in column 7 is a comment only in fixed format
                fixed_comments = [ln for ln in lines if fixed_comment(ln)]
                self.assertEqual(fixed_comments, [])
                self.assertTrue([ln for ln in lines if ln.startswith("      *> GENERATED BY CBLT")])


if __name__ == "__main__":
    unittest.main()
