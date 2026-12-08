"""Unit tests for cobalto.cobparse, the COBOL parser.

The programs are small and synthetic, written inline. No compiler is needed.
"""
import glob
import json
import os
import unittest

import support
from support import TempDirTestCase, fixed, line_of, statement, text_of

from cobalto import cobparse
from cobalto.cobolgen import width
from cobalto.cobparse import TERMINATORS, VERBS, ParseError, Program, describe, summary


def card(code, indicator=" ", sequence="", identification=""):
    """One fixed-format line from its areas: sequence (columns 1-6),
    indicator (7), code (8-72, given relative to column 8) and
    identification (73-80). Columns are bytes, as the compiler counts
    them: the sequence is padded to its 6th byte, and the code to its
    72nd."""
    line = sequence + " " * (6 - width(sequence)) + indicator + code
    if identification:
        line += " " * (72 - width(line)) + identification
    return line


def verbs(prog):
    return [st.verb for st in prog.statements]


def names(paragraphs):
    return [p.name for p in paragraphs]


class FixedFormatTest(TempDirTestCase):
    """Columns 1-6, 7, 8-72 and 73-80 of the fixed format."""

    HEAD = [card("IDENTIFICATION DIVISION."),
            card("PROGRAM-ID. CARDS."),
            card("DATA DIVISION."),
            card("WORKING-STORAGE SECTION."),
            card("01  WS-TOTAL                  PIC 9(3)."),
            card("01  WS-MSG                    PIC X(40)."),
            card("PROCEDURE DIVISION."),
            card("MAIN-PARA.")]

    def parse_cards(self, cards, head=None):
        lines = (self.HEAD if head is None else head) + cards
        return Program(self.write("CARDS.cbl", "\n".join(lines) + "\n"))

    def test_sequence_area_is_not_code(self):
        prog = self.parse_cards([card("IDENTIFICATION DIVISION.", sequence="000100"),
                                 card("PROGRAM-ID. CARDS.", sequence="000200"),
                                 card("PROCEDURE DIVISION.", sequence="MOVE01"),
                                 card("MAIN-PARA.", sequence="STOP02"),
                                 card("    GOBACK.", sequence="000500")], head=[])
        self.assertEqual(prog.fmt, "fixed")
        self.assertEqual(prog.program_id, "CARDS")
        self.assertEqual(names(prog.paragraphs), ["MAIN-PARA"])
        self.assertEqual(verbs(prog), ["GOBACK"])

    def test_identification_area_is_not_code(self):
        prog = self.parse_cards([card("    MOVE 1 TO WS-TOTAL.", identification="GOBACK. "),
                                 card("    STOP RUN.", identification="CARD0002")])
        self.assertEqual(verbs(prog), ["MOVE", "STOP"])

    def test_asterisk_in_column_7_is_a_comment(self):
        prog = self.parse_cards([card("    MOVE 1 TO WS-TOTAL.", indicator="*"),
                                 card("    GOBACK.")])
        self.assertEqual(verbs(prog), ["GOBACK"])

    def test_slash_in_column_7_is_a_comment(self):
        prog = self.parse_cards([card("    MOVE 1 TO WS-TOTAL.", indicator="/"),
                                 card("    GOBACK.")])
        self.assertEqual(verbs(prog), ["GOBACK"])

    def test_debugging_line_is_not_code(self):
        prog = self.parse_cards([card('    DISPLAY "trace".', indicator="D"),
                                 card("    GOBACK.")])
        self.assertEqual(verbs(prog), ["GOBACK"])

    def test_inline_comment_ends_the_code_of_the_line(self):
        prog = self.parse_cards([card("    MOVE 1 TO WS-TOTAL *> MOVE 2 TO WS-TOTAL."),
                                 card("    GOBACK.")])
        self.assertEqual(verbs(prog), ["MOVE", "GOBACK"])
        self.assertEqual(text_of(prog, statement(prog, "MOVE")), "MOVE 1 TO WS-TOTAL")

    def test_literal_continues_with_hyphen_in_column_7(self):
        prog = self.parse_cards([card('    MOVE "first half of the te'),
                                 card('    "xt. second half" TO WS-MSG.', indicator="-"),
                                 card("    GOBACK.")])
        self.assertEqual(verbs(prog), ["MOVE", "GOBACK"])
        literals = [t.text for t in prog.tokens if t.kind == "lit"]
        self.assertEqual(literals, ['"first half of the text. second half"'])

    def test_continued_statement_ends_on_the_continuation_line(self):
        prog = self.parse_cards([card('    MOVE "first half of the te'),
                                 card('    "xt. second half" TO WS-MSG.', indicator="-"),
                                 card("    GOBACK.")])
        move = statement(prog, "MOVE")
        self.assertEqual((move.line, move.end_line), (9, 10))

    def test_word_continues_with_hyphen_in_column_7(self):
        prog = self.parse_cards([card("    MOVE 1 TO WS-TO"),
                                 card("        TAL.", indicator="-"),
                                 card("    GOBACK.")])
        self.assertEqual(text_of(prog, statement(prog, "MOVE")), "MOVE 1 TO WS-TOTAL")

    def test_blank_line_inside_a_statement_does_not_end_it(self):
        prog = self.parse_cards([card("    MOVE 1"), "", "      ", card("        TO WS-TOTAL."),
                                 card("    GOBACK.")])
        self.assertEqual(text_of(prog, statement(prog, "MOVE")), "MOVE 1 TO WS-TOTAL")

    def test_tabs_are_expanded_to_eight_columns(self):
        prog = self.parse_cards(["\tIDENTIFICATION DIVISION.", "\tPROGRAM-ID. TABBED.",
                                 "\tPROCEDURE DIVISION.", "\tMAIN-PARA.", "\t    GOBACK."], head=[])
        self.assertEqual(prog.fmt, "fixed")
        self.assertEqual(prog.program_id, "TABBED")
        self.assertEqual(verbs(prog), ["GOBACK"])

    def test_lowercase_source_gives_uppercase_names_and_verbs(self):
        prog = self.parse_cards([card("identification division."), card("program-id. lower."),
                                 card("procedure division."), card("main-para."),
                                 card("    perform other-para."), card("    goback."),
                                 card("other-para."), card("    exit.")], head=[])
        self.assertEqual(prog.program_id, "LOWER")
        self.assertEqual(names(prog.paragraphs), ["MAIN-PARA", "OTHER-PARA"])
        self.assertEqual(verbs(prog), ["PERFORM", "GOBACK", "EXIT"])

    def test_tokens_carry_their_line_and_column(self):
        prog = self.parse_cards([card("    MOVE 1 TO WS-TOTAL.")])
        move = prog.tokens[statement(prog, "MOVE").start]
        self.assertEqual((move.line, move.col, move.end_col), (9, 12, 15))

    def test_identification_area_starts_at_the_73rd_byte(self):
        # 72 bytes and 67 characters: Ñ and Ú take two bytes each, so the
        # compiler reads STOP RUN in columns 73-80 and ignores it
        prog = self.parse_cards([card('    MOVE "AÑO ÑANDÚ ÑOÑO" TO WS-MSG', identification="STOP RUN"),
                                 card("    GOBACK.")])
        self.assertEqual(verbs(prog), ["MOVE", "GOBACK"])
        self.assertEqual(text_of(prog, statement(prog, "MOVE")), 'MOVE "AÑO ÑANDÚ ÑOÑO" TO WS-MSG')

    def test_literal_continued_after_text_outside_ascii_ends_its_line_at_column_72(self):
        # the literal takes the spaces up to column 72, counted in bytes, and
        # not the identification area, which the in-program copy would move
        first = '    MOVE "AÑO ÑANDÚ'
        prog = self.parse_cards([card(first, identification="CARD0009"),
                                 card('    "ÑU" TO WS-MSG.', indicator="-"),
                                 card("    GOBACK.")])
        spaces = " " * (72 - width(" " * 7 + first))
        literals = [t.text for t in prog.tokens if t.kind == "lit"]
        self.assertEqual(literals, ['"AÑO ÑANDÚ' + spaces + 'ÑU"'])

    def test_tokens_after_text_outside_ascii_keep_their_place_in_the_line(self):
        # token columns index the text of the line, in characters, so the
        # in-program copy can cut a line at a token
        prog = self.parse_cards([card('    MOVE "ÑANDÚ" TO WS-MSG', identification="CARD0009")])
        line = prog.line_by_no[9].text
        found = [line[t.col - 1:t.end_col] for t in prog.tokens if t.line == 9]
        self.assertEqual(found, ["MOVE", '"ÑANDÚ"', "TO", "WS-MSG"])

    def test_sequence_area_outside_ascii_takes_its_bytes(self):
        prog = self.parse_cards([card("MAIN-PARA.", sequence="AÑO26"),
                                 card("    ADD 1 TO WS-TOTAL.", sequence="AÑO26"),
                                 card("    ADD 5 TO WS-TOTAL.", indicator="*", sequence="AÑO26"),
                                 card("    GOBACK.", sequence="AÑO26")], head=self.HEAD[:-1])
        self.assertEqual(names(prog.paragraphs), ["MAIN-PARA"])
        self.assertEqual(verbs(prog), ["ADD", "GOBACK"])
        found = [(prog.line_by_no[t.line].text[t.col - 1:t.end_col], t.text) for t in prog.tokens if t.line > 7]
        self.assertEqual([text for text, _ in found], [token for _, token in found])

    def test_physical_lines_keep_their_number_and_kind(self):
        prog = self.parse_cards([card(" a note", indicator="*"), "",
                                 card('    MOVE "ab'), card('    "cd" TO WS-MSG.', indicator="-")])
        self.assertEqual([(ln.no, ln.kind) for ln in prog.lines[8:]],
                         [(9, "comment"), (10, "blank"), (11, "code"), (12, "cont")])


class ClassifyTest(unittest.TestCase):
    """classify(): what each physical line is."""

    def test_code_area_is_columns_8_to_72(self):
        raw = "000100" + " " + "X" * 65 + "IGNORED!"
        self.assertEqual(cobparse.classify(raw, "fixed"), ("code", "X" * 65, 8))

    def test_code_area_ends_at_the_72nd_byte(self):
        # GnuCOBOL 3.2 cuts a fixed-format line at its 72nd byte: 76 bytes
        # in 72 characters leave RUN in the identification area
        code = 'DISPLAY "ÑÑÑÑ"'.ljust(57) + "STOP"
        raw = " " * 7 + code + " RUN"
        self.assertEqual((len(raw), width(raw)), (72, 76))
        self.assertEqual(cobparse.classify(raw, "fixed"), ("code", code, 8))

    def test_a_character_cut_by_column_72_is_not_code(self):
        # its first byte is in column 72 and its second in column 73
        raw = " " * 7 + "X" * 64 + "Ñ" + "ABCDEFG"
        self.assertEqual(cobparse.classify(raw, "fixed"), ("code", "X" * 64, 8))

    def test_sequence_area_is_counted_in_bytes(self):
        # GnuCOBOL 3.2 reads the indicator at the 7th byte: AÑO26 takes the
        # six bytes of the sequence area, so the asterisk makes a comment
        self.assertEqual(width("AÑO26"), 6)
        self.assertEqual(cobparse.classify("AÑO26*    ADD 5 TO WS-A", "fixed")[0], "comment")

    def test_code_area_starts_at_the_8th_byte(self):
        # a name in Area A after a sequence area outside ASCII: the code
        # column is a position in the text, 7 here, so tokens index the line
        self.assertEqual(cobparse.classify("AÑO26 MAIN-PARA.", "fixed"), ("code", "MAIN-PARA.", 7))

    def test_the_character_that_holds_the_7th_byte_is_the_indicator(self):
        # the compiler rejects it (invalid indicator), and so it is read like
        # any other indicator that is not one of COBOL's: as code
        for raw, expected in (("AAAAAÑ    DISPLAY 'D'", ("code", "    DISPLAY 'D'", 7)),
                              ("AAAAAAÑ   DISPLAY 'E'", ("code", "   DISPLAY 'E'", 8))):
            with self.subTest(raw=raw):
                self.assertEqual(cobparse.classify(raw, "fixed"), expected)

    def test_line_shorter_than_the_indicator_is_blank(self):
        self.assertEqual(cobparse.classify("00010", "fixed")[0], "blank")

    def test_line_with_only_a_sequence_number_is_blank(self):
        self.assertEqual(cobparse.classify("000100   ", "fixed")[0], "blank")

    def test_compiler_directive_is_not_code(self):
        self.assertEqual(cobparse.classify("       >>SOURCE FORMAT IS FIXED", "fixed")[0], "directive")

    def test_free_format_comment(self):
        self.assertEqual(cobparse.classify("   *> a note", "free")[0], "comment")

    def test_free_format_code_keeps_the_whole_line(self):
        raw = "MOVE 1 TO WS-A" + " " * 70 + "MOVE 2 TO WS-B."
        self.assertEqual(cobparse.classify(raw, "free"), ("code", raw, 1))


