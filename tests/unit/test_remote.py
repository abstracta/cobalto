"""Unit tests for cobalto.remote: the manifest that 'report' reads to know
what a run returned by hand from the host was made of."""
import json
import os
import unittest

import support  # noqa: F401  (puts src/ on sys.path)
from support import TempDirTestCase

from cobalto.model import Generated, SuiteRef
from cobalto.remote import MANIFEST, read_manifest, write_manifest

LEFT_OUT = {"id": "TSTAEXT", "file": "tests/A.cblt", "description": "Calls the debit",
            "calls": [{"where": "tests/A.cblt:10", "call": "CALL 'ACCTUPD'", "program": "src/ACCTUPD.cbl"}],
            "cases": [{"name": "the debit returns zero", "ignored": False}]}


class ManifestTest(TempDirTestCase):
    def setUp(self):
        super().setUp()
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)

    def round_trip(self, gen):
        write_manifest(".", "remote-sim", {"results_format": "fixed200"}, gen)
        return read_manifest(MANIFEST)

    def test_suites_left_out_of_the_run_survive_the_round_trip(self):
        gen = Generated(suites=[SuiteRef("TSTZ", "tests/Z.cblt", "Runs")], left_out=[LEFT_OUT])
        man, back = self.round_trip(gen)
        self.assertEqual((man["profile"], [s.id for s in back.suites]), ("remote-sim", ["TSTZ"]))
        self.assertEqual(back.left_out, [LEFT_OUT])

    def test_a_manifest_written_before_left_out_existed_has_none(self):
        man, _ = self.round_trip(Generated(suites=[SuiteRef("TSTZ", "tests/Z.cblt", "Runs")]))
        del man["left_out"]
        with open(MANIFEST, "w", encoding="utf-8") as fh:
            json.dump(man, fh)
        _, back = read_manifest(MANIFEST)
        self.assertEqual(back.left_out, [])


if __name__ == "__main__":
    unittest.main()
