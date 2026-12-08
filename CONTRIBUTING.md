# Contributing to Cobalto

Thank you for looking into this. The contributions that help most are, in this order:

1. **Running Cobalto on a compiler it has not been verified with**, and telling us what happened. See [Adding a compiler](docs/adding-a-compiler.md). You do not need to change any code for this.
2. **Reporting a COBOL construct that Cobalto's parser or rewriter gets wrong.** Real programs are where these show up.
3. **Fixes and improvements** to the CLI, the VS Code extension and the documentation.

## Reporting a problem

Open an issue with the "Bug report" template. What makes a report actionable:

- The output of `cobalto --version` and the name and version of the COBOL compiler.
- The command you ran and what it printed. `-v` shows every command Cobalto executed.
- The smallest program and suite that show the problem.
- If a `MOCK` does not find its target, or a statement is rewritten wrongly, the output of `cobalto parse FILE` for that program: it shows what the parser understood.

**Do not post code that is not yours to share.** Most COBOL belongs to someone's production system. Reduce the problem to a synthetic program with made-up names and data before posting it. If it only happens on the real program, describe the construct (for example, "a `READ` with `INVALID KEY` inside an `IF` closed by a period") and we will build the case from that. The same goes for build output, host names and paths of a private environment.

## Adding a compiler

A compiler is added with a profile, a JSON object that says how to compile and run there. [Adding a compiler](docs/adding-a-compiler.md) goes through it step by step, from a first try in your own project to a built-in profile, and says what evidence a pull request needs.

## Working on Cobalto

