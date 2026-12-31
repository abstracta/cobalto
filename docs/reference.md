# Cobalto: usage reference

Cobalto is Abstracta's unit testing tool for COBOL. This document is the technical reference for the CLI and the DSL; the general introduction is in the [main README](../README.md).

To start with a hands-on walkthrough, see "First suite in 15 minutes" below.

**CBLT** is the technical abbreviation of Cobalto: it appears in the `PROGRAM-ID`s of the library (`CBLTEQ`, `CBLTCTX`), in the messages (`CBLT-E200`), in the extension of the suites (`.cblt`) and in the project file (`cblt.json`). The command is `cobalto`, and `cblt` is the same command under a shorter name. The core is standard COBOL 85, written to compile with any compiler that follows the standard; that is the design goal, and the profiles table below says what has been verified. The CLI is Python with no dependencies; results come out in JUnit.

## Installing

Cobalto needs Python 3.9 or later and a COBOL compiler; the built-in local profiles use GnuCOBOL 3.x. Install it from PyPI, in a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install cobalto
```

The virtual environment keeps the install out of the system Python, which Homebrew and recent Debian and Ubuntu do not let `pip` modify. That installs the `cobalto` command and its alias `cblt`. The COBOL core and the built-in profiles travel inside the package, so a project only holds its own programs, its suites and a `cblt.json`. To install from a clone of the repository instead, run `python3 -m pip install .` from its root; to work on Cobalto itself, `python3 -m pip install -e .` installs it from the working copy.

## Running

The commands are run from the project folder, the one that has `cblt.json`. In this repository the example project is [`examples/`](../examples/).

```bash
cobalto test
```

```bash
cobalto test --profile gnucobol-coverage
```

```bash
cobalto init /path/to/the/project
```

`init` creates `src/`, `tests/` and a `cblt.json` that says where the programs and the suites are (see "Project file").

Options of `test`: `--profile P`, `--filter TEXT` (only suites whose name contains it), `--coverage` (portable coverage by statement, branch and paragraph, see below), `--no-run` (compiles without running), `--generate-only` (only generates the suites, the driver and `build/remote/`; it does not reject remote profiles), `--host user@machine` and `--remote-dir` (remote profiles), `--json` (the result as JSON on standard output, see "Output"), `-v` (commands and output of each test case).

```bash
cobalto test --coverage
```

```bash
cobalto debug --suite TSTINV
```

`debug` compiles a single suite with the debug profile (`gnucobol-debug`, with `-g`) and leaves `.vscode/launch.json` ready to set breakpoints in the COBOL source from VS Code (see "Debugging in VS Code").

```bash
cobalto parse src/INVOICE.cbl
```

```bash
cobalto suggest --program INVOICE
```

`suggest` asks an AI model for a suite for the program, compiles it and runs it with coverage, gives the model back the errors, the failures and the paragraphs not executed, and leaves the best round as a draft in `tests/INVOICE.ai.cblt` (see "AI-assisted test generation"). With `--dry-run` it builds the prompt in `build/ai/` without sending it.

```bash
cobalto list
```

`list` shows the suites of the project and their test cases as the CLI reads them, without generating or compiling anything; with `--json`, as data (`suites` with `id`, `file`, `line`, `description`, `program` and `cases`, and `errors` with the suite files that have a syntax error). The VS Code extension builds its Test Explorer from it.

`parse` shows what Cobalto's own parser understands of a program (format, divisions, files, items, paragraphs, and the CALL, file, SQL, DL/I and clock statements with their lines). It is useful to diagnose a `MOCK` that cannot find its paragraph or file.

## Cobalto's own tests

```bash
python3 tests/run.py
```

runs every layer of Cobalto's own tests: unit tests of the modules, the CLI end to end, interface tests, the example project with each profile and the syntax check in the strict dialects. [`tests/README.md`](../tests/README.md) says what each layer covers and how to run it alone. The one that goes through the whole CLI is:

```bash
python3 tests/cli/selftest.py
```

Regression of the catalog of errors and warnings: it builds a minimal project per scenario (`cobalto init` plus a synthetic program and a suite), breaks it in the way each code describes (invalid DSL, a program or paragraph that does not exist, a missing copybook, a compile error inside a test case, a suite that aborts, a remote profile without a host or without the marker, a line longer than 80 columns, `suggest` with a fake command) and checks the exit code and the message. It also checks the happy path (external, in-program, coverage), a `FAIL` with expected and actual, and `report` on results and screen output returned by hand from a host (with and without the manifest, in the shape that content copied from an OpenVMS terminal comes back in, and with the lines cut by the terminal). It covers the structured outputs too (`--json`, `results.json`, `parse --json`, `list --json`, `profiles --json`, `--version`, and the location of each compile error in the JSON), that a run that stops with an error writes it to the reports instead of leaving those of an earlier run, and a project that overrides a built-in profile, extends another and keeps a template in a file. The scenarios run in parallel in a few seconds, and a run that passes ends with the line `N of N scenarios passed`, where N is the number of scenarios; `--list` enumerates them, `--keep` leaves the temporary projects in place to look at them, and a subset can be passed (`python3 tests/cli/selftest.py E401 W305`). It does not contact any AI provider. Interface tests have their own self-test in `../tests/interface/selftest.py`.

### Checked against real-world code

The example programs are written for Cobalto. To see what the parser and the in-program copy do with code that was not, they were also run on [ACAS](https://sourceforge.net/projects/acas/), an open source accounting system: 298 programs in free-format GnuCOBOL, about 231,000 lines, in the nightly build of version 3.3 of 2026-11-27.

Each program gets a project of its own, with the copybooks of ACAS, and one in-program suite with a single test case that does nothing (`CONTINUE`). `cobalto test --coverage` then has to parse the program, write its in-program copy with the coverage counters, compile it, link it and run it. With GnuCOBOL 3.2.0 on macOS, and Cobalto at commit `438b97e` (after 0.8.0), that ends with exit code 0 for 284 of the 298 programs. Not verified with GnuCOBOL 3.1.2 or on Linux.

What this measures is that Cobalto reads those programs and that its copy of each one builds and starts. It does not measure their behavior: no test case exercises a paragraph, a file or a screen of ACAS, and no mock is tried on them.

None of ACAS is in this repository, and this check is not one of the layers of `tests/run.py`: the license of ACAS does not allow repackaging it. Each defect of Cobalto found this way was reduced to a small synthetic program, and that program is what the scenarios of `tests/cli/selftest.py` and the unit tests keep.

## Example programs

[`examples/src/`](../examples/src/) has eight synthetic programs, each with its suite in [`examples/tests/`](../examples/tests/). The first three are small programs that exercise the tool (they are also the ones the automated checks of the VS Code extension use); the other five model business cases that someone from a bank or an insurer will recognize. All the data is made up.

| Program | What it does | Suite | What it shows |
|---|---|---|---|
| `DISCOUNT` | discount by amount (subprogram) | `DISCOUNT.cblt` (external), `TSTCATEG.cbl` (no DSL) | every kind of `EXPECT`, an intentional failure, `IGNORE` |
| `INVOICE` | invoicing: reads customers, calls `DISCOUNT`, writes a report | `INVOICE.cblt` (in-program) | `MOCK FILE`, `MOCK CALL`, `MOCK CLOCK`, `MOCK PARAGRAPH`, `VERIFY` |
| `LEGACY` | a "legacy style" paragraph (indexed file, dynamic `CALL`, `IF`s closed by the period) | `LEGACY.cblt` (in-program) | regression of the in-program rewriter |
| `LOANCALC` | installment of a loan under the French system, total interest, first due date with end of month and leap years, return codes through `LINKAGE` | `LOANCALC.cblt` (external) | `BEFORE-EACH`, numeric `EXPECT`s with decimals and negatives, `GREATER THAN`, `BETWEEN`, level 88 conditions; it is the suite whose results change with `-std=ibm` |
| `LOANBTCH` | settlement batch: reads the loan master file, calls `LOANCALC`, writes transactions, rejects and a control record | `LOANBTCH.cblt` (in-program) | one **interface** case (the mocked master file and the date go in, only what comes out through the files is checked, and the whole program is executed with `RUN`) and **internal** cases on single paragraphs; master file, transactions, rejects and clock mocked in `BEFORE-EACH` and per case, `MOCK CALL` with `EXPECT` on the parameters, and a case that fails because of a **defect seeded** in the program (the control record also counts the header) |
| `PREMIUM` | annual premium of a life insurance policy by age band (`OCCURS` + `SEARCH`) and coverage (`SEARCH ALL`), minimum premium, return codes | `PREMIUM.cblt` (external) | band limits, tables; in the debugger, the expanded `OCCURS` |
| `DAYCLOSE` | daily close of an account with a long legacy paragraph (`GO TO`, nested `IF`s closed by the period) and a control record with `COMP` fields | `DAYCLOSE.cblt` (in-program) | `PERFORM ... THRU`, `VERIFY PARAGRAPH` on paragraphs reached by `GO TO`, and the two cases that change with the `gnucobol-ibm` and `gnucobol-mf` profiles |
| `OVERDUE` | late-payment reminders, **in free format**: reads the receivables, charges a late fee on each invoice more than 30 days overdue, calls `NOTIFY` (a service outside the project, mocked in every case) and writes a report | `OVERDUE.cblt` (in-program) | in-program mode on a free-format program: the copy keeps the format of the program, while the suite keeps the usual layout; `MOCK FILE`, `MOCK CALL`, `MOCK PARAGRAPH` and `RUN` |

`INVOICE.iface.cblt` and `DISCOUNT.iface.cblt` test the first two programs through their interface: `RUN` on the batch with the files mocked (and a sequence of two calls to `DISCOUNT` told apart with `CBLT-CALL-COUNT`), and `RUN USING` on the subprogram.

In addition, `tests/*.ai.cblt` are the drafts generated by `cobalto suggest` for the first three programs.

Reference state: `cobalto test --coverage` gives **111 test cases, 438 asserts, 2 intentional failures** (the one in `DISCOUNT.cblt` and the seeded defect of `LOANBTCH`), **6 skipped, 0 errors**, and a portable coverage of 248/250 statements (99%) and 117/117 branches (the two statements not executed are the `0000-MAIN` of `DAYCLOSE`, which ends in `STOP RUN`), with 48 interface cases and 62 internal ones (the test without DSL, `TSTCATEG`, counts as one case and is not classified). `--profile gnucobol-coverage` gives the same totals. With `--profile gnucobol-ibm` five more test cases fail (the installment of `LOANCALC`, the two cases of the batch that use it, and the counter and the length of the control record of `DAYCLOSE`) and with `--profile gnucobol-mf`, two more (the two of `DAYCLOSE`). The `Failures` total of the console counts failed asserts: it reads 2 with the default profile, 12 with `gnucobol-ibm` and 5 with `gnucobol-mf`. With `--profile remote-sim` two more test cases fail, the two of `TSTLEG` that use the real indexed file instead of a mock: `LEGACY` assigns it to `build/master.dat`, a path relative to the project folder, and the simulated host runs in `build/sim-host/`, where that folder does not exist. There `Failures` reads 12 and portable coverage 244/250 statements and 113/117 branches.

[`examples/batch-step/`](../examples/batch-step/) is a second project, with one program and its suite. `POSTTXN` is a batch step that posts the day's transactions to the account balances: it reads a flat file of fixed-length records, updates each balance with `EXEC SQL UPDATE`, and writes the transactions it cannot post (an unknown account, `SQLCODE` 100, or an invalid type) to a rejects file. At the end it runs `COMMIT`, writes a control record and ends with return code 0, or 4 when there were rejects. On a deadlock (`SQLCODE` -911) it runs `ROLLBACK` and ends with 12, and on any other SQL error with 16. An SQL error ends the read loop through a flag, and the main paragraph rolls back and stops: a stop in a paragraph reached with `PERFORM` would not stop its caller in the in-program copy ([#53](https://github.com/abstracta/cobalto/issues/53)). Its suite, `POSTTXN.cblt`, has six interface cases that run the program with `RUN`, with `MOCK FILE` on the transactions, the rejects and the control record, `MOCK SQL` for each outcome of the `UPDATE`, `VERIFY SQL 'COMMIT'` and `VERIFY SQL 'ROLLBACK'`, and `EXPECT RETURN-CODE`.

It is a project of its own because the program needs a precompiler. With a profile that has none (`"exec_sql": "mock"`, which the built-in GnuCOBOL profiles and `remote-sim` set), the program is left out of the build with `CBLT-W309` and its suite runs the in-program copy, with no database. With a profile that has one, the default, the build has to run it. The main project is the reference a new compiler is verified with, and has to build with any profile. `cobalto test --coverage` in that folder gives 6 test cases, 52 asserts, no failures, none skipped and no errors, all six interface cases, and a portable coverage of 49/49 statements and 20/20 branches of `POSTTXN`; the five profiles that `tests/examples/selftest.py` runs give the same results. It needs the release after 0.8.0, which brings `EXPECT RETURN-CODE` and the tests with no precompiler. Verified with GnuCOBOL 3.2.0 on macOS.

## First suite in 15 minutes

A hands-on walkthrough on the example project (`examples/`), with `LOANCALC` as the program under test. It requires GnuCOBOL 3.x and Cobalto installed (see "Installing"); the commands are run from `examples/`. The numbers shown are verified with GnuCOBOL 3.2 on macOS.

### 1. Write the first test case

`src/LOANCALC.cbl` receives through `LINKAGE` a group `LN-LOAN` with the principal, the annual rate, the term and the start date, and returns in the same group the installment, the total interest, the first due date and a return code. An external suite declares a group with the same shape, sets it, calls the program and checks.

Create `tests/FIRST.cblt`:

```cobol
       TESTSUITE TSTFIRST 'My first suite: the installment of a loan'

       WORKING-STORAGE SECTION.
       01  WS-LOAN.
           05  WS-PRINCIPAL          PIC 9(9)V99.
           05  WS-ANNUAL-RATE        PIC 9(2)V9(4).
           05  WS-TERM-MONTHS        PIC 9(3).
           05  WS-START-DATE         PIC 9(8).
           05  WS-INSTALLMENT        PIC 9(9)V99.
           05  WS-TOTAL-INTEREST     PIC S9(9)V99.
           05  WS-FIRST-DUE          PIC 9(8).
           05  WS-RETURN-CODE        PIC XX.

       TESTCASE 'installment for 100,000 at 36% a year over 12 months'
           MOVE 100000 TO WS-PRINCIPAL
           MOVE 0.36 TO WS-ANNUAL-RATE
           MOVE 12 TO WS-TERM-MONTHS
           MOVE 20260131 TO WS-START-DATE
           CALL "LOANCALC" USING WS-LOAN
           EXPECT WS-RETURN-CODE TO BE '00'
           EXPECT WS-INSTALLMENT TO BE NUMERIC 10046.21
```

Run only that suite:

```bash
cobalto test --filter TSTFIRST
```

Result: 1 case, 2 asserts, 0 failures. The CLI generated `build/TSTFIRST.cbl` from the `.cblt`, compiled it together with the assertion library and the programs under test, ran it and read `build/cblt-results.txt` to build the console output and `build/junit.xml`.

### 2. Add test cases and fall into the shared state trap

Add two test cases at the end of the suite:

```cobol
       TESTCASE 'zero rate: installment is principal over term'
           MOVE ZERO TO WS-ANNUAL-RATE
           CALL "LOANCALC" USING WS-LOAN
           EXPECT WS-INSTALLMENT TO BE NUMERIC 8333.33

       TESTCASE 'first due date in a leap year'
           MOVE 20280131 TO WS-START-DATE
           CALL "LOANCALC" USING WS-LOAN
           EXPECT WS-FIRST-DUE TO BE NUMERIC 20280229
           EXPECT WS-INSTALLMENT TO BE NUMERIC 10046.21
```

Run it again. The third test case fails:

```
    FAIL  first due date in a leap year  (1 of 2 asserts)
          #5 EQNUM: expected [10046.210] actual [8333.330]
          EXPECT WS-INSTALLMENT TO BE NUMERIC 10046.21
```

The test cases share the `WORKING-STORAGE` of the suite and run in order inside the same generated program: the zero rate case left `WS-ANNUAL-RATE` at zero and the next one inherited it. The fix is to set the typical loan before each test case with `BEFORE-EACH`, and to leave in each case only what makes it different:

```cobol
       BEFORE-EACH
           MOVE 100000 TO WS-PRINCIPAL
           MOVE 0.36 TO WS-ANNUAL-RATE
           MOVE 12 TO WS-TERM-MONTHS
           MOVE 20260131 TO WS-START-DATE
       END-BEFORE

       TESTCASE 'installment for 100,000 at 36% a year over 12 months'
           CALL "LOANCALC" USING WS-LOAN
           EXPECT WS-RETURN-CODE TO BE '00'
           EXPECT WS-INSTALLMENT TO BE NUMERIC 10046.21
```

With the `BEFORE-EACH` block before the first `TESTCASE` and the four `MOVE`s removed from the first case, the suite gives 3 cases, 5 asserts, 0 failures. Rule of thumb: what a test case needs is set in `BEFORE-EACH` or in the case itself; never rely on what the previous one left behind.

### 3. Look at coverage and add the missing test case

```bash
cobalto test --filter TSTFIRST --coverage
```

Below the results comes the portable coverage by program and paragraph. The other programs of the project show 0% because `--filter` ran only this suite. For `LOANCALC`: 39 of 46 statements (84%) and 25 of 42 branches, and in `1100-CHECK-DATE`, 3 of 4 statements, with line 78 not executed. That line is the `MOVE "40" TO LN-RETURN-CODE`: no test case tried an invalid date. Add the case:

```cobol
       TESTCASE 'invalid start date returns 40'
           MOVE 20260230 TO WS-START-DATE
           CALL "LOANCALC" USING WS-LOAN
           EXPECT WS-RETURN-CODE TO BE '40'
           EXPECT WS-INSTALLMENT TO BE ZEROS
```

On the next run, `1100-CHECK-DATE` goes to 4 of 4 and `LOANCALC` to 40 of 46 statements. What is still not executed (zero principal, term out of range, rate above 200%, a month outside 1 to 12, a due date that rolls over into the next year) is the list of the next test cases. The same data is left in `build/lcov.info`, `build/coverage.xml` and `build/sonar-coverage.xml`, ready for CI. Coverage says which code ran, not whether the `EXPECT` was right: a test case with a wrong expected value covers just the same.

### 4. The same suite with another dialect

```bash
cobalto test --filter TSTFIRST --profile gnucobol-ibm
```

Without touching the suite, the profile compiles with `-std=ibm`. The two test cases that check the installment fail:

```
          #2 EQNUM: expected [10046.210] actual [10184.010]
```

With `-std=ibm`, GnuCOBOL limits the precision of the intermediate results of the `COMPUTE` that calculates the installment, and the difference is 137.80 per installment. Nothing failed at compile time: it compiles, runs and gives another number. This is what a portable suite is for: the same suite, with the compiler in use today and with the next one, shows program by program where the behavior changes. It matters in any change of compiler or dialect, and most of all in a migration.

### 5. Ask the AI for a draft of test cases

```bash
cobalto suggest --program LOANCALC --dry-run
```

With `--dry-run` the CLI builds the prompt in `build/ai/LOANCALC.round1.prompt.txt` and sends nothing: it is worth opening it to see exactly what the model receives (the program, the DSL and the rules). With a backend configured and without `--dry-run`, `suggest` proposes test cases, compiles them, runs them with coverage, gives the model back what failed or was left uncovered, and leaves the best round in `tests/LOANCALC.ai.cblt` as a draft for review (see "AI-assisted test generation").

### 6. The same from VS Code (optional)

With the extension installed (`../vscode-cobalto/README.md`), open the `examples/` folder in VS Code: `TSTFIRST` shows up in the Testing view with its test cases, under the `examples` project (the folder holds a second one, `batch-step`), and each one runs with a click. To debug, set a breakpoint on the `CALL` of the first case, run "Cobalto: Debug suite" and choose `TSTFIRST`: the session stops in the `.cblt` and the variables panel shows `WS-LOAN` with its fields and values in COBOL format (see "Debugging in VS Code").

When you are done, delete `tests/FIRST.cblt` so that the example project goes back to its reference totals, or keep it as your first suite.

## Two suite modes

| Mode | How it is declared | What it tests |
|---|---|---|
| External | suite without `PROGRAM` | a whole program through its `LINKAGE`, with `CALL` |
| In-program | `PROGRAM name` or `PROGRAM "path.cbl"` | single paragraphs of the program and its `WORKING-STORAGE`, and it allows `MOCK` / `VERIFY` |

In in-program mode the CLI generates `build/<suite>.cbl` as a **copy of the program under test** with the tests injected at the start of the `PROCEDURE DIVISION`: the `TESTCASE`s `PERFORM` any paragraph and read or set any field of the `WORKING-STORAGE`; when the cases end, the copy does `EXIT PROGRAM` without executing the original flow. The original program is still compiled separately (the copy is renamed to the id of the suite), so external and in-program suites on the same program live side by side. The `COPY` statements are expanded in the copy (they are searched for in the folder of the source, in `lib` and in the `copybooks` folders of `cblt.json`), and compile errors are reported on the line of the `.cblt` or of the original program that caused them.

Within either mode, Cobalto tells apart two **kinds of test case** and marks them in the console and in the JUnit: an **interface** case, if it only touches what goes into the program and what comes out (`LINKAGE` parameters, file records, `CALL`, SQL, DL/I, clock, `STOP`, `RETURN-CODE` and the suite's own fields), and an **internal** case, if it executes a paragraph that is not the entry, mocks or counts a paragraph, or uses a field of the program's `WORKING-STORAGE` outside a `MOCK`. Interface cases stay just as valid when the program is rewritten inside or when the target of a migration is another language; internal cases pinpoint a defect and support a refactoring for as long as the COBOL stays alive. An external suite is all interface cases; in an in-program suite both kinds live together, and `RUN` (see below) makes it possible to write interface cases on a batch without parameters. `BEFORE-EACH` and `AFTER-EACH` do not count for the classification, and neither does the condition of a `MOCK CALL ... WHEN` or a `VERIFY CALL ... WHEN`, which reads what the program passes to the `CALL`. The classification is syntactic: a `WORKING-STORAGE` field that the program uses as an output by convention counts as internal.

## Writing a suite (DSL)

A file `tests/ANYNAME.cblt`. Everything that is not a keyword is plain COBOL and is copied as is to the generated program.

```cobol
       TESTSUITE TSTDISC 'Discounts by amount'

       WORKING-STORAGE SECTION.
       01  WS-AMOUNT                 PIC 9(7)V99.
       01  WS-RESULT                 PIC 9(7)V99.
       01  WS-CATEGORY               PIC X(10).
           88  WS-IS-PREMIUM         VALUE "PREMIUM".

       BEFORE-EACH
           MOVE ZERO TO WS-RESULT
           MOVE SPACES TO WS-CATEGORY
       END-BEFORE

       TESTCASE 'premium amount gets 20%'
           MOVE 2000 TO WS-AMOUNT
           CALL "DISCOUNT" USING WS-AMOUNT WS-RESULT WS-CATEGORY
           EXPECT WS-RESULT TO BE NUMERIC 1600
           EXPECT WS-CATEGORY TO BE 'PREMIUM'
           EXPECT WS-IS-PREMIUM TO BE TRUE

       IGNORE
       TESTCASE 'pending: negative amounts'
           MOVE 0 TO WS-AMOUNT
           EXPECT WS-RESULT TO BE ZEROS
```

| Keyword | What it does |
|---|---|
| `TESTSUITE id 'desc'` | Name of the generated program (30 characters at most, no spaces) and description |
| `WORKING-STORAGE SECTION.` | The suite's own fields; `COPY` is accepted |
| `BEFORE-EACH` … `END-BEFORE` | COBOL that runs before each test case |
| `AFTER-EACH` … `END-AFTER` | COBOL that runs after each test case |
| `TESTCASE 'desc'` | One test case; it is one testcase in the JUnit |
| `IGNORE` | Marks the next `TESTCASE` as skipped |
| `EXPECT field TO BE 'x'` / `identifier` | Alphanumeric equality (ignores trailing spaces) |
| `EXPECT field NOT TO BE 'x'` | Inequality. `NOT` also goes with `SPACES`, `TRUE` and `FALSE`; with the numeric forms and with `CONTAIN` it is a syntax error (`CBLT-E200`): write the opposite check |
| `EXPECT field TO BE NUMERIC n` | Numeric equality by value (works for COMP-3, binary, display) |
| `EXPECT field TO BE GREATER THAN expr` / `LESS THAN expr` | Numeric comparison; `expr` can be an arithmetic expression |
| `EXPECT field TO BE BETWEEN a AND b` | Inclusive range |
| `EXPECT condition-88 TO BE TRUE` / `FALSE` | Level 88 condition |
| `EXPECT field TO BE SPACES` / `ZEROS` | Figurative constants |
| `EXPECT field TO CONTAIN 'x'` | Substring |

Each `EXPECT` records its own line as the message, so a failure explains itself.

The COBOL of a suite cannot contain `GOBACK`, `EXIT PROGRAM` or `STOP RUN`: not in a test case, `BEFORE-EACH`, `AFTER-EACH` or a `MOCK` block. The one exception is a `STOP RUN` on a line of its own in a `MOCK CALL` or `MOCK PARAGRAPH` block, which stands for a routine that does not return (see the rules of in-program mode). The suite is a program that Cobalto's driver calls, and such a statement would return from it in the middle of its test cases, so the ones after it would not run. The suite is rejected with `CBLT-E200`, which names the line. Until 0.8.0 the suite ended there and was reported as passed, with exit code 0, and in an in-program suite with a `RUN` the run never ended ([#80](https://github.com/abstracta/cobalto/issues/80)). The stops of the program under test are another matter: in an in-program suite they end the test case, and `VERIFY STOP` counts them. A `COPY` in a suite is not read, so the check does not see a statement inside a copybook; the run catches it instead, as the next paragraph says. Verified with GnuCOBOL 3.2.0 on macOS.

A suite that stops before its last test case is an error, never a pass. When the results of a suite end with fewer test cases than it declares, ignored ones included, something returned from the suite program in the middle of a test case, such as a `GOBACK` in a copybook that the suite copies. The suite counts as one error, so the run ends with exit code 1. The console shows `ERROR the suite aborted before finishing` and the warning `CBLT-W313`, which names the test case where it stopped and how many of the declared ones started. In `results.json` the suite has `ended` false, and `junit.xml` and `sonar-tests.xml` show it as a suite that aborted. A suite whose log of 500 entries filled up is not checked, because the records of its last test cases may have been left out of the log (`CBLT-W308`). Verified with GnuCOBOL 3.2.0 on macOS, with an external suite and with in-program suites with and without `RUN`.

Text outside ASCII is counted in bytes. Cobalto reads a suite as UTF-8 and writes the COBOL it generates in UTF-8, and the compiler counts the columns of a line and the length of a field in bytes: GnuCOBOL 3.2 cuts a fixed-format line at its 72nd byte, so `Ñ`, two bytes in UTF-8, takes two columns. A line of COBOL in a suite goes up to column 72 counted in bytes; a longer one is error `CBLT-E200`. The name of a test case keeps its first 60 bytes, the message of an `EXPECT` or `VERIFY` its first 60 bytes, and the results file 59 of those; no cut splits a character. The program under test is measured in the same way: the parser counts the columns of a fixed-format line in bytes from column 1, so a sequence number with `Ñ`, such as `AÑO26`, fills columns 1 to 6, the indicator is the 7th byte and the code area runs from the 8th byte to the 72nd, and text in columns 73-80 is never taken as code. A character outside ASCII that holds the 7th byte is not an indicator: GnuCOBOL 3.2 stops with `invalid indicator`, and a run without `--coverage` reports that error from the compile of the program (`E201`). `pad80` pads each line to 80 bytes, warns with `W303` when a line has text past its 72nd byte and stops with `E203` when it has more than 80. Verified with GnuCOBOL 3.2.0 on macOS, with programs and suites saved as UTF-8; not verified with other compilers, nor with VSI COBOL reading the 80-column records of `pad80`. A program saved in another code page is measured in its own bytes, as the next paragraph says.

The program under test and its copybooks can be saved in a code page other than UTF-8, such as Latin-1 or Windows-1252. Cobalto reads them as UTF-8 and keeps each byte that is not part of a valid UTF-8 character as it is, so the in-program copy, the instrumented copy of `--coverage` and the sources a remote profile stages in `build/remote/` hold the bytes of the program, and such a byte takes one column, in the parser, in `pad80` and in the checks for `RETURN-CODE` and `EXEC SQL`. A literal in a suite holds the UTF-8 bytes of its characters: `'MUÑOZ'` in a suite is not the value that a program saved in Latin-1 moves, and an `EXPECT` that compares them fails. Where Cobalto quotes a source in its output (the labels of the branches in the coverage report, a message, the prompt of `suggest`), such a byte shows as its Latin-1 character. Verified with GnuCOBOL 3.2.0 on macOS, with a program and a copybook saved in Latin-1 and the profiles `gnucobol` and `remote-sim`. With `vms-vsi-cobol`, only the files that `--generate-only` stages were checked, not a compile on OpenVMS.

`RETURN-CODE`, the special register through which a program hands a return code to the job step that runs it (an extension to COBOL 85), is checked like any field, anywhere in the test case: `EXPECT RETURN-CODE TO BE NUMERIC 12` after the `CALL` of an external suite or after `RUN`. When the suite or the program under test uses `RETURN-CODE` (for an external suite, any program of `sources` that is in the build, which also counts as using it when it has a `GOBACK` or `EXIT PROGRAM` with `RETURNING` or `GIVING`; a program left out of the build with `CBLT-W309` does not count, because no external suite can call it), the generated code keeps its value across Cobalto's own calls (each `EXPECT` and `VERIFY`, and the coverage collector), sets it to zero at the start of each test case and sets it to zero again before the suite returns, so that the return code of the last test case does not become the exit code of the test binary. After `RUN`, `RETURN-CODE` holds the value it had at the first `STOP RUN`, `GOBACK` or `EXIT PROGRAM` that the test case reached, which is the one the job step would see, wherever that stop was; after a `PERFORM` of a paragraph, it holds whatever the flow left in it. A stop that gives back a return code of its own sets it first, as GnuCOBOL 3.2 does: `RETURNING x` or `GIVING x`, after `STOP RUN`, `GOBACK` or `EXIT PROGRAM`, give back `x`, and `STOP RUN WITH ERROR STATUS x` or `WITH NORMAL STATUS x` give back `x`, or 1 and 0 when there is no `x`. What the test case reads is the value of `RETURN-CODE`; the exit status the operating system keeps for the job step can be different (on Unix, `STOP RUN RETURNING -2` ends with 254). In a `MOCK CALL`, a `MOVE 8 TO RETURN-CODE` in the block plays the return code of the replaced program. When neither the suite nor the program uses `RETURN-CODE`, nothing about it is generated. Verified with GnuCOBOL 3.2 on macOS.

## In-program suite with mocks

Complete example in `tests/INVOICE.cblt` (on `src/INVOICE.cbl`) and `tests/LEGACY.cblt` (on `src/LEGACY.cbl`, "legacy style" code with statements closed only by the period). An excerpt:

```cobol
       TESTSUITE TSTINV 'Invoicing (in-program on INVOICE)'
       PROGRAM INVOICE

       WORKING-STORAGE SECTION.
       01  WS-CAPTURED               PIC X(80).

       TESTCASE 'full process with mocked files'
           MOCK FILE CUST-FILE
               ON READ
                   EVALUATE CBLT-READ-COUNT
                       WHEN 1
                           MOVE "C001ACME      000200000" TO CUST-REC
                       WHEN 2
                           MOVE "C002BETA      000050000" TO CUST-REC
                       WHEN OTHER
                           SET CBLT-AT-END TO TRUE
                   END-EVALUATE
           END-MOCK
           MOCK FILE REPORT-FILE
               ON WRITE
                   MOVE REPORT-REC TO WS-CAPTURED
           END-MOCK
           PERFORM 2000-PROCESS
           EXPECT WS-TOTAL TO BE NUMERIC 2050
           EXPECT WS-CAPTURED TO CONTAIN 'BETA'
           VERIFY PARAGRAPH 2100-CALC HAPPENED 2 TIMES
           VERIFY READ CUST-FILE HAPPENED 3 TIMES
           VERIFY CALL 'DISCOUNT' HAPPENED AT LEAST 2 TIMES
           VERIFY PARAGRAPH 3000-END NEVER HAPPENED

       TESTCASE 'calculation with DISCOUNT mocked'
           MOCK CALL 'DISCOUNT'
               MOVE 999 TO WS-NET
           END-MOCK
           PERFORM 2100-CALC
           EXPECT WS-NET TO BE NUMERIC 999
```

| Keyword | What it does |
|---|---|
| `PROGRAM name` / `PROGRAM "path.cbl"` | Turns on in-program mode; the name is searched for by `PROGRAM-ID` or file name in `sources` |
| `MOCK PARAGRAPH name` … `END-MOCK` | Replaces the body of the paragraph with the COBOL of the block (empty = `CONTINUE`) |
| `MOCK CALL 'PROG'` / `MOCK CALL identifier` … `END-MOCK` | Replaces the `CALL`s to that literal (or to that variable, for a dynamic CALL); the block can set the parameters, which are fields of the program. If the `CALL` had `NOT ON EXCEPTION`, that body runs after the mock, unless the block ended the program with `STOP RUN` |
| `MOCK CALL 'PROG' WHEN condition` … `END-MOCK` | One variant of the mock of that `CALL`, for the calls in which the condition holds when the `CALL` is reached: for a dispatcher, one per activity. A `MOCK CALL` of the same program without `WHEN` answers the calls that no `WHEN` matches; without one, such a call fails the test case (`CBLT-W314`). See the rules below |
| `MOCK FILE file` … `END-MOCK` | Replaces `OPEN`, `CLOSE`, `READ`, `WRITE`, `REWRITE`, `DELETE` and `START` on that file. Inside go the blocks `ON READ`, `ON READ AT END`, `ON WRITE`, `ON REWRITE`, `ON DELETE`, `ON START`, `ON OPEN`, `ON CLOSE` with COBOL; without blocks, everything is a no-op with `FILE STATUS` "00" and `READ` returns end of file. A `SORT` or `MERGE` opens the files of its `USING` and `GIVING` phrases itself, so the mock does not reach those reads and writes (`CBLT-W312`); a file with none of the statements above gives `CBLT-W304` |
| `MOCK SQL ['text']` … `END-MOCK` | Replaces the `EXEC SQL ... END-EXEC` statements (all of them, or the ones that contain the text, ignoring spaces); the block sets the host variables and `SQLCODE`. When several `MOCK SQL` of a case cover a statement, the one with the longest text applies. Declarations (`INCLUDE`, `DECLARE`, `BEGIN`/`END DECLARE SECTION`, `WHENEVER`) are neither mocked nor counted. Without a precompiler, see [Embedded SQL without a precompiler](#embedded-sql-without-a-precompiler) |
| `MOCK DLI ['function [segment] [options]']` … `END-MOCK` | Replaces the `EXEC DLI ... END-EXEC` commands (all of them, those of a function such as `'GNP'`, those of a function on a segment such as `'GNP ORDITEM'`, or of those only the ones with some options, such as `'GU ORDROOT WHERE(ORDKEY = WS-KEY)'`); the block sets the `INTO` areas and `DIBSTAT`. When several `MOCK DLI` of a case cover a command, one that names the segment goes before one that does not, and then the longest text applies. Without a translator, see [EXEC DLI without a translator](#exec-dli-without-a-translator) |
| `MOCK CLOCK` … `END-MOCK` | Lines `DATE 'yymmdd'`, `DATE YYYYMMDD '...'`, `DAY 'yyddd'`, `DAY YYYYDDD '...'`, `DAY-OF-WEEK 'd'`, `TIME 'hhmmsscc'`; replaces the `ACCEPT ... FROM DATE/DAY/TIME` statements of that kind |
| `VERIFY PARAGRAPH name HAPPENED n TIMES` | Counts the entries to the paragraph in the test case (by `PERFORM`, `GO TO` or fall-through) |
| `VERIFY CALL 'PROG' ...` / `VERIFY READ\|WRITE\|REWRITE\|DELETE\|START\|OPEN\|CLOSE file ...` / `VERIFY SQL ...` / `VERIFY DLI ['function [segment] [options]'] ...` / `VERIFY CLOCK ...` | The same for CALL, file operations, SQL, DL/I and clock |
| `VERIFY CALL 'PROG' WHEN condition ...` | Counts the calls in which the condition holds when the `CALL` is reached, before any mock answers, whether the `CALL` is mocked or not |
| Count forms | `HAPPENED ONCE`, `HAPPENED n TIMES`, `NEVER HAPPENED`, `HAPPENED AT LEAST n TIMES`, `HAPPENED NO MORE THAN n TIMES`; `n` is at most 999999998 (a larger count is error `CBLT-E200`) |
| `RUN` / `RUN USING a b c` | Executes the original flow as a `CALL` of the program does: from its entry (the first statement of the `PROCEDURE DIVISION`) until the program stops or reaches its last statement, through every paragraph or section the flow falls into. With `USING`, it sets by position the items of `PROCEDURE DIVISION USING` (which in the copy live in `WORKING-STORAGE`) and on return copies back the ones that are fields, like a `CALL ... BY REFERENCE`; a literal or a figurative constant only goes in |
| `VERIFY STOP ...` | Counts the `STOP RUN`, `GOBACK` and `EXIT PROGRAM` of the program reached in the test case, and the `STOP RUN` of a `MOCK CALL` or `MOCK PARAGRAPH` block |

Rules:

- A `MOCK` applies **only to the `TESTCASE` that declares it** (or to all of them if it is in `BEFORE-EACH`). When each test case starts, all the mocks are turned off and the counters are set to zero. A mock of one case never affects another.
- The counters of `VERIFY`, and `CBLT-READ-COUNT`, `CBLT-WRITE-COUNT` and `CBLT-CALL-COUNT`, are `PIC 9(9)`. A counter that reaches 999,999,999 in a test case stays there instead of wrapping to zero, so every `VERIFY` on it fails except `HAPPENED AT LEAST n TIMES`, which then passes for any `n` it accepts.
- If the original flow falls off the end of the program during a test case (a `GO TO` that leaves the paragraph executed with `PERFORM` and ends in the last paragraph), the case is left with a failed assert ("the case did not finish: the program fell off the end") and the suite goes on with the next case. To execute a paragraph that jumps to another, `PERFORM A THRU B` keeps the jump inside the range.
- Inside a `MOCK FILE ... ON READ` the block has to fill in the record of the `FD` (for example `MOVE ... TO CUST-REC`); the CLI takes care of the `INTO`, of the `FILE STATUS` ("00", "10" at end of file, "23" if the statement used `INVALID KEY`) and of executing the original `AT END` / `NOT AT END`. `CBLT-READ-COUNT` is 1 on the first read of the case, 2 on the second, and so on. `SET CBLT-AT-END TO TRUE` returns end of file. In `ON WRITE` the record already has the `FROM` applied and `CBLT-WRITE-COUNT` counts the writes.
- A routine that does not return, such as an abend routine or the abend or end activity of a dispatcher, is mocked with a `STOP RUN` on a line of its own in its `MOCK CALL` block, usually inside an `IF` on what the block receives. An abend paragraph can be mocked in the same way with `MOCK PARAGRAPH`. That `STOP RUN` is one more stop of the program: it sets `CBLT-STOPPED`, counts in `VERIFY STOP`, and keeps `RETURN-CODE` as any other stop does, so the block can do `MOVE 16 TO RETURN-CODE` before it and the test case can check it with `EXPECT RETURN-CODE`. From `RUN`, nothing else of the program runs, and the test case goes on after the `RUN`. From a `PERFORM` of the test case, the statements that follow the `CALL` in its paragraph and the `NOT ON EXCEPTION` of the `CALL` do not run, with the per-paragraph limit of the stops of the program (see the limits below), and neither do the statements after the `STOP RUN` in the block, so write it last in its branch. Before, nothing in the block made the call end the program ([#81](https://github.com/abstracta/cobalto/issues/81)): `SET CBLT-STOPPED TO TRUE` let it go on, and a `GOBACK` left the copy without counting the stop, or ended the suite early ([#80](https://github.com/abstracta/cobalto/issues/80)). It goes on a line of its own, with no `RETURNING`, `GIVING` or `STATUS` phrase. A `STOP RUN` with more on its line, a `GOBACK` or `EXIT PROGRAM` in a `MOCK CALL` or `MOCK PARAGRAPH` block, and a `STOP RUN` in a `MOCK FILE` or `MOCK SQL` block are rejected with `CBLT-E200`: a read, a write or an SQL statement never ends the program. Verified with GnuCOBOL 3.2.0 on macOS; the copy it generates passes `cobc -fsyntax-only` in the eight strict dialects of `tests/dialects/` when the suite does not use `RETURN-CODE`.
- A `CALL STATIC "PROG"` or `CALL STDCALL "PROG"` (GnuCOBOL) is matched by the name after that word, like any other `CALL`. The compiler resolves a `CALL STATIC` when it links the test executable, not when the `CALL` runs, and the program under test is in that executable twice, as its copy and as written. So the project needs a source that defines `PROG` even when every test case mocks it: the routine itself, or a program with that `PROGRAM-ID` that does nothing. Without one the link fails with `CBLT-E202` and the linker's message (`Undefined symbols`). Before the build, `CBLT-W315` names each such routine and the place of its first `CALL STATIC`; it reads the code of the sources and of the programs under test, not their copybooks, and takes as defined a name that a source of the build has as a `PROGRAM-ID`, as an `ENTRY` or as its file name. It does not know what the compile command of the profile links, so it also appears for a routine that command adds from an object file or a library. A `CALL STDCALL` is resolved when it runs. Verified with GnuCOBOL 3.2.0 on macOS.
- A dispatcher is called with one program name, and its argument says what to do. `MOCK CALL 'PROG' WHEN condition` gives each activity its own block: at each `CALL` to that program, the `WHEN` variants that are on in the test case, those of `BEFORE-EACH` included, are tried in the order of the suite file, and the first one whose condition holds answers. So two that can hold at once go from the narrower to the wider, and a `WHEN` of `BEFORE-EACH` comes before those of the case: a test case cannot override it, as it does a `MOCK CALL` without `WHEN` of `BEFORE-EACH` with its own. A `MOCK CALL` of the same program without `WHEN` answers the calls that no `WHEN` matches, as a `WHEN OTHER` does. Without one, a call that no `WHEN` matches is a failure of the test case, never a pass: the case gets a failed assert ("CALL with no matching WHEN at FILE:LINE"), whose actual value is the first 60 bytes of the first argument of the `CALL` when it is an item of `PIC X` or `A` or a group of `DISPLAY` items, and the text of the `CALL` otherwise; the case ends there, the suite goes on with the next case, and the CLI adds the warning `CBLT-W314`. `VERIFY CALL 'PROG' WHEN condition` counts the calls in which the condition holds, checked when the `CALL` is reached and before any mock runs, whether the `CALL` is mocked or not. The condition is COBOL, written as in an `IF`, on the fields of the program, and a compile error in it points at the line of the suite. It goes on the line of its `MOCK` or `VERIFY`, up to column 72 counted in bytes, as an `EXPECT` does: for a longer one, start the line in column 8, or use a level-88 condition name of the program. Only `MOCK CALL` and `VERIFY CALL` take `WHEN`; on any other `MOCK` or `VERIFY` it is error `CBLT-E200`, and so is a `WHEN` with no condition or with a literal that is not closed on its line. An SQL text without quotes after `MOCK SQL` keeps its own `WHEN`, as in `CASE WHEN`. Before, a dispatcher took one `MOCK CALL` with an `IF` on the activity in its block, and an activity the block did not expect passed without notice ([#79](https://github.com/abstracta/cobalto/issues/79)). Verified with GnuCOBOL 3.2.0 on macOS; the copy it generates passes `cobc -fsyntax-only` in the eight strict dialects of `tests/dialects/` when the suite does not use `RETURN-CODE`.
- The COBOL of a `MOCK` block goes inside an `EVALUATE`, so it **takes no periods** (if a line ends in a period, the CLI removes it). `EXPECT` is accepted inside a mock, for example to check the parameters of a `CALL`.
- The `LINKAGE` items of the original program move to `WORKING-STORAGE` in the copy, so the tests set them with `MOVE` before doing `PERFORM`.
- An `ENTRY "NAME" USING ...` of the program under test does nothing in the copy, which is what an `ENTRY` does when the flow reaches it: its `USING` items are no longer in `LINKAGE` there, and the original program, compiled as written, already defines that name. `RUN` always starts at the first paragraph or section, never at an `ENTRY`: to test what follows one, `PERFORM` its paragraph in an in-program suite, or call the original by that name from an external suite (`CALL 'NAME'`). Verified with GnuCOBOL 3.2.0 on macOS.
- Variables that the CLI adds and that are best left alone: `CBLT-CASE-NAME`, `CBLT-CASE-STAT`, `CBLT-MOCK-CTL` (`CBLT-I`, `CBLT-READ-COUNT`, `CBLT-WRITE-COUNT`, `CBLT-CALL-COUNT`, `CBLT-AT-END`, `CBLT-STOPPED`, `CBLT-MODE`, `CBLT-HIT`), and the paragraphs `CBLT-MAIN`, `CBLT-RESET`, `CBLT-BEFORE`, `CBLT-AFTER`, `CBLT-CASE-n`, `CBLT-ORIGINAL-MAIN`.

Known limitations of in-program mode:

- A mocked paragraph is rewritten as an `EVALUATE` with the original body inside, without its periods; the statements that depended on the period to close get their `END-xxx` added. That is why a paragraph that uses `NEXT SENTENCE` cannot be mocked (error `CBLT-E405`), and a `GO TO` inside the body keeps working but a bare `EXIT` becomes `CONTINUE`.
- Only paragraphs are mocked, not `SECTION`s. `OPEN`/`CLOSE` with several files are split into one statement per file and lose clauses such as `WITH NO REWIND`.
- A `SORT` or `MERGE` with `USING` or `GIVING` reads and writes the real files, even when the suite has a `MOCK FILE` on them, and `VERIFY` does not count those reads and writes: the copy warns with `CBLT-W312`, which names the suite, the file and the statement. A `SORT` with `INPUT PROCEDURE` and `OUTPUT PROCEDURE`, and a `MERGE` with `OUTPUT PROCEDURE`, run in the copy: a `MOCK FILE` on a file an input procedure reads applies as on any other `READ`, and one on a file an output procedure writes, as on any other `WRITE`. A `SORT` of a table has no files and runs as is. Verified with GnuCOBOL 3.2.0 on macOS, with the `gnucobol`, `gnucobol-ibm`, `gnucobol-mf` and `gnucobol-coverage` profiles. `RELEASE` and `RETURN` are not mockable, and the sort work file is a real file. Making the `USING` and `GIVING` files mockable is [#50](https://github.com/abstracta/cobalto/issues/50).
- In the copy, the `STOP RUN`, `GOBACK` and `EXIT PROGRAM` of the program **end the test case, not the process**: they set `CBLT-STOPPED` to true (`EXPECT CBLT-STOPPED TO BE TRUE` or `VERIFY STOP HAPPENED ONCE` check it). What happens next depends on how the test case reached the stop:
  - **From `RUN`**, nothing else of the program runs, as in production, wherever the stop is: in the main paragraph, in a paragraph called with `PERFORM` such as an abend paragraph, deeper, or inside the input or the output procedure of a `SORT`. The fields, the `VERIFY` counts and `RETURN-CODE` are those of the moment of the stop, and the test case goes on with the statement after `RUN`. Until 0.8.0 the paragraph that had called the one that stopped went on running ([#53](https://github.com/abstracta/cobalto/issues/53)). Verified with GnuCOBOL 3.2 on macOS.
  - A stop inside the input or the output procedure of a `SORT` leaves that `SORT` unfinished, and the runtime keeps the memory of the records it held until the test run ends. Measured with GnuCOBOL 3.2 on macOS: a `SORT` of 20,000 records of 200 bytes, cut 200 times in one run, took the process from 7 MB to about 900 MB, and left no work file behind. A test case that feeds a `SORT` a few records does not notice it.
  - **From a `PERFORM` that the test case does itself**, the statements that follow the stop in the same paragraph are guarded with `IF CBLT-NOT-STOPPED`. The guard is per paragraph: if the stop happened in a paragraph that another one called with `PERFORM`, the caller goes on with whatever it has after that `PERFORM`, unless it has a stop of its own further up (then it stops too). To test a flow that stops in a paragraph it performed, enter it with `RUN`.
- In a program with a `STOP RUN`, `GOBACK` or `EXIT PROGRAM`, `RUN` goes at the top level of the test case: not inside an `IF`, an inline `PERFORM` or another statement of the case, and not after a statement that still needs its `END-xxx` or its period. Otherwise the suite is rejected with `CBLT-E200`, which names the line of the `RUN`. The test case goes on after a stop from a paragraph that Cobalto places right after the `RUN`, and a paragraph cannot start inside a statement.
- The `STOP RUN`, `GOBACK` and `EXIT PROGRAM` in the `DECLARATIVES` of the program are stops like the others, such as the `GOBACK` of a `USE AFTER STANDARD ERROR PROCEDURE` that ends the step when an `OPEN` fails: `VERIFY STOP` counts them, they set `CBLT-STOPPED` and keep `RETURN-CODE`. Until now the copy rewrote the stops from the first paragraph after `DECLARATIVES` on: from `RUN` the `GOBACK` left the copy without being counted (`VERIFY STOP` counted 0), from a `PERFORM` of the test case it returned from the copy in the middle of the test case, and a `STOP RUN` there ended the process ([#85](https://github.com/abstracta/cobalto/issues/85)). What happens next depends on how the test case reached the stop, as above:
  - **From `RUN`**, nothing else of the program runs.
  - **From a `PERFORM` of the test case**, the runtime goes back from the declarative to the statement after the file statement whose error ran it. So in a program with a stop in its `DECLARATIVES`, every file statement (`OPEN`, `CLOSE`, `READ`, `WRITE`, `REWRITE`, `DELETE`, `START`, `SORT` and `MERGE`) is guarded as a stop: what follows it in its paragraph runs only if the test case did not stop, with the per-paragraph limit above. The statements after the stop in its own paragraph of the `DECLARATIVES` are guarded too. The file statements are guarded as well when a `PERFORM` or a `GO TO` in the `DECLARATIVES` reaches a paragraph of the body and the program has a stop, since that stop can run from the declarative; GnuCOBOL 3.2.0 on macOS accepts such a `PERFORM` with a warning in its default dialect and rejects it in `cobol85` and `ibm-strict` (a `GO TO` was not checked). A file statement inside a loop whose exit condition the declarative does not set, such as a `READ` until end of file on a file that could not be opened, runs again on every pass and the loop never ends: enter that flow with `RUN`.
  - A stop in a `USE FOR DEBUGGING` or `USE BEFORE REPORTING` declarative is rewritten the same way, but nothing guards the statement that ran it. Not verified.
  - A `MOCK FILE` never runs a `USE` procedure, not even when its `ON OPEN` block sets an error status: the runtime runs the `DECLARATIVES` only when a real file statement fails. To test an I/O error procedure, let the file statement fail for real, for example with a file that does not exist.
  - The statements inside the `DECLARATIVES` are not sites of a mock or of a `VERIFY`: a `CALL`, a file statement or an `ACCEPT ... FROM DATE` there runs as written, and `VERIFY` does not count it. A `MOCK CALL` of a program that only the `DECLARATIVES` call stops the build with `CBLT-E402`.
  - Verified with GnuCOBOL 3.2.0 on macOS, with a `USE AFTER STANDARD ERROR PROCEDURE` on a file that does not exist, from `RUN` and from a `PERFORM` of the test case, in consecutive test cases, with the stop in the declarative and with a declarative that performs a paragraph of the body that stops; the copy passes `cobc -fsyntax-only` in the eight strict dialects of `tests/dialects/` when neither the program nor the suite use `RETURN-CODE`.
- `STOP RUN` closes the files of a real run, and the copy does not. A file that is not mocked and that the program had open when it stopped stays open, and the next test case that opens it ends the suite with an error (with GnuCOBOL 3.2, `file already open (status = 41)`). Mock the file, which is the usual thing in a case with `RUN`, or close it in the test case after `RUN` (`CLOSE IN-FILE`). Verified with GnuCOBOL 3.2 on macOS. Closing those files in the copy is [#78](https://github.com/abstracta/cobalto/issues/78).
- `RUN` follows the flow from the entry to the end of the program: a flow that falls from one paragraph or section into the next without `PERFORM` goes on, and a program that reaches its last statement with no stop ends the `RUN` there, as it returns to its caller when it is called. With Cobalto 0.8.0 `RUN` executed the first paragraph or section only and ended where that one ends, with no message, so a test case could pass or fail on the first part of a program; a suite that relied on that cut now sees the rest of the flow run. To execute one paragraph, `PERFORM` it. Verified with GnuCOBOL 3.2.0 on macOS.
- Inside a `MOCK CALL`, `CBLT-CALL-COUNT` is 1 on the first call of the case to that program, 2 on the second, and so on. Inside a `MOCK CALL ... WHEN` it counts only the calls that variant answered, so a dispatcher's read activity can return one record per call.
- With a profile that has a precompiler (`"exec_sql": "precompiler"`), `MOCK SQL` leaves the original `EXEC SQL` in the "no mock" branch, so the copy still goes through the site's precompiler, and `SQLCA` has to be declared by the program. That mode is not verified with any real precompiler (GnuCOBOL does not ship one). Without a precompiler, see [Embedded SQL without a precompiler](#embedded-sql-without-a-precompiler). `MOCK DLI` does the same with `"exec_dli": "translator"` and the site's translator: see [EXEC DLI without a translator](#exec-dli-without-a-translator).
- `ACCEPT`/`DISPLAY` are treated as verbs without `ON EXCEPTION` (COBOL 85): in `CALL ... ON EXCEPTION DISPLAY x NOT ON EXCEPTION ...` the `NOT` is assigned to the `CALL`.
- Nested programs or several programs per file are not accepted in in-program mode (`CBLT-E406`).
- A program with a `LINKAGE` item of `ANY LENGTH` or `ANY NUMERIC` (GnuCOBOL) is not accepted in in-program mode (`CBLT-E406`, which names the item and its line). Such an item takes its size from the argument of each `CALL` that reaches the program, and the in-program copy is not called with the arguments of a test case: no copy would give `LENGTH OF` the value the program gets. An external suite calls the original, with coverage too, and there the size is the one of each argument. Verified with GnuCOBOL 3.2.0 on macOS.
- Free format: the parser detects it (`>>SOURCE FORMAT IS FREE`, `$SET SOURCEFORMAT"FREE"`, or code that starts before column 7), and the in-program copy keeps the format of the program. What the CLI adds to the copy, and the core it copies in, read the same in both formats. Verified with GnuCOBOL 3.2.0 on macOS on the example program `OVERDUE`, with the `gnucobol`, `gnucobol-ibm`, `gnucobol-mf`, `gnucobol-coverage` and `remote-sim` profiles. With GnuCOBOL 3.2.0, a `>>SOURCE FORMAT` directive in column 1 is read only with `-std=default`: the other dialects read the source in fixed format first, so the directive has to start in column 8 or later, as in `OVERDUE`. Literals joined with `&` (COBOL 2002) stay as the program has them, in free and in fixed format: the copy keeps them line by line, and a statement it rebuilds keeps each literal and each `&`. Verified with GnuCOBOL 3.2.0 on macOS, with and without `--coverage`, in a `VALUE`, an `ASSIGN`, a `MOVE`, the body of a mocked paragraph, the arguments and the `ON EXCEPTION` and `NOT ON EXCEPTION` phrases of a mocked `CALL`, the `AT END` and `NOT AT END` phrases of a `READ` and the `FROM` of a `WRITE` under `MOCK FILE`, conditions measured per operand, abbreviated ones included, and the statements around an `EXEC SQL` mocked with `"exec_sql": "mock"`. `OPEN` and `CLOSE` take no literals. The text inside `EXEC SQL` is SQL, which the copy replaces (`"exec_sql": "mock"`) or keeps as it is (`"precompiler"`, not run through a precompiler). A literal that a rebuilt statement of a free-format copy cannot fit in a line of 250 columns is split into literals joined with `&`; a fixed-format copy continues it in column 7 instead, and never gets an `&` the program does not have. Two cases stop the build with `CBLT-E406`: a literal with a prefix, such as `X"..."`, that does not fit in a line of a free-format copy, which the program can split with `&` itself; and a `MOCK CALL` or `VERIFY CALL` on a program with a `CALL` that joins the name of the program it calls with `&`, which GnuCOBOL 3.2.0 does not accept either.
- Column 7 of a fixed-format line: the parser knows a space, `*` and `/` (comments), `-` (continuation), `D` and `d` (debugging lines), and `$` and `>>` (directives). GnuCOBOL 3.2.0 rejects any other byte there (`invalid indicator`) in each dialect that `tests/dialects` checks; verified on macOS. Column 7 is the 7th byte of the line, so a character outside ASCII in the sequence area can put one of its own bytes there. The copy indents each line it rewrites with spaces, so it does not keep such a character. When the build compiles the original program, which it does for a program in `sources`, with or without `--coverage`, the compiler reports that line (`CBLT-E201`). A program under test that the build does not compile, because it is not in `sources` or because `CBLT-W309` left it out, stops the run with `CBLT-E406`, which names the line. The parser reads `D` and `d` lines as comments; with `-std=cobol2014`, GnuCOBOL 3.2.0 rejects them too. Not verified with Enterprise COBOL, Micro Focus or VSI COBOL, which may give other characters in column 7 a meaning of their own.
- The parser and the rewriter are Cobalto's own (`cobparse.py`, `inprog.py`), with no dependencies and no third-party code; they cover common COBOL 85 plus `END-xxx`, `EVALUATE`, inline `PERFORM`, `COPY ... REPLACING` (with `LEADING` and `TRAILING`) and continuation of literals. They do not cover `REPLACE`, `COPY` inside a statement, or exotic dialects.

### Embedded SQL without a precompiler

A program with `EXEC SQL` normally needs the site's precompiler before any COBOL compiler accepts it, and GnuCOBOL does not ship one. The profile field `exec_sql` says whether the build has one:

- `"precompiler"` (the default when the field is absent): the in-program copy keeps every `EXEC SQL`, the mocked ones in the "no mock" branch, and the build has to run the precompiler. The VMS and Micro Focus profiles leave it like that.
- `"mock"`: there is no precompiler and no database. The built-in GnuCOBOL profiles (`gnucobol`, `gnucobol-coverage`, `gnucobol-debug`, `gnucobol-ibm`, `gnucobol-ibm-ebcdic`, `gnucobol-mf`) and `remote-sim` set it.

It is a property of the profile, not a flag of the command, because whether a precompiler exists is a fact of the environment, like the compile command; a project whose GnuCOBOL build does run a precompiler sets `"exec_sql": "precompiler"` on that profile in its `cblt.json`. Any other value stops the run with `CBLT-E107`.

With `"mock"`, the in-program copy contains no `EXEC SQL` at all:

- `EXEC SQL INCLUDE SQLCA END-EXEC` becomes a `SQLCA` written by Cobalto with the usual names: `SQLCAID`, `SQLCABC`, `SQLCODE`, `SQLERRM` (`SQLERRML`, `SQLERRMC`), `SQLERRP`, `SQLERRD` (`OCCURS 6`), `SQLWARN` (`SQLWARN0` to `SQLWARN7`), `SQLWARN8`, `SQLWARN9`, `SQLWARNA` and `SQLSTATE`. The names follow the common documentation of the SQLCA; the layout is not compared byte by byte with any vendor's.
- `EXEC SQL INCLUDE member END-EXEC` is read like `COPY member`, searched in the same folders.
- In the `DATA DIVISION`, `DECLARE ... CURSOR`, `DECLARE ... TABLE` and `BEGIN`/`END DECLARE SECTION` are removed; the host variables between them stay.
- In the `PROCEDURE DIVISION`, a declaration becomes `CONTINUE`, and every other statement is a mock site. The variant of the `MOCK SQL` that applies starts from the `SQLCA` of a successful statement (`SQLCODE` zero, `SQLSTATE` "00000" and `SQLWARN` spaces, for the fields the program has), so a mock that does not set an outcome means success. The block sets the host variables and, for any other outcome, `SQLCODE` and `SQLSTATE`.
- A statement that the test case reaches with no `MOCK SQL` that covers it is a failure of the case, never a pass: the case gets a failed assert ("SQL without a MOCK at FILE:LINE", with the statement as the actual value), ends there and the suite goes on with the next case. The CLI adds the warning `CBLT-W310` with the statement. The case ends instead of going on so that a loop that waits for an `SQLCODE`, such as a `FETCH` until 100, does not run forever.
- `WHENEVER SQLERROR`, `WHENEVER NOT FOUND` and `WHENEVER SQLWARNING` with `CONTINUE` or `GO TO label` apply, as with a precompiler, to the statements that follow them in the source, and the copy checks them after each mocked statement: `SQLCODE < 0`, `SQLCODE = 100`, and `SQLWARN0 = "W"` or a positive `SQLCODE` other than 100. Any other action of `WHENEVER` stops the build with `CBLT-E406`, and so does an `EXEC SQL` in the `DECLARATIVES`.
- The text after `END-EXEC` on the same line, other than a period, is not accepted (`CBLT-E404`).

The original program, with its `EXEC SQL`, cannot be compiled without a precompiler, so with `"mock"` a source of `sources` that contains `EXEC SQL` is left out of the build with the warning `CBLT-W309`, before coverage instruments it, instead of breaking the build of every suite. The in-program suites of that program test it through their copy.

An external suite that calls such a program cannot run here: at run time its `CALL` would stop the process with the runtime's error (GnuCOBOL: `module 'ACCTUPD' not found`), and every suite after it would never start. So, before anything is compiled, Cobalto looks in each external suite it is about to run for `CALL 'literal'` statements, in the test cases that are not ignored and in `BEFORE-EACH` and `AFTER-EACH`. When the literal names a source that was left out, by its `PROGRAM-ID` or by its file name without the extension, and no source still in the build defines that name, the suite is left out of the run with the warning `CBLT-W311`, which names the suite, the `CALL` with its file and line, and the program. The comparison ignores case. For example:

```
CBLT-W311: TSTAEXT is left out of the run and counts as an error: tests/A.cblt:10 has CALL 'ACCTUPD', and src/ACCTUPD.cbl is not in the build (CBLT-W309)
```

The other suites compile and run as usual. The suite left out is never a pass: it counts as one error, so the run ends with exit code 1, and every report shows it. The console shows it as `ERROR left out of the run`. In `results.json` it has no `cases`, `ended` is false and `left_out` holds the warnings and the test cases it declares. In `junit.xml` and `sonar-tests.xml`, each of those test cases carries an `<error>` with the warning, or `<skipped>` if it is ignored. `--filter` on that suite alone runs no suite and still ends with that error. `cobalto debug` on that suite stops with `CBLT-E502`, which names the programs it calls that are not in the build, since nothing is compiled for it. With a remote profile, the manifest of `--generate-only` keeps the suites left out, so `cobalto report` counts them too.

Cobalto leaves the suite out instead of stopping the whole run with an error because the whole point of leaving the program out of the build (`CBLT-W309`) is that one program does not take every other suite down with it. A suite that cannot run is still reported as an error, never skipped in silence. To test that program, rewrite the suite as an in-program suite with `PROGRAM` and `MOCK SQL`, or run it with a profile that has a precompiler.

These calls to a program that was left out are not checked before the run, and they still stop it with the runtime's error, the suite as `ERROR` and the suites after it with `CBLT-W301`:

- `CALL identifier` in an external suite: the name of the program is only known at run time, so it cannot be resolved before.
- A `CALL` in a hand-written test program (a test without the DSL).
- In an in-program suite, a `CALL` of the program under test with no `MOCK CALL` for it, or a `CALL` in the test cases themselves.

A program that debits an account and commits or rolls back, tested with no precompiler and no database (from Cobalto's own tests, [`tests/fixtures/sql/`](../tests/fixtures/sql/)):

```cobol
       TESTSUITE TSTACCT 'Account debit with embedded SQL, no database'
       PROGRAM ACCTUPD

       WORKING-STORAGE SECTION.
       01  T-RC                      PIC 9(2).

       BEFORE-EACH
           MOVE 99 TO T-RC
           MOCK SQL 'SELECT ACC_BAL'
               MOVE 500 TO ACC-BAL
           END-MOCK
       END-BEFORE

       TESTCASE 'a deadlock on the update rolls back and returns 12'
           MOCK SQL 'UPDATE ACCOUNT'
               MOVE -911 TO SQLCODE
           END-MOCK
           MOCK SQL 'ROLLBACK'
           END-MOCK
           RUN USING 'ACC0000001' 100 T-RC
           EXPECT T-RC TO BE NUMERIC 12
           VERIFY SQL 'ROLLBACK' HAPPENED ONCE
           VERIFY SQL 'COMMIT' NEVER HAPPENED
```

### EXEC DLI without a translator

A program with `EXEC DLI` (the command form of the DL/I calls of IMS) needs a translator before a COBOL compiler accepts it, and GnuCOBOL does not ship one. The profile field `exec_dli` says whether the build has one, as `exec_sql` does for SQL. It covers `EXEC DLI` only: a program that calls `CBLTDLI` is tested with `MOCK CALL 'CBLTDLI'`, and `EXEC CICS` is not supported.

- `"translator"` (the default when the field is absent): the in-program copy keeps every `EXEC DLI`, the mocked ones in the "no mock" branch, and the build has to run the translator, which also declares the DIB.
- `"mock"`: there is no translator and no database. The built-in GnuCOBOL profiles and `remote-sim` set it.

Any other value stops the run with `CBLT-E107`. With `"mock"`, the in-program copy contains no `EXEC DLI` at all:

- The copy declares the DL/I Interface Block (`DIBVER`, `DIBSTAT`, `DIBSEGM`, `DIBSEGLV`, `DIBKFBL`, `DIBDBDNM`, `DIBDBORG`), with the names and pictures of IBM's *EXEC DLI Commands for CICS and IMS* (SC18-7811-04), chapter 2.
- The commands are `GU`, `GN`, `GNP`, `GHU`, `GHN`, `GHNP`, `ISRT`, `REPL`, `DLET`, `CHKP`, `SYMCHKP` and `XRST`; the program can also write their long names, such as `GET NEXT IN PARENT`. The options are `USING PCB`, `SEGMENT`, `INTO`, `FROM`, `SEGLENGTH`, `WHERE`, `FIELDLENGTH`, `KEYS`, `KEYLENGTH`, `KEYFEEDBACK`, `FEEDBACKLEN`, `VARIABLE`, `FIRST`, `LAST`, `CURRENT`, `SETPARENT`, `LOCKED` and `LOCKCLASS`; `ID` for `CHKP`; `ID` and `AREA1` to `AREA7` with `LENGTH1` to `LENGTH7` for `SYMCHKP`; and those and `MAXLENGTH` for `XRST`. Any other command or option stops the build with `CBLT-E406`, which names it and its line, and so does an `EXEC DLI` in the `DECLARATIVES`.
- The text of `MOCK DLI` and `VERIFY DLI` is a function, then a segment, then options. The segment and the options can be left out, and so can the whole text:

  | Text | Commands it covers |
  |---|---|
  | none | all |
  | `'GN'` | every `GN`, with or without a segment, and no `GNP`: the function and the segment are compared as whole words, not as a part of the text as in `MOCK SQL` |
  | `'GN ORDROOT'` | the `GN` of that segment. With several `SEGMENT` options, the last one counts, the segment a path command ends at |
  | `'GU ORDROOT WHERE(ORDKEY = WS-KEY)'` | of those, the ones that have the option as the program writes it, in any spacing. The values of the variables are not compared |
  | `'GN ORDROOT PCB(2) LOCKED'` | the ones that have all the options, in any order |
  | `'GNP ORDITEM SEGMENT(ORDROOT)'` | the ones with that parent |

  The function is the short name, also for a program that writes the long one. A segment whose name is in a variable, `SEGMENT((WS-NAME))`, is named with that option and not as the second word. Options that hold a literal need the other quotes around the text: `MOCK DLI "CHKP ID('PURGE001')"`. A text that cannot name a command is `CBLT-E200`, and one that covers no command of the program is the warning `CBLT-W304`.
- When several `MOCK DLI` of a case cover a command, one that names the segment goes before one that does not, and then the longest text applies. The ones of `BEFORE-EACH` take part too, so a test case that replaces one of them has to give the same text, with the options in any order: `MOCK DLI 'ISRT ORDITEM'` in the test case does not apply while `BEFORE-EACH` has `MOCK DLI 'ISRT ORDITEM SEGMENT(ORDROOT)'`.
- The mock starts from the DIB of a successful command: `DIBSTAT` blank; `DIBSEGM` with the segment of the command for the Get commands and `ISRT`, and blank for the others; `DIBSEGLV` blank, because the level is in the DBD, which Cobalto does not read; and `DIBKFBL` zero. An empty block is a success. The block sets the `INTO` areas and, for any other outcome, `DIBSTAT`; it can set the other fields too.
- `DIBSEGM` is not always what IMS leaves there. If the program reads it, the block has to set it in these cases:
  - after a `GE` or a `GB`, it still has the segment the command asked for, while on IMS it has the last segment on the path that satisfied the command, and blanks if there was none;
  - after a successful Get with no `SEGMENT`, or with the name in a variable, `SEGMENT((WS-NAME))`, it is blank, while on IMS it has the segment that was retrieved.
- `XRST` starts with `DIBSEGM` blank, which is a normal start. To test a restart, the block moves the checkpoint ID to `DIBSEGM` and fills the areas that the command restores:

  ```cobol
           MOCK DLI 'XRST'
               MOVE "ORD00003" TO DIBSEGM
               MOVE 3 TO WS-NEXT-ORDER
           END-MOCK
  ```
- A command that the test case reaches with no `MOCK DLI` that covers it fails the case, which ends there ("DL/I without a MOCK at FILE:LINE"), with the warning `CBLT-W316`.
- A mock that leaves a `DIBSTAT` which does not return to the program after that command fails the case, which ends there ("DL/I status ends the program at FILE:LINE"), with the warning `CBLT-W317`, which names the command and the code. The same chapter of the manual, "Status Codes", lists the codes that come back for each command and says that any other ends the program, so a test case that went on would pass on something that cannot happen:

| `DIBSTAT` | Commands it returns from |
|---|---|
| blank | all |
| `BA`, `FW` | `GU`, `GN`, `GNP`, `GHU`, `GHN`, `GHNP`, `ISRT`, `REPL`, `DLET` |
| `BC` | `ISRT`, `REPL`, `DLET` |
| `FH` | all but `XRST` |
| `GA`, `GK` | `GN`, `GNP`, `GHN`, `GHNP`, with no `SEGMENT` |
| `GB` | `GN`, `GHN` |
| `GD`, `II` | `ISRT` |
| `GE` | `GU`, `GN`, `GNP`, `GHU`, `GHN`, `GHNP`, `ISRT` |
| `GG` | `GU`, `GN`, `GNP`, `GHU`, `GHN`, `GHNP` |
| `NI` | `ISRT`, `REPL` |

For `XRST` only blanks come back (chapter 4, "XRST Command").

What a mock does not check: whether the options of the command are right, such as its lengths, a `WHERE` on a field that the DBD does not have, or a `SYMCHKP` in a program with no `XRST`; and the values of the variables that they name. A program that reads the PCB mask of the `LINKAGE SECTION` sees the storage of the copy, which only the suite fills.

As with SQL, a source of `sources` that contains `EXEC DLI` is left out of the build with `CBLT-W309`, and an external suite that calls it by a literal name is left out of the run with `CBLT-W311`. An `EXEC DLI` in the suite itself is `CBLT-E200` with `"mock"`.

A batch step that deletes the cancelled items of every order and takes a checkpoint, tested with no database (shortened from [`tests/fixtures/dli/`](../tests/fixtures/dli/)):

```cobol
       TESTSUITE TSTPURGE 'purge of cancelled order items'
       PROGRAM ORDPURGE

       WORKING-STORAGE SECTION.
       01  T-ORDERS                  PIC 9 VALUE 0.
       01  T-ITEMS                   PIC 9 VALUE 0.

       TESTCASE 'only the cancelled item is deleted'
           MOCK DLI 'GN ORDROOT'
               ADD 1 TO T-ORDERS
               IF T-ORDERS > 1
                   MOVE "GB" TO DIBSTAT
               END-IF
           END-MOCK
           MOCK DLI 'GNP ORDITEM'
               ADD 1 TO T-ITEMS
               EVALUATE T-ITEMS
                   WHEN 1 MOVE "001C" TO ORDER-ITEM
                   WHEN 2 MOVE "002A" TO ORDER-ITEM
                   WHEN OTHER MOVE "GE" TO DIBSTAT
               END-EVALUATE
           END-MOCK
           MOCK DLI 'DLET ORDITEM'
           END-MOCK
           MOCK DLI 'CHKP'
           END-MOCK
           RUN USING SPACES SPACES
           EXPECT WS-DELETED TO BE NUMERIC 1
           VERIFY DLI 'DLET ORDITEM' HAPPENED ONCE
```

Verified with GnuCOBOL 3.2.0 on macOS and 3.1.2 on Ubuntu 24.04. `"translator"` is not verified with IBM's translator.

## Writing a test without the DSL

A COBOL program whose `PROGRAM-ID` starts with `TST`, receives `CBLT-CTX` through `USING` and calls the library: see `tests/TSTCATEG.cbl`. Useful when the site's compiler has particular rules and full control is wanted.

## Project file (`cblt.json`)

A project is a folder with a `cblt.json`. The file only states what differs from the defaults; an empty object is a valid project.

| Field | Default | What it is |
|---|---|---|
| `profile` | `gnucobol` | The profile used when `--profile` is not passed |
| `sources` | `["src/*.cbl"]` | The programs under test |
| `tests` | `["tests/*.cblt", "tests/*.cbl"]` | The suites: `.cblt` files and COBOL tests without the DSL |
| `copybooks` | `[]` | Folders with the project's copybooks (see below) |
| `build` | `build` | Where everything generated goes |
| `test_prefix` | `TST` | Start of the `PROGRAM-ID` of a COBOL test without the DSL |
| `lib` | the core inside the package | Folder with the COBOL core, for a project that pins its own copy |
| `profiles` | none | Profiles of the project, added to the built-in ones (see "Profiles") |
| `ai` | see "AI-assisted test generation" | Backend, model and rounds of `suggest` |

Paths are relative to the folder the command is run from. This is what `cobalto init` writes, and the whole `cblt.json` of the example project:

```json
{
  "profile": "gnucobol",
  "sources": ["src/*.cbl"],
  "tests": ["tests/*.cblt", "tests/*.cbl"],
  "copybooks": ["src"]
}
```

## Profiles

A profile says how to compile and run with one compiler on one platform. The built-in ones ship with the CLI, one file each in [`src/cobalto/profiles/`](../src/cobalto/profiles/). `cobalto profiles` lists them together with the project's own and marks the default one. With `--json` the list comes out as data (`default`, and `name`, `kind` and `description` of each profile); the VS Code extension reads it from there.

| Profile | Status |
|---|---|
| `gnucobol` | Verified on macOS with GnuCOBOL 3.2 |
| `gnucobol-coverage` | Verified: coverage by COBOL line with gcov (an exact alternative to portable coverage, GnuCOBOL only) |
| `gnucobol-ibm`, `gnucobol-mf` | Verified: the same GnuCOBOL with `-std=ibm` and `-std=mf`, to show that the same suite changes its results when the dialect changes. They are GnuCOBOL dialects, not the IBM or Micro Focus compilers; there is no profile for IBM Enterprise COBOL |
| `gnucobol-ibm-ebcdic` | Verified on macOS with GnuCOBOL 3.2.0: `gnucobol-ibm` with the collating sequence and the sign of z/OS (see below). Needs GnuCOBOL 3.2 or later |
| `gnucobol-debug` | Verified on macOS: compiles with `-g` from `build/` to debug with lldb or lldb-dap (VS Code) |
| `remote-sim` | Verified: simulates a remote host with `sh -c` in `build/sim-host/`, same mechanics as VMS. Two example cases that use a real file fail there (see "Example programs") |
| `vms-vsi-cobol` | Generated DCL plus ssh/scp. Mechanics verified with `remote-sim`; compile, link, run and results file verified with VSI COBOL V3.1-0007 on OpenVMS V8.4-2L3, with the generated scripts run by hand and the results read by `cobalto report`. The labels of the generated DCL build script were renamed after that verification, and the comments of the core and of the generated COBOL changed from `*` to `*>` in column 7; neither change has been run on OpenVMS. ssh/scp is not verified against a real OpenVMS |
| `microfocus` | Template, not verified |

On z/OS, alphanumeric comparisons follow the EBCDIC order: lowercase letters before uppercase ones, and letters before digits. GnuCOBOL on Linux and macOS compares in ASCII order, the other way round, and `gnucobol-ibm` keeps it. `gnucobol-ibm-ebcdic` compiles with `-fdefault-colseq=EBCDIC -fsign=EBCDIC`, so that a program that validates or orders alphanumeric keys behaves as on z/OS:

- `IF`, `SORT`, `MERGE` and `SEARCH ALL` follow the EBCDIC order. `INSPECT`, which looks for equal characters, does not change.
- A signed zoned field keeps its sign as z/OS does: `PIC S9(3)` holds +123 as `12C` and -123 as `12L`, where the other profiles store `123` and `12s`. That changes the bytes of such a field in a file, in a group compared as a whole and in a `REDEFINES`, so a fixture written for `gnucobol-ibm` can differ.
- The core is compiled apart, with the same sign and in the native order: its check for bytes below `SPACE` would otherwise replace bytes of text outside ASCII in the reports, such as the first byte of a `€`.
- It needs GnuCOBOL 3.2 or later. GnuCOBOL 3.1.2 has no `-fdefault-colseq`, so the build fails; what it prints then is not verified.
- Verified with GnuCOBOL 3.2.0 on macOS and its default EBCDIC table: the order of lowercase letters, uppercase letters and digits, and the sign. Where special characters and letters outside ASCII sort may differ from the code page of a given site (037, 1140 and others): not verified. The examples give the same outcome as with `gnucobol-ibm`.

Fields of a local profile: `compile`, `pre`, `run`, `post` (commands with `{lib} {build} {exe} {driver} {tests} {sources}`, plus `{incl}` with one `-I` per `copybooks` folder, and `{lib_rel}`, `{tests_rel}`, `{sources_rel}` and `{incl_rel}`, the same paths relative to the build folder, for a profile that compiles from inside it), `results_org` (`LINE SEQUENTIAL` or `SEQUENTIAL`), `results_format` (`lines` or `fixed200`), `results_path`, `error_regex`, `coverage_glob` (gcov report), `coverage` (`true` to turn on portable coverage without passing `--coverage`). The fields `exec_sql` (`precompiler` or `mock`) and `exec_dli` (`translator` or `mock`) apply to local and remote profiles alike: see [Embedded SQL without a precompiler](#embedded-sql-without-a-precompiler) and [EXEC DLI without a translator](#exec-dli-without-a-translator).

A project adds or adjusts profiles in the `profiles` field of its `cblt.json`, stating only what changes. A profile with the name of a built-in one overrides those fields of it; a profile with a new name starts from another one with `extends`, or stands on its own if it states every field:

```json
{
  "profiles": {
    "vms-vsi-cobol": { "remote_dir": "DKA0:[TESTS]" },
    "gnucobol-strict": { "extends": "gnucobol", "compile": "cobc -x -std=cobol85 -I {lib} {incl} -o {exe} {driver} {lib}/CBLTLIB.cbl {tests} {sources}" }
  }
}
```

A long script does not have to be a JSON string: a field written as `{"file": "NAME"}` takes the text of that file, searched next to the `cblt.json` (next to the profile, for the built-in ones). That is how the build and run scripts of `vms-vsi-cobol` and `remote-sim` are kept: `vms-vsi-cobol.build.com`, `vms-vsi-cobol.run.com`, `remote-sim.build.sh` and `remote-sim.run.sh`. In a template, a literal brace is written twice (`{{` and `}}`).

To try a compiler that has no profile yet, and to contribute the profile, see [Adding a compiler](adding-a-compiler.md).

Field `copybooks` of the project: folders with the project's copybooks, in addition to the core and the folder of the source. They are used by the parser of in-program mode, by the compiler (through `{incl}`) and by the upload of remote profiles.

## Remote profiles

A profile with the `remote` field compiles and runs on another machine. The CLI:

1. Generates the suites and the driver as usual and prepares `build/remote/` with the sources to upload: names in uppercase, with the extension that the host's compile command accepts (`source_ext`, `.COB` in the VMS profile), in ANSI or terminal format (`source_format`; terminal in the VMS profile, which is what `COBOL` reads without `/ANSI_FORMAT`), padded to 80 columns, counted in bytes, if the profile asks for it (`pad80`, which only makes sense with ANSI format), the copybook with the extension the compiler expects (`copybook_ext`, `.LIB` in VSI COBOL), optionally the library split into one program per file (`split_lib`), and the build and run scripts generated from the `compile` and `run` templates of the profile (`scripts`, by default `CBLT_BUILD.COM` and `CBLT_RUN.COM`).
2. Uploads everything with `upload` (`{upload_files}`, `{host}`, `{remote_dir}`).
3. Runs each script with `remote` + `invoke` (`ssh {host}` + `@{script}` on VMS) and looks for the markers `CBLT-BUILD-OK` and `CBLT-RUN-OK` in the output; it does not depend on the exit code of ssh.
4. Brings back the results file with `fetch` to `results_local` and parses it the same way as for a local profile.

Without ssh (someone runs the scripts on the host by hand), the cycle is split in two:

```bash
cobalto test --profile vms-vsi-cobol --generate-only
# copy build/remote/ to the host, run the two scripts there and bring back
# CBLT_RESULTS.DAT and, optionally, the screen output saved to a file
cobalto report --results CBLT_RESULTS.DAT --output screen.txt -v
```

`--generate-only` leaves in `build/remote/` a manifest, `cblt-manifest.json`, with the profile, the results format and the suites; it is not uploaded to the host. `report` uses it instead of generating the suites again (another manifest with `--manifest`), accepts the results file as fixed records with no separator, with one line per record or pasted without trailing spaces, removes from the screen output the DCL echoes and the batch queue notices, and produces the same console output, the same `junit.xml` and the same exit code as `test`. If the copy cut the lines (an assert record that does not reach column 141), it warns with `W307`: the totals are still valid, but the description of each assert is missing and a long value may be incomplete.

```bash
cobalto test --profile remote-sim
```

```bash
cobalto test --profile vms-vsi-cobol --host user@vms -v
```

```bash
cobalto test --profile vms-vsi-cobol --generate-only
```

The last one only leaves `build/remote/` ready to be copied by hand; that is how the OpenVMS verification was done. Placeholders of the script templates: `{files}` (COBOL sources in the order driver, library, suites, programs), `{objs}` (the same ones with `obj_ext`, joined by `objs_sep`), `{compile_each}` (one line per source according to `compile_each`, which can be a text or a dictionary by extension, for example `.SCO` for the Rdb precompiler), `{host}`, `{remote_dir}`. The host is passed with `--host`, which keeps it out of the project file; a profile can also set it in its `host` field. The host's compile command goes in `compile_each` and is written as is into the script (in DCL an intermediate symbol does not resolve); the VMS profile comes with `COBOL/LIST`, and a site with its own compile command replaces it there.

`pad80` converts sources to 80-column records outside the CLI, 80 bytes per line in UTF-8: `python3 -m cobalto.pad80 src/*.cbl --out output --upper`.

## Portable coverage

With `--coverage` (or `"coverage": true` in the profile) the CLI measures which statements, branches and paragraphs of the code under test the suites executed, **without depending on the compiler**: it uses neither gcov nor anything from the runtime. It is verified with GnuCOBOL 3.2.

How it works:

1. Each program of `sources` is compiled from an instrumented copy in `build/cov/` (same `PROGRAM-ID`, same `LINKAGE`): a table `CBLT-COV-HIT` in `WORKING-STORAGE` and an `ADD 1 TO CBLT-COV-HIT(n)` before each statement, including the ones nested in `IF`, `EVALUATE`, `AT END`, `INVALID KEY`, `ON EXCEPTION`, inline `PERFORM`, and so on. The in-program copies (`build/<suite>.cbl`) carry the same counters, with the same numbering, so both modes add up on the same program.
2. At each `EXIT PROGRAM` / `GOBACK` (and, if the flow can fall off the end, in an added paragraph `CBLT-COV-END`) the copy calls `CBLTCOV`, a program of the library that accumulates the counters by program name and sets them to zero in the copy.
3. When all the suites have ended, the driver asks `CBLTCOV` for the counters that are not zero and writes a record `C|program|index|count` for each one in the results file, before the `S|`. The COBOL never knows paragraph names or lines: the CLI keeps the map index -> paragraph and line in `build/cov/map.json`.
4. The CLI reads the `C` records and reports.

Branches: besides the statements, the CLI measures the branches of each `IF` (`THEN` and `ELSE`), of each `EVALUATE` and `SEARCH` (each `WHEN` group, the `WHEN OTHER`, the `AT END`) and of each conditional phrase (`AT END` / `NOT AT END`, `INVALID KEY`, `ON SIZE ERROR`, `ON EXCEPTION`, `ON OVERFLOW`, `AT EOP`). An `EVALUATE` with four `WHEN`s and a `WHEN OTHER` is five branches, and each one counts separately even if they are all on one line. No more code is needed in the copy: the entries to a branch are those of the first statement of its body, which is already instrumented (only a `NEXT SENTENCE` body gets a counter of its own), and the branch that the program does not write (`IF` without `ELSE`, `EVALUATE` without `WHEN OTHER`, `SEARCH` without `AT END`, `READ` without `NOT AT END`, `ADD` without `NOT ON SIZE ERROR`) is derived at report time as entries to the statement minus entries to its explicit branches. That is why the metric holds just the same inside a statement that in-program mode rewrites with a `MOCK` (the mocked `READ` that reaches end of file counts its `AT END`, and the one that does not, its implicit `NOT AT END`). The missing branches are listed by line and name: `140 WHEN "10"`, `55 ELSE implicit`, `42 NOT INVALID KEY implicit`.

Compound conditions: an `IF` with `AND` / `OR` (and each `WHEN` of an `EVALUATE TRUE`) is also measured by operand: each elementary condition counts the times it was true and the times it was false, **only when the program evaluated it**. In `IF WS-A > 0 AND WS-ITEM(WS-A) = 1`, the second operand is not counted when the first was false, just as the compiler does not evaluate it. To do that the CLI does not touch the statement: before it, it inserts a tree of nested `IF`s that evaluates the condition again in the same order and with the same short circuit, adds to one counter per outcome of each operand and discards the result (COBOL conditions have no side effects; the exception is `FUNCTION RANDOM` inside a condition, which would give two different values). In an `EVALUATE TRUE` the `WHEN`s are chained: the next one is only evaluated if the previous one was false. It understands `AND`, `OR`, `NOT` on a group in parentheses, nested groups and the abbreviated combined conditions of the standard (`WS-X = 1 OR 2 OR > 8`, which are expanded with the subject and the operator of the previous relation; a level 88 condition name is told apart from an abbreviation by the `DATA DIVISION`). What it does not understand (an abbreviation with `NOT`, a condition that does not fit within column 72, more than eight operands) keeps the ordinary branch coverage. The outcomes by operand are added to the `THEN` / `ELSE` / `WHEN` branches of the statement and are listed with the text of the operand: `98 WS-REM-400 = ZERO true`. In `LOANCALC`, the suite of the walkthrough above executes every statement of `1300-LEAP-YEAR` and still leaves `98 WS-REM-100 NOT = ZERO false` and `98 WS-REM-400 = ZERO true` not executed: no test case goes through a year divisible by 100 or by 400. `tests/LOANCALC.cblt` has the cases for 1900 and 2000 that close them, and it reaches 42 of 42 branches.

`GO TO a b c DEPENDING ON x` is measured the same way: an `EVALUATE x` inserted before the jump counts the target chosen (`11 GO TO 1200-TWO`), and the implicit fall-through, when `x` is 0 or greater than the number of targets and the program goes on with the next statement, is derived as entries minus jumps (`11 no jump implicit`). A plain `GO TO` is not a branch.

What it produces:

- Console: by program and paragraph, entries to the paragraph (count of its first statement), statements executed over the total, percentage, branches executed over the total (outcomes by operand included), `NOT EXECUTED` for the paragraphs that did not run and, in the partial ones, the lines with statements not executed and the branches not executed. A paragraph that only has `EXIT` is not executable and does not count. A mocked paragraph counts only when the original runs (the branch of the mock is not code under test).
- `build/lcov.info` (LCOV format, `DA:line,count` per statement, `FN`/`FNDA` per paragraph and `BRDA`/`BRF`/`BRH` per branch, on the line of the `IF`, `EVALUATE` or statement with a phrase): it is read by the Coverage Gutters extension of VS Code ("Watch" command) and by any CI tool that accepts LCOV. The Cobalto extension paints lines, not branches.
- `build/coverage.xml` (Cobertura XML, with `branch-rate`, `branches-covered`/`branches-valid` and `condition-coverage` per line): for GitLab, Jenkins, Azure DevOps and similar tools.
- `build/sonar-coverage.xml` (generic coverage format of SonarQube and SonarQube Cloud): see below.

Remote profiles: it works without changes, because the instrumented copies are uploaded like any other source and the `C` records come back in the same results file (verified with `remote-sim`). In `gnucobol-coverage` both reports live together; with `--coverage` the gcov lines are those of the instrumented copies.

### SonarQube

Sonar does not import LCOV or Cobertura XML for COBOL: the only route it documents is its generic format (`sonar.coverageReportPaths`). `cobalto test --coverage` writes it to `build/sonar-coverage.xml`, with paths relative to the folder of `cblt.json`, which must be the one the scanner analyzes:

```properties
sonar.projectKey=my-cobol-project
sonar.sources=src
sonar.tests=tests
sonar.coverageReportPaths=build/sonar-coverage.xml
sonar.testExecutionReportPaths=build/sonar-tests.xml
```

`build/sonar-tests.xml` is the generic test execution format, which Sonar imports with `sonar.testExecutionReportPaths` and shows as "Unit Tests", "Test Failures", "Skipped" and "Test Errors" (Sonar does not import JUnit for COBOL). Its paths are the suite files relative to the folder of `cblt.json`, which must be in `sonar.tests`; the `.cblt` files also need a language assigned in Sonar so that the report is not discarded (for example, `sonar.cobol.file.suffixes` with `.cblt`, with the COBOL analyzer). Cobalto does not measure times per test case: `duration` is 0.

With several Cobalto projects or several runs, each property accepts a comma-separated list. What you need to know:

- **Sonar's COBOL analyzer is required (Enterprise edition).** Verified with SonarQube Community 26.11 in Docker: without the analyzer, the `.cbl` files are indexed "with no language", do not appear in the project and the generic coverage sensor discards the report (`Coverage data ignored for 3 unknown files`). With the same files indexed under a language, the same report is imported whole (`Imported coverage data for 3 files`) and the measures match Cobalto's. The import with the real COBOL analyzer was not tried.
- **Statements and branches, not lines.** Sonar counts lines and conditions; Cobalto, statements and branches. The line of an `IF`, `EVALUATE`, `SEARCH` or of a statement with a conditional phrase is declared with `branchesToCover` = its branches, outcomes by operand included, and `coveredBranches` = the ones executed (with the example suites, the five-branch `EVALUATE` of `LOANBTCH` appears as `branchesToCover="5" coveredBranches="5"`, and the three-operand `IF` of `1300-LEAP-YEAR` in `LOANCALC` as `branchesToCover="8" coveredBranches="8"`). A line with no branches but with several statements (`WRITE ... INVALID KEY CONTINUE`) is declared with `branchesToCover` = statements on the line and `coveredBranches` = the ones executed, so Sonar marks it as partially covered. Even so, Sonar's "coverage" percentage (which combines lines and conditions) is not exactly the one on the console.
- **Copybooks.** The statements that come from a `PROCEDURE DIVISION` copybook are reported on the copybook (`cpy/X.cpy`, with its own lines), not on the program that copies it. For Sonar to show them, the copybook folder has to be in `sonar.sources`.
- **What Cobalto does not instrument** (`DECLARATIVES`, a bare `EXIT`, `NEXT SENTENCE`) does not go in the report; if the COBOL analyzer considers them executable, Sonar will count them as not covered.

Limitations: `DECLARATIVES` are not instrumented; a source with several programs, with a copybook that cannot be found, or with a character in column 7 that is not an indicator the parser knows (see [In-program suite with mocks](#in-program-suite-with-mocks)) is compiled without instrumentation (`CBLT-W305`), and GnuCOBOL 3.2 then rejects that line (`CBLT-E201`), as it does without `--coverage`; a program that exits with `STOP RUN` does not dump its counters (just as the driver would not get to write); `NEXT SENTENCE` counts as a branch but not as a statement; compound conditions are measured in `IF` and `EVALUATE TRUE`, not in `PERFORM UNTIL` or in `SEARCH WHEN` (they are evaluated again on each iteration and the tree cannot follow them without rewriting the loop), and the iterations of a `PERFORM UNTIL` are not measured. A program with more than 9999 counters (statements, `NEXT SENTENCE` bodies, outcomes by operand and targets of `GO TO DEPENDING ON`) cannot be instrumented whole (limit of `CBLTCOV`).

## Debugging in VS Code

The recommended way is Cobalto's VS Code extension (`vscode-cobalto/` in the repository; usage and installation in its [README](../vscode-cobalto/README.md)): Test Explorer, coverage in the gutter, debugging with COBOL names and stepping by COBOL statement, and syntax highlighting for the DSL. What follows describes what the CLI leaves ready, and it also works without the extension, with LLVM's LLDB DAP extension.

```bash
cobalto debug --suite TSTINV
```

That compiles only that suite with the `gnucobol-debug` profile (`cobc -g -fsource-location -save-temps` executed from `build/`, so that the debug map of the executable finds the `.o` files), writes or updates in `.vscode/launch.json` the configuration "Cobalto: debug TSTINV" (type `cobalto`, for the Cobalto extension) and two alternatives that do not need it: "(plain lldb-dap)" for LLVM's **LLDB DAP** extension, `llvm-vs-code-extensions.lldb-dap`, and "(CodeLLDB)" for **CodeLLDB**, `vadimcn.vscode-lldb`. It also leaves three maps in `build/`: `TSTINV.vars.txt` (each COBOL field and the C static that holds it), `TSTINV.lines.json` (each line of the generated source and its file and line of origin, `.cblt` or original program) and `TSTINV.layout.json` (all the data items of each program, with level, PIC, usage, OCCURS and offset inside its 01, taken from the symbol listing of `cobc -ftsymbols`; cobc only generates descriptors for the fields that the program references, and with this map the extension shows and modifies any field and any occurrence). The Cobalto extension runs this same command before launching the session and uses those maps.

With the Cobalto extension: a breakpoint in the `.cblt` or in the program under test, "Cobalto: Debug suite" (or F5), and at the stop you see `Globals` and `Locals` with COBOL names and formatted values, F10/F11 step by COBOL statement and the frames of the generated C are dimmed.

Without the Cobalto extension (LLDB DAP only, verified on macOS with GnuCOBOL 3.2 and the `lldb-dap` of Xcode):

1. Install the LLDB DAP extension. If it cannot find the adapter, in the VS Code settings: `"lldb-dap.executable-path": "/Applications/Xcode.app/Contents/Developer/usr/bin/lldb-dap"` (the CLI prints the path it found with `xcrun`).
2. Open the project folder (the one that has `cblt.json`) in VS Code and set a breakpoint on a COBOL statement: in an in-program suite, in `build/TSTINV.cbl` (the copy that is actually compiled); in a program called with `CALL`, in its source, for example `src/DISCOUNT.cbl`.
3. Run and Debug > "Cobalto: debug TSTINV (plain lldb-dap)".

What you see and what you do not (verified against `lldb-dap` over the DAP protocol and against `lldb`):

- The breakpoint on a COBOL line is verified and stops with the COBOL source in the editor and the stack `TSTINV_` > `TSTINV` > `CBLTDRV_`.
- COBOL variables have no name of their own: GnuCOBOL keeps each field as a static `b_NNN` (the bytes as they are: `b_32 = "000200000"`) and, if it uses it as a field, a descriptor `f_NNN`. In the variables panel, `Locals` shows the `LINKAGE` parameters of the stopped program and `Globals` its `WORKING-STORAGE`. **Each program numbers on its own**: in `TSTINV`, `WS-AMOUNT` is `b_32`; in `DISCOUNT`, `LN-AMOUNT` is `b_18` and `WS-RATE` is `b_17`. The file `build/TSTINV.vars.txt` lists, by program, which field each `b_NNN` is, in which panel it appears and which expression to type in the console.
- In the debug console, with the stack stopped in `DISCOUNT`, `(char*)cob_get_field_str_buffered(&f_17)` returns `WS-RATE` formatted by libcob (`"0.20"`) and `*(char(*)[9])b_18` the bytes of `LN-AMOUNT`. An `f_NNN` of another program gives `use of undeclared identifier`: use the numbering of the program it stopped in.
- Step over advances through the lines of the generated C (`build/TSTINV.c`) between one COBOL statement and the next; to go from statement to statement it is better to use breakpoints.
- These three things (COBOL names in the panel, a formatted value without typing expressions, stepping by COBOL statement) are exactly what the Cobalto extension in `vscode-cobalto/` solves; the above is what you see with plain LLDB DAP.

## AI-assisted test generation

`cobalto suggest --program PROGRAM` asks a language model for a `.cblt` suite for a program and validates it by running it. The result is a **draft for human review**: it documents what the program does today (characterization tests with synthetic data), not what it should do.

How each round works:

1. The CLI builds the prompt with the source of the program (copybooks expanded), the summary of Cobalto's own parser (`cobalto parse`), the suggested mode (external if it is a subprogram with `USING` and no paragraphs to isolate; in-program otherwise), the hand-written suite on that program if there is one (so that it covers what is missing and does not repeat cases), and in the following rounds the previous suite with the output of its run.
2. The model returns the complete suite; the CLI sets the id (`<PROGRAM>AI`), saves it in `build/ai/<PROGRAM>.round<n>.cblt` and runs it on its own with `test --coverage` and the profile of the project.
3. Score of the round: it compiles, no failures or errors, no internal cases when only interface cases were requested, covered statements of the program, cases. It stops when everything passes with the program 100% covered, when a round does not improve on the best one, or when `--rounds` run out (2 by default). The best round is left in `tests/<PROGRAM>.ai.cblt` (or `--out`); if none compiled, `CBLT-W601` and the drafts stay in `build/ai/`; if the best one has failures, `CBLT-W602`.

What is sent to the AI provider (or to the gateway of `ANTHROPIC_BASE_URL`), and nothing else: the source of the program, the summary of the parser, the existing suite and the console output of each round. Each request is left in `build/ai/<PROGRAM>.round<n>.prompt.txt` and the raw answer in `.response.txt`, so they can be audited. **Use it only with your own sources or with the authorization of the owner of the code**; `--dry-run` shows exactly what would be sent without sending it.

Backends (`ai` field of `cblt.json`, or `--backend`, `--command`, `--model`):

| `backend` | What it does | Credentials |
|---|---|---|
| `api` | Anthropic's Messages API over HTTP, with no dependencies (`urllib`), or a gateway that serves the same API (`ANTHROPIC_BASE_URL`, below); default model `claude-opus-5-5`, with server-side `fallbacks` in case of a refusal | environment variable `ANTHROPIC_API_KEY`; it is never printed or stored |
| `command` | A command that receives the prompt on stdin and returns text on stdout. By default `claude -p --permission-mode dontAsk --output-format text` (the Claude Code CLI, with the user's session); it works for any other AI CLI | those of the command |
| `auto` (default) | `api` if there is an `ANTHROPIC_API_KEY`, otherwise `command` if the command is on the PATH | |

**A gateway instead of Anthropic's API.** With `ANTHROPIC_BASE_URL` in the environment, the `api` backend sends its requests to that URL followed by `/v1/messages`, as Anthropic's SDKs and Claude Code do: `https://gateway.example/llm` sends them to `https://gateway.example/llm/v1/messages`. Unset or empty, they go to `https://api.anthropic.com/v1/messages`. The variable is read from the environment only, never from `cblt.json`: the request carries `ANTHROPIC_API_KEY`, and a `cblt.json` comes with the repository, so a project file that named another host could send the key there.

- The console shows the endpoint before the first request: `api endpoint: https://gateway.example/llm/v1/messages (ANTHROPIC_BASE_URL)`, or `(default)`. `--dry-run` shows it too when the run would use the `api` backend (`--backend api`, or `auto` with a key), with no key needed.
- A value that is not an `http://` or `https://` URL with a host, or that has a user, a password, a query or a fragment, stops `suggest` with `CBLT-E601` before anything is sent, and the message does not show the value. `http://` is accepted, as the SDKs accept it; the key then travels unencrypted.
- The request is the same as to Anthropic's API, with `fallbacks`, `output_config` and the `anthropic-beta` header. A gateway that rejects one of them gives `CBLT-E601` with its HTTP status and its message, such as `HTTP 400 invalid_request_error: ...`. An answer that is not a response of the Messages API, such as a sign-in page of a proxy, gives `CBLT-E601` too. Whether a given gateway accepts these fields is not known.
- A Claude Code session can have `ANTHROPIC_BASE_URL` in its environment. Run from inside one, `suggest` with the `api` backend sends its requests, and the key, to that endpoint, which the console line shows.
- Verified with Python 3.12 against a server on the same machine that imitates the Messages API: the path, the headers and the body of the request, an error of the gateway, and an answer that is not JSON. Not verified against a real gateway.

Fields of `ai`: `backend`, `command` (accepts `{model}`), `model` (empty = the default of each backend), `rounds`, `max_cases` (test cases per round, 12), `max_tokens`, `effort`, `timeout`, `mode` and `fill_expected`.

Kind of test case requested (`--mode` or `ai.mode`: `auto`, `interface`, `in-program`): with `interface` the prompt asks only for interface cases, and the classification of each round (the same one `cobalto test` shows) gives the model back the cases that touched the internals, with the reason, as an error of the round; the score penalizes them and a round is not perfect while one is left. With `in-program` it asks for single paragraphs; `auto` lets the model choose. Deterministic characterization (`--fill-expected` or `ai.fill_expected`): each equality `EXPECT` that fails (numeric, alphanumeric, `SPACES`/`ZEROS`, `TRUE`/`FALSE`) is changed to expect the value the program produced, with a `REVIEW` comment that keeps the original, and the round is run again without asking the model. It is "the AI proposes inputs, the program decides the expected values": an interface suite that records what the program does today is done in a single round. Recorded result with Claude (`claude -p`) on `INVOICE` and `LOANBTCH` with the hand-written suites present: 10 and 12 test cases, all with `RUN`, none internal, 32/32 and 55/55 statements in the first round; the seeded defect of `LOANBTCH` is flagged by the review comments of the draft.

What the prompt requires from the model: fixed-format COBOL 85 (a line longer than 72 columns is reported and counts as a round that did not compile), one test case per behavior (branches, `AT END`, limits), mocking files, `CALL`, SQL, DL/I and clock in each case that goes through them, executing the main flow with `RUN` or `RUN USING` (the `STOP RUN`s of the program end the case, not the suite), expected values read from the code (with a `REVIEW` comment when it is not clear), and the suite's own fields with the `T-` prefix.

Recorded result with a real model (Claude through `claude -p`) on the first three example programs, with the hand-written suites already present: `DISCOUNT` 12 test cases and 9/9 statements in two rounds (the first used `NOT TO BE 'text'` on a numeric field, which the DSL does not accept: E201 fixed in round 2); `INVOICE` 12 test cases and 28/32 in the first round (what is missing is `0000-MAIN`, which has `STOP RUN`); `LEGACY` 10 test cases with 5 failures in the first round and 12 test cases with no failures and 21/25 in the second. The suites are in `tests/*.ai.cblt` as reviewed drafts; with them those three programs went from 17 to 53 test cases and their portable coverage from 55/66 to 58/66 statements. Each run took between one and three minutes.

Limitations: the quality of the suites depends on the model and they have to be read; the explanations in the `REVIEW` comments can be wrong even when the expected value is the real one (in `LEGACY` the model attributed to Cobalto a `NOT ON EXCEPTION` that GnuCOBOL binds to the preceding `DISPLAY`). A test case that fails can be a wrongly deduced expected value or a real defect: the loop asks the model to correct the expected value (characterization), so a defect of the program ends up documented as current behavior, not flagged. The score of a round counts covered statements, not branches (the branches not executed do go back to the model with the console output), and there is no guarantee that `max_cases` is respected. If `suggest` is run from inside a Claude Code session, the `command` backend clears the `CLAUDE*` variables and `ANTHROPIC_BASE_URL` from the environment so that the nested `claude -p` finds its session; the `api` backend, on the other hand, sends to the `ANTHROPIC_BASE_URL` of the session (see above).

## Output

- Console with PASS / FAIL / SKIP / ERROR per test case, the `EXPECT` that failed with expected and actual, the `DISPLAY` output of each case with `-v`, and in in-program suites the mark `· interface` or `· internal` per case (with `-v`, the reason) plus the line `Interface cases: X  internal: Y`.
- `build/junit.xml` with one testcase per `TESTCASE`, `<skipped/>`, `<failure>`, `<error>` if the suite aborted or was left out of the run, `<system-out>` and, as properties of the case, `cobalto.kind` (`interface` or `internal`) and, if it failed, `cobalto.expected` and `cobalto.actual` of the first assert that failed. The text of the `<failure>` is for people; whoever needs the values takes them from the properties or from `results.json`.
- `build/results.json`: the complete model of the run, from which the console, the JUnit and the Sonar report are rendered. It carries `schema` (version of the format, 1 today), `cobalto` (version of the CLI), `profile`, `ok`, `totals` (`cases`, `asserts`, `failed_asserts`, `failed_cases`, `skipped`, `errors`, `interface`, `internal`), each suite with its test cases (`status`, `kind`, `reasons`, `asserts` with `expected` and `actual`, `output`), the asserts that ran with no detail (`unlogged_asserts`, `unlogged_failures`) and `left_out`, `null` unless the suite was left out of the run (`CBLT-W311`, see [Embedded SQL without a precompiler](#embedded-sql-without-a-precompiler)), the warnings (`warnings`) and, with `--coverage`, the coverage by program and paragraph (`coverage`). A run that stopped with an error also carries `error`, with `code` and `message`. After a build failure (`CBLT-E202`), `error` also has `details`, one entry per compile error the profile's `error_regex` matched (`code`, `file` and `line` of the `.cblt` or program that caused it, `generated` with the line of the generated COBOL when the error was mapped back from it, or `null`, and `message`), or, when it matched none, `output`, the compiler's output. The compile step takes standard output and standard error as one stream, in the order the compiler wrote them, so `output`, the console and `-v` show a compiler's messages whichever stream it reports on. The run's `binary_exit` is `null`, since nothing ran, and so is the `profile` of a `report` that stopped before reading the manifest.
- `cobalto test --json` and `cobalto report --json` write that same model to standard output and send the console to stderr, also when they stop with an error, with exit code 2. When `cblt.json` cannot be read, and in the other commands, a fatal error is `{"error": {"code", "message"}}` next to `schema` and `cobalto`. `cobalto parse FILE --json` returns what the parser understands of the program. `cblt --version` shows the version.
- A run of `test` or `report` that stops with exit code 2 once `cblt.json` is read (a configuration, DSL, build or fetch error) writes that error to `junit.xml`, `sonar-tests.xml` and `results.json` instead of leaving those of an earlier run. `results.json` has `ok` false, no suites, `totals.errors` 1 and `error`. `junit.xml` has a single testsuite, `cobalto`, with one testcase named after the code and an `<error>` with the message; after a build failure, the text of the `<error>` lists the `CBLT-E201` lines, or holds the compiler's output. `sonar-tests.xml` has no files, since there is no suite file to put the error in. The coverage reports keep the last run with `--coverage`, and a run with `--no-run` or `--generate-only` that ends without an error leaves every report as it was. When `cblt.json` cannot be read, the CLI cannot tell which folder is the build folder and writes nothing there.
- The JSON files that `cobalto debug` writes (`build/<SUITE>.lines.json`, `build/<SUITE>.layout.json`), the manifest of `--generate-only` and the coverage map (`build/cov/map.json`, with the programs under `programs`) carry the same `schema` field. `report` still reads earlier manifests.
- `build/sonar-tests.xml`, SonarQube's generic test execution format (`sonar.testExecutionReportPaths`): one `<file>` per suite file and one `<testCase>` per test case, with `<failure>`, `<skipped>` or `<error>`; `duration` is 0 because Cobalto does not measure times per test case.
- Values outside ASCII: the reports show each field of the results file (an expected or actual value, a test case name, a message) as UTF-8 when its bytes are valid UTF-8, and as Latin-1 otherwise, since a profile does not say which code page the data is in. That choice is for the reports only: the verdict comes from the COBOL code, which compares the bytes. A value keeps its first 60 bytes, and a character that this cut splits is dropped. `report --output` reads each line of the screen in the same way, and so does `test` with what the program writes when it runs: the `DISPLAY` output of each test case (on the console with `-v`, `output` in `results.json` and `<system-out>` in `junit.xml`) and the executable's standard error (`stderr` in `results.json`), on this machine or on a remote host. The compiler's output is read in the same way, and so are the `CBLT-E201` messages taken from it. A program saved in Latin-1 shows what it displays as written; a line that mixes UTF-8 and Latin-1 bytes shows as Latin-1. A line ends at a line feed, at a carriage return and line feed, or at a lone carriage return, and nowhere else: the byte 85 of a Latin-1 line (`…` in Windows-1252) stays in its line. Verified with GnuCOBOL 3.2.0 on macOS, with a program and a suite saved as UTF-8, and with a program saved in Latin-1 called from an external suite with the `gnucobol` profile. A remote host that sends Latin-1 with CRLF line ends, and a compiler message that quotes a Latin-1 byte, are covered by unit tests only: not verified on a real host or with a real compiler.
- Exit code 1 on any failure or error; 2 on a configuration, DSL or compile error.
- Compile errors are reported on the line of the `.cblt` that caused them (or of the original program, in in-program mode).
- With `--profile gnucobol-coverage`, the in-program copy appears as `TSTINV.cbl (in-program copy of INVOICE.cbl)` and counts as code under test.
- With `--coverage`, the table of portable coverage by program and paragraph (statements and branches), `build/lcov.info`, `build/coverage.xml`, `build/sonar-coverage.xml` and `build/cov/map.json`.
- With `debug`, `.vscode/launch.json` and, in `build/`, `<suite>.vars.txt`, `<suite>.lines.json` and `<suite>.layout.json`.
- With `suggest`, the draft `tests/<PROGRAM>.ai.cblt` and in `build/ai/` the prompts, answers and suites of each round.

Messages of the CLI (prefix `CBLT-`): `E100` no suites, `E101` profile does not exist, `E102` host missing, `E103` `cblt.json` missing, `E104`/`E105` remote upload or build, `E106` manifest of `--generate-only` not found (`report`), `E107` invalid value of `exec_sql` or `exec_dli` in the profile, `E200` DSL syntax, `E201` compile error mapped to its source line, `E202` build failed, `E203` source cannot be converted to 80 columns, `E300` no results file, `E400` program of `PROGRAM` not found, `E401` paragraph does not exist, `E402` `CALL` not found, `E403` file not declared or without that operation, `E404` the program could not be parsed (for example, copybook not found), `E405` paragraph with `NEXT SENTENCE`, `E406` program not fit for in-program mode (for example, a character in column 7 that is not an indicator, in a program the build does not compile), `E407` `MOCK`/`VERIFY` without `PROGRAM`; `E500` suite does not exist in `debug`, `E501` `debug` with a remote profile, `E502` `debug` of a suite left out of the run (`W311`), `E600` `suggest` without an AI backend, `E601` the backend failed, `E602` the answer contains no suite; warnings `W301` suites that never started, `W302` `PROGRAM-ID` of a legacy test repeated in a DSL suite (that file is not compiled), `W303` text in columns 73-80, `W304` `MOCK SQL`/`MOCK DLI`/`MOCK CLOCK`/`MOCK FILE` with no statements to mock, `W305` program that could not be instrumented for coverage (the original is compiled), for example because it has a character in column 7 that is not an indicator, `W306` it ran with coverage but no `C` record arrived, `W307` assert records cut when the results file was copied (the description is missing and the values may be incomplete), `W308` a suite ran more asserts than its log keeps (500 entries, asserts plus test cases): the rest are counted with no detail, and if one of them failed the suite is reported as `ERROR` and the run fails, `W309` program with `EXEC SQL` or `EXEC DLI` left out of the build because the profile has no precompiler or translator, `W310` SQL statement reached with no `MOCK SQL` (the case failed and ended there), `W311` external suite left out of the run because it calls by a literal name a program left out of the build (`W309`): it counts as an error and the other suites still run, `W312` file of a `MOCK FILE` or a `VERIFY` named in the `USING` or `GIVING` of a `SORT` or `MERGE`, which opens the real file itself, `W313` suite that stopped before its last test case: it counts as an error, `W314` `CALL` that matched none of the `MOCK CALL ... WHEN` of its test case, with no `MOCK CALL` of that program without `WHEN` (the case failed and ended there), `W315` `CALL STATIC` to a routine that no source in the build defines: the link will fail unless the compile command of the profile adds the routine, `W316` DL/I command reached with no `MOCK DLI` (the case failed and ended there), `W317` `MOCK DLI` that left a `DIBSTAT` which ends a program instead of returning to it (the case failed and ended there), `W601` no round of `suggest` compiled, `W602` the best round has failures.

## Source layout

The CLI is the Python package [`src/cobalto/`](../src/cobalto/), standard library only. It also holds the COBOL core (`lib/`: `CBLTLIB.cbl` and the copybook `CBLTCTX.cpy`) and the built-in profiles (`profiles/`). Dependencies go one way: the entry point imports the commands, the commands import the modules below them, and the parser and the 80-column padder import nothing.

| Module | What it holds |
|---|---|
| `cli.py` | Entry point of `cobalto` and `cblt`: arguments, dispatch and the single place where the process exits |
| `commands.py` | The subcommands: `test`, `report`, `debug`, `suggest`, `init`, `list`, `profiles`, `parse` |
| `config.py` | Loading `cblt.json` over the defaults and the built-in profiles, picking a profile, the fields of the command templates |
| `messages.py` | The catalog of `CBLT-Exxx` / `CBLT-Wxxx` messages, `CobaltoError`, versions and the JSON output |
| `model.py` | Records shared across modules: a suite in a run, and what generating the suites produced |
| `dsl.py` | The `.cblt` parser, its records (suite, test case, mock, verify) and the expansion of an external suite |
| `cobolgen.py` | Writer for generated fixed-format COBOL, with the map from each generated line to its source, and how a source is read and a generated one written so that every byte of the program reaches the copy |
| `build.py` | Discovery of the suites and generation of the test programs and the driver |
| `driver.py` | The generated driver program |
| `inprog.py` | The in-program rewriter: test cases, mocks and coverage counters injected into a copy of the program |
| `cobparse.py` | The COBOL parser |
| `coverage.py`, `condcov.py` | Portable coverage: instrumentation plan, compound conditions, summary and report files |
| `runner.py`, `remote.py` | Running a profile locally, and on another host with staged sources, generated scripts and the manifest |
| `results.py`, `reports.py` | Reading the results file into the run model, and rendering it: console, JUnit, Sonar, JSON |
| `debuginfo.py` | Variable map, data layout and `launch.json` for debugging with GnuCOBOL |
| `suggest.py` | The AI backends, the prompts and the scoring of each round |
| `pad80.py` | Standalone converter to 80-column records |

Cobalto's own tests are in [`tests/`](../tests/), with a README that describes each layer. The reasons behind this structure, and behind the COBOL the CLI generates, are in the [design document](design.md).
