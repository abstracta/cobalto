# Cobalto's own tests

These are the tests of the tool itself. The suites that show how to use Cobalto are in [`examples/`](../examples/).

```bash
python3 tests/run.py
```

runs every layer of the CLI and ends with 0 when all of them pass; `python3 tests/run.py --extension` adds the VS Code extension, and `python3 tests/run.py --list` names the layers. None of them needs Cobalto installed: they use the package in `src/`.

| Layer | Command | What it covers | Needs |
|---|---|---|---|
| `unit` | `python3 -m unittest discover -s tests/unit` | The modules of the CLI one by one: the COBOL parser, coverage, the DSL, the configuration | Python |
| `cli` | `python3 tests/cli/selftest.py` | The CLI end to end on a minimal project per scenario: one scenario per `CBLT-Exxx` / `CBLT-Wxxx` message, the happy paths and the structured outputs | GnuCOBOL |
| `interface` | `python3 tests/interface/selftest.py` | Interface tests: `RUN`, the rewrite of `STOP RUN` / `GOBACK` / `EXIT PROGRAM`, the classification of test cases | GnuCOBOL |
| `examples` | `python3 tests/examples/selftest.py` | The example projects, `examples/` and `examples/batch-step/`, with each profile that works on one machine, compared with `tests/examples/expected.json` | GnuCOBOL |
| `dialects` | `python3 tests/dialects/selftest.py` | Everything Cobalto contributes to a build, checked with `cobc -fsyntax-only` in the eight strict dialects of GnuCOBOL. The free-format example program and its copies are not checked in the three that have no free format (COBOL 85, IBM and RM) | GnuCOBOL |

[`fixtures/sql/`](fixtures/sql/) is a small project with embedded SQL and no database: an account debit that commits or rolls back, and a cursor loop with `WHENEVER`. The `cli` layer runs its suites without a precompiler and the `dialects` layer checks the copies generated from it. [`fixtures/dli/`](fixtures/dli/) is the same for `EXEC DLI`, with no translator and no database: a batch step that deletes the cancelled items of every order and takes a checkpoint, and one that closes orders and restarts from its last checkpoint.

The extension has its own: `npm run lint` and `npm test` in [`vscode-cobalto/`](../vscode-cobalto/), plus the checks against a debugger and inside VS Code that its [DEVELOPMENT.md](../vscode-cobalto/DEVELOPMENT.md) describes.

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs these layers on every push to `main` and every pull request: the CLI ones on Linux, and the lint, unit tests and packaging of the extension. On a release tag of the CLI it also runs the CLI ones on macOS. [`.github/workflows/release.yml`](../.github/workflows/release.yml) builds the package, installs the wheel in a clean environment and runs the example regression with it, on the pull requests that touch the packaging and before every release.

## Defects found in code from somewhere else

Several scenarios of the `cli` layer come from defects found by running Cobalto on a real system, not on the examples: `COPY-COMMENT`, `COPY-LEADING`, `PERFORM-FOREVER`, `UNTIL-EXIT`, `CALL-STATIC`, `W315`, `ENTRY-USING`, `E406-ANY-LENGTH`, `ANY-LENGTH`. The [reference](../docs/reference.md#checked-against-real-world-code) says which system and what was measured.

The rule for such a defect: it enters this repository as a synthetic reproduction, never as the code it was found in. Reduce it to the smallest made-up program that shows it, with made-up names and data, and add that program as a scenario of `tests/cli/selftest.py` and as a unit test of the module that had the defect. The original program, its copybooks and its data stay out of the repository, of the issue and of the pull request, whatever its license.

## The examples are a demo, and they fail on purpose

Two test cases of the example project fail by design: one shows what a failure looks like in the report and the other finds a defect seeded in a program. `cobalto test` therefore ends with exit code 1 in `examples/`, the same code a real regression would give.

`tests/examples/selftest.py` is what a build runs instead. It runs the examples in a temporary copy and compares the outcome with `expected.json`: the exit code, the totals, every test case that does not pass with its status, and the coverage totals, for each profile. It ends with 0 when the examples behave as recorded, failures included. A profile that needs an option of `cobc` that the installed GnuCOBOL lacks is skipped, with a `SKIP` line and a count in the summary: `gnucobol-ibm-ebcdic` needs GnuCOBOL 3.2, so CI checks it only on the macOS leg, which runs on release tags.

When the examples change on purpose, record the new outcome and read the diff before committing it:

```bash
python3 tests/examples/selftest.py --update
```