You need Python 3.9 or later and GnuCOBOL 3.x (`brew install gnucobol` on macOS, the `gnucobol3` package on Debian and Ubuntu). From a clone:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e .
python3 tests/run.py
```

The first three commands install `cobalto` from the working copy, in a virtual environment. The last one runs every layer of the CLI's tests in under a minute, and none of them needs Cobalto installed. [tests/README.md](tests/README.md) describes each layer and how to run one alone.

For the VS Code extension you also need Node.js (CI uses version 22):

```bash
cd vscode-cobalto
npm ci
npm run lint
npm test
```

Its [DEVELOPMENT.md](vscode-cobalto/DEVELOPMENT.md) describes the checks that need a debugger or a running VS Code.

[docs/design.md](docs/design.md) explains how Cobalto is built and why. Reading it first will save you time on anything larger than a small fix.

## What a change has to respect

These are the constraints that keep Cobalto portable. Each one has a reason in the design document.

- **The CLI uses only the Python standard library**, and runs on Python 3.9. It has to work on a machine with nothing but Python.
- **The COBOL core is standard COBOL 85 in fixed format.** `tests/dialects/` checks it, and everything Cobalto generates, against eight dialect configurations of GnuCOBOL. A change to the core also has to be verified again on every compiler listed as verified, which nobody can do alone, so open an issue to discuss it before writing it.
- **Generated COBOL is plain COBOL 85**, in fixed format, with no line past column 72. In the core and in generated COBOL, a comment is a line with `*>` in column 7: a comment line in fixed format and a comment in free format, so both can go into the in-program copy of a free-format program.
- **Columns and lengths are counted in bytes, and a source keeps its bytes.** A compiler cuts a fixed-format line at its 72nd byte, and a program may be saved in a code page other than UTF-8. `src/cobalto/cobolgen.py` has the functions that measure and cut generated COBOL in bytes and that read a program so that every byte reaches its copy; `results.decode_output` decodes what a compiler or a program printed. Use them instead of `len()`, a slice, or a file opened with `errors="replace"`.
- **Every message has a code.** A new error or warning goes in the catalog in `src/cobalto/messages.py`, gets a scenario in `tests/cli/selftest.py`, and is listed in the reference. The first digit of a code is its area: 1 for the project, the profile and the host, 2 for the DSL and the build, 3 for the run and its results, 4 for in-program mode, 5 for `debug`, 6 for `suggest`. A new code takes the next free number in its area, and a code is never reused or renumbered.
- **Outputs that other programs read are contracts**: the `--json` outputs, `results.json`, JUnit properties and the files in `build/`. Adding a field is fine. Changing or removing one means a new `schema` version.
- **The documentation says only what has been verified**, with the version of the compiler and the platform. "Should work" is written as "not verified".
- **Never a silent pass.** When Cobalto cannot check something faithfully, it reports an error or a warning.
- **Everything is in English**: code, comments, messages, documentation and commits.

A change comes with its tests: a unit test for the module it touches, a scenario if it changes what the CLI prints or returns, and unit tests for the modules of the extension that do not depend on VS Code. If it changes what the example project produces on purpose, record the new outcome with `python3 tests/examples/selftest.py --update` and read the diff before committing it.

A change also comes with its documentation:

- A changelog entry, if it changes the CLI, the suite language, the COBOL core, the built-in profiles or the files the CLI writes. It is a new file in [changelog.d/](changelog.d/), named after the branch without its type, such as `52-non-ascii-reports.md`, and not an edit of [CHANGELOG.md](CHANGELOG.md): every pull request used to add a line at the end of the same section, so any two of them conflicted. The entry starts with `- ` and says what a user sees: the behavior before, the behavior now, and the issue it closes. A release moves the entries into `CHANGELOG.md`. A change to the extension goes in [its own changelog](vscode-cobalto/CHANGELOG.md).
- [docs/reference.md](docs/reference.md) for anything a user can type, read or configure, and [docs/design.md](docs/design.md) when a mechanism changes.
- The skill in [.claude/skills/cobalto/](.claude/skills/cobalto/) when the suite language, a command or a message that an agent acts on changes. It is copied into other projects, and agents write suites from it.
- The roadmap table of the [README](README.md) when the change moves one of its rows.

The version number, the date of a changelog section and the tags belong to a release, not to a change: see "Releasing" below.

## Pull requests

- Changes reach `main` through a pull request. Name the branch `<type>/<short-description>`, in lowercase with hyphens, with the issue number first when there is one: `fix/52-non-ascii-reports`, `feature/batch-step-fixtures`, `docs/46-batch-scope`. The types are `feature`, `fix`, `chore`, `docs`, `refactor` and `test`.
- One topic per pull request. A defect found on the way that is not part of the topic gets an issue of its own.
- The title of a commit is an imperative sentence that says what Cobalto does after it, such as "Count the columns of a fixed-format line in bytes in the parser and pad80". The body says what happened before, what happens now and why.
- Say what you verified and how: which layers you ran, with which compiler and version. If something could not be verified, say that too.
- CI runs the test layers on Linux, and the lint, unit tests and packaging of the extension. It has to pass. The test layers run on macOS only for release tags. On Linux, CI uses GnuCOBOL 3.1.2, the `gnucobol3` package of Ubuntu 24.04, while Homebrew installs 3.2: a change that passes on your machine can fail there.

## Releasing

For maintainers. The CLI and the VS Code extension are released separately, each with its own version number and changelog.

**The CLI** goes to PyPI from the [Release CLI](.github/workflows/release.yml) workflow, with Trusted Publishing, so no token is involved:

1. In a pull request, raise `__version__` in `src/cobalto/__init__.py`, run `python3 .github/scripts/release.py changelog`, which moves the entries of [changelog.d/](changelog.d/) to the end of the `Unreleased` section of [CHANGELOG.md](CHANGELOG.md) and deletes their files, and replace `Unreleased` in that section with the date of the release. Merge it.
2. Tag the merge commit and push the tag: `git tag vX.Y.Z`, then `git push origin vX.Y.Z`.
3. The workflow checks that the tag matches the version, that its changelog section has a date and that no entry is left in `changelog.d/`, builds the package, installs it in a clean environment and runs the example regression with it. The publishing job runs in the `pypi` environment, which asks a maintainer to approve it. After PyPI, it creates the GitHub release with the notes from the changelog.
4. The tag also starts [CI](.github/workflows/ci.yml), the only run with the test layers on macOS. Approve the publishing job only after that run passes: a failure caught before PyPI does not use up the version.

PyPI does not accept the same version twice: a release that went out wrong is fixed with the next version.

**The extension** is published from the [Publish VS Code extension](.github/workflows/publish.yml) workflow; its [DEVELOPMENT.md](vscode-cobalto/DEVELOPMENT.md#publishing) has the steps. Tag its releases as `vscode-vX.Y.Z`, which does not start the CLI's workflow.

## License

Cobalto is licensed under [Apache-2.0](LICENSE). As section 5 of the license states, contributions you submit are under the same license.
