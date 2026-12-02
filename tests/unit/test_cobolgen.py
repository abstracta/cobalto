"""Unit tests for cobalto.cobolgen: the writer of the generated COBOL, which
counts columns and field lengths in bytes (a compiler does: GnuCOBOL 3.2
cuts a fixed-format line at its 72nd byte), and how a source that is not
UTF-8 keeps its bytes on the way to the generated COBOL."""
import re
import unittest

import support  # noqa: F401  (puts src/ on sys.path)
from support import TempDirTestCase

from cobalto.cobolgen import CobolWriter, cut, open_source, shown, width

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


if __name__ == "__main__":
    unittest.main()