class UnknownIndicatorTest(TempDirTestCase):
    """unknown_indicator() and Program.unknown_indicators: a character in
    column 7 of a fixed-format line that is not an indicator the parser
    knows. GnuCOBOL 3.2 rejects each of them ("invalid indicator"), and a
    copy that rewrites the line does not keep it."""

    def test_the_indicators_the_parser_knows(self):
        for raw in (card("ADD 1 TO WS-A."), card("a comment", "*"), card("a new page", "/"),
                    card('"A CONTINUED LITERAL"', "-"), card("DISPLAY WS-A", "D"), card("DISPLAY WS-A", "d"),
                    '      $SET SOURCEFORMAT"FIXED"', '      >>D DISPLAY "DEBUG"', "      \tADD 1 TO WS-A.",
                    "000100", "00010", ""):
            with self.subTest(raw=raw):
                self.assertIsNone(cobparse.unknown_indicator(raw))

    def test_any_other_character_is_shown_quoted(self):
        self.assertEqual(cobparse.unknown_indicator(card("ADD 1 TO WS-A.", "X")), "'X'")
        self.assertEqual(cobparse.unknown_indicator("      X"), "'X'")
        # a directive starts with two: one alone is not an indicator
        self.assertEqual(cobparse.unknown_indicator(card(" ADD 1 TO WS-A.", ">")), "'>'")

    def test_a_byte_outside_printable_ascii_is_shown_in_hexadecimal(self):
        self.assertEqual(cobparse.unknown_indicator(card("ADD 1 TO WS-A.", "\f")), "X'0C'")
        # the D1 of a Latin-1 Ñ, kept as a surrogate by load_lines
        self.assertEqual(cobparse.unknown_indicator(card("ADD 1 TO WS-A.", "\udcd1")), "X'D1'")

    def test_column_7_is_the_7th_byte(self):
        # Ñ takes bytes 6 and 7 in UTF-8 (C3 91): the compiler reads 91 as the indicator
        self.assertEqual(cobparse.unknown_indicator("AAAAAÑ   ADD 1 TO WS-A."), "X'91'")
        # AÑO26 is six bytes in five characters: the indicator is the byte after them
        self.assertIsNone(cobparse.unknown_indicator("AÑO26    ADD 1 TO WS-A."))
        self.assertIsNone(cobparse.unknown_indicator("AÑO26*   A COMMENT"))
        self.assertEqual(cobparse.unknown_indicator("AÑO26X   ADD 1 TO WS-A."), "'X'")

    def odd_program(self, copy_indicator=" "):
        self.write("ITEMS.cpy", card("05  ITEM-CODE             PIC X(4).", "Y") + "\n")
        return self.write("ODD.cbl", "\n".join([
            card("IDENTIFICATION DIVISION."), card("PROGRAM-ID. ODD."), card("DATA DIVISION."),
            card("WORKING-STORAGE SECTION."), card("01  WS-ITEM."), card("    COPY ITEMS.", copy_indicator),
            card("PROCEDURE DIVISION."), card("MAIN-PARA."), card("    GOBACK.", "X")]) + "\n")

    def test_a_program_lists_each_with_its_file_and_line(self):
        """The lines of the file come first, then those of each copybook
        as it is expanded."""
        path = self.odd_program()
        expected = [(path, 9, "'X'"), (os.path.join(self.tmp, "ITEMS.cpy"), 1, "'Y'")]
        self.assertEqual(Program(path).unknown_indicators, expected)
        self.assertEqual(cobparse.unknown_indicators(path), expected)

    def test_the_line_of_a_copy_statement_counts(self):
        # the copies hold the copybook in its place, so they never hold this line
        path = self.odd_program(copy_indicator="Z")
        self.assertIn((path, 6, "'Z'"), Program(path).unknown_indicators)

    def test_a_program_without_them_has_none(self):
        self.assertEqual(Program(self.write("OK.cbl", fixed(support.program_text("""
            * a comment
            / a new page
            MAIN-PARA.
                DISPLAY "SPLIT
            -       " LITERAL"
                GOBACK.
        """)))).unknown_indicators, [])

    def test_free_format_has_no_indicator_column(self):
        # column 7 of PROGRAM-ID is M
        path = self.write("FREE.cbl", ">>SOURCE FORMAT IS FREE\nIDENTIFICATION DIVISION.\n"
                                      "PROGRAM-ID. FREEPROG.\nPROCEDURE DIVISION.\nGOBACK.\n")
        self.assertEqual(Program(path).unknown_indicators, [])
        self.assertEqual(cobparse.unknown_indicators(path), [])

    def test_the_example_programs_have_none(self):
        for path in sorted(glob.glob(os.path.join(support.EXAMPLES, "src", "*.cbl"))):
            with self.subTest(program=os.path.basename(path)):
                self.assertEqual(cobparse.unknown_indicators(path, [os.path.join(support.EXAMPLES, "src")]), [])


class FormatDetectionTest(TempDirTestCase):
    def test_source_format_free_directive(self):
        self.assertEqual(cobparse.detect_format([">>SOURCE FORMAT IS FREE", "IDENTIFICATION DIVISION."]), "free")

    def test_source_format_fixed_directive_wins_over_the_layout(self):
        self.assertEqual(cobparse.detect_format(["       >>SOURCE FORMAT IS FIXED", "IDENTIFICATION DIVISION."]),
                         "fixed")

    def test_identification_division_in_area_a_means_fixed(self):
        self.assertEqual(cobparse.detect_format(["000100 IDENTIFICATION DIVISION."]), "fixed")

    def test_identification_division_at_the_margin_means_free(self):
        self.assertEqual(cobparse.detect_format(["*> header", "identification division."]), "free")

    def test_source_without_clues_is_fixed(self):
        self.assertEqual(cobparse.detect_format(["       01  WS-A PIC X."]), "fixed")

    def test_free_format_program_is_parsed(self):
        path = self.write("FREE.cbl", "\n".join([
            ">>SOURCE FORMAT IS FREE",
            "IDENTIFICATION DIVISION.",
            "PROGRAM-ID. FREEFMT.",
            "*> a comment line",
            "DATA DIVISION.",
            "WORKING-STORAGE SECTION.",
            "01 WS-A PIC 9(3). *> trailing comment",
            "PROCEDURE DIVISION.",
            "MAIN-PARA.",
            "    MOVE 1 TO WS-A *> MOVE 2 TO WS-A",
            '    DISPLAY "a line that runs past column seventy-two of the source file" WS-A',
            "    GOBACK."]) + "\n")
        prog = Program(path)
        self.assertEqual(prog.fmt, "free")
        self.assertEqual(prog.program_id, "FREEFMT")
        self.assertEqual(verbs(prog), ["MOVE", "DISPLAY", "GOBACK"])
        self.assertEqual(text_of(prog, statement(prog, "DISPLAY")),
                         'DISPLAY "a line that runs past column seventy-two of the source file" WS-A')


# A free-format program that joins literals with & (COBOL 2002) over
# several lines, in a MOVE and in the FROM of a WRITE.
FREE_AMPERSAND = "\n".join([
    "       >>SOURCE FORMAT IS FREE",
    "*> Synthetic program in free format: literals joined with &.",
    "IDENTIFICATION DIVISION.",
    "PROGRAM-ID. AMPFREE.",
    "ENVIRONMENT DIVISION.",
    "INPUT-OUTPUT SECTION.",
    "FILE-CONTROL.",
    '    SELECT OUT-FILE ASSIGN TO "out" & ".dat".',
    "DATA DIVISION.",
    "FILE SECTION.",
    "FD  OUT-FILE.",
    "01  OUT-REC                   PIC X(20).",
    "WORKING-STORAGE SECTION.",
    "01  WS-NOTE                   PIC X(20).",
    "PROCEDURE DIVISION.",
    "MAIN-PARA.",
    '    MOVE "AB" &',
    '         "CD" TO WS-NOTE',
    '    WRITE OUT-REC FROM "HEADER " &',
    '                       "LINE"',
    "    GOBACK."]) + "\n"


class AmpersandTest(TempDirTestCase):
    """Literals joined with &: each literal and each & is a token of its
    own, and a statement that joins them over several lines keeps its
    extent, in free and in fixed format."""

    def test_each_literal_and_each_ampersand_is_a_token(self):
        prog = Program(self.write("AMPFREE.cbl", FREE_AMPERSAND))
        self.assertEqual(prog.fmt, "free")
        self.assertEqual(verbs(prog), ["MOVE", "WRITE", "GOBACK"])
        st = statement(prog, "MOVE")
        self.assertEqual(text_of(prog, st), 'MOVE "AB" & "CD" TO WS-NOTE')
        self.assertEqual([prog.tokens[j].kind for j in range(st.start + 1, st.start + 4)], ["lit", "sep", "lit"])
        self.assertEqual((st.line, st.end_line), (17, 18))

    def test_write_from_keeps_the_tokens_of_the_joined_literal(self):
        prog = Program(self.write("AMPFREE.cbl", FREE_AMPERSAND))
        found = [d for _, _, op, d in prog.file_sites() if op == "WRITE"]
        self.assertEqual(found, [{"record": "OUT-REC", "from": ['"HEADER "', "&", '"LINE"']}])

    def test_fixed_format_reads_them_the_same_way(self):
        prog, _ = self.parse("""
            IDENTIFICATION DIVISION.
            PROGRAM-ID. AMPFIX.
            DATA DIVISION.
            WORKING-STORAGE SECTION.
            01  WS-NOTE                   PIC X(20).
            PROCEDURE DIVISION.
            MAIN-PARA.
                MOVE "AB" &
                     "CD" TO WS-NOTE
                GOBACK.
        """)
        self.assertEqual(verbs(prog), ["MOVE", "GOBACK"])
        self.assertEqual(text_of(prog, statement(prog, "MOVE")), 'MOVE "AB" & "CD" TO WS-NOTE')


INVENTORY = """
    IDENTIFICATION DIVISION.
    PROGRAM-ID. INVENTRY.
    ENVIRONMENT DIVISION.
    CONFIGURATION SECTION.
    INPUT-OUTPUT SECTION.
    FILE-CONTROL.
        SELECT STOCK-FILE ASSIGN TO "stock.dat"
            ORGANIZATION IS INDEXED
            RECORD KEY IS STOCK-KEY
            FILE STATUS IS WS-STOCK-FS.
        SELECT OPTIONAL REPORT-FILE ASSIGN TO "report.txt"
            FILE STATUS WS-REPORT-FS.
        SELECT AUDIT-FILE ASSIGN TO "audit.dat".
    DATA DIVISION.
    FILE SECTION.
    FD  STOCK-FILE.
    01  STOCK-REC.
        05  STOCK-KEY             PIC X(4).
        05  FILLER                PIC X(16).
    01  STOCK-ALT-REC             PIC X(20).
    FD  REPORT-FILE.
    01  REPORT-REC                PIC X(80).
    FD  AUDIT-FILE.
    01  AUDIT-REC                 PIC X(40).
    WORKING-STORAGE SECTION.
    01  WS-STOCK-FS               PIC XX.
    01  WS-REPORT-FS              PIC XX.
    77  WS-COUNT                  PIC 9(3) VALUE ZERO.
    01  WS-FLAG                   PIC X.
        88  WS-DONE               VALUE "Y".
    01  WS-LINE                   PIC X(80).
    01  FILLER                    PIC X.
    01                            PIC X.
    LINKAGE SECTION.
    01  LN-KEY                    PIC X(4).
    01  LN-QTY                    PIC 9(4).
    PROCEDURE DIVISION USING LN-KEY BY REFERENCE LN-QTY.
    MAIN-LOGIC SECTION.
    0000-START.
        OPEN I-O STOCK-FILE OUTPUT REPORT-FILE AUDIT-FILE.
        PERFORM 1000-READ.
        CLOSE STOCK-FILE REPORT-FILE.
        GOBACK.
    FILE-WORK SECTION.
        MOVE ZERO TO WS-COUNT.
    1000-READ.
        READ STOCK-FILE INTO WS-LINE
            INVALID KEY SET WS-DONE TO TRUE
            NOT INVALID KEY ADD 1 TO WS-COUNT
        END-READ.
        WRITE REPORT-REC FROM WS-LINE AFTER ADVANCING 1 LINE.
        REWRITE STOCK-REC.
        START STOCK-FILE KEY IS >= STOCK-KEY.
        DELETE STOCK-FILE RECORD.
        WRITE WS-LINE.
    1000-EXIT.
        EXIT.
    END PROGRAM INVENTRY.
"""


class ProgramStructureTest(TempDirTestCase):
    """Divisions, sections, data items, files and the PROCEDURE DIVISION header."""

    def setUp(self):
        super().setUp()
        self.prog, self.src = self.parse(INVENTORY)

    def line(self, fragment):
        return line_of(self.src, fragment)

    def test_program_id(self):
        self.assertEqual(self.prog.program_id, "INVENTRY")

    def test_divisions_with_the_line_of_their_header(self):
        found = {name: self.prog.tokens[i].line for name, i in self.prog.divisions.items()}
        self.assertEqual(found, {"IDENTIFICATION": 1,
                                 "ENVIRONMENT": self.line("ENVIRONMENT DIVISION"),
                                 "DATA": self.line("DATA DIVISION"),
                                 "PROCEDURE": self.line("PROCEDURE DIVISION")})

    def test_sections_of_the_environment_and_data_divisions(self):
        self.assertEqual(list(self.prog.sections),
                         [("ENVIRONMENT", "CONFIGURATION"), ("ENVIRONMENT", "INPUT-OUTPUT"),
                          ("DATA", "FILE"), ("DATA", "WORKING-STORAGE"), ("DATA", "LINKAGE")])

    def test_data_items_have_level_name_and_section(self):
        items = {d.name: (d.level, d.section) for d in self.prog.data_items if d.name}
        self.assertEqual(items["WS-COUNT"], (77, "WORKING-STORAGE"))
        self.assertEqual(items["WS-DONE"], (88, "WORKING-STORAGE"))
        self.assertEqual(items["STOCK-KEY"], (5, "FILE"))
        self.assertEqual(items["LN-QTY"], (1, "LINKAGE"))

    def test_data_item_knows_its_line(self):
        item = next(d for d in self.prog.data_items if d.name == "WS-COUNT")
        self.assertEqual(item.line, self.line("77  WS-COUNT"))

    def test_item_without_a_name_is_kept_with_no_name(self):
        unnamed = [d for d in self.prog.data_items if d.name is None]
        self.assertEqual([(d.level, d.section) for d in unnamed], [(1, "WORKING-STORAGE")])

    def test_select_records_the_file_status_field(self):
        self.assertEqual(self.prog.files["STOCK-FILE"]["status"], "WS-STOCK-FS")

    def test_file_status_without_is(self):
        self.assertEqual(self.prog.files["REPORT-FILE"]["status"], "WS-REPORT-FS")

    def test_select_without_file_status(self):
        self.assertIsNone(self.prog.files["AUDIT-FILE"]["status"])

    def test_select_records_the_organization(self):
        self.assertEqual(self.prog.files["STOCK-FILE"]["org"], "INDEXED")

    def test_select_optional_is_named_after_the_file(self):
        self.assertIn("REPORT-FILE", self.prog.files)
        self.assertNotIn("OPTIONAL", self.prog.files)

    def test_fd_collects_its_level_01_records(self):
        self.assertEqual(self.prog.files["STOCK-FILE"]["records"], ["STOCK-REC", "STOCK-ALT-REC"])
        self.assertEqual(self.prog.files["REPORT-FILE"]["records"], ["REPORT-REC"])

    def test_file_of_record_is_case_insensitive(self):
        self.assertEqual(self.prog.file_of_record("stock-alt-rec"), "STOCK-FILE")

    def test_file_of_record_of_a_working_storage_item_is_none(self):
        self.assertIsNone(self.prog.file_of_record("WS-LINE"))

    def test_procedure_using_lists_only_the_parameters(self):
        using = [self.prog.tokens[i].text for i in self.prog.procedure_using]
        self.assertEqual(using, ["LN-KEY", "LN-QTY"])

    def test_end_program_is_recorded(self):
        self.assertEqual([name for name, _, _ in self.prog.end_programs], ["INVENTRY"])
        self.assertFalse(self.prog.nested)

    def test_end_program_is_not_a_paragraph_or_statement(self):
        self.assertNotIn("END", names(self.prog.paragraphs))
        last = max(self.prog.statements, key=lambda st: st.end)
        self.assertEqual(text_of(self.prog, last), "EXIT")


