# Proposal: batch step tests

**Status:** accepted on 2026-12-02, with the decisions of section 10. Nothing in this document is implemented yet.
**Scope:** the DSL, the generated COBOL, the CLI and the profiles. Nothing changes in the COBOL core (`src/cobalto/lib/`).
**Builds on:** [abstracta/cobalto#36](https://github.com/abstracta/cobalto/pull/36), merged, which makes `RETURN-CODE` checkable ([abstracta/cobalto#35](https://github.com/abstracta/cobalto/issues/35)), and [abstracta/cobalto#42](https://github.com/abstracta/cobalto/pull/42), merged, which keeps the `VERIFY` counters from wrapping ([abstracta/cobalto#41](https://github.com/abstracta/cobalto/issues/41)).
**Roadmap:** the "Batch steps" row of the roadmap to 1.0 in the README points to [abstracta/cobalto#38](https://github.com/abstracta/cobalto/issues/38), which this document designs.

A batch program runs in production as one step of a job. It reads input files, writes output files and ends with a return code. The job (`COND`, `IF RC` in JCL) or the scheduler then evaluates that code. This proposal adds a test case with that shape:

- its input files come from fixture files kept in the repository;
- its output files are compared with golden files;
- the return code it ended with is checked.

The background is in [design.md](../design.md), sections 6 (in-program mode) and 8 (profiles), and in the section "In-program suite with mocks" of the [reference](../reference.md#in-program-suite-with-mocks).

## Summary

What we recommend:

1. **Build it on in-program mode**, as two new forms of statements the DSL already has: `MOCK FILE f FROM 'path'` and `EXPECT FILE f TO MATCH 'path'`, with `EXPECT FILE f TO BE EMPTY` for an output that must stay empty. They work per test case and combine with `MOCK CLOCK`, `MOCK CALL` and `MOCK SQL`, which a golden file needs to stay the same from one day to the next (section 3).
2. **Compare in generated COBOL** inside the in-program copy, with one assert per comparison, through the existing results protocol. The CLI checks fixtures and golden files before the run. When the captured output is on this machine, it also adds a diff by record and field after the run (section 4). Nothing in `src/cobalto/lib/` changes, and the results file gets no new record type.
3. **Bind every generated data file through a logical name** of at most eight characters (`CBLT0001`), and let the profile decide what that name points to: an environment variable `DD_CBLT0001` with GnuCOBOL, a `DEFINE` in the DCL run script on OpenVMS, a DD statement in JCL on z/OS (section 5).
4. **Start with sequential files and fixed-length records.** Variable-length records, indexed and relative files, files updated in place, and remote hosts come in later phases. Each phase has its open points listed here (sections 6 and 9).
5. **Check the return code with `EXPECT RETURN-CODE` after `RUN`.** Pull request #36 keeps it across Cobalto's own calls and gives back the value of the first stop of the case, including the value of `RETURNING`, `GIVING` and `WITH ERROR STATUS`. Captures stop recording at the first stop, because after a stop inside a performed paragraph the copy keeps running (section 2.3).
6. **Defer a step mode** that runs the unmodified program as a process of its own. It is the only way to see the return code as the operating system reports it, and to exercise the job's own file bindings. It pays off most on z/OS, which has no profile yet (section 3.3).

### What a test looks like

Today the first test case of `examples/tests/LOANBTCH.cblt` feeds the loan master file with an `EVALUATE CBLT-READ-COUNT` written by hand, one `WHEN` per record. It captures the transactions into a table of ten lines and checks them with `CONTAIN`. With this proposal, the same check reads:

```cobol
       TESTCASE 'March settlement: master file in, debits out'
           MOCK FILE LOAN-FILE FROM 'tests/data/loans-2026-03.txt'
           MOCK CLOCK
               DATE '260301'
           END-MOCK
           RUN
           EXPECT FILE DEBIT-FILE TO MATCH 'tests/data/debits-2026-03.txt'
           EXPECT FILE REJECT-FILE TO BE EMPTY
           EXPECT RETURN-CODE TO BE NUMERIC 0
```

`tests/data/loans-2026-03.txt` has one line per record of `LOAN-REC` (47 bytes):

```
PR000001GARCIA    0001000000000360001220260131A
PR000002LOPEZ     0002500000000240003620260215A
```

`tests/data/debits-2026-03.txt` has what the program writes to `DEBIT-FILE` (records of 60 bytes, trailing spaces left out):

```
SETTLEMENT  20260301
PR000001 GARCIA         10046.21 20260228 INSTALLMENT
PR000002 LOPEZ           9808.21 20260315 INSTALLMENT
CONTROL 00003       19854.42
```

Those four records are what the unmodified `LOANBTCH` wrote when we ran it with GnuCOBOL 3.2.0 on macOS and this fixture as `build/loans.dat`, except for the header. The unmodified run put the date of the day in the header (`SETTLEMENT  20261201`), which is why the test case fixes the clock.

The trailer counts three transactions where there are two. That is the defect seeded in `LOANBTCH` on purpose. A golden file taken from the program records what it does today, defects included. Correcting `00003` to `00002` by hand turns the golden file into the specification, and the case fails until the program is fixed.

## 1. The problem

The test cases of `LOANBTCH.cblt` show three limits of what exists today.

- **Input data is code.** Each record is a `WHEN` of an `EVALUATE CBLT-READ-COUNT` with one `MOVE` per field. That is fine for the five or six records that exercise one branch. It does not scale to the few hundred records of a realistic run, and it cannot reuse a sample file that a team already has.
- **Output is checked by fragments.** The case captures written records into a table it declares itself and checks parts of them with `CONTAIN`. A record that should not be there, a missing one, or a change in a column nobody checked goes unnoticed.
- **The return code cannot be checked reliably.** Issue #35 explains why: every assert is a `CALL`, and a `CALL` resets `RETURN-CODE`. Pull request #36 fixes it; section 2.3 covers what is left for a step test.

What a batch step test needs: name the input files and where their content comes from, run the program from its entry, compare every output file with its expected content, and check the return code. The data lives in files next to the suite, in a form that can be reviewed in a diff.

Out of scope: a job of several steps, sort and utility steps, generation data groups, the definition of VSAM clusters, and the `COND` logic of the JCL itself. This proposal tests one program as one step.

## 2. Proposed syntax

### 2.1 Input from a fixture

```
MOCK FILE file-name FROM [BINARY] 'path' [RECORD n]
```

- **What it does.** It is a one-line `MOCK FILE`, with no `END-MOCK` and no `ON` blocks. It replaces the `OPEN`, `READ` and `CLOSE` of the file with reads of the fixture. Each `READ` delivers the next record into the record of the `FD`, and then the existing mock logic takes over: `INTO`, `FILE STATUS` and the original `AT END` or `NOT AT END` branch (design.md, 6.3). `CBLT-READ-COUNT` and `VERIFY READ` count as they do today.
- **Which name.** The file is named by its `SELECT` name, as every `MOCK FILE` is today, not by its DD or `ASSIGN` name. In the copy the program's own binding is never used, so the `SELECT` name is the only key that is certain. The `ASSIGN` target is not a second key: it takes many forms (a literal, a word, a `UT-S-` prefix that only some dialects remove (appendix A.2), a path, or `ASSIGN USING` a data item with no fixed name), two `SELECT`s can share one, and `VERIFY READ` keeps the `SELECT` name anyway. In the step mode of section 3.3, the DD or `ASSIGN` name is the natural key.
- **A bridge to the job.** People who know the job better than the program think in DD names, so phase 1 records the `ASSIGN` target of each `SELECT` and uses it in two places. When a `MOCK FILE` or an `EXPECT FILE` names a file that is not a `SELECT` but is the `ASSIGN` target of one, `E403` says so: `LOANIN is the ASSIGN target of LOAN-FILE; use LOAN-FILE`. It removes the `UT-S-` prefix as the dialect of the profile does, and lists every `SELECT` when more than one matches. The console and the diff also show the target next to the file, as in `DEBIT-FILE (ASSIGN "build/debits.dat")`. Either way the target is only a hint and a label: it never decides which file a statement mocks or captures.
- **Where it goes.** It is valid wherever `MOCK` is: in a `TESTCASE`, or in `BEFORE-EACH` for every case. A `MOCK FILE` declared later in the case, of either form, replaces it for that case, as mocks do today.
- **Which files.** In phase 1, a sequential file that the program opens `INPUT`. Any other organization or open mode is a new error (section 7).
- **The path.** It is relative to the project folder, like `sources` in `cblt.json`.
- **Text or binary.** Without `BINARY`, the fixture is text, and each line is one record. Before the run the CLI encodes each line in the profile's `data_encoding` and pads it with spaces to the record length, counting bytes (section 6.6). With `BINARY`, the file holds raw records of exactly the record length, with no separator, and the CLI uses it byte for byte. That is the form for records with `COMP` or `COMP-3` fields.
- **The record length.** The CLI computes it from the `FD`. `RECORD n` states it when the CLI cannot compute it (section 6.1).

### 2.2 Output against a golden file

```
EXPECT FILE file-name TO MATCH [BINARY] 'path' [RECORD n] [LAYOUT item ...]
EXPECT FILE file-name TO BE EMPTY
```

- **Why `EXPECT`.** In the DSL, `EXPECT` checks a state, such as the value of a field or `RETURN-CODE` after `RUN`, and `VERIFY` counts events (`VERIFY READ f HAPPENED n TIMES`). An output file is what the step leaves behind, like its return code, so both are checked with `EXPECT`. The number of `WRITE`s stays with `VERIFY WRITE`.
- **Capture.** When a test case has an `EXPECT FILE f`, the file `f` is captured for the whole case, from its first statement, even though the `EXPECT` comes after `RUN`. Its `OPEN`, `WRITE` and `CLOSE` go to a capture file instead of the file the program names. Each captured record starts with 5 digits that number the `WRITE` statement that wrote it, then the record as the program wrote it (section 4.5). The capture is internal: the golden file never holds the prefix. If a `MOCK FILE f` with `ON WRITE` is also active, its block still runs after the record is captured. `LOANBTCH.cblt` keeps working unchanged: its `BEFORE-EACH` captures into `WS-DEBIT-CAP`. Since a statement after `RUN` changes how the case runs from its start, `-v` lists the files each case captures.
- **`TO BE EMPTY`.** It passes when the capture has no records, which is also the case of a file the program never opened (rule 5 of section 4.4). It saves an empty golden file for the usual reject or error file of a step. When it fails, it says how many records were captured, and the diff of section 4.5 shows the first ones. `--update-golden` does not change it: there is no golden file to write, and the suite is not rewritten, so it stays a failure for a person to look at.
- **Fields that change on every run (not in phase 1).** A golden file only works when the output is the same from one run to the next. `MOCK CLOCK`, `MOCK CALL` and `MOCK SQL` fix most of what changes, but a field whose value the suite does not control would make the comparison fail every time. A later clause, `IGNORING item ...`, would leave out the columns of the named layout fields. It names fields rather than columns, so it keeps working when a layout changes. The verb `MATCH` leaves room for it.
- **Where it goes.** Only in a `TESTCASE`, like every `EXPECT` today: the parser rejects `EXPECT` and `VERIFY` outside a case. In `AFTER-EACH`, a case that expects the opposite could not turn the check off, the file would be captured in every case, and a reader of a case would not see all it checks. If suites ever need a check for every case, the design to start from is a default that a case's own `EXPECT FILE` on the same file replaces, as a case's `MOCK` replaces the one in `BEFORE-EACH`.
- **Comparison.** At the point where the `EXPECT FILE` appears, the capture is compared with the golden file, record by record. The rules are in section 4.4.
- **Which files.** In phase 1, a sequential file that the program opens `OUTPUT` or `EXTEND`. The capture starts empty in each case, so for `EXTEND` the golden file holds the records this run appended.
- **`LAYOUT`.** It names the records that describe the content, for the diff only (section 4.5). Without it, the CLI uses the `01` records of the `FD` and the `FROM` items of the program's `WRITE` statements on that file.

### 2.3 Return code

No new item is needed: the suite checks `RETURN-CODE` after `RUN`. Pull request #36, the pull request for #35, does four things when the suite or the program uses `RETURN-CODE`:

- it keeps `RETURN-CODE` intact across the `CALL`s that Cobalto adds;
- it sets it to zero at the start of each test case and before the suite returns to the driver;
- since commit `72f2a21`, it saves `RETURN-CODE` at the first `STOP RUN`, `GOBACK` or `EXIT PROGRAM` of the case into an internal item, and gives it back after `RUN` when the case stopped;
- since commit `cb7786e`, at that first stop it first moves to `RETURN-CODE` the value the stop gives back: the operand of `RETURNING` or `GIVING` on `STOP RUN`, `GOBACK` and `EXIT PROGRAM`, and the value of `STOP RUN WITH ERROR STATUS` or `WITH NORMAL STATUS`, which give 1 and 0 when they have none, as GnuCOBOL 3.2 does.

So `EXPECT RETURN-CODE TO BE NUMERIC 8`, or `TO BE LESS THAN 5` for a step that a `COND=(4,LT)` lets through, reads the value the job step would end with. That holds even when the program stops inside a paragraph it reached with `PERFORM` and the copy keeps running afterwards (appendix A.8).

**The value of `RETURNING`, `GIVING` and `WITH STATUS`.** `STOP RUN RETURNING 12` sets the step's return code without naming `RETURN-CODE`, and the unmodified program exits with that value. Up to `72f2a21` the copy lost it: the statement was rewritten to end the case, and `EXPECT RETURN-CODE` read 0, a silent pass for `TO BE NUMERIC 0` (appendix A.9). Since `cb7786e` the copy moves that value to `RETURN-CODE` first. With #36 at `2e3ec51`, `STOP RUN RETURNING 4`, `STOP RUN RETURNING 12` and `GOBACK RETURNING 8` in a performed paragraph, and `STOP RUN WITH ERROR STATUS` with no value, read 4, 12, 8 and 1 after `RUN`. Those are the exit statuses of the same programs compiled on their own (appendix A.9).

In in-program mode the move is generated only when the suite or the program names `RETURN-CODE`, like the rest of #36. A step test that checks the return code names it in `EXPECT RETURN-CODE`, so it always gets the move. A suite that never names it reads nothing, so nothing can pass silently. A stop with `RETURNING` does not count as naming it, on purpose: `STOP RUN WITH ERROR STATUS` compiles under `-std=cobol85`, which has no `RETURN-CODE` (appendix A.9). For external suites, commit `2e3ec51` counts `GOBACK` or `EXIT PROGRAM` with `RETURNING` or `GIVING` in the sources as use of `RETURN-CODE`. This keeps the value the last case leaves from becoming the exit status of the test binary.

**A stop inside a performed paragraph has other effects that #36 does not change.** In the in-program copy, a `STOP RUN` ends the case, not the process. It sets `CBLT-STOPPED` (design.md, 6.4), and the statements that follow it in the same paragraph are skipped. The paragraph that performed it still runs what comes after its `PERFORM`, so the read loop goes on, and records are written that production would never write. In appendix A.8, after the second record performs the abend paragraph, the copy still processes the third record, and `VERIFY STOP HAPPENED ONCE` counts 2 stops.

For a step test, that means **a capture stops recording at the first stop** (rule 11 of section 4.4), so the output compared with the golden file is the one production would leave. Making a stop end `RUN` outright would fix the counters and `VERIFY STOP` as well, for every suite. design.md (6.4) explains why the copy does not jump out of an active `PERFORM`. [abstracta/cobalto#53](https://github.com/abstracta/cobalto/issues/53) proposes the other way: extending the guard to every statement that can run after a stop. That change is outside this proposal and does not block it. Once it is in, rule 11 stays as a safety net.

`RETURN-CODE` is not COBOL 85: under `-std=cobol85` GnuCOBOL rejects it with `'RETURN-CODE' is not defined` (appendix A.3). #36 generates its statements only when the suite or the program uses `RETURN-CODE`, so `tests/dialects/` is unaffected. A suite that checks `RETURN-CODE` with a strict COBOL 85 profile fails to compile, just as a program that used it would. A COBOL 85 program can still end with a return code: under `-std=cobol85` GnuCOBOL 3.2 accepts `STOP RUN WITH ERROR STATUS 3`, and the program exits with 3, while `GOBACK RETURNING 3` is a syntax error (appendix A.9). No suite in that dialect can read that code through `RETURN-CODE`. The suite fails to compile if it tries, so nothing passes silently. Only the step mode (section 3.3) would observe it.

Two consequences to state in the reference:

- A mocked `CALL` does not set `RETURN-CODE`, while the real one does: with GnuCOBOL, the caller's `RETURN-CODE` takes the callee's after the `CALL` (appendix A.3). A program whose return code comes from the last program it called must set it in the `MOCK CALL` block, as #36 documents.
- This is the return code the program set, not the one the operating system reports. On Unix the exit status keeps the low eight bits: with GnuCOBOL, `MOVE 300 TO RETURN-CODE` and `STOP RUN` exit with 44 (appendix A.3). On OpenVMS the exit status is a condition value with a severity, and how VSI COBOL maps a return code to it is not verified. Only the step mode (section 3.3) observes those.

### 2.4 Updating golden files

```bash
cobalto test --update-golden
```

After the run, for each `EXPECT FILE ... TO MATCH` that failed, the CLI writes the captured output over the golden file and lists every file it wrote under a new warning code. The run still reports those cases as failed: an update never turns a failure into a pass in the same run. The next run compares against the new files. A golden file that does not exist is an error before the run (section 7), except with `--update-golden`, which creates it.

This is the file counterpart of `cobalto suggest --fill-expected`: it records what the program does today, for a person to review in the diff of the commit. It needs the captures on this machine, so in phase 1 it works where they already are: the local profiles and `remote-sim`.

In phase 2, once captures come back from remote hosts, it works with remote profiles too, and on the manual path as `cobalto report --data DIR --update-golden`. Recording on the host matters for two reasons:

- **The host is where the program really runs.** A golden file that characterizes a program should record what it does there. For a program that compiles only on the host, for example because it uses extensions of its compiler, it is the only way to get a golden file.
- **A text golden file serves every profile.** The CLI decodes the capture with the host's `data_encoding` and writes UTF-8 (section 6.6), so a golden file recorded on the host also compares locally, and the other way round. When GnuCOBOL writes something else, that shows up as a difference, which is what a port or a migration needs to see.

A `BINARY` golden file holds the host's bytes: a `COMP-3` or a `COMP` field in EBCDIC is not the same bytes as in ASCII. Compared on another kind of host it fails, and it can never pass by mistake, since equal bytes mean equal output. To keep one per host side by side, a path can name the profile (section 2.5).

### 2.5 Paths per profile

```
EXPECT FILE DEBIT-FILE TO MATCH BINARY 'tests/data/{profile}/debits.bin'
```

In the path of `MOCK FILE ... FROM` and of `EXPECT FILE ... TO MATCH`, `{profile}` is replaced by the name of the profile of the run, such as `gnucobol` or `vms-vsi-cobol`. It is meant for `BINARY` data, whose bytes depend on the host. Text files rarely need it, since the CLI converts them for each host. When the file for the running profile does not exist, it is `E408`, as for any other path, except that `--update-golden` creates a golden file. Typed fixtures (section 6.5) remain the portable answer for binary data. The placeholder is the cheap step until they exist (phase 2).

## 3. Where the step runs: three alternatives

### 3.1 A. In-program, with the file mocked (recommended)

This is what section 2 describes. The copy keeps the program's own `SELECT` and `FD` untouched. It adds one generated `SELECT` and `FD` per distinct fixture, golden file and capture, and the mocked statements read and write those.

- **Per test case.** Fixtures change per case through the mock modes that already exist (design.md, 6.3).
- **Deterministic.** The clock, the called programs and SQL can be mocked in the same case. The unmodified `LOANBTCH` writes the date of the day in its header (appendix A.5). No golden file holds still without `MOCK CLOCK`.
- **One executable.** It runs inside the copy, like any other suite. `STOP RUN` is already handled, the results arrive through the existing protocol, and remote hosts need nothing beyond the data files.
- **Small to build.** The input side is a generated `ON OPEN`, `ON READ` and `ON CLOSE` body on top of the mock code that exists today. The output side is a capture plus a comparison.
- **Limits.**
  - It does not exercise the runtime's own I/O on the program's file: the `FILE STATUS` is the synthetic one the mock sets.
  - It cannot serve a keyed `READ` or a `START` from a sequential fixture.
  - On z/OS it relies on the `FD` record area being usable while the file is not open, which is not verified (section 8).

### 3.2 B. In-program, with the original `ASSIGN` rewritten

In this alternative, the copy rewrites the `ASSIGN` of the program's own `SELECT` to a logical name, and the program's real `OPEN`, `READ` and `WRITE` run against a real file.

- **Per test case only by rebuilding.** An `ASSIGN` is static: it binds once for the whole executable, not per test case, and COBOL 85 has no dynamic assignment. Per-case data then means that generated code rebuilds the file at the start of every case: `OPEN OUTPUT` on the program's own `SELECT`, `WRITE` each fixture record, `CLOSE`. Every case of the suite sees the redirected file, empty unless the case declares `FROM`. A case that relied on the file the program names finds nothing there.
- **The `ASSIGN` has many forms to rewrite.** A literal, a word, a data-name filled at run time, `ASSIGN TO DISK`, `ASSIGN USING`, and `VALUE OF FILE-ID` in the `FD`. Each needs its own parser support.
- **What it gives.** The runtime's real behavior: real `FILE STATUS` values, keyed access, `REWRITE` on files opened `I-O`, and an `FD` record area that exists because the file was really opened.

We do not recommend it for sequential files: A does the same job with less risk. It is the planned mechanism for indexed and relative files and for files updated in place (phase 3, section 6.4), where A cannot serve.

### 3.3 C. The unmodified program as a step of its own (deferred)

In this alternative, the program is compiled as a main program into an executable of its own, outside `CBLTDRV`. A generated run script then does this for each test case:

1. Bind the program's own file names to the case's fixtures.
2. Run the program.
3. Record the exit status it observes.
4. Run a generated comparison program that writes asserts to a results file, using the same comparison code as A.

The script passes the status to the comparison program in a one-record file, since `ACCEPT FROM COMMAND-LINE` is not COBOL 85.

- **What only C gives.**
  - The return code as the operating system reports it.
  - The binding of the program's own file names, as the job would do it.
  - Programs that in-program mode cannot rewrite (`CBLT-E406`).
- **What it costs.**
  - No mocks, so outputs that depend on the clock, on a database or on called programs are not deterministic unless the program takes them from a file or a parameter.
  - One process per case, and one executable per program, which means linking a main program with the programs it calls.
  - Portable coverage collects nothing, because counters are flushed at `GOBACK` and `EXIT PROGRAM`, not at `STOP RUN` (reference, "Portable coverage").
- **Binding with GnuCOBOL is narrow.** Only names without a path can be redirected one by one (appendix A.1, A.2):
  - `ASSIGN TO "LOANIN"` and `ASSIGN TO LOANIN` follow `DD_LOANIN`, `dd_LOANIN` or `LOANIN` in the environment.
  - A literal path such as `"build/loans.dat"` can only be redirected through its first directory (`DD_build`), which moves every file under it at once.
  - The IBM prefix `UT-S-` is removed under `-std=ibm` and `-std=cobol85`, but not under `-std=default` or `-std=mf`.

  So a step mode works best on programs written for JCL, with DD names, which is where it matters.

We defer it until there is a z/OS profile. Before that, A covers the logic of the step on every compiler that runs in-program suites.

| | A. Mocked (recommended) | B. `ASSIGN` rewritten | C. Step of its own |
|---|---|---|---|
| Data per test case | Yes, through mock modes | Only by rebuilding the file each case | Yes, one process per case |
| Clock, `CALL`, SQL mocked in the same case | Yes | Yes | No |
| Real runtime I/O on the program's file | No | Yes | Yes |
| Keyed access, `REWRITE` | No | Yes | Yes |
| Return code | As set by the program (`RETURN-CODE` after `RUN`, #36) | As set by the program | As reported by the operating system |
| Job's own file bindings exercised | No | No | Yes |
| Fits the single executable and the results protocol | Yes | Yes | No: a process and a comparison per case |
| New parser work | None | Every form of `ASSIGN` | Every form of `ASSIGN`, to bind names |
| Phase | 1 | 3, for indexed and in-place files | After a z/OS profile |

## 4. Where the comparison happens

### 4.1 In generated COBOL (recommended)

Each `EXPECT FILE` expands, in the test case paragraph of the copy, to code that does the following:

1. Close the capture if the program left it open. The copy tracks the open state of every generated file.
2. Open the capture and the golden file for input.
3. Read both in step and compare each pair of records over the full record length, skipping the 5-digit prefix of the captured record.
4. Count the records on each side and the records that differ.
5. Keep the number of the first differing record and the first differing column.
6. Record one assert through the existing assert programs. When it fails, `CBLT-EXP` and `CBLT-ACT` hold a 60-byte window of the golden record and of the actual one, starting a few columns before the difference.

The assert's description holds a tag that identifies the comparison (`F` and its number), then the record, the column and the counts. The CLI reads that tag to attach the details below. The description is 60 characters long, so the file name and the golden path are not in it. The CLI has them, in the list of comparisons that the generation step produces.

Why the verdict stays on the side of the COBOL:

- **It travels in the results file**, which is the only file that comes back from a host today. The manual path (`--generate-only`, run by hand, `cobalto report`) gains files to upload, but none to bring back.
- **It compares like with like.** On the host, the capture and the golden file are both in the host's format, whatever the encoding and the record format.
- **It fits the protocol.** One assert per comparison, whatever the size of the files, fits the log of 500 entries (design.md, 3.4) and the 60, 60 and 60 columns of the `A` record. No new record type is needed, and `SCHEMA` does not change.

The cost: the generated code grows by a few dozen lines per `EXPECT FILE`, and on its own it reports only the first difference. Bytes below space are shown as `?`, because `CBLTREC` replaces them, so a difference inside a `COMP-3` field reads `?` against `?`. The CLI fills that gap when it can (section 4.5).

### 4.2 In the CLI after the run (rejected for the verdict)

The CLI could read the captures after the run and compare them with the golden files itself. That gives the richest diff, and the generated code stays small. But every output file must then come back from the host for the verdict:

- a `fetch` per file, or one more file to bring back by hand per comparison;
- possibly a large file, and on z/OS EBCDIC with packed fields, which a text-mode transfer damages;
- a verdict that depends on a transfer that can fail, which must then be reported as an error, never as a pass;
- asserts written by the CLI instead of by the COBOL, a second source of asserts in the model of the run.

We keep the CLI for the explanation (section 4.5), not for the verdict.

### 4.3 A comparison routine in the core (rejected for now)

A program such as `CBLTCMP` in `src/cobalto/lib/` would make the generated code shorter. But:

- a change to the core needs an issue first, and a new round of verification on every compiler listed as verified (CONTRIBUTING.md);
- without `ANY LENGTH`, the routine would need the record length as a parameter and a buffer sized for the longest record any program might have.

It is worth reconsidering if the size of the generated code becomes a problem.

### 4.4 Comparison rules

1. **One assert per `EXPECT FILE`**, whether it passes or fails.
2. **Records are compared over the full record length, byte for byte**, without the prefix that numbers the `WRITE` in the capture. A text golden file is padded with spaces to that length before the run, so its trailing spaces do not count. In a `BINARY` golden file every byte counts.
3. **Records are compared in order.** A record missing on either side is a difference, and the assert says how many records each side had. The verdict is positional, which is right for a verdict, since any difference fails. The assert reports the first position where the files differ, and the diff of section 4.5 aligns the files to say what changed.
4. **A file the program left open** is closed before the comparison.
5. **A file the program never opened in the case** compares as a file of zero records: captures are emptied at the start of every case. `VERIFY OPEN f HAPPENED ONCE` checks that it was opened.
6. **A missing golden file or fixture, or one that does not fit the record**, is an error before the run, never a pass (section 7).
7. **An I/O error on a generated file during the run**, any status other than `00` and `10`, fails the assert with the status as the actual value. A golden file that the host cannot find reads as `35`.
8. **The program's declaratives also see the generated files.** A `USE AFTER STANDARD ERROR PROCEDURE ON INPUT` (or `OUTPUT`) applies to them, since it names an open mode and not a file. The error still reaches the assert through the generated file's own `FILE STATUS`, but the program's procedure runs first. The reference has to say so.
9. **Counters.** The comparison counts records in `PIC 9(9)`, the width of the `VERIFY` counters since #42 (`dsl.COUNTER_DIGITS`). Each count uses the same `ON SIZE ERROR CONTINUE` as those counters, so a full count stays at 999,999,999 instead of wrapping to zero, as a counter without that clause does with GnuCOBOL 3.2 (appendix A.6). The count only places a difference in the file. The verdict compares record by record, and a file that ends before the other is a difference whatever the count says.
10. **`--update-golden`** never changes the outcome of the run that wrote the files.
11. **A capture stops at the program's first stop.** A record written after the first `STOP RUN`, `GOBACK` or `EXIT PROGRAM` of the case is not captured, since production would never write it (section 2.3). `VERIFY WRITE` still counts every `WRITE` the copy executed, until #53 keeps the copy from running past the stop.

### 4.5 What the CLI adds

**Before the run.** The CLI computes the record length of each file (section 6.1). It then checks every fixture and golden file and converts it into `build/data/`, as fixed-length records in the host's encoding. It stops with an error when:

- a text line is longer than the record;
- a `BINARY` file is not a multiple of the record length;
- a text file has a character that the profile's `data_encoding` cannot hold (section 6.6).

These checks cannot be left to the runtime. With GnuCOBOL 3.2 a short fixed record reads with status `00` and the bytes of the previous record in the rest of the area. A line sequential line longer than the record arrives cut with status `06`, and its remainder arrives as the next record, with status `00` (appendix A.4). A program that checks only for `00` and `10` would run on wrong data without a sign.

**After the run.** For every `EXPECT FILE` that failed, when the capture is on this machine (local profiles and `remote-sim`), the CLI reads the capture and the golden file and lists what differs, with columns and the fields that cover them.

- **Aligned, not positional.** A record missing near the start of a file makes every record after it differ by position. The CLI aligns the two files with `difflib` from the standard library before it lists anything, so a missing record reads as one missing record. On synthetic files of a million unique records, with one record missing and one changed, the positional comparison finds 999,998 differing records and the aligned one finds 2, in about a second (appendix A.11).
- **A limit on alignment.** Unique records are the best case for `difflib`, and many identical records are its worst. Above a size or a time limit, to be measured while building it, the CLI falls back to the positional diff and says so in the output.
- **How much it shows.** The console shows the first 3 differences, and `-v` shows as many as `results.json` keeps, which is 100. When there are more, the output says how many were left out.

With the example of the summary and the trailer corrected by hand to `00002`, the console would show something like this sketch:

```
    FAIL  March settlement: master file in, debits out  (1 of 3 asserts)  · interface
          #1 EQUALS: expected [CONTROL 00002       19854.42] actual [CONTROL 00003       19854.42]
          EXPECT FILE DEBIT-FILE TO MATCH 'tests/data/debits-2026-03.txt'
          4 records expected, 4 actual: 1 changed, 0 missing, 0 extra
            record 4, columns 9-13: WS-T-COUNT in WS-TRAILER (WRITE at src/LOANBTCH.cbl:161)  expected [00002] actual [00003]
```

When the capture is not available, the console says the detail is missing (a new warning code) and shows what the `A` record carries. The verdict is the same either way.

The fields come from the layouts of section 2.2, as the parser sees them, so a record described in a copybook arrives with `COPY ... REPLACING` already expanded. `LAYOUT` can also name an `01` that the suite brings in with `COPY` in its own `WORKING-STORAGE`, which covers a layout the program does not declare. Record *r* of a text golden file is line *r* of that file, so the report points at the line to open. A file such as `DEBIT-FILE` holds three kinds of record (header, detail, trailer). The prefix of each captured record says which `WRITE` wrote it:

- **The generator numbers the `WRITE` statements on each captured file.** It already finds them, since it rewrites them for the capture, and it already maps every generated line back to the program's source, copybooks included. A program with more `WRITE` statements on one file than 5 digits can number is an error at generation, never a wrong layout.
- **The layout follows from the `WRITE`.** With `WRITE r FROM item`, it is `item`, as `WS-TRAILER` for the trailer of `LOANBTCH`. With a plain `WRITE r`, it is the `01` records of the `FD`, and `LAYOUT` can narrow them.
- **A record that is missing or extra names its `WRITE` too.** For an extra record, the diff says which statement wrote it, with its file and line, which is often where a defect in a batch program is.
- **The prefix is display digits in the host's code page**, so on a remote host the CLI decodes it with `data_encoding` like the rest of the capture.

The prefix lives only in the capture, which the CLI reads and never shows as it is. `--update-golden` writes the records without it. Without the capture on this machine, only the first difference is shown, as before, and the `A` record has no room for the site.

**In `results.json`**, an assert that comes from an `EXPECT FILE` gains a `file_compare` object:

- `file`, `assign` (the `ASSIGN` target, or null when it has no fixed name), `golden` and `record_length`;
- `records_expected` and `records_actual`;
- `changed`, `missing` and `extra`, the counts of the aligned diff, or `differing_records` when the diff is positional;
- `first`, with the record and the column of the first difference;
- `diffs`, up to 100 entries, each with its kind (`changed`, `missing` or `extra`), its record number in the golden file and in the capture, the `write` that wrote the captured record, with its file and line, and, for a changed record, its fields, their columns and their expected and actual values;
- `truncated`: true when there were more differences than `diffs` holds;
- `aligned`: false when the CLI fell back to the positional diff;
- `detail`: `full`, or `first-difference` when the capture was not available.

In `junit.xml` it gains the properties `cobalto.file`, `cobalto.record` and `cobalto.column`. All of these are new fields, so `SCHEMA` stays at 1, and the VS Code extension keeps reading the files as it does today.

## 5. Binding the data files per profile

### 5.1 Logical names

Every generated data file gets a logical name `CBLTnnnn`, numbered across the run. A fixture or a golden file used by several statements gets one name per distinct path. Each `EXPECT FILE` of each test case gets a capture of its own, since the diff after the run (section 4.5) reads the capture of every comparison that failed, and a capture shared by the cases of a suite would only hold the last one. The generated `SELECT` uses that name as a literal, in the same form the driver already uses for the results file:

```cobol
           SELECT CBLT-D0001 ASSIGN TO "CBLT0001"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS CBLT-D0001-ST.
```

The `FD` declares one record of the computed length, for example `01 CBLT-D0001-REC PIC X(47).`, or five bytes longer for a capture, for the number of the `WRITE`.

Why these choices:

- **Eight characters** is what a z/OS DD name allows. The same name also works as an OpenVMS logical name and through GnuCOBOL's `DD_` mapping (verified, appendix A.1). It also keeps long paths out of the generated source: the writer of generated COBOL has no continuation of literals, and a path past column 72 would not fit.
- **`ORGANIZATION IS SEQUENTIAL`, with fixed records, on every host.** `LINE SEQUENTIAL` is an extension, which design.md (3.3) already leaves to the profile. It is also not safe for binary data: a byte `x'0A'` inside a `COMP-3` field would split the record. Text fixtures and golden files are converted to fixed records by the CLI before the run, and captures are converted back to lines for the diff and for `--update-golden`.
- **The numbering covers the whole run**, since every suite runs in one process: up to 9,999 data files per run. A run that needs more stops before anything runs, with `E412`, which names the count and the limit, and the suites are split with `--filter`. The limit is a parameter of the message, so a profile can later declare a lower one without a new code.
- **Bindings use paths relative to the project folder**, where the run step runs. 9,999 bindings such as `DD_CBLT0001=build/data/CBLT0001.dat` take about 360 KB of environment. macOS caps the arguments and the environment of a new process at 1 MB together (`getconf ARG_MAX` gives 1,048,576 on the machine of appendix A), and absolute paths in a long project path could come near it.
- **On z/OS the limit is lower, and not ours.** Each DD statement takes room in the step's task I/O table (TIOT). The figure usually given is 3,273 DD statements with the largest TIOT, and fewer with smaller ones. That comes from Broadcom's documentation and from forum posts, not from IBM's JCL reference, and it is not verified. A z/OS profile would declare its own limit, and dynamic allocation is the way around it (`DYNAMNBR` on the `EXEC` statement, or an allocation from an environment variable at `OPEN`, if Enterprise COBOL allows it). None of this is verified.
- **If the limit is ever reached in practice**, one capture file for the whole run, to which a failed comparison copies its records with the number of the comparison, would let the captures of a suite share one name. It would also make the generated code more complex, so it waits for a project that needs it.

### 5.2 Per profile

A profile gains these fields (the names are tentative):

- `data_bind`: how one name is bound;
- `data_dir`: where converted files go;
- `data_encoding`: the code page of the program's data on that host, `ascii` when the profile does not say (section 6.6);
- `binary_size`: the sizes of `BINARY` items, for the record length.

| Profile | Binding | Status |
|---|---|---|
| `gnucobol` and the other local GnuCOBOL profiles | The CLI passes `DD_CBLT0001=build/data/CBLT0001.dat` in the environment of the run step, and writes the same bindings to `build/data/bindings.env` so the executable can be run by hand. Today `runner.py` passes no environment of its own, so this is new | Mapping verified with GnuCOBOL 3.2.0 (appendix A.1). The rest is not built |
| `remote-sim` | Data files staged in `build/remote/` as `CBLT0001.DAT`, and one `DD_CBLT0001=CBLT0001.DAT; export DD_CBLT0001` line per file in the run script | Not built. Same mapping as above |
| `vms-vsi-cobol` | Data files staged as `CBLT0001.DAT`, and `$ DEFINE/USER_MODE CBLT0001 CBLT0001.DAT` lines in `CBLT_RUN.COM`, as the results file is bound today. A file copied to the host may not carry fixed-length RMS attributes, so the run script will probably need `SET FILE/ATTRIBUTES=(RFM:FIX,LRL:n,MRS:n)` per fixture | Not verified. Only the binding of the results file has run on OpenVMS |
| z/OS (no profile) | One DD statement per name in the generated JCL, with datasets allocated `RECFM=FB` and `LRECL` the record length. Text fixtures converted to EBCDIC by the CLI (the standard library has `cp037`, `cp500` and `cp1140`) and uploaded in binary, so that no second conversion happens on the way | Not verified |
| `microfocus` (template) | To be found out: whether the `DD_` and `dd_` environment variables that GnuCOBOL follows work the same way | Not verified |

The manual path stays as it is. `--generate-only` stages the converted data files next to the sources, and the manifest lists the bindings and the comparisons (new fields). `cobalto report` reads the verdicts from the `A` records as it does today. The field diff needs the captures brought back as well, for example with a new `report --data DIR`, which with `--update-golden` also writes golden files from them (phase 2, section 2.4). Without them, the console says the detail is not available.

## 6. Record formats and file organizations

### 6.1 Fixed-length records (phase 1)

The CLI needs the record length of each file:

- to size the generated `FD`;
- to check fixtures and golden files before the run;
- to cut a binary file into records;
- to place fields in the diff.

Today it has no data layout of its own. `cobalto debug` takes the layout from GnuCOBOL's symbol listing (design.md, 10), which exists only for GnuCOBOL. Phase 1 therefore adds a layout calculator to the CLI, a new module with real work in it. It covers:

- `DISPLAY`, with `SIGN SEPARATE`;
- `PACKED-DECIMAL` and `COMP-3`;
- `BINARY`, `COMP` and `COMP-4`, with sizes from the profile's `binary_size`. GnuCOBOL 3.2 sets them in its dialect configurations: `1-2-4-8` in `default.conf` and `cobol85.conf`, `2-4-8` in `ibm-strict.conf` (which `-std=ibm` includes), `1--8` in `mf-strict.conf` (which `-std=mf` includes);
- `OCCURS` with a fixed count, `REDEFINES`, `FILLER`, levels 66 and 88;
- an `FD` with several `01` records, which share one area: the length is the longest of them;
- `RECORD CONTAINS n CHARACTERS`, checked against the computed length.

Anything where the size depends on the implementation is an error unless `RECORD n` states the length: `SYNCHRONIZED`, `POINTER`, `INDEX`, `COMP-1`, `COMP-2`, `COMP-5`, `OCCURS DEPENDING ON`. The CLI never guesses a length. Cobalto's own tests can compare the calculator with GnuCOBOL's symbol listing on the example programs.

### 6.2 Variable-length records (phase 2)

A file whose `FD` has `RECORD IS VARYING ... DEPENDING ON` (COBOL 85), or whose program relies on `01` records of different lengths, needs:

- **A format in the repository that keeps the length of each record.** A text line cannot do it, because trailing spaces would then count. A binary form with a length prefix can.
- **A conversion per host.** GnuCOBOL writes a 2-byte big-endian length and two zero bytes before each record by default (verified, appendix A.4). z/OS uses a record descriptor word, whose length counts the 4 bytes of the descriptor itself. OpenVMS keeps the length in RMS. The last two are not verified.
- **Generated code that sets the program's `DEPENDING ON` item** on each mocked `READ`, and that writes each captured record with the length of the record the program wrote.

### 6.3 Programs that use `LINE SEQUENTIAL`

The program's own file is mocked, so its organization does not matter. Fixtures, captures and golden files are fixed records whatever the program declares, and a text golden file is padded to the record length. With GnuCOBOL 3.2, a `LINE SEQUENTIAL` write drops trailing spaces (appendix A.4). The capture keeps them, and the padding of the golden file makes the two equal. The comparison therefore agrees with what the program writes in production.

### 6.4 Indexed and relative files (phase 3)

A mocked indexed `READ` behaves like a sequential one (design.md, 6.6). A fixture cannot answer a `READ ... KEY` or a `START`, so in phase 1, `FROM` or `MATCH` on an indexed or relative file is an error.

Phase 3 would use alternative B (section 3.2) for these files:

1. Redirect the program's own `SELECT` to a logical name.
2. Rebuild the file at the start of every case from the case's fixture, written in key order: a fixture out of order fails with the status the runtime gives.
3. Let the program's real keyed `READ`, `START`, `REWRITE` and `DELETE` run against it.
4. Read it back in key order for `MATCH`.

`FROM` and `MATCH` on the same file then describe a master file updated in place (`OPEN I-O` with `REWRITE`). A file declared `ACCESS MODE IS RANDOM` cannot be read back in order through its own `SELECT`. It would need a second generated `SELECT` with the same keys.

What this install of GnuCOBOL uses for indexed files is BDB (`cobc --info`). That has not been tried for this feature, and neither have VSAM on z/OS or RMS indexed files on OpenVMS.

### 6.5 Typed fixtures (later)

A `BINARY` fixture with `COMP-3` fields made for an ASCII host is not valid on an EBCDIC one. A fixture written as values per field, encoded by the CLI from each `PICTURE` and usage for the host of the profile, would be portable. It needs an encoder for every usage that the layout calculator knows. It is listed here as the way to portable binary data, not as part of the first phases.

### 6.6 Characters and code pages (phase 1)

A fixed record is measured in bytes, and a text file in a repository is UTF-8. `MUÑOZ` takes 6 bytes in UTF-8 and 5 in Latin-1, CP1252 or EBCDIC. If the CLI copied the bytes of a fixture as they are, every field after the `Ñ` would shift by one byte without a word. So a text file goes through the profile's `data_encoding`:

- **Fixtures.** The CLI reads each line as UTF-8, encodes it in `data_encoding`, and pads it with the encoded space to the record length, counting bytes. A character that the code page cannot hold, or a line that is longer than the record once encoded, is `E410`.
- **Golden files.** They are encoded the same way before the run. After the run, the CLI decodes the capture with the same code page, for the diff and for `--update-golden`, which writes UTF-8.
- **The default is `ascii`.** A profile that does not declare its code page accepts only ASCII text, so a project whose data has an `Ñ` gets an error that names the setting, never a shifted field.
- **Which code pages.** Any single-byte code page in Python's standard library, and `utf-8`. On Python 3.12 that includes `latin-1`, `cp1252` and `cp850`, and the EBCDIC code pages `cp037`, `cp500`, `cp1140` and `cp273`. It does not include `cp284` (EBCDIC for Spain and Latin America), `cp1145` or `cp1047`. Those would need a table of 256 entries of our own, checked against the real code page, which is not in phase 1.
- **With `utf-8`.** A field boundary can fall inside a character. The comparison is still byte for byte, so the verdict is right, but the diff shows a replacement character at the cut.
- **`BINARY` files** are never converted.

The same setting should also decide how the CLI shows the actual values that the `A` records carry. Today it decodes the results file as Latin-1, whatever the data. A program whose UTF-8 source moves `MUÑOZ` to a field reads `MUÃOZ` in the console, with an invisible control byte after the `Ã` (appendix A.10). That is a defect of its own, independent of this feature: [abstracta/cobalto#52](https://github.com/abstracta/cobalto/issues/52), which also covers test descriptions that lose bytes.

## 7. New messages

These are tentative codes, the next free ones on `main` when this was written (`W309` to `W311` were taken by the work on #40 and #44). Each would get a scenario in `tests/cli/selftest.py` and a line in the "Output" section of the reference. `E403` keeps its code and gains the hint of section 2.1.

| Code | When |
|---|---|
| `E408` | A fixture or golden file does not exist or cannot be read (with `--update-golden`, a missing golden file is created instead) |
| `E409` | The record length of the file cannot be computed from its `FD`: add `RECORD n` |
| `E410` | A data file does not fit the record: a line longer than the record, a size that is not a multiple of it, a character that the profile's `data_encoding` cannot hold. With the file and the line |
| `E411` | `FROM`, `MATCH` or `EMPTY` on an organization or open mode the current phase does not support |
| `E412` | A run needs more data files than the limit: `a run needs {n} data files and the limit is {max}`. Split it with `--filter` |
| `W312` | `--update-golden` rewrote a golden file (one per file) |
| `W313` | An `EXPECT FILE` failed and its capture is not on this machine: only the first difference is shown |

## 8. What is not verified, by compiler

What says "verified" was run with GnuCOBOL 3.2.0 (Homebrew build `3.2_1`) on macOS 27.2.1, with the programs of appendix A. Nothing in this proposal has been built, so no line here verifies the feature itself.

| Point | GnuCOBOL 3.2.0, macOS | VSI COBOL, OpenVMS | IBM Enterprise COBOL, z/OS | Micro Focus |
|---|---|---|---|---|
| Binding a literal `ASSIGN` name through the environment or the job | Verified: `DD_x`, `dd_x` and `x`, for a literal and for a word; a path only through its first directory; `UT-S-` removed under `ibm` and `cobol85` only | Verified only for the results file (`CBLT_RESULTS`), not for data files | Not verified (no profile) | Not verified |
| An in-program suite, which this feature builds on | Verified (the example project) | Not verified: the reference records compile, link, run and the results file, and we found no record of an in-program suite run there | Not verified | Not verified |
| The `FD` record area used while the file is not open, which every file mock relies on, the existing ones included | Works: the example suites mock files that are never opened | Not verified | **Risk, not verified.** With QSAM the record area may be valid only between `OPEN` and `CLOSE`, in which case filling it in a mock would fail. Possible ways around it: bind the program's own file to `DD DUMMY` and really open it, or use alternative B. Either way, it argues for the step mode on z/OS | Not verified |
| Reading fixed-length sequential fixtures | Verified, including the silent short record (appendix A.4) | Not verified: RMS attributes of a file uploaded by `scp` | Not verified: `RECFM=FB` | Not verified |
| Variable-length records on disk | Verified: 2-byte big-endian length plus two zero bytes | Not verified | Not verified | Not verified |
| `RETURN-CODE` | Verified: a `CALL` sets the caller's `RETURN-CODE` to the callee's, and `STOP RUN` exits with it, modulo 256, under `default`, `ibm` and `mf`; undefined under `cobol85`, where `STOP RUN WITH ERROR STATUS 3` still exits with 3 | Not verified that the dialect has it, nor how it maps to `$STATUS` | Not verified (the register exists; its behavior with Cobalto does not) | Not verified |
| Indexed files | Not tried (BDB in this install) | Not verified | Not verified (VSAM) | Not verified |
| Code page conversion (section 6.6) | Not built. Phase 1 would verify `ascii`, `latin-1`, `cp1252` and `utf-8` | Not verified | Not verified (`cp037`, `cp500`, `cp1140` and `cp273` are in the standard library; `cp284` and `cp1145` are not) | Not verified |
| The generated forms in the strict dialects of `tests/dialects/` | Verified for syntax only, on a sketch written by hand: the `SELECT`, `FD`, `READ ... INTO`, `WRITE ... FROM` and comparison loop pass `-fsyntax-only` in all eight dialects (appendix A.7). The generator that will produce them does not exist yet | n/a | n/a | n/a |

## 9. Phases

1. **Phase 1, local GnuCOBOL and `remote-sim`.**
   - In the DSL: `MOCK FILE ... FROM`, `EXPECT FILE ... TO MATCH` and `EXPECT FILE ... TO BE EMPTY`.
   - In the generated copy: the `SELECT`s, `FD`s, captures with the number of the `WRITE` in each record, the comparison, the open-state tracking, and captures that stop at the first stop.
   - In the CLI: the `ASSIGN` target of each `SELECT` in the parser, with the hint in `E403`, the layout calculator, the check and conversion of data files through `data_encoding`, the bindings through `DD_`, the field diff, `--update-golden`, and the messages of section 7.
   - Tests: unit tests per module, scenarios per code, the dialect check on a copy with generated files, and an interface case of `LOANBTCH.cblt` rewritten with a fixture and golden files. A `CHANGELOG.md` entry.
2. **Phase 2.** Variable-length records. Staging and binding of data files on OpenVMS, verified on a real host. Bringing captures back from remote hosts for the diff and for `--update-golden`, also on the manual path. The `{profile}` placeholder in paths.
3. **Phase 3.** Indexed and relative files, and files updated in place, through alternative B. Typed fixtures.
4. **Later.** The step mode, together with a z/OS profile.

## 10. Decisions on the open questions

The questions below were open when this proposal was first published. Each one now records what was decided and where the document says it.

1. **Syntax.** Decided: `EXPECT FILE f TO MATCH 'g'`, not `VERIFY FILE`, plus `EXPECT FILE f TO BE EMPTY`, with `IGNORING` left for later (section 2.2).
2. **Placement.** Decided: `EXPECT FILE` goes only in a `TESTCASE`, not in `AFTER-EACH`, in phase 1. A default that a case can replace is noted as the design to start from if it is ever needed (section 2.2).
3. **Characters.** Decided: not limited to ASCII. Text files go through the profile's `data_encoding`, which is `ascii` when the profile does not say (section 6.6).
4. **Diff size.** Decided: the console shows 3 differences, `-v` and `results.json` up to 100, and the output says when there were more. The CLI aligns the files before it lists them, and falls back to a positional diff, saying so, above a limit (section 4.5).
5. **Remote updates.** Decided: yes, in phase 2, for text and `BINARY` golden files, also on the manual path, with a `{profile}` placeholder in paths for data that depends on the host (sections 2.4 and 2.5).
6. **Which `WRITE` wrote a record.** Decided: in phase 1, each captured record starts with 5 digits that number its `WRITE`, so the diff names one layout and the statement, with its file and line (section 4.5).
7. **Limits.** Decided: 9,999 data files per run, no letters. A run over the limit stops with `E412` before it starts, with the limit as a parameter so a z/OS profile can lower it later, and bindings use relative paths (section 5.1).
8. **Naming a file by its DD or `ASSIGN` name.** Decided: the `SELECT` name stays the only key. The `ASSIGN` target is recorded for a hint in `E403` and a label in the console, the diff and `results.json` (section 2.1).
9. **A stop that ends `RUN`.** Decided: an issue of its own, [abstracta/cobalto#53](https://github.com/abstracta/cobalto/issues/53), which extends the guard of the stop to every statement that can run after it, in the generated copy only. One process per test case was set aside: it would make a `GO TO` out of the stop safe, but it changes the driver, every host and what a suite means. Its real value, containing crashes, is a different feature.

## Appendix A. Experiments

Synthetic programs compiled with `cobc -x` (GnuCOBOL 3.2.0, Homebrew `3.2_1`) on macOS 27.2.1, run from a scratch folder. Outputs are copied as they came.

### A.1 A literal `ASSIGN` and a path, bound through the environment

```cobol
           SELECT F1 ASSIGN TO "LOANIN"
               ORGANIZATION IS LINE SEQUENTIAL
               FILE STATUS IS WS-ST1.
           SELECT F3 ASSIGN TO "data/loans.dat"
               ORGANIZATION IS LINE SEQUENTIAL
               FILE STATUS IS WS-ST3.
```

The program opens each file, reads one record and displays the status and the record. `alt/in.txt` holds `SHORT`, `data/loans.dat` holds `FROM-DATA` and `alt/loans.dat` holds `FROM-ALT-DIR`.

| Environment | `F1` | `F3` |
|---|---|---|
| (none) | `OPEN 35` | `[FROM-DATA]` |
| `DD_LOANIN=alt/in.txt` | `[SHORT]` | `[FROM-DATA]` |
| `dd_LOANIN=alt/in.txt` | `[SHORT]` | `[FROM-DATA]` |
| `LOANIN=alt/in.txt` | `[SHORT]` | `[FROM-DATA]` |
| `DD_data=alt` | `OPEN 35` | `[FROM-ALT-DIR]` |
| `COB_FILE_PATH=alt` | `OPEN 35` | `OPEN 35` |

### A.2 An `ASSIGN` word and the `UT-S-` prefix

```cobol
           SELECT F1 ASSIGN TO LOANIN
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS WS-ST1.
           SELECT F2 ASSIGN TO UT-S-LOANOUT
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS WS-ST2.
```

Run with `DD_LOANIN=alt/fixed.dat DD_LOANOUT=alt/out.dat`:

- **`F1`, every dialect** (`-std=default`, `ibm`, `mf` and `cobol85`): reads `alt/fixed.dat`.
- **`F2` under `ibm` and `cobol85`**: writes `alt/out.dat`.
- **`F2` under `default` and `mf`**: writes a file named `UT-S-LOANOUT` in the current folder.

### A.3 `RETURN-CODE` through a `CALL`, and the exit status

`RCMAIN` calls `RCSUB`, which does `MOVE 8 TO RETURN-CODE` and `EXIT PROGRAM`. `RCMAIN` then displays `RETURN-CODE` and does `STOP RUN`. `RCSTOP` does `MOVE 12 TO RETURN-CODE` and `STOP RUN`.

| Dialect | After the `CALL` | Exit status of `RCMAIN` | Exit status of `RCSTOP` |
|---|---|---|---|
| `default`, `ibm`, `mf` | `+000000008` | 8 | 12 |
| `cobol85` | compile error: `'RETURN-CODE' is not defined` | | |

With `MOVE 300 TO RETURN-CODE` and `STOP RUN`, the exit status is 44.

### A.4 Record formats

- **A fixed-length `SEQUENTIAL` file with 10-byte records and a file of 25 bytes**: three reads, all with status `00`. The third returns `CCCCCBBBBB`: the five bytes left in the file, then five bytes of the previous record.
- **A `LINE SEQUENTIAL` file with 8-byte records, reading the line `TWELVECHARS!`**: status `06` with `TWELVECH`. The next read returns `ARS!` with status `00`.
- **`WRITE` of `AB` to a `LINE SEQUENTIAL` record of 10 bytes**: the file holds `AB` and a line feed, with no trailing spaces.
- **`WRITE` of a 3-byte record to a file with `RECORD IS VARYING IN SIZE FROM 1 TO 20 DEPENDING ON`**: the file holds `00 03 00 00 58 59 5a`.

### A.5 The unmodified `LOANBTCH`

`examples/src/LOANBTCH.cbl` and `LOANCALC.cbl`, compiled together with `-x`, with the fixture of the summary written to `build/loans.dat` as two 47-byte records with no separator. It exits with 0 and writes four 60-byte records to `build/debits.dat`. The first one is `SETTLEMENT  20261201`, the date of the run. The other three are the ones in the summary. `build/rejects.dat` is empty.

### A.6 A `PIC 9(5)` counter

`ADD 1 TO WS-HIT`, with `WS-HIT PIC 9(5) VALUE 99999` and no `ON SIZE ERROR`, displays `00000`. The `VERIFY` counters of the in-program copy were declared this way until #42, which made them `PIC 9(9)` and added `ON SIZE ERROR CONTINUE`.

### A.7 The generated forms in the strict dialects

A program written by hand with what phase 1 would generate:

- three `SELECT`s `ASSIGN TO "CBLT000n"` with `ORGANIZATION IS SEQUENTIAL` and a `FILE STATUS`, and their `FD`s with one `PIC X(n)` record;
- the control items for the generated files and the comparison;
- `OPEN`, `READ ... INTO` the program's `FD` record with `AT END`, `WRITE ... FROM`, `CLOSE`;
- the comparison loop: two `READ`s in step, a record comparison, a `PERFORM VARYING` over reference-modified bytes to find the column, and a `STRING` into the description.

`cobc -fsyntax-only -std=D` reports no error and no warning for each of `default`, `cobol85`, `cobol2002`, `cobol2014`, `ibm-strict`, `mf-strict`, `acu-strict` and `rm-strict`, the eight dialects of `tests/dialects/`. This checks syntax only. The program was not run, and the code a generator will emit may differ in detail.

### A.8 A stop inside a performed paragraph, with #36

This experiment ran with the CLI of pull request #36 and the `gnucobol` profile. The synthetic program `RCBATCH` reads `IN-FILE` in a loop and performs `2000-RECORD` for each record. That paragraph adds 1 to `WS-COUNT`, performs `9999-ABEND` when the record starts with `BAD`, and then calls `RCSUBP`, which only does `EXIT PROGRAM`. `9999-ABEND` does `MOVE 16 TO RETURN-CODE` and `STOP RUN`.

The in-program case mocks `IN-FILE` with three records, the second one bad, and then does `RUN`. In production the step would end with 16 after two records.

At commit `82745f4`, the first commit of #36, the case reports:

```
    FAIL  a bad second record ends the step with 16  (3 of 3 asserts)  · internal
          #1 EQNUM: expected [16.000] actual [0.000]
          EXPECT RETURN-CODE TO BE NUMERIC 16
          #2 EQNUM: expected [2.000] actual [3.000]
          EXPECT WS-COUNT TO BE NUMERIC 2
          #3 EQNUM: expected [1.000] actual [2.000]
          VERIFY STOP HAPPENED ONCE
```

At commit `72f2a21`, which gives back the return code of the first stop after `RUN`, the return code passes, and the other two effects remain:

```
    FAIL  a bad second record ends the step with 16  (2 of 3 asserts)  · internal
          #2 EQNUM: expected [2.000] actual [3.000]
          EXPECT WS-COUNT TO BE NUMERIC 2
          #3 EQNUM: expected [1.000] actual [2.000]
          VERIFY STOP HAPPENED ONCE
```

At commit `2e3ec51`, the output is the same.

### A.9 `RETURNING` and `WITH ERROR STATUS`, with #36

The synthetic program `RCRET` ends its main paragraph with `STOP RUN RETURNING 4`. When `WS-MODE` is `B`, it first performs `9999-ABEND`, which does `STOP RUN RETURNING 12`. Compiled on its own with `cobc -x`, it exits with 4.

An in-program suite with two cases does `RUN` and checks `EXPECT RETURN-CODE TO BE NUMERIC 4`, and then `12` with `WS-MODE` set to `B`. With the CLI of #36 at `72f2a21` and the `gnucobol` profile, both fail with `actual [0.000]`. The generated copy saves `RETURN-CODE` into the internal item at each stop, but the `RETURNING` operand is not moved anywhere first.

At commit `2e3ec51` both cases pass. Before saving `RETURN-CODE` into `CBLT-RC-STOP`, the generated copy now does `MOVE 4 TO RETURN-CODE` at the first stop, and `MOVE 12 TO RETURN-CODE` at the second.

A second synthetic program, `RCRET2`, also ends its main paragraph with `STOP RUN RETURNING 4`. When `WS-MODE` is `C`, it first performs `9000-GOBACK`, which does `GOBACK RETURNING 8`. When it is `D`, it performs `9100-ERROR`, which does `STOP RUN WITH ERROR STATUS` with no value. Compiled on its own with `WS-MODE` set to each value, it exits with 8 and with 1. With the CLI of #36 at `2e3ec51`, a suite with one case per mode passes `EXPECT RETURN-CODE TO BE NUMERIC 8` and `EXPECT RETURN-CODE TO BE NUMERIC 1`.

At the same commit, #36's own scenarios pass with `python3 tests/cli/selftest.py RC-RET RC-GOBACK`. Between them they cover:

- `GOBACK GIVING`;
- `WITH NORMAL STATUS` over a return code of 4;
- `RETURNING` with a subscripted item;
- an external suite that never names `RETURN-CODE`, for a program that ends with `GOBACK RETURNING`.

`EXIT PROGRAM RETURNING` and `EXIT PROGRAM GIVING` were not tried.

In the `cobol85` dialect, `cobc -fsyntax-only -std=cobol85` accepts `STOP RUN WITH ERROR STATUS 3`, and the program compiled with `cobc -x -std=cobol85` exits with 3. `GOBACK RETURNING 3` is a syntax error in that dialect.

### A.10 A name with `Ñ`, today

The synthetic program `ENCNAME`, saved as UTF-8, does `MOVE "MUÑOZ" TO WS-NAME` with `WS-NAME PIC X(10)`. An in-program suite, also UTF-8, runs it twice, with the CLI of `main` after #36 and #42 and the `gnucobol` profile:

- `EXPECT WS-NAME TO BE 'MUÑOZ'` passes: the suite and the program carry the same bytes.
- `EXPECT WS-NAME TO BE 'MUNOZ'` fails, and the console shows `actual [MUÃOZ]`. The results file holds the bytes `4D 55 C3 91 4F 5A`, the UTF-8 of `MUÑOZ`, and the CLI decodes them as Latin-1: `C3` becomes `Ã` and `91` a control character.

### A.11 A positional diff and an aligned one

A Python 3.12.8 script on the same machine builds synthetic files of 60-byte records, every record different from the others. The capture is the golden file with its third record removed and one record in the middle changed. `difflib.SequenceMatcher` from the standard library, with `autojunk=False`, aligns them. The positional count compares record *n* with record *n*.

| Records | Differing by position | Differences once aligned | Time to align |
|---|---|---|---|
| 10,000 | 9,998 | 2 (one missing, one changed) | under 0.01 s |
| 100,000 | 99,998 | 2 | 0.07 s |
| 1,000,000 | 999,998 | 2 | 0.98 s |

Files with many identical records, the worst case for `difflib`, were not tried.
