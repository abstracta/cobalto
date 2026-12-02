"""Unit tests for cobalto.build: what a build with no SQL precompiler
compiles. The programs are small and synthetic. No compiler is needed."""
import contextlib
import io
import os
import unittest

import support
from support import TempDirTestCase, fixed

from cobalto import build
from cobalto.config import load_config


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


if __name__ == "__main__":
    unittest.main()