class ProcedureHeaderTest(TempDirTestCase):
    def test_procedure_division_without_using(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                GOBACK.
        """)
        self.assertEqual(prog.procedure_using, [])

    def test_using_by_value_and_by_content_list_only_the_parameters(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                GOBACK.
        """, using="BY VALUE WS-A BY CONTENT WS-B")
        self.assertEqual([prog.tokens[i].text for i in prog.procedure_using], ["WS-A", "WS-B"])

    def test_program_without_procedure_division(self):
        prog, _ = self.parse("""
            IDENTIFICATION DIVISION.
            PROGRAM-ID. DATAONLY.
            DATA DIVISION.
            WORKING-STORAGE SECTION.
            01  WS-A                      PIC 9.
        """)
        self.assertIsNone(prog.procedure_tok)
        self.assertEqual(prog.paragraphs, [])
        self.assertEqual(prog.statements, [])
        self.assertEqual([d.name for d in prog.data_items], ["WS-A"])

    def test_empty_source(self):
        prog = Program(self.write("EMPTY.cbl", ""))
        self.assertIsNone(prog.program_id)
        self.assertEqual(prog.tokens, [])

    def test_second_program_in_the_file_marks_it_as_nested(self):
        prog, _ = self.parse("""
            IDENTIFICATION DIVISION.
            PROGRAM-ID. FIRST.
            PROCEDURE DIVISION.
            FIRST-PARA.
                GOBACK.
            END PROGRAM FIRST.
            IDENTIFICATION DIVISION.
            PROGRAM-ID. SECOND.
            PROCEDURE DIVISION.
            SECOND-PARA.
                STOP RUN.
            END PROGRAM SECOND.
        """)
        self.assertTrue(prog.nested)
        self.assertEqual(prog.program_id, "FIRST")

    def test_body_of_the_first_program_stops_at_its_end_program(self):
        prog, _ = self.parse("""
            IDENTIFICATION DIVISION.
            PROGRAM-ID. FIRST.
            PROCEDURE DIVISION.
            FIRST-PARA.
                GOBACK.
            END PROGRAM FIRST.
            IDENTIFICATION DIVISION.
            PROGRAM-ID. SECOND.
            PROCEDURE DIVISION.
            SECOND-PARA.
                STOP RUN.
            END PROGRAM SECOND.
        """)
        self.assertEqual(names(prog.paragraphs), ["FIRST-PARA"])
        self.assertEqual(verbs(prog), ["GOBACK"])

    def test_declaratives_are_kept_out_of_the_body(self):
        prog, src = self.parse("""
            IDENTIFICATION DIVISION.
            PROGRAM-ID. DECL.
            ENVIRONMENT DIVISION.
            INPUT-OUTPUT SECTION.
            FILE-CONTROL.
                SELECT IN-FILE ASSIGN TO "in.dat".
            DATA DIVISION.
            FILE SECTION.
            FD  IN-FILE.
            01  IN-REC                    PIC X(20).
            PROCEDURE DIVISION.
            DECLARATIVES.
            IO-ERROR SECTION.
                USE AFTER STANDARD ERROR PROCEDURE ON IN-FILE.
            IO-ERROR-PARA.
                DISPLAY "input error".
            END DECLARATIVES.
            MAIN-PARA.
                GOBACK.
        """)
        self.assertEqual(names(prog.paragraphs), ["MAIN-PARA"])
        self.assertEqual(verbs(prog), ["GOBACK"])
        first, end = prog.declaratives
        self.assertEqual(prog.tokens[first].line, line_of(src, "       DECLARATIVES."))
        self.assertEqual(end, prog.body_begin)
        self.assertEqual(prog.tokens[prog.body_begin].text, "MAIN-PARA")


    def test_the_sections_paragraphs_and_statements_of_the_declaratives_are_kept_apart(self):
        # the copy rewrites their stops (#85), and nothing else reads them
        prog, src = self.parse("""
            IDENTIFICATION DIVISION.
            PROGRAM-ID. DECL.
            ENVIRONMENT DIVISION.
            INPUT-OUTPUT SECTION.
            FILE-CONTROL.
                SELECT IN-FILE ASSIGN TO "in.dat".
            DATA DIVISION.
            FILE SECTION.
            FD  IN-FILE.
            01  IN-REC                    PIC X(20).
            PROCEDURE DIVISION.
            DECLARATIVES.
            IO-ERROR SECTION.
                USE AFTER STANDARD ERROR PROCEDURE ON INPUT.
                DISPLAY "input error".
            IO-ERROR-PARA.
                IF IN-REC = SPACES
                    GOBACK
                END-IF
                DISPLAY "goes on".
            END DECLARATIVES.
            MAIN-PARA.
                OPEN INPUT IN-FILE
                GOBACK.
        """)
        self.assertEqual([(pg.name, pg.is_section, pg.section) for pg in prog.decl_paragraphs],
                         [("IO-ERROR", True, "IO-ERROR"), ("IO-ERROR-PARA", False, "IO-ERROR")])
        goback = [n for n, ln in enumerate(src.splitlines(), 1) if ln.strip() == "GOBACK"]
        self.assertEqual(len(goback), 1)
        self.assertEqual([(st.verb, st.line) for st in prog.decl_statements],
                         [("DISPLAY", line_of(src, 'DISPLAY "input error"')), ("IF", line_of(src, "IF IN-REC")),
                          ("GOBACK", goback[0]), ("DISPLAY", line_of(src, 'DISPLAY "goes on"'))])
        section, para = prog.decl_paragraphs
        self.assertEqual((section.body_end, para.header), (para.header, para.header))
        self.assertEqual(prog.tokens[para.body_end].text.upper(), "END")
        # the body is as it was
        self.assertEqual(names(prog.paragraphs), ["MAIN-PARA"])
        self.assertEqual(verbs(prog), ["OPEN", "GOBACK"])


