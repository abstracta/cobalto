# Changelog

Changes to the Cobalto CLI: the commands, the suite language, the COBOL core, the built-in profiles and the files it writes. The VS Code extension has its own [changelog](vscode-cobalto/CHANGELOG.md).

Until 1.0, a minor version can change the CLI, the suite language and the file formats. Every such change is listed here. Each section is headed `## X.Y.Z - YYYY-MM-DD`, or `## X.Y.Z - Unreleased` while it is being prepared; the release workflow refuses to publish a version whose section has no date.

## 0.8.1 - Unreleased

- A test case can check `RETURN-CODE` ([#35](https://github.com/abstracta/cobalto/issues/35)). Each `EXPECT` and `VERIFY` is a `CALL` into Cobalto's library, and with `--coverage` the program calls the coverage collector right before it returns; with the compilers that have `RETURN-CODE`, each of those calls set it to zero. `EXPECT RETURN-CODE` read 0 after any other assert, so a check that expected 0 passed on a program that returned 12, and with `--coverage` it read 0 even as the first assert. When the suite or the program under test uses `RETURN-CODE` (for an external suite, any program in `sources`), the generated code now keeps it across those calls, sets it to zero at the start of each test case and sets it to zero before the suite returns. After `RUN`, `RETURN-CODE` is the value at the first `STOP RUN`, `GOBACK` or `EXIT PROGRAM` the test case reached, even when that stop was in a paragraph called with `PERFORM` and the copy went on running its caller, which could change it before the test case read it. A stop that gives back a return code of its own (`RETURNING x` or `GIVING x` after `STOP RUN`, `GOBACK` or `EXIT PROGRAM`, and `STOP RUN WITH ERROR STATUS` or `WITH NORMAL STATUS`) now sets it in the copy; the copy used to drop that phrase, and `RETURN-CODE` kept the value it had before the stop. That also fixes a run that ended with exit code 1 and no failed assert: the return code left by the last test case became the exit code of the test binary. Nothing changes for a suite and a program that do not use `RETURN-CODE`, which COBOL 85 does not have.

## 0.8.0 - 2026-11-22

First release published on PyPI: `pip install cobalto` installs the `cobalto` command and its short alias `cblt`.

- Test suites written in a DSL that reads like COBOL and expands to standard COBOL 85. External suites call the program under test through its interface; in-program suites run inside a copy of it and can `PERFORM` any paragraph, read and set its fields, and run the whole flow with `RUN` or `RUN USING`.
- Mocks per test case for paragraphs, `CALL`, files, `EXEC SQL` and the clock, and `VERIFY` to count how many times each of them happened. The program's `STOP RUN`, `GOBACK` and `EXIT PROGRAM` end the test case, not the process.
- Each test case classified as an interface case or an internal case.
- Portable coverage by statement, branch, condition and paragraph, without gcov or a special runtime, with reports in LCOV, Cobertura XML and SonarQube's generic format. Test results in JUnit and in SonarQube's generic execution format.
- Built-in profiles for GnuCOBOL (plain, with gcov coverage, for debugging, and with the IBM and Micro Focus dialects), a local simulator of a remote host, VSI COBOL on OpenVMS and a Micro Focus template. The profiles table of the [reference](docs/reference.md#profiles) says how far each one has been verified. A project adds or adjusts profiles in its `cblt.json`.
- Remote profiles that build and run on another machine over ssh, and `--generate-only` with `cobalto report` for a host without ssh.
- Structured outputs for programs and agents: `--json` in `test`, `report`, `parse`, `list` and `profiles`, and `build/results.json`, all with `schema` 1.
- A run of `test` or `report` that stops with exit code 2 writes the error to `build/results.json`, `build/junit.xml` and `build/sonar-tests.xml`, with `"ok": false` and an `error` object in the JSON, instead of leaving the reports of an earlier run for a CI step or a script to read as this run's ([#20](https://github.com/abstracta/cobalto/issues/20)). With `--json`, standard output carries the same document. The coverage reports keep the last run with `--coverage`.
- After a build failure, the `error` object lists each compile error in `details`, with the `file` and `line` of the `.cblt` or program that caused it, or carries the compiler's `output` when the profile's `error_regex` matches none; the `<error>` of `junit.xml` lists them too. A program or a CI step that reads the JSON or the JUnit report no longer needs the console to know where to fix ([#21](https://github.com/abstracta/cobalto/issues/21)). The compile step reads standard output and standard error as one stream, so the messages of a compiler that reports on standard output are not lost, and `-v` shows both.
- `cobalto debug` prepares a suite to be debugged in VS Code with COBOL names.
- `cobalto suggest` asks an AI model for a draft suite, compiles it, runs it with coverage and feeds the results back in rounds, for a person to review.
- Python 3.9 or later, standard library only.
