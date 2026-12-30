# Cobalto DSL reference

Everything that is not a DSL keyword is plain COBOL and is copied as is to the generated program.

Contents: [Structure](#structure) · [Assertions](#assertions) · [Two suite modes](#two-suite-modes) · [Mocks](#mocks-only-with-program) · [Count verifications](#count-verifications-only-with-program) · [RUN](#run-executing-the-original-flow) · [Examples](#examples) · [Known limits](#known-limits)

## Structure

| Keyword | What it does |
|---|---|
| `TESTSUITE id 'desc'` | First line. `id` is the name of the generated program: up to 30 characters (letters, digits and hyphens, starting with a letter), no spaces, by convention with the project's test prefix (`TST` by default) |
| `PROGRAM name` / `PROGRAM "path.cbl"` | Turns on in-program mode; the name is searched by `PROGRAM-ID` or file name in `sources` |
| `WORKING-STORAGE SECTION.` | The suite's own fields; `COPY` is allowed |
| `BEFORE-EACH` … `END-BEFORE` | COBOL that runs before each case |
| `AFTER-EACH` … `END-AFTER` | COBOL that runs after each case |
| `TESTCASE 'desc'` | One test case; it is a testcase in the JUnit report |
| `IGNORE` | Marks the next `TESTCASE` as skipped |

Columns: keywords in column 8, the COBOL of the cases from column 12, nothing after column 72, an asterisk in column 7 for comments. The statements inside `TESTCASE`, `BEFORE-EACH`, `AFTER-EACH` and `MOCK` take no final period. The `WORKING-STORAGE` declarations do take a period, as in any program.

The COBOL of a suite cannot contain `GOBACK`, `EXIT PROGRAM` or `STOP RUN`, in any block: the suite is a program that Cobalto's driver calls, and the statement would return from it before the test cases after it ran (`CBLT-E200`). The one exception is a `STOP RUN` on a line of its own in a `MOCK CALL` or `MOCK PARAGRAPH` block, which ends the program (see the `MOCK` rules below). A `COPY` in a suite is not read, so a stop inside a copybook gets through the check; the run then ends the suite early, as an error with `CBLT-W313`.

## Assertions

| Form | Purpose |
|---|---|
| `EXPECT field TO BE 'x'` / `TO BE identifier` | Alphanumeric equality (ignores trailing spaces) |
| `EXPECT field NOT TO BE 'x'` | Alphanumeric inequality. `NOT` is not accepted with the numeric forms or with `CONTAIN`: write the opposite check |
| `EXPECT field TO BE NUMERIC n` | Numeric equality by value (works for `COMP-3`, binary and display) |
| `EXPECT field TO BE GREATER THAN expr` / `LESS THAN expr` | Numeric comparison; `expr` may be arithmetic |
| `EXPECT field TO BE BETWEEN a AND b` | Inclusive range |
| `EXPECT condition-88 TO BE TRUE` / `FALSE` | Level 88 condition |
| `EXPECT field TO BE SPACES` / `ZEROS` | Figurative constants |
| `EXPECT field TO CONTAIN 'x'` | Substring |

A subscripted field is written without a space before the parenthesis: `EXPECT T-ID(1) TO BE 'x'`. On a numeric field use only `NUMERIC`, `GREATER THAN`, `LESS THAN`, `BETWEEN` and `ZEROS`. Numeric comparison works with a fixed scale of 3 decimals. Each `EXPECT` records its own line as the message of the failure.

## Two suite modes

| Mode | How it is declared | What it tests |
|---|---|---|
| External | suite without `PROGRAM` | a whole program through its `LINKAGE`, with `CALL "PROG" USING ...` |
| In-program | suite with `PROGRAM` | a copy of the program with the cases injected: `PERFORM` of any paragraph, access to its `WORKING-STORAGE`, `MOCK`, `VERIFY` and `RUN` |

In in-program mode the program's `LINKAGE` items move to `WORKING-STORAGE` in the copy, so they are set with `MOVE`. The original program is still compiled separately, so suites of both modes can coexist on the same program.

External mode suits a subprogram whose whole logic runs in one `CALL` and that touches no files, SQL, DL/I or other programs. A batch program without parameters, or one with files, needs in-program mode to be able to mock what is external.

## Mocks (only with `PROGRAM`)

| Form | What it replaces |
|---|---|
| `MOCK PARAGRAPH name` … `END-MOCK` | The body of the paragraph (empty is the same as `CONTINUE`) |
| `MOCK CALL 'PROG'` / `MOCK CALL identifier` … `END-MOCK` | The `CALL`s to that program; the block can set the parameters, which are fields of the program |
| `MOCK CALL 'PROG' WHEN condition` … `END-MOCK` | Only the `CALL`s to that program in which the condition holds, such as one activity of a dispatcher |
| `MOCK FILE file` … `END-MOCK` | `OPEN`, `CLOSE`, `READ`, `WRITE`, `REWRITE`, `DELETE` and `START` on that file |
| `MOCK SQL ['text']` … `END-MOCK` | The `EXEC SQL` statements (all of them, or those that contain the text); the block sets the host variables and `SQLCODE`. When several cover a statement, the one with the longest text applies. Declarations (`INCLUDE`, `DECLARE`, `WHENEVER`) are neither mocked nor counted |
| `MOCK DLI ['function [segment] [options]']` … `END-MOCK` | The `EXEC DLI` commands (all of them, those of a function, `'GNP'`, those of a function on a segment, `'GNP ORDITEM'`, or only the ones that have some options as the program writes them, `'GU ORDROOT WHERE(ORDKEY = WS-KEY)'`, `'GN ORDROOT PCB(2)'`); the block sets the `INTO` areas and `DIBSTAT`. One that names the segment applies before one that does not, and then the longest text, also between a test case and `BEFORE-EACH`: to replace a mock of `BEFORE-EACH`, repeat its text. `'GN'` does not cover `GNP`. The segment is that of the last `SEGMENT` option |
| `MOCK CLOCK` … `END-MOCK` | The `ACCEPT ... FROM DATE/DAY/TIME` statements, with lines `DATE 'yymmdd'`, `DATE YYYYMMDD '...'`, `DAY 'yyddd'`, `DAY YYYYDDD '...'`, `DAY-OF-WEEK 'd'`, `TIME 'hhmmsscc'` |

Inside `MOCK FILE` go the blocks `ON READ`, `ON READ AT END`, `ON WRITE`, `ON REWRITE`, `ON DELETE`, `ON START`, `ON OPEN` and `ON CLOSE`. Without blocks, every operation is a no-op with `FILE STATUS` "00" and `READ` returns end of file.

- In `ON READ` the block sets the record of the `FD` (for example `MOVE ... TO CUST-REC`). Cobalto takes care of the `INTO`, of the `FILE STATUS` and of executing the original `AT END` or `NOT AT END`.
- `CBLT-READ-COUNT` is 1 on the first read of the case, 2 on the second, and so on. `SET CBLT-AT-END TO TRUE` returns end of file.
- In `ON WRITE` the record already has the `FROM` applied; copy it to a `T-*` field to check it afterwards. `CBLT-WRITE-COUNT` counts the writes.
- Inside a `MOCK CALL`, `CBLT-CALL-COUNT` is 1 on the first call of the case to that program, 2 on the second, and so on. Inside a `MOCK CALL ... WHEN` it counts only the calls that variant answered.
- `EXPECT` is allowed inside a `MOCK`, for example to check the parameters a `CALL` receives.
- A routine that does not return (an abend routine, the abend or end activity of a dispatcher) gets a `STOP RUN` on a line of its own in its `MOCK CALL` block, usually inside an `IF` on the activity; an abend paragraph can get one in its `MOCK PARAGRAPH`. It is a stop of the program: `VERIFY STOP` counts it, `CBLT-STOPPED` is true, and a `MOVE 16 TO RETURN-CODE` before it is what `EXPECT RETURN-CODE` reads after `RUN`. After it, nothing else of the program runs when the case entered with `RUN`. No `RETURNING` or `STATUS` phrase on that line, and no `GOBACK` or `EXIT PROGRAM` in a mock (`CBLT-E200`).
- A dispatcher, one program called for every activity with a control block, gets one `MOCK CALL 'PROG' WHEN condition` per activity the case goes through, such as `MOCK CALL 'DSPTCH' WHEN CTL-ACTIVITY = 0101`. The condition is COBOL, as in an `IF`, on the fields of the program, and goes on the line of the `MOCK`, up to column 72. At each `CALL`, the first `WHEN` that is on, those of `BEFORE-EACH` included, in the order of the suite file, whose condition holds answers: a `WHEN` of `BEFORE-EACH`, such as the end activity, comes before those of the case. A `MOCK CALL` of the same program without `WHEN` answers the calls no `WHEN` matches; without one, such a call fails the case and ends it (`CBLT-W314`, with the start of the first argument of the `CALL`), so a case that mocks by activity mocks every activity it reaches, the end activity included. Only `MOCK CALL` and `VERIFY CALL` take `WHEN` (`CBLT-E200`).

A `MOCK` applies only to the `TESTCASE` that declares it, or to all of them if it is in `BEFORE-EACH`. A `MOCK` in `BEFORE-EACH` that takes its data from a `T-*` table (with `OCCURS`) that each case fills avoids repeating the block in every case. When each case starts, every mock is turned off and the counters go back to zero.

## Count verifications (only with `PROGRAM`)

`VERIFY PARAGRAPH name`, `VERIFY CALL 'PROG'`, `VERIFY READ|WRITE|REWRITE|DELETE|START|OPEN|CLOSE file`, `VERIFY SQL`, `VERIFY DLI`, `VERIFY CLOCK` and `VERIFY STOP`, followed by a count form:

`HAPPENED ONCE` · `HAPPENED n TIMES` · `NEVER HAPPENED` · `HAPPENED AT LEAST n TIMES` · `HAPPENED NO MORE THAN n TIMES`

`VERIFY CALL 'PROG' WHEN condition` followed by a count form counts the calls in which the condition holds when the `CALL` is reached, whether a mock answers them or not: `VERIFY CALL 'DSPTCH' WHEN CTL-ACTIVITY = 9998 NEVER HAPPENED` checks that the case did not reach the abend activity.

`VERIFY STOP` counts the `STOP RUN`, `GOBACK` and `EXIT PROGRAM` statements reached in the case, those of the program and the `STOP RUN` of a `MOCK CALL` or `MOCK PARAGRAPH` block. `EXPECT CBLT-STOPPED TO BE TRUE` checks the same thing.

## RUN: executing the original flow

- `RUN` executes the original flow as a `CALL` of the program does: from the first statement of the `PROCEDURE DIVISION` until the program stops or reaches its last statement.
- `RUN USING a b c` sets by position the items of `PROCEDURE DIVISION USING` and on return copies back those that are fields, like a `CALL ... BY REFERENCE`. A literal or a figurative constant only goes in.
- A flow that falls from one paragraph or section into the next without a `PERFORM` goes on inside `RUN`. To execute one paragraph only, `PERFORM` it (an internal case).
- Write `RUN` as a statement of its own at the top level of the case, never inside an `IF` or an inline `PERFORM`.

## Examples

External suite on a pure-logic subprogram:

```cobol
       TESTSUITE TSTDISC 'Discounts by amount'

       WORKING-STORAGE SECTION.
       01  T-AMOUNT                  PIC 9(7)V99.
       01  T-RESULT                  PIC 9(7)V99.
       01  T-CATEGORY                PIC X(10).

       BEFORE-EACH
           MOVE ZERO TO T-RESULT
       END-BEFORE

       TESTCASE 'premium amount gets 20%'
           MOVE 2000 TO T-AMOUNT
           CALL "DISCOUNT" USING T-AMOUNT T-RESULT T-CATEGORY
           EXPECT T-RESULT TO BE NUMERIC 1600
           EXPECT T-CATEGORY TO BE 'PREMIUM'
```

Interface case on a batch program with files and a `CALL`:

```cobol
       TESTSUITE TSTIFACE 'INVOICE through its interface'
       PROGRAM INVOICE

       WORKING-STORAGE SECTION.
       01  T-LINE                    PIC X(80).

       TESTCASE 'one customer: writes its line and ends'
           MOCK FILE CUST-FILE
               ON READ
                   EVALUATE CBLT-READ-COUNT
                       WHEN 1
                           MOVE "C001ACME      000200000" TO CUST-REC
                       WHEN OTHER
                           SET CBLT-AT-END TO TRUE
                   END-EVALUATE
           END-MOCK
           MOCK FILE REPORT-FILE
               ON WRITE
                   IF CBLT-WRITE-COUNT = 2
                       MOVE REPORT-REC TO T-LINE
                   END-IF
           END-MOCK
           RUN
           EXPECT T-LINE TO CONTAIN 'ACME'
           VERIFY READ CUST-FILE HAPPENED 2 TIMES
           VERIFY STOP HAPPENED ONCE
```

Internal case on a paragraph, with the `CALL` mocked:

```cobol
       TESTCASE 'the net amount is what DISCOUNT returns'
           MOCK CALL 'DISCOUNT'
               MOVE 999 TO WS-NET
           END-MOCK
           PERFORM 2100-CALC
           EXPECT WS-NET TO BE NUMERIC 999
           VERIFY CALL 'DISCOUNT' HAPPENED ONCE
```

## Known limits

- A paragraph that uses `NEXT SENTENCE` cannot be mocked (`CBLT-E405`). Only paragraphs are mocked, not sections.
- Nested programs or several programs per file do not support in-program mode (`CBLT-E406`).
- A program with a `LINKAGE` item of `ANY LENGTH` or `ANY NUMERIC` does not support in-program mode either (`CBLT-E406`): the item takes its size from the argument of a real `CALL`. Test it with an external suite (no `PROGRAM`).
- A character in column 7 that is not an indicator (anything but a space, `*`, `/`, `-`, `D`, `d`, `$` or `>>`) is lost in the in-program copy and in the coverage copy. When the program is in `sources`, the original is compiled and GnuCOBOL rejects the line (`CBLT-E201`); with `--coverage` that program is not instrumented (`CBLT-W305`). A program the build does not compile stops the run with `CBLT-E406`. Fix the line of the program; the suite is not the cause.
- Literals joined with `&` work in-program, in both formats. Two cases stop the build with `CBLT-E406`, and both are fixed in the program: a `MOCK CALL` or `VERIFY CALL` on a program with `CALL "A" & "B"` (write the name as one literal), and a literal with a prefix, such as `X"..."`, too long for a line of the free-format copy (split it with `&`).
- There are no transitive mocks: a `CALL` inside B while A is under test is not mocked; B is tested with its own suite.
- A `SORT` or `MERGE` with `USING` or `GIVING` reads and writes the real files, even with a `MOCK FILE` on them (`CBLT-W312`). To feed a sort from a test, mock the file its `INPUT PROCEDURE` reads.
- After a `STOP RUN`, `GOBACK` or `EXIT PROGRAM` reached from `RUN`, nothing else of the program runs, as in production, also when the stop is in a paragraph called with `PERFORM` (an abend paragraph): fields, `VERIFY` counts and `RETURN-CODE` are those of the moment of the stop. With Cobalto 0.8.0 the calling paragraph went on after its `PERFORM`.
- Reached from a `PERFORM` that the case does itself, a stop only protects its own paragraph: the calling paragraph goes on with whatever it has after the `PERFORM` that stopped. To test a flow that stops in a paragraph it performed, enter it with `RUN`.
- The `STOP RUN`, `GOBACK` and `EXIT PROGRAM` in the `DECLARATIVES` of the program are stops like the others: `VERIFY STOP` counts them and `RETURN-CODE` is the one at the stop. To test an I/O error procedure, let the file statement fail for real (a file that does not exist), since a `MOCK FILE` never runs the `DECLARATIVES`, not even with an error status set in `ON OPEN`. The statements inside the `DECLARATIVES` are not mocked or counted: a `CALL` there runs as written, and a `MOCK CALL` of a program that only they call is `CBLT-E402`. Reached from a `PERFORM` of the case, what follows the file statement whose error ran the declarative, in its paragraph, does not run, but a `READ` in a loop that the declarative does not end runs forever: enter that flow with `RUN`.
- In a program that has a stop, `RUN` goes at the top level of the case: not inside an `IF`, an inline `PERFORM` or another statement, and not after a statement that still needs its `END-xxx` or its period (`CBLT-E200` otherwise).
- A real file that the program had open when it stopped stays open: mock it, or `CLOSE` it in the case after `RUN`, or the next case that opens it ends the suite with an error.
- `EXEC DLI` depends on the profile's `exec_dli`. With `"mock"` (the built-in GnuCOBOL profiles), there is no translator and no database: the copy declares the DIB, every command starts as a success, and one reached with no `MOCK DLI` fails the case and ends it (`CBLT-W316`), so each case mocks every command it goes through, `CHKP` included. End a loop of `GN` with `MOVE "GB" TO DIBSTAT` and one of `GNP` with `"GE"`, counting the calls in a `T-*` field. A `DIBSTAT` that does not come back to the program after that command fails the case (`CBLT-W317`). A command or option outside the reference's list is `CBLT-E406`. If the program reads `DIBSEGM`, set it in the block after a `GE` or a `GB` (the last segment that satisfied the command) and after a Get with no `SEGMENT` or with its name in a variable (the segment retrieved): the mock does not know them. An `XRST` starts as a normal start, with `DIBSEGM` blank; for a restart, move the checkpoint ID to `DIBSEGM` and fill the areas. The mock does not check that the options of a command are right, only that they are there: say so in the report. A suite cannot contain `EXEC DLI` in this mode. The original program is left out of the build (`CBLT-W309`), as one with SQL is.
- Embedded SQL depends on the profile's `exec_sql`. With `"mock"` (the built-in GnuCOBOL profiles), there is no precompiler and no database: the copy writes its own `SQLCA`, reads `INCLUDE member` as a `COPY`, and a statement reached with no `MOCK SQL` fails the case and ends it (`CBLT-W310`), so each case mocks every SQL statement it goes through, `COMMIT` and `ROLLBACK` included (an empty block is a success). The original program is left out of the build (`CBLT-W309`), so an external suite cannot call it: one that does `CALL 'literal'` on it is left out of the run and counts as an error (`CBLT-W311`); test the program with an in-program suite instead. With `"precompiler"`, the original `EXEC SQL` stays in the branch without a mock, the copy needs the project's precompiler, and `SQLCA` must be declared by the program.
- The classification of cases is syntactic: a `WORKING-STORAGE` field that the program uses as an output by convention counts as internal.
- Reserved names that Cobalto adds and that should not be reused: everything that starts with `CBLT-`.
- To diagnose a mock that cannot find its paragraph, file or `CALL`: `cobalto parse src/PROGRAM.cbl`.
