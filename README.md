<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/logo/cobalto-logo-white.svg"><img src="docs/logo/cobalto-logo.svg" alt="Cobalto" width="360"></picture></p>

# Cobalto

[![PyPI](https://img.shields.io/pypi/v/cobalto?label=PyPI)](https://pypi.org/project/cobalto/) [![Visual Studio Marketplace](https://vsmarketplacebadges.dev/version/abstracta.vscode-cobalto.svg)](https://marketplace.visualstudio.com/items?itemName=abstracta.vscode-cobalto) [![Open VSX](https://img.shields.io/open-vsx/v/abstracta/vscode-cobalto?label=Open%20VSX)](https://open-vsx.org/extension/abstracta/vscode-cobalto)

**Unit testing for COBOL that runs wherever your COBOL runs.**

Cobalto lets a team test, debug and understand its COBOL with the compiler it already has: no new licenses and no vendor lock-in. Tests are written in a small language that reads like COBOL and run from the command line or from VS Code, where a suite can also be debugged in COBOL terms, with the program's own statements and data names. Results come out in JUnit, LCOV, Cobertura XML and SonarQube's generic format, so they fit into an existing CI pipeline, and an AI model can propose a first draft of a suite for a person to review.

It is an open source project by [Abstracta](https://abstracta.us), created by Fabian Baptista and released under Apache-2.0.

![Cobalto in VS Code: a failing test case, a debugging session that steps into the program down to the defect, the fix, and the suites passing with coverage](vscode-cobalto/images/demo.gif)

## Why

COBOL systems run critical processes in banks, insurers, government agencies and utilities, and the teams that maintain them change business logic with no tests to tell them when something breaks. The unit testing tools that exist for COBOL are tied to one compiler, one platform or one license, or are no longer maintained. For many teams the alternative is not another tool but no unit tests at all.

Cobalto gives a program a suite that does not depend on where it is compiled: the part that runs inside the COBOL is standard COBOL 85, and everything specific to an environment lives in a profile. GnuCOBOL shows the value of this on a single machine: the same suite compiled with the IBM or the Micro Focus dialect catches behavior that changes with the compiler, such as rounding, binary field sizes and truncation.

Cobalto is not a migration tool: it does not translate, convert or move code. A migration is one of the changes a suite makes safer, along with everyday maintenance, refactoring and a change of compiler or dialect. It is also the one where a portable suite pays off most, because the same tests run before and after.

## How it works

- **Portable core.** The assertions, the test context and the driver that runs the suites are plain COBOL 85, fixed format, with no extensions.
- **One profile per environment.** How to compile, link and run, where the results file goes, and whether the build happens on another machine over ssh, all live in a declarative profile. Adding a compiler means writing a profile, not touching the core.
- **A CLI with no dependencies.** Python 3, standard library only. It discovers the suites, generates the test COBOL, compiles, runs, reads the results and writes the console output and the reports. It works on any machine with Python, with or without internet access.
- **A VS Code extension.** Test Explorer, coverage in the gutter and debugging in COBOL terms (breakpoints in the suite, stepping by statement, conditions written in COBOL, changing values) on top of the same project and the same CLI. It is on the [Visual Studio Marketplace](https://marketplace.visualstudio.com/items?itemName=abstracta.vscode-cobalto) and on [Open VSX](https://open-vsx.org/extension/abstracta/vscode-cobalto).

## What you can test

**Whole programs.** A suite describes test cases that call the program under test through its interface (`CALL ... USING`) and check the results with readable assertions:

```cobol
       TESTSUITE TSTDISC 'Discounts by amount'

       WORKING-STORAGE SECTION.
       01  WS-AMOUNT                 PIC 9(7)V99.
       01  WS-RESULT                 PIC 9(7)V99.
       01  WS-CATEGORY               PIC X(10).

       TESTCASE 'premium amount gets 20%'
           MOVE 2000 TO WS-AMOUNT
           CALL "DISCOUNT" USING WS-AMOUNT WS-RESULT WS-CATEGORY
           EXPECT WS-RESULT TO BE NUMERIC 1600
           EXPECT WS-CATEGORY TO BE 'PREMIUM'
```

**Single paragraphs of a program, without refactoring it.** With in-program mode, Cobalto injects the suite into a copy of the program. Test cases can `PERFORM` any paragraph, read and set any `WORKING-STORAGE` field, and replace, one test case at a time, calls to other programs, file access, embedded SQL, `EXEC DLI` and the system date. `RUN` executes the original flow from its entry point, with the program's `STOP RUN` ending the test case instead of the process:

```cobol
       TESTSUITE TSTINV 'Invoicing (in-program on INVOICE)'
       PROGRAM INVOICE

       TESTCASE 'full process with mocked files'
           MOCK FILE CUST-FILE
               ON READ
                   EVALUATE CBLT-READ-COUNT
                       WHEN 1
                           MOVE "C001ACME      000200000" TO CUST-REC
                       WHEN OTHER
                           SET CBLT-AT-END TO TRUE
                   END-EVALUATE
           END-MOCK
           PERFORM 2000-PROCESS
           EXPECT WS-TOTAL TO BE NUMERIC 1600
           VERIFY CALL 'DISCOUNT' HAPPENED ONCE
           VERIFY PARAGRAPH 3000-END NEVER HAPPENED
```

A mock applies only to the test case that declares it. Every other test case runs the original code.

**Interface and internal cases.** The report marks each test case as an *interface* case, which only looks at what goes into the program and what comes out, or an *internal* case, which runs a paragraph or looks at the program's own fields. Interface cases are the ones that still make sense after the program is rewritten or translated.

**Coverage with any compiler.** With `--coverage`, the CLI instruments a copy of each program under test and measures statements, the branches of `IF`, `EVALUATE` and `SEARCH`, compound conditions by operand, and paragraphs, without gcov or a special runtime. The result goes to the console and to LCOV, Cobertura XML and SonarQube's generic format.

**Results as data.** `cobalto test --json` writes the whole run as JSON: totals, every test case, the expected and actual value of each assert and, with `--coverage`, coverage. The same model is saved to `build/results.json`, so a script never has to read console text. [Using Cobalto from a coding agent](docs/coding-agents.md) covers the Claude Code skill, the loop it follows and which of these outputs an agent can rely on.

**A draft suite proposed by AI.** `cobalto suggest` asks a model for a suite for a program, compiles it, runs it with coverage and feeds back what failed or was left uncovered, in rounds. The result is a draft of characterization tests for a person to review, and everything sent to the provider is kept in `build/ai/`.

**What it leaves to other tools.** In a batch system, Cobalto tests the programs, one at a time. The JCL itself (`DD` statements, conditions between steps, restart), the job network and its scheduler (the order of the jobs, their dependencies, reruns), file transfers such as FTP, and flows that cross platforms, are outside it: each program in such a flow can be tested on its own, and the flow as a whole needs other tools. At the edge of the program, from the release after 0.8.0, `EXPECT RETURN-CODE` checks the return code it hands to its job step: [`examples/batch-step/`](examples/batch-step/) shows it on a step with a flat file, embedded SQL, `COMMIT` and `ROLLBACK`. Still open: testing a program as a job step, with fixture files in and golden files out ([#38](https://github.com/abstracta/cobalto/issues/38)); and mocking the files of a `SORT` or `MERGE` with `USING` or `GIVING` ([#50](https://github.com/abstracta/cobalto/issues/50)). [Section 6.7 of the design](docs/design.md#67-where-testing-stops-in-a-batch-system) says where the line is drawn and why.

## Status

What exists today, and how far each part has been verified:

| Capability | Verification |
|---|---|
| COBOL 85 core (assertions, context, driver) | `cobc -fsyntax-only` with no errors or warnings in the eight strict dialects of GnuCOBOL. Compiled, linked and run with VSI COBOL on OpenVMS |
| External and in-program suites, with mocks per test case (paragraphs, `CALL`, files, `EXEC SQL`, `EXEC DLI`, clock) | GnuCOBOL 3.2 on the eight example programs, one of them in free format: 111 test cases, 438 asserts, 2 intentional failures, 6 skipped. 48 interface cases and 62 internal ones; the one test written in plain COBOL, without the DSL, is not classified. Embedded SQL runs with no precompiler and no database: the copy carries its own `SQLCA` and a statement with no mock fails the test case (Cobalto's own tests and the `batch-step` example, GnuCOBOL 3.2). The SQL mock is not verified with a real precompiler. `EXEC DLI` runs in the same way with no translator and no database (Cobalto's own tests, GnuCOBOL 3.2). Literals joined with `&` are kept in the statements the in-program copy rebuilds, in free and in fixed format (Cobalto's own tests, GnuCOBOL 3.2) |
| In-program mode on code that was not written for Cobalto | The in-program copy with coverage compiles and runs for 284 of the 298 programs of [ACAS](https://sourceforge.net/projects/acas/), an open source accounting system in free-format GnuCOBOL (GnuCOBOL 3.2.0, macOS). It measures that the copy builds, not the behavior of those programs: see [the reference](docs/reference.md#checked-against-real-world-code) |
| Portable coverage by statement, branch, condition and paragraph | GnuCOBOL 3.2. The Sonar report was checked with SonarQube Community; Sonar's COBOL analyzer (Enterprise edition) was not tried |
| The same suite across dialects: profiles `gnucobol-ibm` and `gnucobol-mf` | With `-std=ibm` five more test cases fail and with `-std=mf` two more, because of rounding and the size and truncation of binary fields. `gnucobol-ibm-ebcdic` adds the EBCDIC collating sequence and sign of z/OS (GnuCOBOL 3.2 or later): the examples give the same outcome as with `gnucobol-ibm` |
| VS Code extension | macOS with GnuCOBOL 3.2, lldb-dap from Xcode and VS Code 1.147. On Linux, the debug adapter was verified over the protocol in a container |
| AI-assisted drafts (`cobalto suggest`) | Claude on three of the example programs: 36 test cases proposed in two rounds, all passing |
| Remote profiles (build and run on another machine) | The ssh mechanics are verified with a local simulator, where two test cases that use an indexed file still fail. For hosts without ssh, `cobalto report` reads a results file and a screen capture brought back by hand |

| Compiler | Status |
|---|---|
| GnuCOBOL 3.x on Linux and macOS | Verified |
| VSI COBOL V3.1-0007 on OpenVMS V8.4-2L3 | Verified with the generated DCL scripts run by hand and the results read by `cobalto report`. The generated build script was edited after that run (its labels were renamed), and the comments of the core and of the generated COBOL changed from `*` to `*>` in column 7 ([#5](https://github.com/abstracta/cobalto/issues/5)). Neither change has been run on OpenVMS. Automation over ssh is not verified |
| Micro Focus | Profile template only. Not verified |
| IBM Enterprise COBOL | No profile yet. Not verified |

Running on any compiler that follows the standard is the design goal. The table above is what has been checked.

## Roadmap

The first release is 0.8.0, on PyPI, and every release is listed in the [changelog](CHANGELOG.md). Until 1.0, the CLI, the suite language and the file formats can still change. This is what is missing to get there:

| Area | Today | Needed for 1.0 |
|---|---|---|
| Compilers | GnuCOBOL and VSI COBOL verified | Micro Focus and IBM Enterprise COBOL verified with a real run |
| Remote builds | The ssh mechanics run against a local simulator | A build and a run over ssh on a real host |
| SQL mock | Runs without a precompiler (GnuCOBOL profiles); with a precompiler, covered by Cobalto's own tests but never run through one | Verified with a real precompiler |
| Batch steps | A program runs whole with `RUN`, with its files, calls and clock replaced per test case; from the release after 0.8.0, `EXPECT RETURN-CODE` checks the return code it hands to the job step | A program tested as a job step, with fixture files in, golden files out and its return code ([#38](https://github.com/abstracta/cobalto/issues/38)) |
| VS Code extension | On the [Marketplace](https://marketplace.visualstudio.com/items?itemName=abstracta.vscode-cobalto) and [Open VSX](https://open-vsx.org/extension/abstracta/vscode-cobalto). Verified on macOS; on Linux, only the debug adapter | Verified end to end on Linux |
| Windows | Not tried | Verified, or documented as not supported |
| Stability | Interfaces can change between minor versions, and every change is listed in the changelog | The CLI, the suite language and the results format frozen and versioned |

The compiler rows are the ones where outside help counts most: see [Adding a compiler](docs/adding-a-compiler.md).

## Try it

You need Python 3.9 or later and GnuCOBOL 3.x (`brew install gnucobol` on macOS, the `gnucobol3` package on Debian and Ubuntu). Install the CLI from PyPI, in a virtual environment; it adds the `cobalto` command and its short alias `cblt`:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install cobalto
```

The virtual environment keeps the install out of the system Python, which Homebrew and recent Debian and Ubuntu do not let `pip` modify. The command is available while the environment is active.

To work from VS Code, also install the extension, `abstracta.vscode-cobalto`. It is on the [Visual Studio Marketplace](https://marketplace.visualstudio.com/items?itemName=abstracta.vscode-cobalto) and on [Open VSX](https://open-vsx.org/extension/abstracta/vscode-cobalto), where Cursor, VSCodium and other editors built on VS Code look for extensions:

```bash
code --install-extension abstracta.vscode-cobalto
```

The extension runs the same CLI. [Its README](vscode-cobalto/README.md) says where it looks for it.

The example project is in this repository. Clone it and run its suites:

```bash
git clone https://github.com/abstracta/cobalto.git
cd cobalto/examples
```

```bash
cobalto test --coverage
```

```bash
cobalto test --profile gnucobol-ibm
```

```bash
cobalto test --json
```

The example project includes two test cases that fail on purpose, so these commands end with exit code 1.

To start a project of your own:

```bash
cobalto init /path/to/my/project
```

To install from a clone instead, for example to try a change that is not released yet, run `python3 -m pip install .` from the root of the clone, in a virtual environment.

To write a first suite step by step, see [First suite in 15 minutes](docs/reference.md#first-suite-in-15-minutes) in the reference.

## Where things are

| Path | What it is |
|---|---|
| [src/cobalto/](src/cobalto/) | The tool, as a Python package: the CLI, the COBOL core (`lib/`) and the built-in profiles (`profiles/`) |
| [examples/](examples/) | The example project: eight programs (`src/`), their suites (`tests/`) and its `cblt.json`. `batch-step/` is a second project, a batch step with embedded SQL |
| [docs/reference.md](docs/reference.md) | The reference for the DSL, the project file, profiles, coverage, debugging and AI-assisted drafts |
| [docs/design.md](docs/design.md) | How Cobalto is built and why: the portable core, the results protocol, in-program mode, coverage, and the limits of each |
| [docs/adding-a-compiler.md](docs/adding-a-compiler.md) | How to try Cobalto with another compiler and contribute its profile |
| [docs/coding-agents.md](docs/coding-agents.md) | Using Cobalto from a coding agent: the Claude Code skill, its loop and the outputs an agent can rely on |
| [vscode-cobalto/](vscode-cobalto/) | The VS Code extension |
| [tests/](tests/) | Cobalto's own tests: `python3 tests/run.py` runs them all; its [README](tests/README.md) describes each layer |
| [.claude/skills/cobalto/](.claude/skills/cobalto/) | A Claude Code skill for writing and running Cobalto suites |
| [AGENTS.md](AGENTS.md) | Instructions for coding agents that work on Cobalto itself |
| [docs/logo/](docs/logo/) | Logo |

## Contributing

The most useful contribution is running Cobalto on a compiler it has not been verified with and reporting what happened, whether it worked or not: [Adding a compiler](docs/adding-a-compiler.md) explains how, and it needs no change to the code. For problems, fixes and everything else, see [CONTRIBUTING.md](CONTRIBUTING.md).

## About the name

Cobalto is COBOL plus cobalt (*cobalto* in Spanish), element 27, a stable metal that resists heat and corrosion. **CBLT** is its technical abbreviation, used where standard COBOL needs short names: the `PROGRAM-ID`s of the library (`CBLTEQ`), the context copybook (`CBLTCTX`), the message codes (`CBLT-E200`), the suite extension (`.cblt`) and the CLI.

## License

Apache-2.0. See [LICENSE](LICENSE). Cobalto borrows ideas from earlier COBOL unit testing projects, but includes no code from them: the parser, the rewriter, the COBOL library, the CLI and the extension were written from scratch.