class ParagraphTest(TempDirTestCase):
    def test_paragraph_runs_from_its_header_to_its_last_statement(self):
        prog, src = self.parse_body("""
            FIRST-PARA.
                MOVE 1 TO WS-A.
                MOVE 2 TO WS-B.
            * a note between the paragraphs

            SECOND-PARA.
                GOBACK.
        """)
        first = prog.paragraph("FIRST-PARA")
        self.assertEqual((first.line, first.end_line),
                         (line_of(src, "FIRST-PARA."), line_of(src, "MOVE 2 TO WS-B")))

    def test_last_paragraph_ends_with_the_program(self):
        prog, src = self.parse_body("""
            FIRST-PARA.
                MOVE 1 TO WS-A.
            SECOND-PARA.
                MOVE 2 TO WS-B.
                GOBACK.
        """)
        second = prog.paragraph("SECOND-PARA")
        self.assertEqual((second.line, second.end_line),
                         (line_of(src, "SECOND-PARA."), line_of(src, "GOBACK.")))

    def test_paragraph_lookup_ignores_case(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                GOBACK.
        """)
        self.assertIs(prog.paragraph("main-para"), prog.paragraphs[0])

    def test_paragraph_lookup_of_an_unknown_name_is_none(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                GOBACK.
        """)
        self.assertIsNone(prog.paragraph("NO-SUCH-PARA"))

    def test_paragraph_names_can_start_with_digits_or_be_numeric(self):
        prog, _ = self.parse_body("""
            1000-START.
                PERFORM 2000.
                GOBACK.
            2000.
                MOVE 1 TO WS-A.
        """)
        self.assertEqual(names(prog.paragraphs), ["1000-START", "2000"])

    def test_statements_fall_inside_the_token_range_of_their_paragraph(self):
        prog, _ = self.parse_body("""
            FIRST-PARA.
                MOVE 1 TO WS-A.
            SECOND-PARA.
                MOVE 2 TO WS-B.
                GOBACK.
        """)
        second = prog.paragraph("SECOND-PARA")
        inside = prog.statements_in(second.body_start, second.body_end)
        self.assertEqual([text_of(prog, st) for st in inside], ["MOVE 2 TO WS-B", "GOBACK"])

    def test_program_without_sections(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                GOBACK.
        """)
        self.assertFalse(prog.has_sections)
        self.assertIsNone(prog.paragraphs[0].section)

    def test_sections_are_listed_with_their_paragraphs_and_flagged(self):
        prog, _ = self.parse(INVENTORY)
        self.assertTrue(prog.has_sections)
        self.assertEqual([(p.name, bool(p.is_section)) for p in prog.paragraphs],
                         [("MAIN-LOGIC", True), ("0000-START", False), ("FILE-WORK", True),
                          ("1000-READ", False), ("1000-EXIT", False)])

    def test_paragraph_knows_its_section(self):
        prog, _ = self.parse(INVENTORY)
        self.assertEqual(prog.paragraph("0000-START").section, "MAIN-LOGIC")
        self.assertEqual(prog.paragraph("1000-EXIT").section, "FILE-WORK")

    def test_statements_right_after_a_section_header_belong_to_the_section(self):
        prog, src = self.parse(INVENTORY)
        section = prog.paragraph("FILE-WORK")
        inside = prog.statements_in(section.body_start, section.body_end)
        self.assertEqual([text_of(prog, st) for st in inside], ["MOVE ZERO TO WS-COUNT"])
        self.assertEqual((section.line, section.end_line),
                         (line_of(src, "FILE-WORK SECTION."), line_of(src, "MOVE ZERO TO WS-COUNT")))

    def test_statements_before_the_first_paragraph_are_parsed(self):
        prog, _ = self.parse_body("""
                MOVE 1 TO WS-A.
            LATER-PARA.
                GOBACK.
        """)
        self.assertEqual(verbs(prog), ["MOVE", "GOBACK"])
        self.assertEqual(names(prog.paragraphs), ["LATER-PARA"])


class StatementTest(TempDirTestCase):
    """Extent of each statement: closed by a period or by END-xxx."""

    def test_each_statement_of_a_sentence_is_recorded(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                MOVE 1 TO WS-A
                ADD 1 TO WS-B
                GOBACK.
        """)
        self.assertEqual([text_of(prog, st) for st in prog.statements],
                         ["MOVE 1 TO WS-A", "ADD 1 TO WS-B", "GOBACK"])

    def test_statement_spans_the_lines_it_is_written_on(self):
        prog, src = self.parse_body("""
            MAIN-PARA.
                COMPUTE WS-A =
                    WS-B * 2
                    + WS-C.
                GOBACK.
        """)
        compute = statement(prog, "COMPUTE")
        self.assertEqual((compute.line, compute.end_line),
                         (line_of(src, "COMPUTE WS-A"), line_of(src, "+ WS-C.")))

    def test_period_is_not_part_of_the_statement(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                MOVE 1 TO WS-A.
        """)
        move = statement(prog, "MOVE")
        self.assertEqual(prog.tokens[move.end - 1].text, "WS-A")
        self.assertEqual(prog.tokens[move.end].text, ".")

    def test_two_word_statements_keep_their_second_word(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                GO TO LAST-PARA.
            LAST-PARA.
                EXIT PROGRAM.
                STOP RUN.
        """)
        self.assertEqual([text_of(prog, st) for st in prog.statements],
                         ["GO TO LAST-PARA", "EXIT PROGRAM", "STOP RUN"])

    def test_if_closed_by_a_period_is_not_terminated(self):
        prog, src = self.parse_body("""
            MAIN-PARA.
                IF WS-A = 1
                    MOVE 1 TO WS-B
                ELSE
                    MOVE 2 TO WS-B.
                MOVE 9 TO WS-C.
        """)
        st = statement(prog, "IF")
        self.assertFalse(st.terminated)
        self.assertTrue(st.needs_terminator())
        self.assertEqual((st.line, st.end_line), (line_of(src, "IF WS-A = 1"), line_of(src, "MOVE 2 TO WS-B.")))

    def test_if_closed_by_end_if_is_terminated(self):
        prog, src = self.parse_body("""
            MAIN-PARA.
                IF WS-A = 1
                    MOVE 1 TO WS-B
                END-IF
                MOVE 9 TO WS-C.
        """)
        st = statement(prog, "IF")
        self.assertTrue(st.terminated)
        self.assertFalse(st.needs_terminator())
        self.assertEqual(prog.tokens[st.end - 1].text, "END-IF")
        self.assertEqual(st.end_line, line_of(src, "END-IF"))

    def test_statement_after_end_if_is_outside_the_if(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                IF WS-A = 1
                    MOVE 1 TO WS-B
                END-IF
                MOVE 9 TO WS-C.
        """)
        inner = prog.statements_in(statement(prog, "IF").start + 1, statement(prog, "IF").end)
        self.assertEqual([text_of(prog, st) for st in inner], ["MOVE 1 TO WS-B"])

    def test_period_closes_every_open_if(self):
        prog, src = self.parse_body("""
            MAIN-PARA.
                IF WS-A = 1
                    IF WS-B = 2
                        MOVE 3 TO WS-C.
                MOVE 9 TO WS-C.
        """)
        outer, inner = statement(prog, "IF", 0), statement(prog, "IF", 1)
        last = line_of(src, "MOVE 3 TO WS-C.")
        self.assertEqual((outer.end_line, inner.end_line), (last, last))
        self.assertEqual(statement(prog, "MOVE", 1).depth, 0)

    def test_else_belongs_to_the_nearest_open_if(self):
        prog, src = self.parse_body("""
            MAIN-PARA.
                IF WS-A = 1
                    IF WS-B = 2
                        MOVE 1 TO WS-C
                    ELSE
                        MOVE 2 TO WS-C
                    END-IF
                    MOVE 3 TO WS-C
                END-IF.
        """)
        inner = statement(prog, "IF", 1)
        self.assertEqual(text_of(prog, inner),
                         "IF WS-B = 2 MOVE 1 TO WS-C ELSE MOVE 2 TO WS-C END-IF")

    def test_else_if_chain_closed_by_one_period(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                IF WS-A = 1 MOVE 1 TO WS-B
                ELSE IF WS-A = 2 MOVE 2 TO WS-B
                ELSE MOVE 3 TO WS-B.
                GOBACK.
        """)
        outer, inner = statement(prog, "IF", 0), statement(prog, "IF", 1)
        self.assertEqual(text_of(prog, inner), "IF WS-A = 2 MOVE 2 TO WS-B ELSE MOVE 3 TO WS-B")
        self.assertEqual(outer.end, inner.end)
        self.assertEqual(statement(prog, "GOBACK").depth, 0)

    def test_nesting_depth_of_statements(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                IF WS-A = 1
                    IF WS-B = 2
                        MOVE 3 TO WS-C
                    END-IF
                END-IF
                GOBACK.
        """)
        self.assertEqual([(st.verb, st.depth) for st in prog.statements],
                         [("IF", 0), ("IF", 1), ("MOVE", 2), ("GOBACK", 0)])

    def test_next_sentence_is_part_of_the_if_and_not_a_statement(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                IF WS-A = 1 NEXT SENTENCE ELSE MOVE 2 TO WS-B.
                GOBACK.
        """)
        self.assertEqual(verbs(prog), ["IF", "MOVE", "GOBACK"])
        self.assertEqual(text_of(prog, statement(prog, "IF")),
                         "IF WS-A = 1 NEXT SENTENCE ELSE MOVE 2 TO WS-B")

    def test_evaluate_contains_the_statements_of_its_whens(self):
        prog, src = self.parse_body("""
            MAIN-PARA.
                EVALUATE WS-A
                    WHEN 1
                        MOVE 1 TO WS-B
                    WHEN 2 THRU 5
                        MOVE 2 TO WS-B
                        ADD 1 TO WS-C
                    WHEN OTHER
                        CONTINUE
                END-EVALUATE
                GOBACK.
        """)
        ev = statement(prog, "EVALUATE")
        self.assertTrue(ev.terminated)
        self.assertEqual((ev.line, ev.end_line), (line_of(src, "EVALUATE WS-A"), line_of(src, "END-EVALUATE")))
        inner = prog.statements_in(ev.start + 1, ev.end)
        self.assertEqual([st.verb for st in inner], ["MOVE", "MOVE", "ADD", "CONTINUE"])

    def test_evaluate_closed_by_a_period_needs_its_terminator(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                EVALUATE TRUE
                    WHEN WS-A = 1 MOVE 1 TO WS-B
                    WHEN OTHER MOVE 2 TO WS-B.
                GOBACK.
        """)
        ev = statement(prog, "EVALUATE")
        self.assertFalse(ev.terminated)
        self.assertTrue(ev.needs_terminator())
        self.assertEqual(ev.terminator(), "END-EVALUATE")

    def test_evaluate_nested_in_evaluate_and_if(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                EVALUATE TRUE
                    WHEN WS-A = 1
                        EVALUATE WS-B
                            WHEN 1 MOVE 1 TO WS-C
                            WHEN OTHER CONTINUE
                        END-EVALUATE
                    WHEN OTHER
                        IF WS-B = 2 MOVE 3 TO WS-C END-IF
                END-EVALUATE.
        """)
        self.assertEqual([(st.verb, st.depth) for st in prog.statements],
                         [("EVALUATE", 0), ("EVALUATE", 1), ("MOVE", 2), ("CONTINUE", 2),
                          ("IF", 1), ("MOVE", 2)])
        self.assertEqual(text_of(prog, statement(prog, "EVALUATE", 1)),
                         "EVALUATE WS-B WHEN 1 MOVE 1 TO WS-C WHEN OTHER CONTINUE END-EVALUATE")

    def test_search_with_at_end_and_when(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                SEARCH WS-ENTRY
                    AT END MOVE 0 TO WS-A
                    WHEN WS-ENTRY(WS-IX) = 1
                        MOVE 1 TO WS-A
                END-SEARCH.
        """, data="""
            01  WS-A                      PIC 9.
            01  WS-TABLE.
                05  WS-ENTRY              PIC 9 OCCURS 5 INDEXED BY WS-IX.
        """)
        search = statement(prog, "SEARCH")
        self.assertTrue(search.terminated)
        self.assertEqual([p[0] for p in search.phrases], ["AT END"])
        self.assertEqual([st.verb for st in prog.statements_in(search.start + 1, search.end)], ["MOVE", "MOVE"])

    def test_inline_perform_contains_its_body(self):
        prog, src = self.parse_body("""
            MAIN-PARA.
                PERFORM VARYING WS-A FROM 1 BY 1 UNTIL WS-A > 3
                    ADD 1 TO WS-B
                    PERFORM OTHER-PARA
                END-PERFORM
                GOBACK.
            OTHER-PARA.
                EXIT.
        """)
        loop = statement(prog, "PERFORM", 0)
        self.assertTrue(loop.terminated)
        self.assertEqual((loop.line, loop.end_line), (line_of(src, "PERFORM VARYING"), line_of(src, "END-PERFORM")))
        self.assertEqual([text_of(prog, st) for st in prog.statements_in(loop.start + 1, loop.end)],
                         ["ADD 1 TO WS-B", "PERFORM OTHER-PARA"])

    def test_inline_perform_forms(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                PERFORM UNTIL WS-A > 3
                    ADD 1 TO WS-A
                END-PERFORM
                PERFORM 3 TIMES
                    ADD 1 TO WS-B
                END-PERFORM
                PERFORM WITH TEST AFTER UNTIL WS-C > 3
                    ADD 1 TO WS-C
                END-PERFORM
                GOBACK.
        """)
        loops = [st for st in prog.statements if st.verb == "PERFORM"]
        self.assertEqual(len(loops), 3)
        for loop in loops:
            self.assertEqual([st.verb for st in prog.statements_in(loop.start + 1, loop.end)], ["ADD"])

    def test_perform_forever_is_an_inline_perform(self):
        prog, src = self.parse_body("""
            MAIN-PARA.
                PERFORM FOREVER
                    ADD 1 TO WS-A
                    IF WS-A > 3
                        EXIT PERFORM
                    END-IF
                END-PERFORM
                GOBACK.
        """)
        loop = statement(prog, "PERFORM", 0)
        self.assertTrue(loop.terminated)
        self.assertEqual((loop.line, loop.end_line), (line_of(src, "PERFORM FOREVER"), line_of(src, "END-PERFORM")))
        self.assertEqual([st.verb for st in prog.statements_in(loop.start + 1, loop.end)],
                         ["ADD", "IF", "EXIT"])
        self.assertGreater(statement(prog, "GOBACK").start, loop.end - 1)

    def test_perform_forever_without_end_perform_needs_a_terminator(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                PERFORM FOREVER ADD 1 TO WS-A.
                GOBACK.
        """)
        loop = statement(prog, "PERFORM")
        self.assertTrue(loop.needs_terminator())
        self.assertEqual(loop.terminator(), "END-PERFORM")

    def test_a_paragraph_named_forever_is_performed_out_of_line(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                PERFORM FOREVER.
                PERFORM FOREVER THRU LAST-PARA
                PERFORM FOREVER 3 TIMES
                PERFORM FOREVER UNTIL WS-A > 5
                GOBACK.
            FOREVER.
                ADD 1 TO WS-A.
            LAST-PARA.
                EXIT.
        """)
        performs = [text_of(prog, st) for st in prog.statements if st.verb == "PERFORM"]
        self.assertEqual(performs, ["PERFORM FOREVER", "PERFORM FOREVER THRU LAST-PARA",
                                    "PERFORM FOREVER 3 TIMES", "PERFORM FOREVER UNTIL WS-A > 5"])
        self.assertFalse(any(st.needs_terminator() for st in prog.statements if st.verb == "PERFORM"))

    def test_exit_after_until_is_the_condition_of_the_loop(self):
        prog, src = self.parse_body("""
            MAIN-PARA.
                PERFORM UNTIL EXIT
                    PERFORM OTHER-PARA
                    IF WS-A > 3
                        EXIT PERFORM
                    END-IF
                END-PERFORM
                PERFORM WITH TEST AFTER UNTIL EXIT
                    PERFORM OTHER-PARA
                    EXIT PERFORM
                END-PERFORM
                GOBACK.
            OTHER-PARA.
                ADD 1 TO WS-A.
        """)
        first, second = [st for st in prog.statements if st.verb == "PERFORM" and st.depth == -1][:2]
        self.assertTrue(first.terminated and second.terminated)
        self.assertEqual([text_of(prog, st) for st in prog.statements_in(first.start + 1, first.end)
                          if st.verb in ("PERFORM", "EXIT")], ["PERFORM OTHER-PARA", "EXIT PERFORM"])
        self.assertEqual([text_of(prog, st) for st in prog.statements_in(second.start + 1, second.end)],
                         ["PERFORM OTHER-PARA", "EXIT PERFORM"])

    def test_out_of_line_perform_until_exit_keeps_exit(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                PERFORM OTHER-PARA UNTIL EXIT
                PERFORM OTHER-PARA
                GOBACK.
            OTHER-PARA.
                ADD 1 TO WS-A.
        """)
        self.assertEqual([text_of(prog, st) for st in prog.statements if st.verb in ("PERFORM", "EXIT")],
                         ["PERFORM OTHER-PARA UNTIL EXIT", "PERFORM OTHER-PARA"])

    def test_out_of_line_perform_is_a_single_statement(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                PERFORM OTHER-PARA
                PERFORM OTHER-PARA THRU LAST-PARA
                PERFORM OTHER-PARA 3 TIMES
                PERFORM OTHER-PARA UNTIL WS-A > 5
                PERFORM OTHER-PARA VARYING WS-B FROM 1 BY 1 UNTIL WS-B > 2
                GOBACK.
            OTHER-PARA.
                ADD 1 TO WS-A.
            LAST-PARA.
                EXIT.
        """)
        performs = [text_of(prog, st) for st in prog.statements if st.verb == "PERFORM"]
        self.assertEqual(performs, ["PERFORM OTHER-PARA",
                                    "PERFORM OTHER-PARA THRU LAST-PARA",
                                    "PERFORM OTHER-PARA 3 TIMES",
                                    "PERFORM OTHER-PARA UNTIL WS-A > 5",
                                    "PERFORM OTHER-PARA VARYING WS-B FROM 1 BY 1 UNTIL WS-B > 2"])

    def test_only_an_inline_perform_without_end_perform_needs_a_terminator(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                PERFORM OTHER-PARA.
                PERFORM UNTIL WS-A > 3 ADD 1 TO WS-A.
                GOBACK.
            OTHER-PARA.
                EXIT.
        """)
        out_of_line, inline = statement(prog, "PERFORM", 0), statement(prog, "PERFORM", 1)
        self.assertFalse(out_of_line.needs_terminator())
        self.assertTrue(inline.needs_terminator())
        self.assertEqual(inline.terminator(), "END-PERFORM")

    def test_exit_perform_is_one_statement(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                PERFORM UNTIL WS-A > 3
                    IF WS-B = 2
                        EXIT PERFORM
                    END-IF
                    ADD 1 TO WS-A
                END-PERFORM
                GOBACK.
        """)
        self.assertEqual(verbs(prog), ["PERFORM", "IF", "EXIT", "ADD", "GOBACK"])
        self.assertEqual(text_of(prog, statement(prog, "EXIT")), "EXIT PERFORM")

    def test_simple_statement_does_not_need_a_terminator(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                MOVE 1 TO WS-A.
        """)
        self.assertFalse(statement(prog, "MOVE").needs_terminator())


READER = """
    IDENTIFICATION DIVISION.
    PROGRAM-ID. READER.
    ENVIRONMENT DIVISION.
    INPUT-OUTPUT SECTION.
    FILE-CONTROL.
        SELECT IN-FILE ASSIGN TO "in.dat"
            ORGANIZATION IS INDEXED RECORD KEY IS IN-KEY.
    DATA DIVISION.
    FILE SECTION.
    FD  IN-FILE.
    01  IN-REC.
        05  IN-KEY                PIC X(4).
    WORKING-STORAGE SECTION.
    01  WS-A                      PIC 9(3).
    01  WS-B                      PIC 9(3).
    01  WS-PGM                    PIC X(8).
    01  WS-TEXT                   PIC X(20).
    01  WS-FLAG                   PIC X.
        88  WS-DONE               VALUE "Y".
    PROCEDURE DIVISION.
    MAIN-PARA.
"""


class ConditionalPhraseTest(TempDirTestCase):
    """AT END, INVALID KEY, ON SIZE ERROR, ON EXCEPTION, ON OVERFLOW."""

    def parse_reader(self, statements):
        return self.parse(support.blocks(READER, statements))

    def phrases(self, st):
        return [p[0] for p in st.phrases]

    def test_read_with_at_end_and_not_at_end(self):
        prog, src = self.parse_reader("""
                READ IN-FILE
                    AT END SET WS-DONE TO TRUE
                    NOT AT END ADD 1 TO WS-A
                END-READ
                GOBACK.
        """)
        read = statement(prog, "READ")
        self.assertEqual(self.phrases(read), ["AT END", "NOT AT END"])
        self.assertTrue(read.terminated)
        self.assertEqual((read.line, read.end_line), (line_of(src, "READ IN-FILE"), line_of(src, "END-READ")))

    def test_statements_of_a_phrase_are_nested_in_the_statement(self):
        prog, _ = self.parse_reader("""
                READ IN-FILE
                    AT END SET WS-DONE TO TRUE
                    NOT AT END ADD 1 TO WS-A
                END-READ
                GOBACK.
        """)
        self.assertEqual([(st.verb, st.depth) for st in prog.statements],
                         [("READ", 0), ("SET", 1), ("ADD", 1), ("GOBACK", 0)])

    def test_phrase_body_is_the_token_range_after_the_phrase_words(self):
        prog, _ = self.parse_reader("""
                READ IN-FILE
                    AT END SET WS-DONE TO TRUE
                    NOT AT END ADD 1 TO WS-A
                END-READ.
        """)
        read = statement(prog, "READ")
        bodies = [" ".join(t.text for t in prog.tokens[b0:b1]) for _, _, b0, b1 in read.phrases]
        self.assertEqual(bodies, ["SET WS-DONE TO TRUE", "ADD 1 TO WS-A"])

    def test_main_part_of_the_statement_ends_at_its_first_phrase(self):
        prog, _ = self.parse_reader("""
                READ IN-FILE INTO WS-TEXT
                    AT END SET WS-DONE TO TRUE
                END-READ.
        """)
        read = statement(prog, "READ")
        self.assertEqual(" ".join(t.text for t in prog.tokens[read.start:read.main_end]),
                         "READ IN-FILE INTO WS-TEXT")

    def test_phrase_closed_by_a_period_needs_the_terminator(self):
        prog, _ = self.parse_reader("""
                READ IN-FILE AT END MOVE 1 TO WS-A.
                GOBACK.
        """)
        read = statement(prog, "READ")
        self.assertFalse(read.terminated)
        self.assertTrue(read.needs_terminator())
        self.assertEqual(read.terminator(), "END-READ")
        self.assertEqual(statement(prog, "GOBACK").depth, 0)

    def test_statement_without_phrases_closed_by_a_period_needs_nothing(self):
        prog, _ = self.parse_reader("""
                READ IN-FILE.
        """)
        self.assertFalse(statement(prog, "READ").needs_terminator())

    def test_invalid_key_with_and_without_the_word_key(self):
        prog, _ = self.parse_reader("""
                WRITE IN-REC INVALID KEY MOVE 1 TO WS-A END-WRITE
                REWRITE IN-REC INVALID MOVE 2 TO WS-A END-REWRITE
                DELETE IN-FILE NOT INVALID KEY MOVE 3 TO WS-A END-DELETE.
        """)
        self.assertEqual(self.phrases(statement(prog, "WRITE")), ["INVALID KEY"])
        self.assertEqual(self.phrases(statement(prog, "REWRITE")), ["INVALID KEY"])
        self.assertEqual(self.phrases(statement(prog, "DELETE")), ["NOT INVALID KEY"])

    def test_on_size_error_of_arithmetic_statements(self):
        prog, _ = self.parse_reader("""
                ADD 1 TO WS-A ON SIZE ERROR MOVE 0 TO WS-A.
                COMPUTE WS-A = WS-A * 2
                    SIZE ERROR MOVE 0 TO WS-A
                    NOT ON SIZE ERROR MOVE 1 TO WS-B
                END-COMPUTE.
        """)
        self.assertEqual(self.phrases(statement(prog, "ADD")), ["ON SIZE ERROR"])
        self.assertEqual(self.phrases(statement(prog, "COMPUTE")), ["ON SIZE ERROR", "NOT ON SIZE ERROR"])

    def test_call_on_exception_and_not_on_exception(self):
        prog, _ = self.parse_reader("""
                CALL WS-PGM USING WS-A
                    ON EXCEPTION MOVE 9 TO WS-B
                    NOT ON EXCEPTION ADD 1 TO WS-B
                END-CALL.
        """)
        self.assertEqual(self.phrases(statement(prog, "CALL")), ["ON EXCEPTION", "NOT ON EXCEPTION"])

    def test_not_on_exception_after_a_display_belongs_to_the_call(self):
        # Documented choice: DISPLAY and ACCEPT are verbs without ON EXCEPTION.
        prog, _ = self.parse_reader("""
                CALL WS-PGM USING WS-A ON EXCEPTION
                    DISPLAY "not found" NOT ON EXCEPTION ADD 1 TO WS-B
                END-CALL.
        """)
        self.assertEqual(self.phrases(statement(prog, "CALL")), ["ON EXCEPTION", "NOT ON EXCEPTION"])
        self.assertEqual(text_of(prog, statement(prog, "DISPLAY")), 'DISPLAY "not found"')

    def test_string_on_overflow(self):
        prog, _ = self.parse_reader("""
                STRING WS-PGM DELIMITED BY SIZE INTO WS-TEXT
                    ON OVERFLOW MOVE 1 TO WS-A
                END-STRING.
        """)
        string = statement(prog, "STRING")
        self.assertEqual(self.phrases(string), ["ON OVERFLOW"])
        self.assertEqual(" ".join(t.text for t in prog.tokens[string.start:string.main_end]),
                         "STRING WS-PGM DELIMITED BY SIZE INTO WS-TEXT")

    def test_if_inside_a_phrase_ends_where_the_opposite_phrase_starts(self):
        prog, _ = self.parse_reader("""
                READ IN-FILE
                    INVALID KEY MOVE 1 TO WS-A
                    NOT INVALID KEY IF WS-B = 1 MOVE 2 TO WS-A
                        ELSE MOVE 3 TO WS-A END-IF.
                GOBACK.
        """)
        read = statement(prog, "READ")
        self.assertEqual(self.phrases(read), ["INVALID KEY", "NOT INVALID KEY"])
        self.assertEqual(text_of(prog, statement(prog, "IF")),
                         "IF WS-B = 1 MOVE 2 TO WS-A ELSE MOVE 3 TO WS-A END-IF")

    def test_phrase_of_the_outer_statement_closes_an_inner_if(self):
        prog, _ = self.parse_reader("""
                READ IN-FILE
                    AT END IF WS-A = 1 MOVE 2 TO WS-B
                    NOT AT END MOVE 3 TO WS-B
                END-READ.
        """)
        self.assertEqual(text_of(prog, statement(prog, "IF")), "IF WS-A = 1 MOVE 2 TO WS-B")
        self.assertEqual(self.phrases(statement(prog, "READ")), ["AT END", "NOT AT END"])


SORTING = """
    IDENTIFICATION DIVISION.
    PROGRAM-ID. SORTING.
    ENVIRONMENT DIVISION.
    INPUT-OUTPUT SECTION.
    FILE-CONTROL.
        SELECT IN-A ASSIGN TO "in-a.dat".
        SELECT IN-B ASSIGN TO "in-b.dat".
        SELECT IN-C ASSIGN TO "in-c.dat".
        SELECT OUT-FILE ASSIGN TO "out.dat".
        SELECT WORK-FILE ASSIGN TO "work".
    DATA DIVISION.
    FILE SECTION.
    FD  IN-A.
    01  IN-A-REC                  PIC X(10).
    FD  IN-B.
    01  IN-B-REC                  PIC X(10).
    FD  IN-C.
    01  IN-C-REC                  PIC X(10).
    FD  OUT-FILE.
    01  OUT-REC                   PIC X(10).
    SD  WORK-FILE.
    01  WORK-REC.
        05  WORK-KEY              PIC X(4).
        05  FILLER                PIC X(6).
    WORKING-STORAGE SECTION.
    01  WS-FLAG                   PIC X.
    PROCEDURE DIVISION.
    MAIN-PARA.
        SORT WORK-FILE ON ASCENDING KEY WORK-KEY
            USING IN-A IN-B
            GIVING OUT-FILE
        MERGE WORK-FILE ON DESCENDING KEY WORK-KEY
            USING IN-A IN-B
            OUTPUT PROCEDURE 2000-OUT
        SORT WORK-FILE ON ASCENDING KEY WORK-KEY
            INPUT PROCEDURE 1000-IN
            OUTPUT PROCEDURE 2000-OUT
        STOP RUN.
    1000-IN.
        OPEN INPUT IN-A IN-C
        READ IN-A
        READ IN-C
        RELEASE WORK-REC FROM IN-C-REC
        CLOSE IN-A IN-C.
    2000-OUT.
        RETURN WORK-FILE
            AT END MOVE "Y" TO WS-FLAG
        END-RETURN.
"""

# A SORT of a table (COBOL 2002) has no files, so nothing to warn about.
SORT_TABLE = """
    IDENTIFICATION DIVISION.
    PROGRAM-ID. SORTTAB.
    ENVIRONMENT DIVISION.
    INPUT-OUTPUT SECTION.
    FILE-CONTROL.
        SELECT TAB-FILE ASSIGN TO "tab.dat".
    DATA DIVISION.
    FILE SECTION.
    FD  TAB-FILE.
    01  TAB-REC                   PIC X(7).
    WORKING-STORAGE SECTION.
    01  WS-TABLE.
        05  WS-ENTRY OCCURS 3 TIMES.
            10  WS-KEY            PIC X(4).
            10  WS-VAL            PIC 9(3).
    PROCEDURE DIVISION.
    MAIN-PARA.
        OPEN INPUT TAB-FILE
        READ TAB-FILE INTO WS-ENTRY(1)
        CLOSE TAB-FILE
        SORT WS-ENTRY ON ASCENDING KEY WS-KEY
        STOP RUN.
"""


class SiteTest(TempDirTestCase):
    """Statements the in-program mode can mock: files, CALL, SQL, clock."""

    def test_file_sites_of_the_program(self):
        prog, _ = self.parse(INVENTORY)
        found = [(op, file) for _, file, op, _ in prog.file_sites()]
        self.assertEqual(found, [("OPEN", None), ("CLOSE", None), ("READ", "STOCK-FILE"),
                                 ("WRITE", "REPORT-FILE"), ("REWRITE", "STOCK-FILE"),
                                 ("START", "STOCK-FILE"), ("DELETE", "STOCK-FILE")])

    def test_files_a_sort_or_merge_opens_itself(self):
        prog, _ = self.parse(SORTING)
        found = [(st.verb, phrase, file) for st, phrase, file in prog.sort_files()]
        # the SD file and the procedures are not among them
        self.assertEqual(found, [("SORT", "USING", "IN-A"), ("SORT", "USING", "IN-B"), ("SORT", "GIVING", "OUT-FILE"),
                                 ("MERGE", "USING", "IN-A"), ("MERGE", "USING", "IN-B")])

    def test_a_program_without_sort_has_no_sort_files(self):
        prog, _ = self.parse(INVENTORY)
        self.assertEqual(prog.sort_files(), [])

    def test_a_sort_of_a_table_has_no_sort_files(self):
        prog, _ = self.parse(SORT_TABLE)
        self.assertEqual(prog.sort_files(), [])

    def details(self, op):
        prog, _ = self.parse(INVENTORY)
        return next(d for _, _, o, d in prog.file_sites() if o == op)

    def test_open_lists_each_file_with_its_mode(self):
        self.assertEqual(self.details("OPEN")["items"],
                         [("I-O", "STOCK-FILE"), ("OUTPUT", "REPORT-FILE"), ("OUTPUT", "AUDIT-FILE")])

    def test_close_lists_its_files(self):
        self.assertEqual([f for _, f in self.details("CLOSE")["items"]], ["STOCK-FILE", "REPORT-FILE"])

    def test_read_into_names_the_target(self):
        self.assertEqual(self.details("READ"), {"into": "WS-LINE"})

    def test_write_is_matched_to_its_file_by_the_record(self):
        self.assertEqual(self.details("WRITE"), {"record": "REPORT-REC", "from": ["WS-LINE"]})

    def test_write_without_from(self):
        self.assertEqual(self.details("REWRITE"), {"record": "STOCK-REC", "from": None})

    def test_write_of_something_that_is_not_a_file_record_is_not_a_site(self):
        prog, _ = self.parse(INVENTORY)
        writes = [d["record"] for _, _, op, d in prog.file_sites() if op == "WRITE"]
        self.assertNotIn("WS-LINE", writes)

    def test_call_target_literal_and_identifier(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                CALL "RATES" USING WS-A
                CALL WS-PGM USING WS-A
                GOBACK.
        """, data="""
            01  WS-A                      PIC 9.
            01  WS-PGM                    PIC X(8).
        """)
        self.assertEqual([prog.call_target(st) for st in prog.statements if st.verb == "CALL"],
                         [('"RATES"', True), ("WS-PGM", False)])

    def test_call_target_after_static_or_stdcall(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                CALL STATIC "ROUND2" USING BY REFERENCE WS-A
                CALL STDCALL "ROUND3" USING WS-A
                CALL STATIC WS-PGM USING WS-A
                GOBACK.
        """, data="""
            01  WS-A                      PIC 9.
            01  WS-PGM                    PIC X(8).
        """)
        self.assertEqual([prog.call_target(st) for st in prog.statements if st.verb == "CALL"],
                         [('"ROUND2"', True), ('"ROUND3"', True), ("WS-PGM", False)])

    def test_exec_sql_is_one_statement_up_to_end_exec(self):
        prog, src = self.parse_body("""
            MAIN-PARA.
                EXEC SQL
                    DELETE FROM ORDERS
                    WHERE ORDER_ID = :WS-A
                END-EXEC
                GOBACK.
        """)
        self.assertEqual(verbs(prog), ["EXEC", "GOBACK"])
        sql = statement(prog, "EXEC")
        self.assertTrue(sql.terminated)
        self.assertEqual((sql.line, sql.end_line), (line_of(src, "EXEC SQL"), line_of(src, "END-EXEC")))

    def test_sql_sites_give_the_text_between_exec_sql_and_end_exec(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                EXEC SQL SELECT NAME FROM CUSTOMERS END-EXEC.
                EXEC CICS RETURN END-EXEC.
        """)
        self.assertEqual([text for _, text in prog.sql_sites()], ["SELECT NAME FROM CUSTOMERS"])

    def test_clock_sites(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                ACCEPT WS-DATE FROM DATE YYYYMMDD
                ACCEPT WS-TIME FROM TIME
                ACCEPT WS-DAY FROM DAY-OF-WEEK
                GOBACK.
        """, data="""
            01  WS-DATE                   PIC 9(8).
            01  WS-TIME                   PIC 9(8).
            01  WS-DAY                    PIC 9.
        """)
        self.assertEqual([(kind, target) for _, kind, target in prog.clock_sites()],
                         [("DATE YYYYMMDD", "WS-DATE"), ("TIME", "WS-TIME"), ("DAY-OF-WEEK", "WS-DAY")])

    def test_accept_from_the_terminal_is_not_a_clock_site(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                ACCEPT WS-A
                ACCEPT WS-B FROM CONSOLE
                GOBACK.
        """)
        self.assertEqual(prog.clock_sites(), [])


