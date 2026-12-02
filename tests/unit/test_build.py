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

    def test_no_sources(self):
        self.assertFalse(sources_use_return_code([]))


if __name__ == "__main__":
    unittest.main()
