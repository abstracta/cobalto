"""Unit tests for cobalto.remote: the manifest that 'report' reads to know
what a run returned by hand from the host was made of, and the sources it
stages for the host, which keep their bytes."""
import json
import os
import unittest

import support  # noqa: F401  (puts src/ on sys.path)
from support import TempDirTestCase

from cobalto.model import Generated, SuiteRef
from cobalto.remote import MANIFEST, read_manifest, stage_remote, write_manifest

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



class StageNotUtf8Test(TempDirTestCase):
    """A program and a copybook saved in Latin-1 reach build/remote/ with
    their bytes, in every source format a remote profile can ask for."""

    PROGRAM = ('       IDENTIFICATION DIVISION.\n'
               '       PROGRAM-ID. LATPROG.\n'
               '      * Programa en Latin-1: año, señal.\n'
               '       PROCEDURE DIVISION.\n'
               '           DISPLAY "MUÑOZ"\n'
               '           GOBACK.\n').encode("latin-1")
    COPYBOOK = '       01  WS-CITY                   PIC X(6) VALUE "MÁLAGA".\n'.encode("latin-1")

    def stage(self, **prof):
        os.makedirs(os.path.join(self.tmp, "lib"))
        cfg = {"lib": os.path.join(self.tmp, "lib"), "copybooks": [os.path.join(self.tmp, "copy")]}
        driver = self.write("build/CBLTDRV.cbl", "       IDENTIFICATION DIVISION.\n")
        program = self.write_bytes("src/LATPROG.cbl", self.PROGRAM)
        self.write_bytes("copy/LATCOPY.cpy", self.COPYBOOK)
        stage, _, _, _ = stage_remote(cfg, dict(prof, scripts={}), {"build": os.path.join(self.tmp, "build")},
                                      driver, [], [], [program])
        return {name: self.read_bytes(os.path.join("build", "remote", name)) for name in os.listdir(stage)}

    def test_ansi_format_keeps_every_byte(self):
        staged = self.stage()
        self.assertEqual(staged["LATPROG.CBL"], self.PROGRAM)
        self.assertEqual(staged["LATCOPY.CPY"], self.COPYBOOK)

    def test_80_column_cards_keep_every_byte_and_take_80_bytes(self):
        staged = self.stage(pad80=True)
        self.assertEqual([line.rstrip() for line in staged["LATPROG.CBL"].splitlines()],
                         self.PROGRAM.splitlines())
        self.assertEqual({len(line) for line in staged["LATPROG.CBL"].splitlines()}, {80})
        self.assertEqual(staged["LATCOPY.CPY"].rstrip(), self.COPYBOOK.rstrip())

    def test_terminal_format_keeps_every_byte(self):
        staged = self.stage(source_format="terminal")
        self.assertIn(b"* Programa en Latin-1: a\xf1o, se\xf1al.\n", staged["LATPROG.CBL"])
        self.assertIn(b'     DISPLAY "MU\xd1OZ"\n', staged["LATPROG.CBL"])
        self.assertIn(b' 01  WS-CITY                   PIC X(6) VALUE "M\xc1LAGA".\n', staged["LATCOPY.CPY"])
        self.assertNotIn(b"\xef\xbf\xbd", b"".join(staged.values()))


if __name__ == "__main__":
    unittest.main()
