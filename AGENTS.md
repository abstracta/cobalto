# AGENTS.md

Instructions for coding agents that work on Cobalto itself. To use Cobalto from an agent, to write and run test suites for COBOL programs, see [Using Cobalto from a coding agent](docs/coding-agents.md) instead.

[CONTRIBUTING.md](CONTRIBUTING.md) is the source for the rules below; this file picks out the ones an agent is most likely to break. [docs/design.md](docs/design.md) gives the reasons behind them, and is worth reading before any change larger than a small fix.

## Where things are

- [src/cobalto/](src/cobalto/): the CLI, a Python package. The module map is in the [reference](docs/reference.md#source-layout). It also holds the COBOL core (`lib/`) and the built-in profiles (`profiles/`).
- [vscode-cobalto/](vscode-cobalto/): the VS Code extension, in TypeScript. Its [DEVELOPMENT.md](vscode-cobalto/DEVELOPMENT.md) covers its build and checks.
- [tests/](tests/): Cobalto's own tests.
- [examples/](examples/): the example project, eight synthetic programs and their suites, and in `batch-step/` a second project, a batch step with embedded SQL.
- [docs/](docs/): the reference, the design document and the guides.

## Setup

You need Python 3.9 or later and GnuCOBOL 3.x. From the root of the working copy:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e .
```

That installs the `cobalto` command, and its alias `cblt`, from the working copy. The tests do not need it: they import the package from `src/`.

An editable install runs the code of the working copy it was made in. In another clone or in a git worktree, a `cobalto` found on the `PATH` may run the code of a different checkout. To run the CLI of the working copy you are in, without installing anything, use the package in `src/`:

```bash
cd examples
PYTHONPATH=../src python3 -m cobalto list
```

## Tests

```bash
python3 tests/run.py
```

It runs every layer of the CLI's tests (`unit`, `cli`, `interface`, `examples` and `dialects`) and ends with 0 when all of them pass. Run it before you report a change as done.

- `python3 tests/run.py --extension` also runs the lint and the unit tests of the VS Code extension. It needs Node.js and `npm ci` run once in `vscode-cobalto/`. Run it whenever you touch `vscode-cobalto/`.
- `python3 tests/run.py unit cli` runs only those layers, and `--list` names them all. `python3 tests/cli/selftest.py E401 W305` runs only those scenarios.
- [tests/README.md](tests/README.md) says what each layer covers.

Three traps:

- CI does not run the compiler you probably have. It runs the layers on Ubuntu 24.04 with GnuCOBOL 3.1.2 (the `gnucobol3` package), on Python 3.9 and 3.13. Homebrew installs GnuCOBOL 3.2, and the macOS leg of CI runs on release tags only. A change that passes on your machine can fail in CI, and the other way round: check `cobc --version`, name that version in your report, and do not rely on behavior that only one of the two versions has.
- `cobalto test` in `examples/` ends with exit code 1 on purpose: two test cases fail by design. That is not a regression. The check for the examples is `python3 tests/examples/selftest.py`, which compares their outcome with `tests/examples/expected.json`.
- `python3 tests/examples/selftest.py --update` rewrites `expected.json`. Run it only when a change to the outcome of the examples is intended, and read the diff before committing it. Never run it to make a failing layer pass.

## Rules a change has to respect

- **Standard library only, on Python 3.9.** No dependencies in `pyproject.toml`, no imports from outside the standard library, and no syntax newer than 3.9, such as `match` or `X | Y` type unions. CI runs the CLI's layers on Python 3.9 and 3.13, so a newer local Python does not catch a mistake here.
- **COBOL 85 in fixed format**, in the core (`src/cobalto/lib/`) and in everything the CLI generates: no extensions, no intrinsic functions, no line past column 72. A comment is a line with `*>` in column 7, never a bare `*`: an in-program copy keeps the format of its program, which may be free format, and the core is copied into it. `tests/dialects/` checks it in eight strict dialects of GnuCOBOL, and `tests/unit/test_cobolgen.py` checks the comments. Do not change the core without an issue that discusses it first: every compiler listed as verified would have to be verified again.
- **Columns and lengths are counted in bytes, and a source keeps its bytes.** A compiler cuts a fixed-format line at its 72nd byte, not at its 72nd character, and a program may be saved in a code page other than UTF-8. Measure and cut generated COBOL with `width` and `cut` of `src/cobalto/cobolgen.py`, never with `len()` or a slice of the text. Take the code area of a line of a program with `cobparse.fixed_code`. Read a program or a copybook, and write a generated source, with `cobolgen.open_source`, which keeps every byte that is not valid UTF-8; opening one with `errors="replace"` changes the program that gets compiled. Decode what a compiler or a program printed with `results.decode_output`. Pass text that quotes a source through `cobolgen.shown` before it reaches the console, a JSON output or a prompt, and never before it goes back into a generated source.
- **A code for every message.** A new error or warning goes in the catalog in `src/cobalto/messages.py`, gets a scenario in `tests/cli/selftest.py`, and is listed in the "Output" section of [docs/reference.md](docs/reference.md#output). The first digit of a code is its area: 1 for the project, the profile and the host, 2 for the DSL and the build, 3 for the run and its results, 4 for in-program mode, 5 for `debug`, 6 for `suggest`. Take the next free number in the area, and never reuse or renumber a code: a script or a CI step may match on it.
- **Outputs that other programs read are contracts, versioned with `schema`.** These are the `--json` outputs, `build/results.json`, the JUnit properties and the JSON files in `build/`, and the VS Code extension is one of their readers. Adding a field is fine. Changing or removing one means raising `SCHEMA` in `src/cobalto/messages.py`, updating `SUPPORTED_SCHEMA` in `vscode-cobalto/src/dap/schema.ts` when the extension reads the new format, and listing the change in [CHANGELOG.md](CHANGELOG.md).
- **Never a silent pass.** When Cobalto cannot check something faithfully, it reports an error or a warning. Do not make a check pass by skipping it, by catching and ignoring an exception, or by loosening a comparison.
- **The documentation says only what has been verified**, with the compiler, its version and the platform. Write "not verified" instead of "should work".
- **Everything is in English**: code, comments, messages, documentation and commits.
- **Synthetic data only.** Programs, suites and test fixtures use made-up names and data. Never add COBOL, output, host names or paths from a real system.

## What a change comes with

- A unit test in `tests/unit/` for each module it touches.
- A scenario in `tests/cli/selftest.py` if it changes what the CLI prints, writes or returns.
- Unit tests for the modules of the extension that do not depend on VS Code, if it touches `vscode-cobalto/`.
- A changelog entry if it changes the CLI, the suite language, the COBOL core, the built-in profiles or the files the CLI writes. It is a new file in [changelog.d/](changelog.d/), named after the branch without its type (`52-non-ascii-reports.md`), never an edit of [CHANGELOG.md](CHANGELOG.md): two pull requests that add a line to the same section of that file conflict with each other. The entry starts with `- ` and says what a user sees: the behavior before, the behavior now, and the issue it closes. A change to the extension goes in [vscode-cobalto/CHANGELOG.md](vscode-cobalto/CHANGELOG.md) instead; the extension has its own version.
- The documentation that describes what changed:
  - [docs/reference.md](docs/reference.md) for anything a user can type, read or configure. A statement that something is verified names the compiler, its version and the platform it was verified with, and so does the profiles table.
  - [docs/design.md](docs/design.md) when a mechanism changes: the generated COBOL, the results protocol, in-program mode, coverage or the profiles.
  - The skill in [.claude/skills/cobalto/](.claude/skills/cobalto/) when the suite language, a command or a message that an agent acts on changes: `SKILL.md` and `references/dsl.md` are copied into other projects, and agents write suites from them.
  - The roadmap table of [README.md](README.md) when the change moves one of its rows.

Do not raise `__version__` in `src/cobalto/__init__.py`, move the entries of `changelog.d/` into `CHANGELOG.md`, date a section of the changelog or create a tag as part of a change. Those belong to a release, which a maintainer does with the steps in [CONTRIBUTING.md](CONTRIBUTING.md#releasing).

## Branches, commits and pull requests

- Changes reach `main` through a pull request, never with a direct push. Work on a branch named `<type>/<short-description>`, in lowercase with hyphens, with the issue number first when there is one: `fix/52-non-ascii-reports`, `feature/batch-step-fixtures`, `docs/46-batch-scope`. The types are `feature`, `fix`, `chore`, `docs`, `refactor` and `test`.
- One topic per pull request. A defect you find on the way that is not part of the topic gets an issue, not a commit in the same branch.
- The title of a commit is an imperative sentence that says what Cobalto does after it, such as "Count the columns of a fixed-format line in bytes in the parser and pad80". The body says what happened before, what happens now and why, and names the functions and the message codes involved.
- CI has to pass before a pull request is merged.

When you report a change or open its pull request, say which test layers you ran, with which compiler and version, and what could not be verified.
