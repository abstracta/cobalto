"""Unit tests for cobalto.remote: the manifest that 'report' reads to know
what a run returned by hand from the host was made of, the sources it
stages for the host, which keep their bytes, and the output of a run on
the host as Cobalto reads it."""
import argparse
import contextlib
import io
import json
import os
import unittest

import support  # noqa: F401  (puts src/ on sys.path)
from support import TempDirTestCase

from cobalto.model import Generated, SuiteRef
from cobalto.remote import MANIFEST, clean_screen, read_manifest, run_remote, stage_remote, write_manifest
from cobalto.results import decode_lines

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

    def test_the_test_cases_each_suite_declares_survive_the_round_trip(self):
        # 'report' checks that each DSL suite reported every test case (CBLT-W313)
        gen = Generated(suites=[SuiteRef("TSTZ", "tests/Z.cblt", "Runs"), SuiteRef("TSTHAND", "tests/TSTHAND.cbl")],
                        declared={"TSTZ": 3})
        man, back = self.round_trip(gen)
        self.assertEqual(man["declared"], {"TSTZ": 3})
        self.assertEqual(back.declared, {"TSTZ": 3})

    def test_a_manifest_written_before_declared_existed_checks_no_suite(self):
        man, _ = self.round_trip(Generated(suites=[SuiteRef("TSTZ", "tests/Z.cblt", "Runs")], declared={"TSTZ": 3}))
        del man["declared"]
        with open(MANIFEST, "w", encoding="utf-8") as fh:
            json.dump(man, fh)
        _, back = read_manifest(MANIFEST)
        self.assertEqual(back.declared, {})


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


class RunRemoteTest(TempDirTestCase):
    """A host that ends the lines it sends with CRLF, running a program that
    displays Latin-1 bytes. The host is a shell in the staging folder, as
    with remote-sim. printf takes octal escapes: \\321 is the byte D1, the
    Latin-1 "Ñ", and \\205 the byte 85."""

    RUN = (r"printf 'CBLT-T|TSTNAME\r\nCBLT-C|the name\r\nname: MU\321OZ\r\nwait\205 done\r\n"
           r"CBLT-RUN-OK\r\n'; printf 'A\321O\r\n' >&2")

    def setUp(self):
        super().setUp()
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)

    def test_the_output_of_the_run_reads_as_written(self):
        os.makedirs("lib")
        driver = self.write(os.path.join("build", "CBLTDRV.cbl"), "       IDENTIFICATION DIVISION.\n")
        prof = {"remote": "sh -c", "upload": "true", "fetch": "true", "invoke": "cd {stage} && sh {script}",
                "scripts": {"compile": "B.SH", "run": "R.SH"}, "compile": "echo CBLT-BUILD-OK", "run": self.RUN,
                "results_format": "fixed200"}
        a = argparse.Namespace(host=None, remote_dir=None, generate_only=False, no_run=False, verbose=False)
        with contextlib.redirect_stdout(io.StringIO()):
            _, outputs, rc = run_remote({"lib": "lib"}, prof, "crlf-host", a, {"build": "build"},
                                        Generated(driver=driver))
        self.assertEqual(rc, 0)
        self.assertEqual(outputs[("TSTNAME", "the name")], ["name: MUÑOZ", "wait\x85 done"])
        self.assertEqual(outputs[("__stderr__", None)], ["AÑO"])


class CleanScreenTest(unittest.TestCase):
    def test_a_byte_85_of_a_latin1_line_does_not_split_it(self):
        screen = decode_lines(b"CBLT-C|case\r\nwait\x85 done\r\n$ SET NOVERIFY\r\nCBLT-RUN-OK\r\n")
        self.assertEqual(clean_screen(screen), "CBLT-C|case\nwait\x85 done")


if __name__ == "__main__":
    unittest.main()
