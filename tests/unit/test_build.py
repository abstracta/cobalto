"""Unit tests for cobalto.build: which programs under test turn on the
keeping of RETURN-CODE in the external suites.

The sources are small synthetic files; no compiler is needed.
"""
import unittest

import support
from support import TempDirTestCase

from cobalto.build import sources_use_return_code


class SourcesUseReturnCodeTest(TempDirTestCase):
    def source(self, name, *lines):
        return self.write(name, "".join(line + "\n" for line in lines))

    def test_a_program_that_sets_it(self):
        self.assertTrue(sources_use_return_code([
            self.source("A.cbl", "       PROCEDURE DIVISION.", "           MOVE 12 TO RETURN-CODE", "           GOBACK."),
        ]))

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

    def test_no_sources(self):
        self.assertFalse(sources_use_return_code([]))


if __name__ == "__main__":
    unittest.main()
