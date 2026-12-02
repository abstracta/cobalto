# Changelog

Changes to the Cobalto CLI: the commands, the suite language, the COBOL core, the built-in profiles and the files it writes. The VS Code extension has its own [changelog](vscode-cobalto/CHANGELOG.md).

Until 1.0, a minor version can change the CLI, the suite language and the file formats. Every such change is listed here. Each section is headed `## X.Y.Z - YYYY-MM-DD`, or `## X.Y.Z - Unreleased` while it is being prepared; the release workflow refuses to publish a version whose section has no date.

## 0.9.0 - Unreleased

- A program with embedded SQL can be tested with GnuCOBOL and no precompiler or database. The new profile field `exec_sql` says whether the build has a precompiler: `"precompiler"`, the default and the behavior until now, or `"mock"`, which the built-in GnuCOBOL profiles and `remote-sim` now set. With `"mock"`, the in-program copy keeps no `EXEC SQL`: `INCLUDE SQLCA` becomes an `SQLCA` written by Cobalto with the usual field names, `INCLUDE member` is read as a `COPY`, cursor and table declarations and `BEGIN`/`END DECLARE SECTION` are removed, each mocked statement starts from the `SQLCA` of a successful one, and `WHENEVER SQLERROR`, `NOT FOUND` and `SQLWARNING` with `CONTINUE` or `GO TO` are checked after each mocked statement. A statement that a test case reaches with no `MOCK SQL` fails that case and ends it, with the new warning `CBLT-W310`; it never passes. See [Embedded SQL without a precompiler](docs/reference.md#embedded-sql-without-a-precompiler).
- With `"exec_sql": "mock"`, a source of `sources` that contains `EXEC SQL` is left out of the build with the new warning `CBLT-W309`, instead of breaking the build of every suite of the project. An external suite that calls it stops at run time with `ERROR`. A project whose GnuCOBOL build runs a precompiler sets `"exec_sql": "precompiler"` on that profile in its `cblt.json`.
- A value of `exec_sql` other than those two stops the run with the new error `CBLT-E107`.
- When several targets cover one `EXEC SQL` statement, every one of them counts it and the mock with the longest text applies. Until now only the first target saw the statement, so a catch-all `MOCK SQL` hid it from `VERIFY SQL 'COMMIT'`, and `VERIFY SQL 'COMMIT' NEVER HAPPENED` could pass after a `COMMIT`.
- SQL declarations in the `PROCEDURE DIVISION` (`INCLUDE`, `DECLARE`, `BEGIN`/`END DECLARE SECTION`, `WHENEVER`) are no longer matched by `MOCK SQL` or counted by `VERIFY SQL`, with or without a precompiler.
- `VERIFY SQL` accepts a quoted text with spaces, such as `VERIFY SQL 'UPDATE ACCOUNT' HAPPENED ONCE`, which was a DSL error.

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