class TokenTest(TempDirTestCase):
    def kinds(self, prog, st):
        return [(t.kind, t.text) for t in prog.tokens[st.start:st.end]]

    def test_decimal_point_is_part_of_the_number(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                COMPUTE WS-A = WS-B * 12.5 + .25 - 3.
                GOBACK.
        """)
        compute = statement(prog, "COMPUTE")
        self.assertEqual([t.text for t in prog.tokens[compute.start:compute.end] if t.kind == "num"],
                         ["12.5", ".25", "3"])
        self.assertEqual(verbs(prog), ["COMPUTE", "GOBACK"])

    def test_signed_number_is_one_token(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                MOVE -5 TO WS-A.
        """)
        self.assertEqual(self.kinds(prog, statement(prog, "MOVE"))[1], ("num", "-5"))

    def test_minus_between_operands_is_an_operator(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                COMPUTE WS-A = WS-B - 5.
        """)
        self.assertEqual(self.kinds(prog, statement(prog, "COMPUTE"))[-2:], [("sep", "-"), ("num", "5")])

    def test_period_and_keywords_inside_a_literal_are_text(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                DISPLAY "END-IF. GOBACK. ELSE"
                GOBACK.
        """)
        self.assertEqual(verbs(prog), ["DISPLAY", "GOBACK"])
        self.assertEqual(self.kinds(prog, statement(prog, "DISPLAY"))[1], ("lit", '"END-IF. GOBACK. ELSE"'))

    def test_apostrophe_literal_can_hold_a_quote(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                DISPLAY 'say "hello"'.
        """)
        self.assertEqual(self.kinds(prog, statement(prog, "DISPLAY"))[1], ("lit", "'say \"hello\"'"))

    def test_doubled_quote_inside_a_literal_is_kept(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                DISPLAY 'it''s done'.
        """)
        self.assertEqual(self.kinds(prog, statement(prog, "DISPLAY"))[1], ("lit", "'it''s done'"))

    def test_literal_with_a_doubled_quote_is_one_token(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                DISPLAY 'it''s done' WS-A.
        """)
        self.assertEqual([t.kind for t in prog.tokens[statement(prog, "DISPLAY").start:statement(prog, "DISPLAY").end]],
                         ["word", "lit", "word"])

    def test_hexadecimal_literal_is_one_token(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                MOVE X"0A" TO WS-FLAG.
        """)
        self.assertEqual(self.kinds(prog, statement(prog, "MOVE"))[1], ("lit", 'X"0A"'))

    def test_commas_and_semicolons_are_separators_without_meaning(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                MOVE 1 TO WS-A, WS-B; WS-C.
        """)
        self.assertEqual(text_of(prog, statement(prog, "MOVE")), "MOVE 1 TO WS-A WS-B WS-C")

    def test_picture_string_with_periods_and_commas_is_one_token(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                GOBACK.
        """, data="""
            01  WS-EDITED                 PIC ZZ,ZZ9.99.
            01  WS-AFTER                  PIC X.
        """)
        self.assertIn(("pic", "ZZ,ZZ9.99"), [(t.kind, t.text) for t in prog.tokens])
        self.assertEqual([d.name for d in prog.data_items], ["WS-EDITED", "WS-AFTER"])

    def test_relational_operators_of_two_characters(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                IF WS-A >= 1 AND WS-B <= 2 MOVE 1 TO WS-C.
        """)
        ops = [t.text for t in prog.tokens[statement(prog, "IF").start:statement(prog, "IF").end]
               if t.kind == "sep"]
        self.assertEqual(ops, [">=", "<="])

    def test_value_literal_that_looks_like_code_does_not_create_items(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                GOBACK.
        """, data="""
            01  WS-NOTE     PIC X(30) VALUE "01 FAKE-ITEM PIC X.".
        """)
        self.assertEqual([d.name for d in prog.data_items], ["WS-NOTE"])


class CopyTest(TempDirTestCase):
    """COPY: finding the copybook, expanding it and remembering origins."""

    ITEMS = """
        * Synthetic copybook.
            05  :TAG:-CODE            PIC X(4).
            05  :TAG:-QTY             PIC 9(3).
    """

    def program_with(self, copy_line, more_data=""):
        return support.program_text("""
            MAIN-PARA.
                GOBACK.
        """, data="01  WS-ITEM.\n" + copy_line + "\n01  WS-LAST                   PIC X.\n" + more_data)

    def item_names(self, prog):
        return [d.name for d in prog.data_items]

    def test_copybook_next_to_the_source_is_expanded(self):
        self.write("ITEMS.cpy", fixed("""
            05  ITEM-CODE             PIC X(4).
            05  ITEM-QTY              PIC 9(3).
        """))
        prog, _ = self.parse(self.program_with("    COPY ITEMS."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "ITEM-CODE", "ITEM-QTY", "WS-LAST"])

    def test_copybook_is_searched_in_the_copy_dirs(self):
        self.write("copylib/ITEMS.cpy", fixed("""
            05  ITEM-CODE             PIC X(4).
        """))
        prog, _ = self.parse(self.program_with("    COPY ITEMS."), copy_dirs=[os.path.join(self.tmp, "copylib")])
        self.assertIn("ITEM-CODE", self.item_names(prog))

    def test_folder_of_the_source_is_searched_before_the_copy_dirs(self):
        self.write("ITEMS.cpy", fixed("""
            05  LOCAL-CODE            PIC X(4).
        """))
        self.write("copylib/ITEMS.cpy", fixed("""
            05  SHARED-CODE           PIC X(4).
        """))
        prog, _ = self.parse(self.program_with("    COPY ITEMS."), copy_dirs=[os.path.join(self.tmp, "copylib")])
        self.assertIn("LOCAL-CODE", self.item_names(prog))
        self.assertNotIn("SHARED-CODE", self.item_names(prog))

    def test_copybook_extensions(self):
        for ext in (".cpy", ".CPY", ".cob", ".cbl", ".copy", ""):
            with self.subTest(ext=ext):
                folder = "ext" + (ext.replace(".", "-") or "-none")
                self.write(os.path.join(folder, "ITEMS" + ext), fixed("""
                    05  ITEM-CODE             PIC X(4).
                """))
                path = self.write(os.path.join(folder, "PROG.cbl"), fixed(self.program_with("    COPY ITEMS.")))
                self.assertIn("ITEM-CODE", self.item_names(Program(path)))

    def test_copybook_file_in_lowercase_is_found(self):
        self.write("items.cpy", fixed("""
            05  ITEM-CODE             PIC X(4).
        """))
        prog, _ = self.parse(self.program_with("    COPY ITEMS."))
        self.assertIn("ITEM-CODE", self.item_names(prog))

    def test_quoted_copybook_name(self):
        self.write("ITEMS.cpy", fixed("""
            05  ITEM-CODE             PIC X(4).
        """))
        prog, _ = self.parse(self.program_with('    COPY "ITEMS.cpy".'))
        self.assertIn("ITEM-CODE", self.item_names(prog))

    def test_library_name_after_of_is_accepted(self):
        self.write("ITEMS.cpy", fixed("""
            05  ITEM-CODE             PIC X(4).
        """))
        prog, _ = self.parse(self.program_with("    COPY ITEMS OF SHARDLIB."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "ITEM-CODE", "WS-LAST"])

    def test_replacing_pseudo_text(self):
        self.write("ITEMS.cpy", fixed(self.ITEMS))
        prog, _ = self.parse(self.program_with("    COPY ITEMS REPLACING ==:TAG:== BY ==WS==."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "WS-CODE", "WS-QTY", "WS-LAST"])

    def test_same_copybook_twice_with_different_replacing(self):
        self.write("ITEMS.cpy", fixed(self.ITEMS))
        prog, _ = self.parse(self.program_with("    COPY ITEMS REPLACING ==:TAG:== BY ==OLD==.",
                                               "01  WS-NEW.\n    COPY ITEMS REPLACING ==:TAG:== BY ==NEW==.\n"))
        self.assertEqual(self.item_names(prog),
                         ["WS-ITEM", "OLD-CODE", "OLD-QTY", "WS-LAST", "WS-NEW", "NEW-CODE", "NEW-QTY"])

    def test_replacing_a_word_leaves_longer_words_alone(self):
        self.write("ITEMS.cpy", fixed("""
            05  OLD-NAME              PIC X(4).
            05  OLD-NAME-EXTRA        PIC X(4).
        """))
        prog, _ = self.parse(self.program_with("    COPY ITEMS REPLACING OLD-NAME BY NEW-NAME."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "NEW-NAME", "OLD-NAME-EXTRA", "WS-LAST"])

    def test_several_replacing_pairs(self):
        self.write("ITEMS.cpy", fixed("""
            05  :TAG:-CODE            PIC X(4).
            05  OLD-NAME              PIC X(4).
        """))
        prog, _ = self.parse(self.program_with(
            "    COPY ITEMS REPLACING ==:TAG:== BY ==WS==\n        OLD-NAME BY NEW-NAME."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "WS-CODE", "NEW-NAME", "WS-LAST"])

    def test_copy_statement_written_on_several_lines(self):
        self.write("ITEMS.cpy", fixed(self.ITEMS))
        prog, _ = self.parse(self.program_with("    COPY ITEMS\n        REPLACING ==:TAG:==\n        BY ==WS==."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "WS-CODE", "WS-QTY", "WS-LAST"])

    def test_comment_on_the_first_line_of_a_copy_statement_is_not_part_of_it(self):
        self.write("ITEMS.cpy", fixed(self.ITEMS))
        prog, _ = self.parse(self.program_with(
            "    COPY ITEMS              *> the items\n        REPLACING ==:TAG:== BY ==WS==."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "WS-CODE", "WS-QTY", "WS-LAST"])
        self.assertTrue(prog.paragraphs)

    def test_comment_after_the_period_of_a_copy_statement_is_not_part_of_it(self):
        self.write("ITEMS.cpy", fixed("""
            05  OLD-NAME              PIC X(4).
        """))
        prog, _ = self.parse(self.program_with("    COPY ITEMS REPLACING OLD-NAME BY NEW-NAME. *> renamed"))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "NEW-NAME", "WS-LAST"])
        self.assertTrue(any(ln.code.split() == ["05", "NEW-NAME", "PIC", "X(4)."] for ln in prog.lines))

    def test_replacing_written_in_a_comment_is_not_applied(self):
        self.write("ITEMS.cpy", fixed("""
            05  OLD-NAME              PIC X(4).
        """))
        prog, _ = self.parse(self.program_with("    COPY ITEMS.   *> REPLACING OLD-NAME BY NEW-NAME."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "OLD-NAME", "WS-LAST"])

    def test_comment_between_the_pairs_of_a_replacing_is_not_part_of_it(self):
        self.write("ITEMS.cpy", fixed("""
            05  :TAG:-CODE            PIC X(4).
            05  OLD-NAME              PIC X(4).
        """))
        prog, _ = self.parse(self.program_with(
            "    COPY ITEMS REPLACING ==:TAG:== BY ==WS==  *> OTHER BY THIS.\n        OLD-NAME BY NEW-NAME."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "WS-CODE", "NEW-NAME", "WS-LAST"])

    def test_the_comment_mark_inside_a_literal_of_a_replacing_is_kept(self):
        self.write("ITEMS.cpy", fixed("""
            05  WS-MARK               PIC X(2) VALUE 'XX'.
        """))
        prog, _ = self.parse(self.program_with("    COPY ITEMS REPLACING =='XX'== BY =='*>'==.  *> the mark"))
        self.assertTrue(any(ln.code.split()[-2:] == ["VALUE", "'*>'."] for ln in prog.lines))

    def test_without_comment_cuts_at_the_first_mark_outside_a_literal(self):
        self.assertEqual(cobparse.without_comment("COPY A. *> one *> two"), "COPY A. ")
        self.assertEqual(cobparse.without_comment("DISPLAY '*>' \"*>\" *> said"), "DISPLAY '*>' \"*>\" ")
        self.assertEqual(cobparse.without_comment("MOVE 1 TO WS-A"), "MOVE 1 TO WS-A")

    PARTS = """
            05  ACC                   PIC X.
            05  ACC-NAME              PIC X(7) VALUE 'ACC-LIT'.
            05  OLD-ACC               PIC X.
            05  XACC                  PIC X.
    """

    def test_replacing_leading_replaces_the_start_of_each_word(self):
        self.write("ITEMS.cpy", fixed(self.PARTS))
        prog, _ = self.parse(self.program_with("    COPY ITEMS REPLACING LEADING ==ACC== BY ==NEW==."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "NEW", "NEW-NAME", "OLD-ACC", "XACC", "WS-LAST"])

    def test_replacing_trailing_replaces_the_end_of_each_word(self):
        self.write("ITEMS.cpy", fixed(self.PARTS))
        prog, _ = self.parse(self.program_with("    COPY ITEMS REPLACING TRAILING ==ACC== BY ==NEW==."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "NEW", "ACC-NAME", "OLD-NEW", "XNEW", "WS-LAST"])

    def test_replacing_leading_leaves_a_literal_as_it_is(self):
        self.write("ITEMS.cpy", fixed(self.PARTS))
        prog, _ = self.parse(self.program_with("    COPY ITEMS REPLACING LEADING ==ACC== BY ==NEW==."))
        self.assertTrue(any(ln.code.split()[-2:] == ["VALUE", "'ACC-LIT'."] for ln in prog.lines))

    def test_replacing_leading_ignores_case(self):
        self.write("ITEMS.cpy", fixed(self.PARTS))
        prog, _ = self.parse(self.program_with("    COPY ITEMS REPLACING leading ==acc-== BY ==New-==."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "ACC", "NEW-NAME", "OLD-ACC", "XACC", "WS-LAST"])

    def test_leading_trailing_and_whole_pairs_in_one_replacing(self):
        self.write("ITEMS.cpy", fixed(self.PARTS))
        prog, _ = self.parse(self.program_with(
            "    COPY ITEMS REPLACING LEADING ==ACC-== BY ==NEW-==\n"
            "        TRAILING ==-ACC== BY ==-END==\n        XACC BY WHOLE."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "ACC", "NEW-NAME", "OLD-END", "WHOLE", "WS-LAST"])

    def test_same_copybook_as_written_and_with_replacing_leading(self):
        self.write("ITEMS.cpy", fixed("""
            05  ACC-CODE              PIC X(4).
        """))
        prog, _ = self.parse(self.program_with(
            "    COPY ITEMS.\n    COPY ITEMS REPLACING LEADING ==ACC== BY ==SAVED-ACC==."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "ACC-CODE", "SAVED-ACC-CODE", "WS-LAST"])

    def test_parse_copy_clause_gives_the_part_of_each_pair(self):
        name, reps = cobparse.parse_copy_clause(
            "COPY ITEMS REPLACING LEADING ==A-== BY ==B-== TRAILING ==-X== BY ==-Y== OLD BY NEW.")
        self.assertEqual(name, "ITEMS")
        self.assertEqual(reps, [("A-", "B-", "LEADING"), ("-X", "-Y", "TRAILING"), ("OLD", "NEW", "")])

    def test_text_before_copy_on_the_same_line_is_kept(self):
        self.write("ITEMS.cpy", fixed("""
            05  ITEM-CODE             PIC X(4).
        """))
        prog, _ = self.parse(support.program_text("""
            MAIN-PARA.
                GOBACK.
        """, data="01  WS-ITEM. COPY ITEMS.\n01  WS-LAST                   PIC X.\n"))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "ITEM-CODE", "WS-LAST"])

    def test_copybook_that_copies_another(self):
        self.write("OUTER.cpy", fixed("""
            05  OUTER-FIELD           PIC X.
            COPY INNER.
        """))
        self.write("INNER.cpy", fixed("""
            05  INNER-FIELD           PIC X.
        """))
        prog, _ = self.parse(self.program_with("    COPY OUTER."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "OUTER-FIELD", "INNER-FIELD", "WS-LAST"])

    def test_expanded_lines_remember_their_file_and_line(self):
        copybook = self.write("ITEMS.cpy", fixed(self.ITEMS))
        prog, src = self.parse(self.program_with("    COPY ITEMS REPLACING ==:TAG:== BY ==WS==."))
        qty = next(d for d in prog.data_items if d.name == "WS-QTY")
        self.assertEqual(prog.origin_of_line(qty.line), (copybook, 3))
        last = next(d for d in prog.data_items if d.name == "WS-LAST")
        self.assertEqual(prog.origin_of_line(last.line), (prog.path, line_of(src, "WS-LAST")))

    def test_expanded_lines_are_numbered_consecutively(self):
        self.write("ITEMS.cpy", fixed(self.ITEMS))
        prog, _ = self.parse(self.program_with("    COPY ITEMS REPLACING ==:TAG:== BY ==WS==."))
        self.assertEqual([ln.no for ln in prog.lines], list(range(1, len(prog.lines) + 1)))

    def test_copy_in_the_procedure_division(self):
        copybook = self.write("CHECKS.cpy", fixed("""
            IF WS-A = 9
                MOVE 9 TO WS-B
            END-IF.
        """))
        prog, src = self.parse_body("""
            MAIN-PARA.
                MOVE 1 TO WS-A.
                COPY CHECKS.
                GOBACK.
        """)
        self.assertEqual(verbs(prog), ["MOVE", "IF", "MOVE", "GOBACK"])
        self.assertEqual(prog.origin_of_line(statement(prog, "IF").line), (copybook, 1))
        self.assertEqual(prog.origin_of_line(statement(prog, "GOBACK").line), (prog.path, line_of(src, "GOBACK.")))

    def test_copy_in_a_comment_is_not_expanded(self):
        prog, _ = self.parse(self.program_with("*    COPY NOWHERE."))
        self.assertEqual(self.item_names(prog), ["WS-ITEM", "WS-LAST"])

    def test_missing_copybook_is_a_parse_error_that_names_it_and_the_reference(self):
        text = self.program_with("    COPY NOWHERE.")
        with self.assertRaises(ParseError) as caught:
            self.parse(text)
        message = str(caught.exception)
        self.assertIn("'NOWHERE'", message)
        self.assertIn(f"PROG.cbl:{line_of(fixed(text), 'COPY NOWHERE')}", message)

    def test_copy_without_a_name_is_a_parse_error(self):
        with self.assertRaises(ParseError):
            self.parse(self.program_with("    COPY ."))

    def test_copybook_that_copies_itself_is_a_parse_error(self):
        self.write("LOOPING.cpy", fixed("""
            COPY LOOPING.
        """))
        with self.assertRaises(ParseError):
            self.parse(self.program_with("    COPY LOOPING."))

    def test_paragraph_whose_name_starts_with_copy_is_not_a_copy_statement(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                PERFORM COPY-RECORD.
                GOBACK.
            COPY-RECORD.
                MOVE 1 TO WS-A.
        """)
        self.assertEqual(names(prog.paragraphs), ["MAIN-PARA", "COPY-RECORD"])

    def test_the_word_copy_inside_a_literal_is_not_a_copy_statement(self):
        prog, _ = self.parse_body("""
            MAIN-PARA.
                DISPLAY "SAVED. COPY IT".
                GOBACK.
        """)
        self.assertEqual(verbs(prog), ["DISPLAY", "GOBACK"])


class VerbTableTest(unittest.TestCase):
    def test_common_verbs_are_known(self):
        for verb in ("MOVE", "IF", "EVALUATE", "PERFORM", "READ", "WRITE", "CALL", "COMPUTE",
                     "GO", "STOP", "GOBACK", "EXIT", "EXEC", "ACCEPT", "DISPLAY", "CONTINUE"):
            self.assertIn(verb, VERBS)

    def test_clause_words_are_not_verbs(self):
        for word in ("ELSE", "WHEN", "THEN", "END-IF", "TO", "USING", "NEXT", "UNTIL", "VARYING"):
            self.assertNotIn(word, VERBS)

    def test_every_scope_terminator_closes_a_known_verb(self):
        self.assertEqual({t for t in TERMINATORS if t[len("END-"):] not in VERBS}, set())


class DescribeTest(TempDirTestCase):
    """describe(): the data behind 'cobalto parse --json'."""

    def setUp(self):
        super().setUp()
        self.prog, self.src = self.parse(INVENTORY)
        self.data = describe(self.prog)

    def line(self, fragment):
        return line_of(self.src, fragment)

    def test_is_json_serializable(self):
        self.assertEqual(json.loads(json.dumps(self.data)), self.data)

    def test_header_fields(self):
        self.assertEqual(self.data["file"], self.prog.path)
        self.assertEqual(self.data["format"], "fixed")
        self.assertEqual(self.data["lines"], len(self.src.splitlines()))
        self.assertEqual(self.data["program_ids"], ["INVENTRY"])

    def test_divisions_in_source_order(self):
        self.assertEqual(self.data["divisions"],
                         [{"name": "IDENTIFICATION", "line": 1},
                          {"name": "ENVIRONMENT", "line": self.line("ENVIRONMENT DIVISION")},
                          {"name": "DATA", "line": self.line("DATA DIVISION")},
                          {"name": "PROCEDURE", "line": self.line("PROCEDURE DIVISION")}])

    def test_sections(self):
        self.assertIn({"division": "DATA", "name": "LINKAGE", "line": self.line("LINKAGE SECTION")},
                      self.data["sections"])

    def test_files_with_status_and_records(self):
        self.assertEqual(self.data["files"],
                         [{"name": "STOCK-FILE", "status": "WS-STOCK-FS", "records": ["STOCK-REC", "STOCK-ALT-REC"]},
                          {"name": "REPORT-FILE", "status": "WS-REPORT-FS", "records": ["REPORT-REC"]},
                          {"name": "AUDIT-FILE", "status": None, "records": ["AUDIT-REC"]}])

    def test_data_items(self):
        self.assertIn({"level": 88, "name": "WS-DONE", "section": "WORKING-STORAGE"}, self.data["data_items"])
        self.assertIn({"level": 1, "name": "LN-KEY", "section": "LINKAGE"}, self.data["data_items"])

    def test_procedure_using(self):
        self.assertEqual(self.data["procedure_using"], ["LN-KEY", "LN-QTY"])

    def test_paragraphs_with_line_range_and_section_flag(self):
        self.assertIn({"name": "0000-START", "section": False,
                       "line": self.line("0000-START."), "end_line": self.line("GOBACK.")},
                      self.data["paragraphs"])
        self.assertIn("FILE-WORK", [p["name"] for p in self.data["paragraphs"] if p["section"]])

    def test_statements_list_only_the_mockable_sites(self):
        self.assertEqual([s["verb"] for s in self.data["statements"]],
                         ["OPEN", "CLOSE", "READ", "WRITE", "REWRITE", "START", "DELETE", "WRITE"])

    def test_statement_entry_has_lines_phrases_and_terminator_flag(self):
        read = next(s for s in self.data["statements"] if s["verb"] == "READ")
        self.assertEqual(read, {"verb": "READ", "line": self.line("READ STOCK-FILE"),
                                "end_line": self.line("END-READ"),
                                "phrases": ["INVALID KEY", "NOT INVALID KEY"], "terminated": True})

    def test_program_without_procedure_division(self):
        prog, _ = self.parse("""
            IDENTIFICATION DIVISION.
            PROGRAM-ID. DATAONLY.
            DATA DIVISION.
            WORKING-STORAGE SECTION.
            01  WS-A                      PIC 9.
        """, name="DATAONLY.cbl")
        data = describe(prog)
        self.assertEqual((data["procedure_using"], data["paragraphs"], data["statements"]), ([], [], []))


class SummaryTest(TempDirTestCase):
    """summary(): the readable output of 'cobalto parse FILE'."""

    def setUp(self):
        super().setUp()
        self.prog, self.src = self.parse(INVENTORY)
        self.text = summary(self.prog)

    def test_names_the_program(self):
        self.assertIn("PROGRAM-ID: INVENTRY", self.text.splitlines())

    def test_lists_files_with_status_and_records(self):
        self.assertIn("STOCK-FILE (status WS-STOCK-FS, rec STOCK-REC,STOCK-ALT-REC)", self.text)

    def test_lists_the_using_parameters(self):
        self.assertIn("PROCEDURE DIVISION USING: LN-KEY LN-QTY", self.text.splitlines())

    def test_lists_each_paragraph_with_its_lines(self):
        first, last = line_of(self.src, "0000-START."), line_of(self.src, "GOBACK.")
        rows = [ln.split() for ln in self.text.splitlines() if "0000-START" in ln]
        self.assertEqual(rows, [["paragraph", "0000-START", "lines", f"{first}-{last}"]])

    def test_tells_sections_from_paragraphs(self):
        rows = [ln.split()[0] for ln in self.text.splitlines() if "MAIN-LOGIC" in ln]
        self.assertEqual(rows, ["SECTION"])

    def test_lists_site_statements_with_their_phrases(self):
        row = next(ln for ln in self.text.splitlines() if ln.split()[:1] == ["READ"])
        self.assertIn("phrases: INVALID KEY NOT INVALID KEY", row)
        self.assertIn("[END-x]", row)


class ExampleProgramsTest(unittest.TestCase):
    """A few realistic checks on the programs of examples/src."""

    SOURCES = sorted(glob.glob(os.path.join(support.EXAMPLES, "src", "*.cbl")))

    def test_every_example_parses_and_is_named_after_its_file(self):
        self.assertTrue(self.SOURCES)
        for path in self.SOURCES:
            with self.subTest(source=os.path.basename(path)):
                prog = Program(path, [os.path.dirname(path)])
                self.assertEqual(prog.program_id, os.path.splitext(os.path.basename(path))[0])
                self.assertTrue(prog.paragraphs)
                self.assertFalse(prog.nested)

    def test_statements_of_every_example_are_properly_nested(self):
        for path in self.SOURCES:
            with self.subTest(source=os.path.basename(path)):
                prog = Program(path, [os.path.dirname(path)])
                stack = []
                for st in prog.statements:
                    self.assertLess(st.start, st.end)
                    while stack and stack[-1].end <= st.start:
                        stack.pop()
                    if stack:
                        self.assertLessEqual(st.end, stack[-1].end, f"{st.verb} at line {st.line} overlaps")
                    stack.append(st)

    def test_legacy_example_copy_replacing_and_file(self):
        prog = Program(os.path.join(support.EXAMPLES, "src", "LEGACY.cbl"))
        item_names = [d.name for d in prog.data_items]
        self.assertIn("M-KEY", item_names)
        self.assertIn("WS-KEY", item_names)
        self.assertEqual(prog.files["MASTER-FILE"]["status"], "WS-FS")
        self.assertEqual(prog.files["MASTER-FILE"]["records"], ["M-REC"])

    def test_legacy_example_statements_closed_only_by_the_period(self):
        prog = Program(os.path.join(support.EXAMPLES, "src", "LEGACY.cbl"))
        read = statement(prog, "READ")
        self.assertEqual([p[0] for p in read.phrases], ["INVALID KEY", "NOT INVALID KEY"])
        self.assertTrue(read.needs_terminator())
        self.assertEqual(prog.call_target(statement(prog, "CALL")), ("WS-PROG", False))
        self.assertEqual([kind for _, kind, _ in prog.clock_sites()], ["TIME"])

    def test_legacy_example_continued_literal(self):
        prog = Program(os.path.join(support.EXAMPLES, "src", "LEGACY.cbl"))
        self.assertIn('"hello, world. this is not a final period"', [t.text for t in prog.tokens if t.kind == "lit"])


class SqlWithoutPrecompilerTest(TempDirTestCase):
    """Program(..., sql_stub=True): the declarations of embedded SQL resolved
    the way a precompiler would, for a profile with "exec_sql": "mock"."""

    DCLGEN = """
        * Synthetic DCLGEN-style member.
            EXEC SQL DECLARE ACCOUNT TABLE
              ( ACC_ID     CHAR(10) NOT NULL ) END-EXEC.
        01  DCLACCOUNT.
            05  ACC-ID                PIC X(10).
    """

    def stub(self, data, procedure="MAIN-PARA.\n    GOBACK.", copy_dirs=None):
        path, source = self.write_cobol(support.program_text(procedure, data=data))
        return Program(path, copy_dirs, sql_stub=True), source

    def names(self, prog):
        return [d.name for d in prog.data_items]

    def test_include_sqlca_becomes_an_sqlca_with_the_standard_names(self):
        prog, src = self.stub("    EXEC SQL INCLUDE SQLCA END-EXEC.")
        names = self.names(prog)
        for name in ("SQLCA", "SQLCAID", "SQLCABC", "SQLCODE", "SQLERRM", "SQLERRML", "SQLERRMC", "SQLERRP",
                     "SQLERRD", "SQLWARN", "SQLWARN0", "SQLWARN7", "SQLWARN8", "SQLWARNA", "SQLSTATE"):
            self.assertIn(name, names)
        sqlca = [ln for ln in prog.lines if "SQL" in ln.text and ln.kind == "code"]
        self.assertEqual({ln.origin for ln in sqlca}, {(prog.path, line_of(src, "INCLUDE SQLCA"))})

    def test_sqlca_takes_136_bytes(self):
        sizes = {"X": 1, "X(8)": 8, "X(70)": 70, "X(5)": 5, "S9(9) COMP": 4, "S9(4) COMP": 2}
        total = 0
        for line in cobparse.SQLCA_LINES:
            if " PIC " not in line:
                continue
            pic = line.split(" PIC ")[1].split(" VALUE")[0].replace(" OCCURS 6 TIMES", "").rstrip(".")
            total += sizes[pic] * (6 if "OCCURS 6" in line else 1)
        self.assertEqual(total, 136)

    def test_include_of_a_member_is_expanded_like_a_copy_without_its_declare_table(self):
        self.write("DCLACCT.cpy", fixed(self.DCLGEN))
        prog, _ = self.stub("""
                EXEC SQL
                    INCLUDE DCLACCT
                END-EXEC.
            01  WS-LAST                   PIC X.
        """)
        self.assertEqual(self.names(prog), ["DCLACCOUNT", "ACC-ID", "WS-LAST"])
        self.assertFalse(any("EXEC" in ln.text.upper() for ln in prog.lines if ln.kind == "code"))

    def test_member_is_searched_in_the_copy_dirs(self):
        self.write("copylib/DCLACCT.cpy", fixed(self.DCLGEN))
        prog, _ = self.stub("    EXEC SQL INCLUDE DCLACCT END-EXEC.", copy_dirs=[os.path.join(self.tmp, "copylib")])
        self.assertIn("ACC-ID", self.names(prog))

    def test_missing_member_is_a_parse_error_that_names_it(self):
        with self.assertRaises(ParseError) as caught:
            self.stub("    EXEC SQL INCLUDE NOSUCH END-EXEC.")
        self.assertIn("NOSUCH", str(caught.exception))

    def test_declare_section_and_cursor_in_working_storage_are_left_out(self):
        prog, _ = self.stub("""
                EXEC SQL BEGIN DECLARE SECTION END-EXEC.
            01  WS-ID                     PIC X(10).
                EXEC SQL END DECLARE SECTION END-EXEC.
                EXEC SQL DECLARE C1 CURSOR FOR
                    SELECT ACC_ID FROM ACCOUNT
                END-EXEC.
            01  WS-LAST                   PIC X.
        """)
        self.assertEqual(self.names(prog), ["WS-ID", "WS-LAST"])
        self.assertFalse(any("EXEC" in ln.text.upper() for ln in prog.lines if ln.kind == "code"))

    def test_statements_of_the_procedure_division_are_left_to_the_rewriter(self):
        prog, _ = self.stub("    EXEC SQL INCLUDE SQLCA END-EXEC.", procedure="""
            MAIN-PARA.
                EXEC SQL DECLARE C2 CURSOR FOR SELECT X FROM T END-EXEC
                EXEC SQL WHENEVER SQLERROR CONTINUE END-EXEC
                EXEC SQL COMMIT END-EXEC.
        """)
        self.assertEqual([cobparse.sql_verb(t) for _, t in prog.sql_sites()], ["DECLARE", "WHENEVER", "COMMIT"])

    def test_text_after_end_exec_of_a_declaration_is_a_parse_error(self):
        with self.assertRaises(ParseError) as caught:
            self.stub("    EXEC SQL INCLUDE SQLCA END-EXEC. 01 WS-X PIC X.")
        self.assertIn("END-EXEC", str(caught.exception))

    def test_without_sql_stub_nothing_changes(self):
        path, _ = self.write_cobol(support.program_text("MAIN-PARA.\n    GOBACK.",
                                                        data="    EXEC SQL INCLUDE SQLCA END-EXEC."))
        prog = Program(path)
        self.assertNotIn("SQLCODE", self.names(prog))
        self.assertTrue(any("INCLUDE SQLCA" in ln.text for ln in prog.lines))

    def test_sql_verb_and_declarations(self):
        self.assertEqual(cobparse.sql_verb("  begin declare section"), "BEGIN DECLARE")
        self.assertEqual(cobparse.sql_verb("END DECLARE SECTION"), "END DECLARE")
        self.assertEqual(cobparse.sql_verb("UPDATE ACCOUNT SET X = 1"), "UPDATE")
        for text in ("DECLARE C1 CURSOR FOR SELECT X FROM T", "INCLUDE SQLCA", "WHENEVER NOT FOUND CONTINUE",
                     "BEGIN DECLARE SECTION"):
            self.assertTrue(cobparse.sql_is_declaration(text), text)
        for text in ("OPEN C1", "FETCH C1 INTO :X", "COMMIT", "SELECT X INTO :Y FROM T"):
            self.assertFalse(cobparse.sql_is_declaration(text), text)


class StaticLinksTest(TempDirTestCase):
    def links(self, procedure, program_id="SAMPLE"):
        path, _ = self.write_cobol(support.program_text(procedure, program_id=program_id))
        return cobparse.static_links(path)

    def test_call_static_with_a_literal(self):
        names, calls = self.links("MAIN-PARA.\n    CALL STATIC \"extround\" USING WS-A\n    GOBACK.")
        self.assertEqual(names, {"SAMPLE"})
        self.assertEqual([(lit, name) for _, lit, name in calls], [('"extround"', "EXTROUND")])
        self.assertEqual(calls[0][0], 12)

    def test_other_calls_are_not_resolved_by_the_link(self):
        _, calls = self.links("MAIN-PARA.\n    CALL \"PLAIN\"\n    CALL STDCALL \"WINAPI\"\n"
                              "    CALL STATIC WS-NAME\n    GOBACK.")
        self.assertEqual(calls, [])

    def test_comments_and_literals_are_not_code(self):
        _, calls = self.links("MAIN-PARA.\n*   CALL STATIC \"OLD\"\n"
                              "    DISPLAY \"CALL STATIC 'TEXT'\"   *> CALL STATIC \"NOTE\"\n    GOBACK.")
        self.assertEqual(calls, [])

    def test_names_are_the_program_ids_and_the_entries(self):
        names, _ = self.links("MAIN-PARA.\n    GOBACK.\n    ENTRY \"second\" USING WS-A.\n    GOBACK.",
                              program_id="First")
        self.assertEqual(names, {"FIRST", "SECOND"})

    def test_free_format(self):
        path = self.write("FREE.cbl", "       >>SOURCE FORMAT IS FREE\nidentification division.\n"
                          "program-id. freeprog.\nprocedure division.\n"
                          "    call static 'ROUND2'  *> call static 'NOTE'\n    goback.\n")
        names, calls = cobparse.static_links(path)
        self.assertEqual(names, {"FREEPROG"})
        self.assertEqual(calls, [(5, "'ROUND2'", "ROUND2")])


class HasExecSqlTest(TempDirTestCase):
    def has(self, procedure):
        path, _ = self.write_cobol(support.program_text(procedure))
        return cobparse.has_exec_sql(path)

    def test_statement_in_the_code(self):
        self.assertTrue(self.has("MAIN-PARA.\n    EXEC SQL COMMIT END-EXEC."))

    def test_a_latin1_line_is_measured_in_its_own_bytes(self):
        # EXEC SQL ends at column 72 of a line saved in Latin-1; read with the
        # replacement character, each Ñ would take 3 bytes and the code area
        # would end at "EXEC"
        line = '           DISPLAY "ÑÑ"'.ljust(64) + "EXEC SQL"
        self.assertEqual(len(line.encode("latin-1")), 72)
        source = fixed(support.program_text("MAIN-PARA.")) + line + "\n           COMMIT END-EXEC.\n"
        self.assertTrue(cobparse.has_exec_sql(self.write_bytes("PROG.cbl", source.encode("latin-1"))))

    def test_exec_and_sql_on_different_lines(self):
        self.assertTrue(self.has("MAIN-PARA.\n    EXEC\n      SQL COMMIT END-EXEC."))

    def test_comment_and_literal_do_not_count(self):
        self.assertFalse(self.has("""
            MAIN-PARA.
            *    EXEC SQL COMMIT END-EXEC.
                DISPLAY "EXEC SQL IS NOT HERE"
                GOBACK.
        """))

    def test_exec_cics_is_not_sql(self):
        self.assertFalse(self.has("MAIN-PARA.\n    EXEC CICS RETURN END-EXEC."))



LATIN1_PROGRAM = fixed(support.program_text("""
    * Programa en Latin-1: año, señal
    MAIN-PARA.
        MOVE "MUÑOZ" TO WS-NAME
        GOBACK.
""", data="01  WS-NAME                   PIC X(5).\n    COPY LATCOPY.\n", program_id="LATPROG")).encode("latin-1")
LATIN1_COPYBOOK = fixed("""
    01  WS-CITY                   PIC X(6) VALUE "MÁLAGA".
""").encode("latin-1")


class SourceNotUtf8Test(TempDirTestCase):
    """A program and a copybook saved in Latin-1: every line keeps its bytes
    (cobolgen.open_source), so the copies that are generated from them do."""

    def setUp(self):
        super().setUp()
        self.write_bytes("LATCOPY.cpy", LATIN1_COPYBOOK)
        self.prog = Program(self.write_bytes("LATPROG.cbl", LATIN1_PROGRAM), [])

    def test_each_line_holds_the_bytes_of_its_file(self):
        program_lines = LATIN1_PROGRAM.splitlines()
        copybook_lines = LATIN1_COPYBOOK.splitlines()
        for line in self.prog.lines:
            source = copybook_lines if line.origin[0].endswith("LATCOPY.cpy") else program_lines
            with self.subTest(line=line.no):
                self.assertEqual(line.text.encode("utf-8", "surrogateescape"), source[line.origin[1] - 1].rstrip())

    def test_the_bytes_outside_ascii_are_never_replaced(self):
        text = "\n".join(line.text for line in self.prog.lines)
        self.assertNotIn("\ufffd", text)
        self.assertIn('"MU\udcd1OZ"', text)
        self.assertIn('"M\udcc1LAGA"', text)

    def test_the_literal_token_keeps_the_byte(self):
        self.assertIn('"MU\udcd1OZ"', [t.text for t in self.prog.tokens])

    def test_the_names_are_parsed_as_in_a_utf8_source(self):
        self.assertEqual([d.name for d in self.prog.data_items], ["WS-NAME", "WS-CITY"])
        self.assertEqual(names(self.prog.paragraphs), ["MAIN-PARA"])


class UnnamedItemTest(TempDirTestCase):
    """A data item with no name is an implicit FILLER."""

    def setUp(self):
        super().setUp()
        self.prog, self.src = self.parse_body("""
            MAIN-PARA.
                GOBACK.
        """, data="""
            01  WS-LINE.
                05  WS-CODE               PIC X(4).
                05                        PIC X(2) VALUE SPACES.
                05  WS-TEXT               PIC X(10).
        """)

    def test_the_item_is_kept_with_no_name(self):
        items = [(d.level, d.name) for d in self.prog.data_items]
        self.assertEqual(items, [(1, "WS-LINE"), (5, "WS-CODE"), (5, None), (5, "WS-TEXT")])

    def test_the_summary_shows_it_as_filler(self):
        self.assertIn("WS/LINKAGE items: 1 WS-LINE, 5 WS-CODE, 5 FILLER, 5 WS-TEXT", summary(self.prog))

    def test_the_json_gives_it_a_null_name(self):
        names = [d["name"] for d in describe(self.prog)["data_items"]]
        self.assertEqual(names, ["WS-LINE", "WS-CODE", None, "WS-TEXT"])


if __name__ == "__main__":
    unittest.main()
