#!/usr/bin/env python3
"""inprog - in-program mode of Cobalto (CBLT).

Generates a copy of the program under test with the tests injected:

  - PROGRAM-ID renamed to the suite id (the original is still compiled
    separately for the suites that do not use in-program mode)
  - the LINKAGE items of the original move to WORKING-STORAGE, so the
    tests can set them; the only LINKAGE is CBLT-CTX
  - at the start of PROCEDURE DIVISION go CBLT-MAIN (which runs the
    cases and does EXIT PROGRAM without touching the original flow),
    CBLT-RESET, CBLT-BEFORE, CBLT-AFTER and one paragraph per case
  - STOP RUN, GOBACK and EXIT PROGRAM of the original end the test
    case, not the process. Reached from RUN, a stop leaves the copy
    with EXIT PROGRAM, which ends every active PERFORM, and the driver
    calls the copy again: it goes on at the paragraph after that RUN
    (CBLT-R-n). The copy then takes a second parameter, CBLT-MORE,
    that tells the driver when the last case has run. A STOP RUN on a
    line of its own in a MOCK CALL or MOCK PARAGRAPH block is one more
    stop of the program: a routine that does not return
  - each mockable point (paragraph, CALL, file statement, EXEC SQL,
    ACCEPT FROM DATE/TIME) is rewritten as
        ADD 1 TO CBLT-HIT(c)
            ON SIZE ERROR CONTINUE
        END-ADD
        EVALUATE CBLT-MODE(m)
            WHEN v  <mock v>
            WHEN OTHER <original statement>
        END-EVALUATE
    with one mode per target, which each case sets and CBLT-RESET
    clears, and one counter per target and operation for VERIFY. A
    counter that reaches 999999999 stays there instead of wrapping.

The body of a mocked paragraph goes into the WHEN OTHER without its
periods; the statements that relied on the period to close get their
END-xxx added. Everything else in the program is copied line by line
as is, with the source map for compilation errors.

Portable coverage: if the generator receives a coverage.Plan, it
merges its inserts (ADD 1 TO CBLT-COV-HIT(n) before each statement and
the CALL to the collector before each EXIT PROGRAM / GOBACK) into every
rewrite, adds the counter table to WORKING-STORAGE and flushes before
the EXIT PROGRAM of CBLT-MAIN. generate_coverage_copy() does the same
on a program without a suite (external mode): the copy keeps the
original PROGRAM-ID and LINKAGE.
"""
import os
import re
import tempfile

from . import coverage as covmod
from .cobolgen import AREA_A, AREA_B, CobolWriter, cut, open_source, width
from .cobparse import Program, ParseError, VERBS, sql_is_declaration, sql_verb
from .dli import DIB_FIELDS, FUNCTIONS, NAMES_SEGMENT, parse_command, parse_pattern, pattern_of
from .dsl import (COUNTER_DIGITS, RC_SAVE, DslError, condition_tokens, gen_expect, lib_call, mock_has_stop,
                  mock_stop_line, suite_uses_return_code)
from .messages import CobaltoError, warn
from .model import (CALL_NO_MOCK_EXPECTED, CALL_NO_MOCK_MESSAGE, DLI_NO_MOCK_EXPECTED, DLI_NO_MOCK_MESSAGE,
                    DLI_STATUS_ACTUAL, DLI_STATUS_EXPECTED, DLI_STATUS_MESSAGE, SQL_NO_MOCK_EXPECTED,
                    SQL_NO_MOCK_MESSAGE)

RC_STOP = "CBLT-RC-STOP"      # RETURN-CODE at the first stop of the case
RESUME = "CBLT-RESUME"        # the RUN in progress: where the copy goes on when it is called again
MORE = "CBLT-MORE"            # "N" when the copy has run its last case (see driver.DRIVER_TEST_AGAIN)
ORIGINAL_END = "CBLT-ORIGINAL-END"   # right after the last statement of the program: where a RUN ends
RUN_MARK = "CBLT-RUN-MARK"    # stands for a RUN in nested_run
FILE_OPS = ("READ", "WRITE", "REWRITE", "DELETE", "START", "OPEN", "CLOSE")
CLOCK_KINDS = ("DATE", "DATE YYYYMMDD", "DAY", "DAY YYYYDDD", "DAY-OF-WEEK", "TIME")
# What a precompiler checks after each SQL statement in the scope of an
# EXEC SQL WHENEVER, in the order the checks are emitted (IBM Db2 SQL
# Reference, WHENEVER statement).
WHENEVER_TESTS = (("SQLERROR", "SQLCODE < 0"),
                  ("NOT FOUND", "SQLCODE = 100"),
                  ("SQLWARNING", 'SQLWARN0 = "W" OR (SQLCODE > 0 AND SQLCODE NOT = 100)'))


def literal_piece(text, room, q):
    """The start of a literal that does not fit in a line, for a line that
    continues it on the next one: (spaces, piece), to write the spaces and
    then the piece in the room left on the line. The compiler takes a line
    that continues a literal up to column 72 as part of it (GnuCOBOL 3.2
    pads a shorter one with spaces, which the literal would gain), so the
    piece ends right at the end of the room. It ends neither inside a
    character, which takes more than one byte outside ASCII, nor right
    after the first quote of a doubled quote: the spaces before it move it
    to the right instead."""
    for shift in range(min(8, room)):
        piece = cut(text, room - shift)
        if width(piece) == room - shift and piece and not (piece.endswith(q) and text[len(piece):len(piece) + 1] == q):
            return " " * shift, piece
    raise ValueError(f"cannot split the literal in {room} columns: {text[:40]}...")


def joined_literal(pc, first, cont, limit):
    """A literal that does not fit in a line of a free-format copy, split
    into literals joined with & (COBOL 2002): a "-" in column 7, the
    continuation of fixed format, is not one in free format. Returns the
    lines: the first starts with first and the others with cont, every one
    but the last ends with &, and the last is left open for the tokens that
    follow. No piece splits a character or a doubled quote, and none is
    empty, so the pieces joined hold the bytes of the literal. pc can carry
    the parentheses that glue() put around the literal. Returns None for a
    literal with a prefix (X, N, Z...): a hexadecimal one cannot be cut at
    any digit, and a Z literal ends in a null byte that a cut would repeat."""
    i = next(k for k, c in enumerate(pc) if c in "\"'")
    head, q = pc[:i], pc[i]
    if head.strip("("):
        return None
    j = i + 1
    while j < len(pc) and not (pc[j] == q and pc[j + 1:j + 2] != q):
        j += 2 if pc[j] == q else 1
    body, tail = pc[i + 1:j], pc[j + 1:]
    units, k = [], 0
    while k < len(body):
        n = 2 if body[k:k + 2] == q + q else 1
        units.append(body[k:k + n])
        k += n
    lines, start = [], first + head
    while True:
        last = start + q + "".join(units) + q + tail
        if width(last) <= limit:
            return lines + [last]
        room = limit - width(start + q + q + " &")
        take = used = 0
        while take < len(units) - 1 and used + width(units[take]) <= room:
            used += width(units[take])
            take += 1
        if take == 0:
            raise ValueError(f"cannot split the literal in {limit} columns: {pc[:40]}...")
        lines.append(start + q + "".join(units[:take]) + q + " &")
        units = units[take:]
        start = cont


# usages whose bytes are not characters: a group with one of them is not
# shown as the actual value of a failure (first_argument)
NOT_DISPLAY = re.compile(r"(?:COMP|COMPUTATIONAL)(?:-[1-6XN])?|BINARY(?:-(?:CHAR|SHORT|LONG|DOUBLE|C-LONG))?|"
                         r"PACKED-DECIMAL|POINTER|INDEX|PROCEDURE-POINTER|FUNCTION-POINTER|NATIONAL|"
                         r"FLOAT-(?:SHORT|LONG|EXTENDED|BINARY-\d+|DECIMAL-\d+)")


class Target:
    def __init__(self, key):
        self.key = key              # ("PARAGRAPH", N) ("CALL", N) ("FILE", N) ("SQL", txt) ("DLI", txt) ("CLOCK", "")
        self.mocks = []             # declared mocks, in order
        self.plain = []             # the mocks with no WHEN (variant = position + 1)
        self.whens = []             # MOCK CALL ... WHEN variants, in the order of the suite (#79)
        self.mode = None            # index into CBLT-MODE if there are mocks with no WHEN
        self.when_flag = None       # index into CBLT-MODE: a WHEN variant is on in the case
        self.counters = {}          # op -> index into CBLT-HIT ("" for paragraph/CALL/SQL/CLOCK)
        self.verify_whens = {}      # VERIFY CALL ... WHEN condition -> index into CBLT-HIT
        self.verify_lines = {}      # VERIFY CALL ... WHEN condition -> line of its first VERIFY
        self.sites = []
        self.pattern = pattern_of(key[1]) if key[0] == "DLI" else None

    @property
    def kind(self):
        return self.key[0]

    @property
    def name(self):
        return self.key[1]


class Site:
    def __init__(self, target, stmt, op, details):
        self.target, self.stmt, self.op, self.details = target, stmt, op, details


class InProgramError(CobaltoError):
    """An error found while rewriting a program for in-program mode or for
    coverage."""


def unknown_indicator_text(found):
    """What a message says of the lines that Program.unknown_indicators
    lists: the first one, and how many more there are."""
    path, no, ind = found[0]
    more = f" (and {len(found) - 1} more line(s))" if len(found) > 1 else ""
    return f"{path}:{no} has {ind} in column 7, which is not an indicator Cobalto knows{more}"


def target_key(kind, name):
    kind = kind.upper()
    if kind == "PARAGRAPH":
        return ("PARAGRAPH", name.upper())
    if kind == "CALL":
        return ("CALL", name.strip("'\"").upper())
    if kind == "FILE" or kind in FILE_OPS:
        return ("FILE", name.upper())
    if kind == "SQL":
        return ("SQL", re.sub(r"\s+", " ", (name or "").strip("'\"")).upper())
    if kind == "DLI":
        return ("DLI", parse_pattern(name).text())
    if kind == "STOP":
        return ("STOP", "")
    return ("CLOCK", "")


def counter_op(kind):
    return "" if kind in ("PARAGRAPH", "CALL", "SQL", "DLI", "CLOCK", "STOP") else None


def is_stop(p, st):
    """STOP RUN, GOBACK or EXIT PROGRAM: in the in-program copy they end
    the case, not the process (part of interface testing)."""
    if st.verb == "GOBACK":
        return True
    if st.verb == "STOP":
        return p.up(st.start + 1) == "RUN"
    return st.verb == "EXIT" and p.up(st.start + 1) == "PROGRAM"


def stop_status(p, st):
    """Token texts of the return code a stop gives back, or None.

    RETURNING x and GIVING x, after STOP RUN, GOBACK or EXIT PROGRAM,
    give back x. [WITH] ERROR [STATUS] [x] and [WITH] NORMAL [STATUS] [x],
    after STOP RUN, give back x, or 1 and 0 when there is no x (what
    GnuCOBOL 3.2 does). Any other phrase gives back nothing."""
    j = st.start + (1 if st.verb == "GOBACK" else 2)
    end = st.end
    while end > j and p.up(end - 1) == ".":
        end -= 1
    if j >= end:
        return None
    if p.up(j) in ("RETURNING", "GIVING"):
        return [p.tokens[k].text for k in range(j + 1, end)] or None
    if st.verb != "STOP":
        return None
    if p.up(j) == "WITH":
        j += 1
    kind = p.up(j) if j < end else None
    if kind not in ("ERROR", "NORMAL"):
        return None
    j += 1
    if j < end and p.up(j) == "STATUS":
        j += 1
    return [p.tokens[k].text for k in range(j, end)] or ["1" if kind == "ERROR" else "0"]


def nested_run(stmts, fmt):
    """The line of the first RUN of a test case that is inside another
    statement of the case (an IF, an inline PERFORM, a READ ... AT END), or
    None. The statements of the case are read with the parser of the
    programs, as the body of a paragraph, with each RUN as a MOVE of a
    mark. A case the parser cannot read is left to the compiler."""
    head = ([">>SOURCE FORMAT FREE"] if fmt == "free" else []) + [
        AREA_A + "IDENTIFICATION DIVISION.", AREA_A + "PROGRAM-ID. CBLTCASE.",
        AREA_A + "PROCEDURE DIVISION.", AREA_A + "CBLT-CASE."]
    body = []
    for _, kind, text in stmts:
        if kind == "COBOL":
            body.append(text)
        elif kind == "RUN":
            body.append(AREA_B + f"MOVE {RUN_MARK} TO {RUN_MARK}")
        else:
            body.append(AREA_B + "CONTINUE")
    fd, path = tempfile.mkstemp(suffix=".cbl")
    os.close(fd)
    try:
        with open_source(path, "w") as fh:
            fh.write("\n".join(head + body + [AREA_B + "."]) + "\n")
        try:
            p = Program(path)
        except ParseError:
            return None
    finally:
        os.remove(path)
    for st in p.statements:
        if st.verb == "MOVE" and p.up(st.start + 1) == RUN_MARK:
            if any(o.start < st.start < o.end for o in p.statements):
                return stmts[st.line - len(head) - 1][0]
    return None


def entry_name(p):
    """Paragraph or section where the original flow enters; it is what
    RUN executes and what the classification considers 'the entry'."""
    T = p.tokens
    b = p.body_begin
    if b is None or p.procedure_end is None or b >= p.procedure_end:
        return None
    starts_with_header = (T[b].kind in ("word", "num") and (p.up(b + 1) == "." or p.up(b + 1) == "SECTION")
                          and p.up(b) not in VERBS)
    if starts_with_header:
        return T[b].up
    return "CBLT-ORIGINAL" if p.has_sections else "CBLT-ORIGINAL-MAIN"


def words_of(text):
    """COBOL words of a line, without literals, in uppercase."""
    text = re.sub(r"""'(?:[^']|'')*'|"(?:[^"]|"")*\"""", " ", text)
    return [w.upper() for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9-]*", text)]


def program_uses_return_code(prog):
    """Whether the program names the RETURN-CODE special register (an
    extension to COBOL 85) anywhere in its code or its copybooks."""
    return any(t.kind == "word" and t.up == "RETURN-CODE" for t in prog.tokens)


def classify_cases(suite, prog, entry):
    """What each case looks at. "interface" if it only touches the boundary of
    the program (LINKAGE, file records, CALL, clock, STOP, RETURN-CODE, its own fields);
    "internal" if it executes a paragraph that is not the entry, mocks a
    paragraph, counts a paragraph, or uses a field of the program's
    WORKING-STORAGE outside a MOCK. BEFORE-EACH and AFTER-EACH do not count.
    Sets on each case c.kind and c.reasons: up to four
    {"construct", "line"} that make it internal."""
    # an item with no name (an implicit FILLER) cannot be named by a case
    named = [it for it in prog.data_items if it.name]
    ws = {it.name.upper() for it in named if it.section == "WORKING-STORAGE"}
    ws -= {it.name.upper() for it in named if it.section != "WORKING-STORAGE"}
    paras = {pg.name for pg in prog.paragraphs}
    for c in suite.cases:
        reasons = []

        def because(construct, line):
            reasons.append({"construct": construct, "line": line})

        for n, kind, text in c.stmts:
            if kind == "MOCK":
                if text.kind == "PARAGRAPH":
                    because(f"MOCK PARAGRAPH {text.name}", n)
            elif kind == "VERIFY":
                if text.kind.upper() == "PARAGRAPH":
                    because(f"VERIFY PARAGRAPH {text.name}", n)
            elif kind == "RUN":
                continue
            else:
                words = words_of(text)
                if kind == "COBOL":
                    for i, w in enumerate(words):
                        if w == "PERFORM" and i + 1 < len(words) and words[i + 1] in paras \
                                and words[i + 1] != entry:
                            because(f"PERFORM {words[i + 1]}", n)
                        elif w == "THRU" and i + 1 < len(words) and words[i + 1] in paras:
                            because(f"PERFORM THRU {words[i + 1]}", n)
                hit = [w for w in words if w in ws]
                if hit:
                    because(f"{'EXPECT' if kind == 'EXPECT' else words[0] if words else '?'} {hit[0]}", n)
        c.kind = "internal" if reasons else "interface"
        c.reasons = reasons[:4]


# ---------------------------------------------------------------- generator
class Generator:
    def __init__(self, suite, prog, exec_sql="precompiler", exec_dli="translator"):
        self.s, self.p = suite, prog
        # "mock": there is no precompiler, so no EXEC SQL is left in the copy
        # (see collect_sql_stubs and emit_sql)
        self.stub = exec_sql == "mock"
        self.dli_stub = exec_dli == "mock"    # the same for EXEC DLI
        self.has_dli = bool(prog.dli_sites())
        self.dli_no_mock = False    # a command jumps to CBLT-DLI-NO-MOCK
        self.sql_checks = {}        # token idx of an SQL statement -> [(test, label, origin)] of WHENEVER
        self.sql_no_mock = False    # an SQL statement jumps to CBLT-SQL-NO-MOCK
        self.call_no_mock = False   # a CALL with WHEN variants jumps to CBLT-CALL-NO-MOCK
        self.data_names = {it.name for it in prog.data_items if it.name}
        self.w = CobolWriter(limit=72 if prog.fmt == "fixed" else 250)
        # RETURN-CODE survives Cobalto's own CALLs, and is zero at the start
        # of each case and when the suite returns, only when someone uses it
        self.keep_rc = self.w.keep_rc = program_uses_return_code(prog) or (
            suite is not None and suite_uses_return_code(suite))
        self.targets = {}
        self.sites_by_start = {}
        self.mocked_ranges = []     # (start, end) of statements rewritten with EVALUATE
        self.para_sites = {}        # header token idx -> Target
        self.nmodes = self.ncounters = 0
        self.last_line = 0
        self.cov = None             # coverage.Plan (portable coverage) or None
        self.guard_open = {}        # token idx -> ["IF CBLT-NOT-STOPPED"]: statements that follow a STOP
        self.guard_close = {}       # token idx (the period or the next statement) -> ["END-IF"]
        self.entry = None           # name of the entry paragraph or section of the original flow
        # True when a RUN can reach a stop: the stop then leaves the copy with
        # EXIT PROGRAM, and the driver calls it again to go on after the RUN
        self.resumable = False
        self.resume_points = 0      # RUNs emitted so far: each one has a paragraph CBLT-R-n after it

    # ------------------------------------------------------ targets
    def target(self, key):
        if key not in self.targets:
            self.targets[key] = Target(key)
        return self.targets[key]

    def collect(self):
        s, p = self.s, self.p
        for m in s.mocks:
            t = self.target(target_key(m.kind, m.name))
            t.mocks.append(m)
            if m.cond is None:
                t.plain.append(m)
                m.variant = len(t.plain)
            else:
                t.whens.append(m)
            m.target = t
        for v in s.verifies:
            t = self.target(target_key(v.kind, v.name))
            v.target = t
            v.op = "" if t.kind in ("PARAGRAPH", "CALL", "SQL", "DLI", "CLOCK", "STOP") else v.kind.upper()
            if v.cond is not None and v.cond not in t.verify_whens:
                t.verify_whens[v.cond] = None
                t.verify_lines[v.cond] = v.line
        # STOP RUN / GOBACK / EXIT PROGRAM of the original flow: always
        # rewritten (they end the case), whether or not there is a VERIFY STOP
        stops = [st for st in p.statements if p.body_begin is not None
                 and p.body_begin <= st.start < p.procedure_end and is_stop(p, st)]
        # and those of the DECLARATIVES, such as the GOBACK of an I/O error
        # procedure: a stop of the program like any other (#85)
        decl_stops = [st for st in p.decl_statements if is_stop(p, st)]
        stops += decl_stops
        # a MOCK CALL or MOCK PARAGRAPH with a STOP RUN of its own ends the
        # program where the mocked CALL or paragraph is: one more stop (#81)
        stopping = [m for m in s.mocks if mock_has_stop(m)]
        if stops or stopping:
            self.target(("STOP", ""))
        runs = [c for c in s.cases if not c.ignored and any(kind == "RUN" for _, kind, _ in c.stmts)]
        self.resumable = bool(stops or stopping) and bool(runs)
        if self.resumable:
            for c in runs:
                line = nested_run(c.stmts, p.fmt)
                if line is not None:
                    raise DslError(line, "RUN inside another statement of the test case (an IF, an inline "
                                         "PERFORM, a statement with no END-xxx above it): the program can "
                                         "stop, and the test case goes on after RUN from a paragraph of its "
                                         "own, which cannot be inside a statement. Write RUN at the top "
                                         "level of the test case")
        # sites per target
        for t in self.targets.values():
            if t.kind == "PARAGRAPH":
                para = p.paragraph(t.name)
                if para is None or para.is_section:
                    raise InProgramError("E401", name=t.name, program=p.program_id)
                for st in p.statements_in(para.body_start, para.body_end):
                    if st.verb == "NEXT" or any(p.up(j) == "NEXT" and p.up(j + 1) == "SENTENCE"
                                                for j in range(st.start, st.end)):
                        if t.mocks:
                            raise InProgramError("E405", name=t.name, program=p.program_id)
                t.sites.append(Site(t, para, "", {}))
                self.para_sites[para.header] = t
            elif t.kind == "CALL":
                for st in p.statements:
                    if st.verb == "CALL":
                        txt, lit = p.call_target(st)
                        if lit and p.up(p.call_target_at(st) + 1) == "&":
                            # CALL "LOOK" & "UP": the name would be matched by its first literal
                            f, n = self.origin(st.line)
                            raise InProgramError("E406", program=p.program_id,
                                                 detail=f"the CALL at {os.path.basename(f)}:{n} joins the name of "
                                                        f"the program it calls with &, so MOCK CALL and VERIFY "
                                                        f"CALL cannot match it: write the name as one literal")
                        if txt.strip("'\"").upper() == t.name:
                            t.sites.append(Site(t, st, "", {"literal": lit}))
                if not t.sites:
                    raise InProgramError("E402", name=t.name, program=p.program_id)
            elif t.kind == "FILE":
                if t.name not in p.files:
                    raise InProgramError("E403", name=t.name, program=p.program_id)
                for st, f, op, det in p.file_sites():
                    if op in ("OPEN", "CLOSE"):
                        if any(fn == t.name for _, fn in det["items"]):
                            t.sites.append(Site(t, st, op, det))
                    elif f == t.name:
                        t.sites.append(Site(t, st, op, det))
                # a SORT or MERGE with USING or GIVING opens the real file itself:
                # neither the MOCK FILE nor a VERIFY reaches it
                sorted_at = [(st, ph) for st, ph, f in p.sort_files() if f == t.name]
                if sorted_at:
                    st, ph = sorted_at[0]
                    path, line = p.origin_of_line(st.line)
                    warn("W312", suite=s.id, file=t.name, phrase=ph, verb=st.verb, where=f"{path}:{line}")
                elif t.mocks and not t.sites:
                    warn("W304", kind=f"input-output ({t.name})", program=p.program_id)
            elif t.kind == "SQL":
                want = re.sub(r"\s+", "", t.name)
                for st, text in p.sql_sites():
                    if sql_is_declaration(text):
                        continue    # DECLARE, INCLUDE, WHENEVER...: nothing executes there
                    if not want or want in re.sub(r"\s+", "", text).upper():
                        t.sites.append(Site(t, st, "", {"text": text}))
                if not t.sites:
                    warn("W304", kind="EXEC SQL", program=p.program_id)
            elif t.kind == "DLI":
                for st, text in p.dli_sites():
                    if t.pattern.covers(parse_command(text)):
                        t.sites.append(Site(t, st, "", {"text": text}))
                if not t.sites:
                    warn("W304", kind=f"EXEC DLI ({t.name})" if t.name else "EXEC DLI", program=p.program_id)
            elif t.kind == "CLOCK":
                for st, kind, tgt in p.clock_sites():
                    t.sites.append(Site(t, st, kind, {"target": tgt}))
                if not t.sites:
                    warn("W304", kind="ACCEPT FROM DATE/TIME/DAY", program=p.program_id)
            elif t.kind == "STOP":
                for st in stops:
                    t.sites.append(Site(t, st, "", {}))
                if not t.sites and not stopping:
                    warn("W304", kind="STOP RUN / GOBACK / EXIT PROGRAM", program=p.program_id)
        # the CALLs that a mock can end the program at are guarded as stops;
        # a mocked paragraph that stops has nothing after it in its own body
        mocked_stops = [site.stmt for t in self.targets.values() if t.kind == "CALL"
                        and any(mock_has_stop(m) for m in t.mocks) for site in t.sites]
        # a stop in DECLARATIVES ends the program at the file statement whose
        # error ran it, and the runtime goes back to the statement after it:
        # every file statement is guarded as a stop. It is too when a PERFORM
        # or a GO TO in DECLARATIVES reaches a paragraph of the body and the
        # program has a stop, which may then run from the declarative
        # (GnuCOBOL 3.2.0 accepts such a PERFORM with a warning in its default
        # dialect). Guarding a file statement that no USE names costs
        # nothing, since the guard acts only after a stop
        body_names = {pg.name for pg in p.paragraphs}
        to_body = [st for st in p.decl_statements if st.verb in ("PERFORM", "GO")
                   and any(p.up(k) in body_names for k in range(st.start + 1, st.end))]
        file_stops = []
        if decl_stops or (to_body and (stops or stopping)):
            file_stops = [st for st, _, _, _ in p.file_sites()]
            file_stops += [st for st in p.statements if st.verb in ("SORT", "MERGE")]
        self.collect_guards(stops + mocked_stops + file_stops)
        # modes and counters
        for t in self.targets.values():
            if t.plain:
                self.nmodes += 1
                t.mode = self.nmodes
            # each WHEN variant is turned on by itself, and a flag says that
            # one of them is: a CALL that none matches then fails the case
            for m in t.whens:
                self.nmodes += 1
                m.slot = self.nmodes
            if t.whens:
                self.nmodes += 1
                t.when_flag = self.nmodes
            ops = {s.op for s in t.sites} if t.kind == "FILE" else {""}
            for v in self.s.verifies:
                if v.target is t and v.op not in ops:
                    raise InProgramError("E403", name=f"{v.kind} {t.name}", program=p.program_id)
            for op in sorted(ops):
                self.ncounters += 1
                t.counters[op] = self.ncounters
            for m in t.whens:
                self.ncounters += 1
                m.counter = self.ncounters
            for cond in t.verify_whens:
                self.ncounters += 1
                t.verify_whens[cond] = self.ncounters
            for site in t.sites:
                if t.kind != "PARAGRAPH":
                    self.sites_by_start.setdefault(site.stmt.start, []).append(site)
                    if t.mocks:
                        self.mocked_ranges.append((site.stmt.start, site.stmt.end))
        if self.stub:
            self.collect_sql_stubs()
        if self.dli_stub:
            self.collect_dli_stubs()
        # an ENTRY of the original gives the program one more name to be
        # called by, with USING items that have to be in LINKAGE. The copy
        # has those items in WORKING-STORAGE, and the original, compiled
        # as written, already defines that name: in the copy the statement
        # does nothing, which is what an ENTRY does when the flow reaches it
        for st in p.statements:
            if st.verb == "ENTRY" and st.start not in self.sites_by_start:
                self.sites_by_start[st.start] = [Site(None, st, "", {})]

    def refuse_in_declaratives(self, interface, tool):
        """The copy keeps the DECLARATIVES as written, and p.statements does
        not have their statements: an EXEC there would reach the compiler."""
        p = self.p
        if p.declaratives:
            d0, d1 = p.declaratives
            at = next((j for j in range(d0, d1) if p.up(j) == "EXEC" and p.up(j + 1) == interface), None)
            if at is not None:
                f, n = self.origin(p.tokens[at].line)
                raise InProgramError("E406", program=p.program_id,
                                     detail=f"EXEC {interface} inside DECLARATIVES ({os.path.basename(f)}:{n}) is not "
                                            f"supported without a {tool}")

    def collect_sql_stubs(self):
        """Without a precompiler every EXEC SQL of the PROCEDURE DIVISION is
        a site, mocked or not: no EXEC SQL is left in the copy. Along the way
        it follows EXEC SQL WHENEVER as a precompiler does, by position in
        the source: each statement gets the checks of the last WHENEVER of
        each condition above it."""
        p = self.p
        self.refuse_in_declaratives("SQL", "precompiler")
        active = {}
        for st, text in sorted(p.sql_sites(), key=lambda x: x[0].start):
            if sql_verb(text) == "WHENEVER":
                cond, label = self.parse_whenever(st, text)
                active[cond] = (label, self.origin(st.line))
            elif not sql_is_declaration(text):
                self.sql_checks[st.start] = [(test, active[c][0], active[c][1]) for c, test in WHENEVER_TESTS
                                             if c in active and active[c][0]]
            if st.start not in self.sites_by_start:
                self.sites_by_start[st.start] = [Site(None, st, "", {"text": text})]
            self.mocked_ranges.append((st.start, st.end))

    def collect_dli_stubs(self):
        """Without a translator every EXEC DLI of the PROCEDURE DIVISION is
        a site, mocked or not: no EXEC DLI is left in the copy."""
        p = self.p
        self.refuse_in_declaratives("DLI", "translator")
        for st, text in p.dli_sites():
            command = parse_command(text)
            f, n = self.origin(st.line)
            where = f"{os.path.basename(f)}:{n}"
            if command.function not in FUNCTIONS:
                raise InProgramError("E406", program=p.program_id,
                                     detail=f"EXEC DLI {command.function} ({where}): without a translator only "
                                            f"{', '.join(FUNCTIONS)} can be mocked")
            unknown = command.unknown_option()
            if unknown:
                raise InProgramError("E406", program=p.program_id,
                                     detail=f"EXEC DLI {command.function} ({where}): the option {unknown} is not "
                                            f"supported without a translator")
            if st.start not in self.sites_by_start:
                self.sites_by_start[st.start] = [Site(None, st, "", {"text": text})]
            self.mocked_ranges.append((st.start, st.end))

    def parse_whenever(self, st, text):
        """(condition, label or None for CONTINUE) of an EXEC SQL WHENEVER."""
        m = re.match(r"^WHENEVER\s+(SQLERROR|SQLWARNING|NOT\s+FOUND)\s+"
                     r"(?:CONTINUE|GO\s*TO\s+(?::\s*)?([A-Za-z0-9][A-Za-z0-9-]*))\s*$", text.strip(), re.I)
        if not m:
            f, n = self.origin(st.line)
            raise InProgramError("E406", program=self.p.program_id,
                                 detail=f"EXEC SQL {' '.join(text.split())} ({os.path.basename(f)}:{n}): without "
                                        f"a precompiler only WHENEVER ... CONTINUE and WHENEVER ... GO TO are supported")
        return " ".join(m.group(1).upper().split()), (m.group(2).upper() if m.group(2) else None)

    def collect_guards(self, stops):
        """After a rewritten STOP, the top-level statements that follow
        in the same paragraph, of the body or of the DECLARATIVES, run
        only if it did not stop:
        IF CBLT-NOT-STOPPED ... END-IF. The guard is for a stop that a
        test case reaches with a PERFORM of its own: what follows in the
        paragraphs that did the PERFORM is not guarded (documented
        limit). A stop reached from RUN does not need it: it leaves the
        copy (emit_site)."""
        p = self.p
        paragraphs = [(para, p.statements) for para in p.paragraphs]
        paragraphs += [(para, p.decl_statements) for para in p.decl_paragraphs]
        for para, statements in paragraphs:
            inside = [st for st in stops if para.body_start <= st.start < para.body_end]
            if not inside:
                continue
            top, last_end = [], -1
            within = [st for st in statements if st.start >= para.body_start and st.end <= para.body_end]
            for st in sorted(within, key=lambda s: s.start):
                if st.start >= last_end:
                    top.append(st)
                    last_end = st.end
            first_stop = min(st.start for st in inside)
            holder = next((st for st in top if st.start <= first_stop < st.end), None)
            if holder is None:
                continue
            for st in top:
                if st.start >= holder.end:
                    self.guard_open.setdefault(st.start, []).append("IF CBLT-NOT-STOPPED")
                    self.guard_close.setdefault(st.end, []).append("END-IF")

    def entry_name(self):
        return entry_name(self.p)

    # ------------------------------------------------------ utilities
    def origin(self, no):
        return self.p.origin_of_line(no)

    def emit_line(self, no):
        ln = self.p.line_by_no[no]
        text = ln.text
        if self.p.fmt == "fixed" and width(text) > 72:
            # what the compiler reads of the line: its first 72 bytes
            text = cut(text, 72).rstrip()
        self.w.raw(text, ln.origin)

    def emit_noncode(self, upto):
        for no in range(self.last_line + 1, upto):
            ln = self.p.line_by_no.get(no)
            if ln is not None and ln.kind in ("comment", "blank", "directive"):
                self.emit_line(no)
        self.last_line = max(self.last_line, upto - 1)

    def indent_of(self, tok, mid=False):
        col = tok.col
        first = self.p.first_tok_of_line.get(tok.line)
        if first is not None:
            col = self.p.tokens[first].col
        ln = self.p.line_by_no.get(tok.line)
        if ln is not None:
            # token columns are positions in the text; the compiler counts
            # bytes, and a sequence area outside ASCII takes more than six
            col = width(ln.text[:col - 1]) + 1
        if self.p.fmt == "fixed":
            col = max(col, 8)
        return " " * (col - 1 + (4 if mid else 0))

    @staticmethod
    def glue(pieces):
        """Glues parentheses and colons to their neighbors so that
        splitting by token does not leave 'X( 1 : 2 )' or ': HOST-VAR'."""
        out = []
        glue_next = False
        for pc in pieces:
            if out and (pc in (")", ":") or glue_next):
                out[-1] += pc
            else:
                out.append(pc)
            glue_next = pc in ("(", ":")
        return out

    def emit_pieces(self, indent, pieces, origin):
        limit = self.w.limit
        cont = indent + "    "
        line = indent
        for pc in self.glue(pieces):
            sep = "" if line in (indent, cont) else " "
            if width(line + sep + pc) <= limit:
                line += sep + pc
                continue
            if line not in (indent, cont):
                self.w.raw(line, origin)
            line = cont
            if width(line + pc) <= limit:
                line += pc
                continue
            if (pc[0] in "\"'" or (len(pc) > 1 and pc[1] in "\"'")) and self.p.fmt == "free":
                lines = joined_literal(pc, line, cont, limit)
                if lines is None:
                    where = f"{os.path.basename(origin[0])}:{origin[1]}" if origin else "?"
                    raise InProgramError(
                        "E406", program=self.p.program_id,
                        detail=f"the literal {pc[:20]}... in the statement at {where} does not fit in a line of "
                               f"the free-format copy ({limit} columns), and Cobalto splits only a literal without "
                               f"a prefix such as X, N or Z: split it with & in the program")
                for text in lines[:-1]:
                    self.w.raw(text, origin)
                line = lines[-1]
                continue
            if pc[0] in "\"'" or (len(pc) > 1 and pc[1] in "\"'"):
                q = pc[0] if pc[0] in "\"'" else pc[1]
                pad, chunk = literal_piece(pc, limit - width(line), q)
                self.w.raw(line + pad + chunk, origin)
                rest = pc[len(chunk):]
                while rest:
                    pre = "      -    "
                    if width(pre + q + rest) <= limit:
                        pad, chunk = "", rest
                    else:
                        pad, chunk = literal_piece(rest, limit - width(pre) - 1, q)
                    rest = rest[len(chunk):]
                    self.w.raw(pre + pad + q + chunk, origin)
                line = cont
                continue
            raise DslError(origin[1] if origin else "?", f"does not fit in {limit} columns: {pc[:40]}...")
        if line not in (indent, cont):
            self.w.raw(line, origin)

    def emit_fragment(self, indent, k, m, drop_periods, origin):
        """Re-emits the tokens [k, m) of a single line keeping the original
        spacing (it matters in EXEC SQL, :HOST-VAR, X(1:2)). If it does not
        fit in the width, falls back to emit_pieces, which splits by token."""
        T = self.p.tokens
        ln = self.p.line_by_no[T[k].line]
        if all(T[x].end_line == T[x].line for x in range(k, m)):
            out, prev = "", None
            for x in range(k, m):
                if prev is not None:
                    out += ln.text[prev:T[x].col - 1]
                out += "" if (drop_periods and T[x].up == ".") else T[x].text
                prev = T[x].end_col
            out = out.strip()
            if not out:
                return
            base = indent if len(indent) < 11 else indent[:11]
            for ind in (indent, self.indent_of(T[k]), base):
                if width(ind + out) <= self.w.limit:
                    self.w.raw(ind + out, origin)
                    return
        pieces = [T[x].text for x in range(k, m) if not (drop_periods and T[x].up == ".")]
        if pieces:
            self.emit_pieces(indent, pieces, origin)

    def terminator_inserts(self, start, end):
        """idx -> [END-xxx] to insert before that token, for the
        statements of [start, end) that rely on the period. Those that
        live inside a mocked statement are skipped (its WHEN OTHER
        rewrites them on its own), except [start, end) itself."""
        ins = {}
        inner = [(a, b) for a, b in self.mocked_ranges if start <= a and b <= end and (a, b) != (start, end)]
        for st in sorted(self.p.statements_in(start, end), key=lambda s: -s.start):
            if any(a <= st.start and st.end <= b for a, b in inner):
                continue
            if st.needs_terminator():
                ins.setdefault(st.end, []).append(st.terminator())
        return ins

    def merge_inserts(self, inserts, i, j, skip):
        """Terminators requested by the caller + STOP guards + coverage
        counters of the range [i, j), in that order at each index (the
        END-IF of a statement goes before the IF and the counter of the
        next one). At skip (the original statement inside its own WHEN
        OTHER) the guard and the counter were already emitted before the
        EVALUATE."""
        out = {k: list(v) for k, v in (inserts or {}).items()}
        for src in (self.guard_close, self.guard_open, self.cov.inserts if self.cov is not None else {}):
            for k, v in src.items():
                if i <= k < j and k != skip:
                    out.setdefault(k, []).extend(v)
        return out

    # ------------------------------------------------------ rewriting
    def emit_range(self, i, j, drop_periods=False, inserts=None, indent=0, skip=None):
        """Copies the tokens [i, j), rewriting mocked paragraphs and
        statements. skip: index of a site that must not be rewritten (the
        original statement inside its own WHEN OTHER)."""
        T = self.p.tokens
        inserts = self.merge_inserts(inserts, i, j, skip)
        k = i
        while k < j:
            t = T[k]
            self.emit_noncode(t.line)
            if k in inserts:
                for txt in inserts[k]:
                    self.w.b(txt, self.origin(t.line), indent)
                if t.up == "." and not drop_periods:
                    # the period of the statement also closes what was inserted (guard END-IF)
                    self.w.lines[-1] += "."
                    k += 1
                    self.last_line = t.end_line
                    continue
            tgt = self.para_sites.get(k)
            if tgt is not None:
                para = tgt.sites[0].stmt
                if para.body_end <= j:
                    self.emit_para(tgt, para, indent)
                    k = para.body_end
                    self.last_line = T[k - 1].end_line
                    continue
            sites = self.sites_by_start.get(k) if k != skip else None
            if sites and sites[0].stmt.end <= j:
                self.emit_site(sites, indent)
                k = sites[0].stmt.end
                if k < j and k in inserts and T[k].up == ".":
                    # guards that close on the period of the rewritten statement
                    for txt in inserts.pop(k):
                        self.w.b(txt, self.origin(T[k].line), indent)
                if k < j and T[k].up == ".":
                    if not drop_periods:
                        self.w.lines[-1] += "."
                    k += 1
                self.last_line = T[k - 1].end_line
                continue
            first = self.p.first_tok_of_line.get(t.line)
            m, L = k, t.line
            while m < j and T[m].line <= L:
                if m > k and ((m in self.sites_by_start and m != skip) or m in self.para_sites or m in inserts):
                    break
                L = max(L, T[m].end_line)
                m += 1
            whole = m >= len(T) or T[m].line > L
            has_period = any(T[x].up == "." for x in range(k, m))
            if first == k and whole and indent == 0 and not (drop_periods and has_period):
                for no in range(t.line, L + 1):
                    self.emit_line(no)
            elif m > k:
                self.emit_fragment(self.indent_of(t, mid=(first != k)) + " " * indent, k, m,
                                   drop_periods, self.origin(t.line))
            k = m
            self.last_line = L

    def emit_hit(self, c, origin, indent=0):
        """Counts one hit for VERIFY. ON SIZE ERROR keeps a full counter
        at its largest value instead of wrapping it to zero; a VERIFY
        count is at most one below that value (dsl.MAX_VERIFY_COUNT), so
        a full counter fails every VERIFY it could otherwise pass."""
        w = self.w
        w.b(f"ADD 1 TO CBLT-HIT({c})", origin, indent)
        w.b("ON SIZE ERROR CONTINUE", origin, indent + 4)
        w.b("END-ADD", origin, indent)

    def emit_para(self, tgt, para, indent):
        p, w = self.p, self.w
        o = self.origin(para.line)
        w.a(f"{para.name}.", o)
        c = tgt.counters[""]
        self.emit_hit(c, o)
        self.last_line = p.tokens[para.header + 1].end_line
        if not tgt.mocks:
            # VERIFY only: count and leave the body as is
            w.lines[-1] += "."
            self.emit_range(para.body_start, para.body_end)
            return
        w.b(f"EVALUATE CBLT-MODE({tgt.mode})", o)
        for m in tgt.mocks:
            w.b(f"WHEN {m.variant}", o)
            self.emit_dsl_body(m.body, m.line, 4, stops=True)
        w.b("WHEN OTHER", o)
        stmts = p.statements_in(para.body_start, para.body_end)
        if not stmts or (len(stmts) == 1 and stmts[0].verb == "EXIT" and stmts[0].end - stmts[0].start == 1):
            w.b("CONTINUE", o, 4)
        else:
            self.emit_range(para.body_start, para.body_end, drop_periods=True,
                            inserts=self.terminator_inserts(para.body_start, para.body_end), indent=4)
        w.b("END-EVALUATE.", o)

    def emit_dsl_body(self, body, line, indent, stops=False):
        """COBOL/EXPECT lines of a MOCK, without periods (they go inside
        an EVALUATE). With stops, the block of a MOCK CALL or MOCK
        PARAGRAPH, a STOP RUN on a line of its own becomes a stop of the
        program: the routine the block stands for does not return (#81)."""
        f = self.s.file
        if not body:
            self.w.b("CONTINUE", (f, line), indent)
            return
        for n, kind, text in body:
            if kind == "EXPECT":
                gen_expect(self.w, (f, n), text)
            elif stops and mock_stop_line(text):
                o = (f, n)
                # at the column of the STOP RUN, so the block reads as written
                col = max(indent, min(len(text) - len(text.lstrip(" ")) - len(AREA_B), 24))
                self.emit_hit(self.targets[("STOP", "")].counters[""], o, col)
                self.emit_stop(o, col)
            else:
                t = text.rstrip()
                if t.endswith(".") and t.count('"') % 2 == 0 and t.count("'") % 2 == 0:
                    t = t[:-1]
                self.w.raw(t, (f, n))

    def phrase_body(self, st, names):
        """Range (start, end) of the body of the first phrase with that name."""
        for name, _, b0, b1 in st.phrases:
            if name in names:
                return b0, b1
        return None

    def emit_phrase_body(self, st, names, indent):
        rng = self.phrase_body(st, names)
        if rng and rng[1] > rng[0]:
            self.emit_range(rng[0], rng[1], drop_periods=True,
                            inserts=self.terminator_inserts(rng[0], rng[1]), indent=indent)
            return True
        return False

    def emit_original(self, st, indent):
        """The original statement inside its WHEN OTHER: without the
        period and with the END-xxx it was missing."""
        ins = self.terminator_inserts(st.start, st.end)
        self.emit_range(st.start, st.end, drop_periods=True, inserts=ins, indent=indent, skip=st.start)
        if st.end in ins:
            for txt in ins[st.end]:
                self.w.b(txt, self.origin(st.end_line), indent)

    def emit_site(self, sites, indent):
        p, w = self.p, self.w
        st = sites[0].stmt
        o = self.origin(st.line)
        if st.verb == "EXEC" and p.up(st.start + 1) == "DLI":
            self.emit_dli(sites, st, indent)
            return
        if st.verb == "EXEC":
            self.emit_sql(sites, st, indent)
            return
        if st.verb in ("OPEN", "CLOSE"):
            self.emit_open_close(sites, st, indent)
            return
        if st.verb == "ENTRY":
            w.b("CONTINUE", o, indent)
            return
        site = sites[0]
        tgt = site.target
        c = tgt.counters[site.op if tgt.kind == "FILE" else ""]
        self.emit_hit(c, o, indent)
        if tgt.kind == "STOP":
            # STOP RUN / GOBACK / EXIT PROGRAM of the original: ends the case, not the process
            self.emit_stop(o, indent, stop_status(p, st))
            return
        if tgt.verify_whens:
            self.emit_verify_whens(tgt, indent)
        if not tgt.mocks:
            # VERIFY only: count and copy the statement as is
            self.emit_range(st.start, st.end, indent=indent, skip=st.start)
            return
        if tgt.whens:
            self.emit_when_site(tgt, site, st, c, indent)
            return
        w.b(f"EVALUATE CBLT-MODE({tgt.mode})", o, indent)
        for m in tgt.mocks:
            if tgt.kind == "CLOCK" and site.op not in m.clock:
                continue
            w.b(f"WHEN {m.variant}", o, indent)
            self.emit_variant(m, site, st, c, indent + 4)
        w.b("WHEN OTHER", o, indent)
        self.emit_original(st, indent + 4)
        w.b("END-EVALUATE", o, indent)

    def condition(self, head, cond, origin, indent):
        """head (a list of words) and then (cond), a WHEN condition of the
        suite, split by token within the columns of the copy, as the
        statements of the program are. The origin is the line of the suite,
        so a compile error in the condition points at the .cblt."""
        self.emit_pieces(AREA_B + " " * indent, head + ["("] + condition_tokens(cond) + [")"], origin)

    def emit_verify_whens(self, tgt, indent):
        """VERIFY CALL ... WHEN: each condition counts the calls in which it
        holds, before any mock runs, whether or not a mock answers them."""
        w = self.w
        for cond, k in tgt.verify_whens.items():
            o = (self.s.file, tgt.verify_lines[cond])
            self.condition(["IF"], cond, o, indent)
            self.emit_hit(k, o, indent + 4)
            w.b("END-IF", o, indent)

    def emit_when_site(self, tgt, site, st, c, indent):
        """A CALL with MOCK CALL ... WHEN variants (#79). The variants that
        are on are tried in the order of the suite, and the first whose
        condition holds answers the call, with its own CBLT-CALL-COUNT. A
        MOCK CALL with no WHEN that is on answers the calls that none of
        them matched. With none, the call fails the case and ends it, as an
        SQL statement with no mock does (CBLT-W314)."""
        w = self.w
        o = self.origin(st.line)
        w.b("EVALUATE TRUE", o, indent)
        for m in tgt.whens:
            mo = (self.s.file, m.line)
            self.condition(["WHEN", f"CBLT-MODE({m.slot})", "=", "1", "AND"], m.cond, mo, indent)
            self.emit_hit(m.counter, mo, indent + 4)
            self.emit_call_answer(m, st, m.counter, indent + 4)
        for m in tgt.plain:
            w.b(f"WHEN CBLT-MODE({tgt.mode}) = {m.variant}", o, indent)
            self.emit_variant(m, site, st, c, indent + 4)
        w.b(f"WHEN CBLT-MODE({tgt.when_flag}) = 1", o, indent)
        self.emit_call_no_mock(st, indent + 4)
        w.b("WHEN OTHER", o, indent)
        self.emit_original(st, indent + 4)
        w.b("END-EVALUATE", o, indent)

    def first_argument(self, st):
        """The first argument of a CALL, when it is a data name that a MOVE
        to an alphanumeric field takes in every dialect: a group, or an item
        with a picture of only X and A. None otherwise (a literal, BY VALUE,
        ADDRESS OF, a qualified or subscripted name, a numeric item)."""
        p = self.p
        j = next((k for k in range(st.start, st.end) if p.up(k) == "USING"), None)
        if j is None:
            return None
        j += 1
        while j < st.end and p.up(j) in ("BY", "REFERENCE", "CONTENT"):
            j += 1
        if j >= st.end or p.kind(j) != "word" or p.up(j) in ("VALUE", "ADDRESS", "LENGTH", "OMITTED"):
            return None
        if j + 1 < st.end and p.up(j + 1) in ("OF", "IN", "("):
            return None
        name = p.up(j)
        items = [it for it in p.data_items if it.name == name]
        if len(items) != 1 or items[0].level in (66, 88):
            return None
        first = p.data_items.index(items[0])
        pics, _ = self.declaration(items[0])
        if pics:
            return name if re.fullmatch(r"(?:[XA](?:\(\d+\))?)+", pics[0]) else None
        # a group: only when every item in it is DISPLAY, since a binary or
        # packed byte can be a line end that splits the results record
        level = 1 if items[0].level == 77 else items[0].level
        for it in p.data_items[first:]:
            if it is not items[0] and (it.level <= level or it.level in (66, 77)):
                break
            if it.level == 88:
                continue
            pics, words = self.declaration(it)
            if any(NOT_DISPLAY.fullmatch(wd) for wd in words) or any(re.search(r"[N1EU]", pc) for pc in pics):
                return None
        return name

    def declaration(self, item):
        """(its pictures, its other words), up to the period of the entry of
        a data item."""
        p = self.p
        k, pics, words = item.tok, [], []
        while k < len(p.tokens) and p.up(k) != ".":
            (pics if p.kind(k) == "pic" else words).append(p.tokens[k].text.upper() if p.kind(k) == "pic"
                                                          else p.up(k))
            k += 1
        return pics, words

    def emit_call_no_mock(self, st, indent):
        """A CALL that matched none of the WHEN variants that are on: a
        failed assert that says where, with the start of the first argument
        (or the CALL) as its actual value, and the case ends there (GO TO
        CBLT-CALL-NO-MOCK, like CBLT-SQL-NO-MOCK)."""
        w = self.w
        o = self.origin(st.line)
        w.move_literal(cut(f"{CALL_NO_MOCK_MESSAGE}{os.path.basename(o[0])}:{o[1]}", 60), "CBLT-MSG", o, indent)
        w.move_literal(CALL_NO_MOCK_EXPECTED, "CBLT-EXP", o, indent)
        arg = self.first_argument(st)
        if arg:
            # only its first 60 bytes, where a dispatcher keeps the code
            # that chose the call: a whole record would bury it
            w.b("MOVE SPACES TO CBLT-ACT", o, indent)
            w.b(f"MOVE {arg} TO CBLT-ACT(1:60)", o, indent)
        else:
            txt, _ = self.p.call_target(st)
            w.move_literal(cut(f"CALL {txt}", 60), "CBLT-ACT", o, indent)
        w.b("GO TO CBLT-CALL-NO-MOCK", o, indent)
        self.call_no_mock = True

    def emit_call_answer(self, m, st, counter, ind):
        """What a MOCK CALL block does in place of the CALL: CBLT-CALL-COUNT,
        the block, and the NOT ON EXCEPTION of the CALL, which does not run
        when the block ended the program (#81)."""
        w = self.w
        o = (self.s.file, m.line)
        w.b(f"MOVE CBLT-HIT({counter}) TO CBLT-CALL-COUNT", o, ind)
        self.emit_dsl_body(m.body, m.line, ind, stops=True)
        phrase = ("NOT ON EXCEPTION", "NOT ON OVERFLOW")
        rng = self.phrase_body(st, phrase)
        if mock_has_stop(m) and rng and rng[1] > rng[0]:
            # a CALL that did not return has no NOT ON EXCEPTION to run
            w.b("IF CBLT-NOT-STOPPED", o, ind)
            self.emit_phrase_body(st, phrase, ind + 4)
            w.b("END-IF", o, ind)
        else:
            self.emit_phrase_body(st, phrase, ind)

    def emit_stop(self, o, indent, status=None):
        """A stop of the program, after its hit is counted: it ends the
        test case, not the process. status is the return code the stop
        gives back (stop_status), or None."""
        w = self.w
        if self.keep_rc:
            # the return code the job step would see is the one at the first stop:
            # RUN gives it back even if the copy goes on running the caller.
            # STOP RUN RETURNING x and the like set it before the stop.
            w.b("IF CBLT-NOT-STOPPED", o, indent)
            if status:
                self.emit_pieces(AREA_B + " " * (indent + 4), ["MOVE"] + status + ["TO", "RETURN-CODE"], o)
            w.b(f"MOVE RETURN-CODE TO {RC_STOP}", o, indent + 4)
            w.b("END-IF", o, indent)
        w.b("SET CBLT-STOPPED TO TRUE", o, indent)
        if self.resumable:
            # inside a RUN the stop is a real one: EXIT PROGRAM ends every
            # active PERFORM, as it does in a called program, and the driver
            # calls the copy again, which goes on after the RUN (CBLT-R-n)
            w.b(f"IF {RESUME} NOT = ZERO", o, indent)
            w.b("EXIT PROGRAM", o, indent + 4)
            w.b("END-IF", o, indent)

    def emit_variant(self, m, site, st, counter, ind):
        p, w = self.p, self.w
        tgt = site.target
        o = (self.s.file, m.line)
        kind = tgt.kind
        if kind == "CALL":
            self.emit_call_answer(m, st, counter, ind)
            return
        if kind == "CLOCK":
            w.b(f"MOVE {m.clock[site.op]} TO {site.details['target']}", o, ind)
            return
        # FILE
        info = p.files[tgt.name]
        status = info["status"]
        op = site.op
        body = m.ops.get(op)

        def set_status(val, extra=0):
            if status:
                w.b(f'MOVE "{val}" TO {status}', o, ind + extra)

        if op == "READ":
            rec = info["records"][0] if info["records"] else None
            w.b(f"MOVE CBLT-HIT({counter}) TO CBLT-READ-COUNT", o, ind)
            w.b("SET CBLT-NOT-AT-END TO TRUE", o, ind)
            if body is None:
                w.b("SET CBLT-AT-END TO TRUE", o, ind)
            else:
                self.emit_dsl_body(body, m.line, ind)
            w.b("IF CBLT-AT-END", o, ind)
            uses_invalid = self.phrase_body(st, ("INVALID KEY",)) is not None
            set_status("23" if uses_invalid else "10", 4)
            # a branch with no statements does not compile: without FILE STATUS and
            # without the matching phrase in the original READ, the branch gets CONTINUE
            done = self.emit_phrase_body(st, ("AT END", "INVALID KEY"), ind + 4)
            if not status and not done:
                w.b("CONTINUE", o, ind + 4)
            w.b("ELSE", o, ind)
            set_status("00", 4)
            into = bool(site.details.get("into") and rec)
            if into:
                w.b(f"MOVE {rec} TO {site.details['into']}", o, ind + 4)
            done = self.emit_phrase_body(st, ("NOT AT END", "NOT INVALID KEY"), ind + 4)
            if not status and not into and not done:
                w.b("CONTINUE", o, ind + 4)
            w.b("END-IF", o, ind)
            return
        if op in ("WRITE", "REWRITE"):
            if site.details.get("from"):
                # split by token: FROM can be literals joined with & over several
                # lines. Its text is the program's, and so is its origin.
                self.emit_pieces(AREA_B + " " * ind, ["MOVE"] + site.details["from"] + ["TO", site.details["record"]],
                                 self.origin(st.line))
            w.b(f"MOVE CBLT-HIT({counter}) TO CBLT-WRITE-COUNT", o, ind)
            set_status("00")
            if body:
                self.emit_dsl_body(body, m.line, ind)
            self.emit_phrase_body(st, ("NOT INVALID KEY", "NOT AT EOP"), ind)
            if not status and not body and not self.phrase_body(st, ("NOT INVALID KEY", "NOT AT EOP")) \
                    and not site.details.get("from"):
                w.b("CONTINUE", o, ind)
            return
        # DELETE / START
        set_status("00")
        if body:
            self.emit_dsl_body(body, m.line, ind)
        done = self.emit_phrase_body(st, ("NOT INVALID KEY",), ind)
        if not status and not body and not done:
            w.b("CONTINUE", o, ind)

    def emit_sql(self, sites, st, indent):
        """An EXEC SQL. Every target whose text it contains counts it, and
        the mocks of those targets are tried from the most specific (longest
        text) to the catch-all: a catch-all MOCK SQL and a VERIFY SQL 'COMMIT'
        both see a COMMIT. With no mock active, the original statement runs
        (precompiler) or the case fails (no precompiler, emit_sql_no_mock).
        Without a precompiler, a declaration (DECLARE, WHENEVER...) becomes
        CONTINUE, and a mocked statement starts from the SQLCA of a
        successful one before the mock sets the outcome."""
        w = self.w
        o = self.origin(st.line)
        text = sites[0].details["text"]
        if self.stub and sql_is_declaration(text):
            w.b("CONTINUE", o, indent)
            return
        tgts = [s.target for s in sites if s.target is not None]
        for t in tgts:
            self.emit_hit(t.counters[''], o, indent)
        mocked = sorted((t for t in tgts if t.mocks), key=lambda t: -len(re.sub(r"\s+", "", t.name)))
        if not mocked:
            if self.stub:
                self.emit_sql_no_mock(st, text, indent)
            else:
                # VERIFY only: count and copy the statement as is
                self.emit_range(st.start, st.end, indent=indent, skip=st.start)
            return
        single = len(mocked) == 1
        w.b(f"EVALUATE CBLT-MODE({mocked[0].mode})" if single else "EVALUATE TRUE", o, indent)
        for t in mocked:
            for m in t.mocks:
                w.b(f"WHEN {m.variant}" if single else f"WHEN CBLT-MODE({t.mode}) = {m.variant}", o, indent)
                if self.stub:
                    self.emit_sql_reset((self.s.file, m.line), indent + 4)
                self.emit_dsl_body(m.body, m.line, indent + 4)
        w.b("WHEN OTHER", o, indent)
        if self.stub:
            self.emit_sql_no_mock(st, text, indent + 4)
        else:
            self.emit_original(st, indent + 4)
        w.b("END-EVALUATE", o, indent)
        for test, label, wo in self.sql_checks.get(st.start, []):
            w.b(f"IF {test}", wo, indent)
            w.b(f"GO TO {label}", wo, indent + 4)
            w.b("END-IF", wo, indent)

    def emit_dli(self, sites, st, indent):
        """An EXEC DLI, as emit_sql: the mocks of the targets that cover it
        are tried in the order of Pattern.order. A mock starts from the DIB
        of a successful command, and after it a DIBSTAT that would end the
        program ends the test case."""
        w = self.w
        o = self.origin(st.line)
        text = sites[0].details["text"]
        command = parse_command(text)
        tgts = [s.target for s in sites if s.target is not None]
        for t in tgts:
            self.emit_hit(t.counters[''], o, indent)
        mocked = sorted((t for t in tgts if t.mocks), key=lambda t: t.pattern.order())
        if not mocked:
            if self.dli_stub:
                self.emit_dli_no_mock(st, text, indent)
            else:
                self.emit_range(st.start, st.end, indent=indent, skip=st.start)
            return
        single = len(mocked) == 1
        w.b(f"EVALUATE CBLT-MODE({mocked[0].mode})" if single else "EVALUATE TRUE", o, indent)
        for t in mocked:
            for m in t.mocks:
                w.b(f"WHEN {m.variant}" if single else f"WHEN CBLT-MODE({t.mode}) = {m.variant}", o, indent)
                self.emit_dib_reset(command, (self.s.file, m.line), indent + 4)
                self.emit_dsl_body(m.body, m.line, indent + 4)
                self.emit_dib_check(command, o, indent + 4)
        w.b("WHEN OTHER", o, indent)
        if self.dli_stub:
            self.emit_dli_no_mock(st, text, indent + 4)
        else:
            self.emit_original(st, indent + 4)
        w.b("END-EVALUATE", o, indent)

    def emit_dib_reset(self, command, origin, indent):
        """The fields that a command sets. The other three are the version
        of the translator and the answer of a QUERY."""
        w = self.w
        w.b("MOVE SPACES TO DIBSTAT DIBSEGLV", origin, indent)
        named = command.segment and command.function in NAMES_SEGMENT
        w.b(f'MOVE "{command.segment}" TO DIBSEGM' if named else "MOVE SPACES TO DIBSEGM", origin, indent)
        w.b("MOVE ZERO TO DIBKFBL", origin, indent)

    def emit_dib_check(self, command, origin, indent):
        """The actual value of the failed assert is the command and the
        status, which results.build_run takes apart for CBLT-W317."""
        w = self.w
        w.b("EVALUATE DIBSTAT", origin, indent)
        w.b('WHEN "  "', origin, indent)
        for code in command.returned():
            w.b(f'WHEN "{code}"', origin, indent)
        w.b("CONTINUE", origin, indent + 4)
        w.b("WHEN OTHER", origin, indent)
        w.move_literal(cut(f"{DLI_STATUS_MESSAGE}{os.path.basename(origin[0])}:{origin[1]}", 60), "CBLT-MSG",
                       origin, indent + 4)
        w.move_literal(DLI_STATUS_EXPECTED, "CBLT-EXP", origin, indent + 4)
        actual = command.label() + DLI_STATUS_ACTUAL
        w.move_literal(actual, "CBLT-ACT", origin, indent + 4)
        w.b(f"MOVE DIBSTAT TO CBLT-ACT({len(actual) + 1}:2)", origin, indent + 4)
        w.b("GO TO CBLT-DLI-NO-MOCK", origin, indent + 4)
        w.b("END-EVALUATE", origin, indent)
        self.dli_no_mock = True

    def emit_dli_no_mock(self, st, text, indent):
        w = self.w
        o = self.origin(st.line)
        w.move_literal(cut(f"{DLI_NO_MOCK_MESSAGE}{os.path.basename(o[0])}:{o[1]}", 60), "CBLT-MSG", o, indent)
        w.move_literal(DLI_NO_MOCK_EXPECTED, "CBLT-EXP", o, indent)
        w.move_literal(cut(re.sub(r" (?=[()])|(?<=\() ", "", " ".join(text.split())), 60), "CBLT-ACT", o, indent)
        w.b("GO TO CBLT-DLI-NO-MOCK", o, indent)
        self.dli_no_mock = True

    def emit_sql_reset(self, origin, indent):
        """The SQLCA of a successful statement, for the fields the program
        has: a precompiled statement always sets them, so a mock that does
        not set an outcome means success, not the outcome of the statement
        before."""
        for name, value in (("SQLCODE", "ZERO"), ("SQLSTATE", '"00000"'), ("SQLWARN", "SPACES")):
            if name in self.data_names:
                self.w.b(f"MOVE {value} TO {name}", origin, indent)

    def emit_sql_no_mock(self, st, text, indent):
        """No mock of the case covers this SQL statement and there is no
        database behind it: a failed assert that says where and which, and
        the case ends there (GO TO CBLT-SQL-NO-MOCK, like CBLT-FELL-OFF), so
        that a loop waiting for an SQLCODE does not run forever."""
        w = self.w
        o = self.origin(st.line)
        w.move_literal(cut(f"{SQL_NO_MOCK_MESSAGE}{os.path.basename(o[0])}:{o[1]}", 60), "CBLT-MSG", o, indent)
        w.move_literal(SQL_NO_MOCK_EXPECTED, "CBLT-EXP", o, indent)
        w.move_literal(cut(re.sub(r":\s+", ":", " ".join(text.split())), 60), "CBLT-ACT", o, indent)
        w.b("GO TO CBLT-SQL-NO-MOCK", o, indent)
        self.sql_no_mock = True

    def emit_open_close(self, sites, st, indent):
        p, w = self.p, self.w
        o = self.origin(st.line)
        verb = st.verb
        by_file = {s.target.name: s for s in sites}
        for mode, fname in sites[0].details["items"]:
            plain = f"OPEN {mode} {fname}" if verb == "OPEN" else f"CLOSE {fname}"
            site = by_file.get(fname)
            if site is None:
                w.b(plain, o, indent)
                continue
            tgt = site.target
            c = tgt.counters[verb]
            self.emit_hit(c, o, indent)
            if not tgt.mocks:
                w.b(plain, o, indent)
                continue
            status = p.files[fname]["status"]
            w.b(f"EVALUATE CBLT-MODE({tgt.mode})", o, indent)
            for m in tgt.mocks:
                w.b(f"WHEN {m.variant}", o, indent)
                if status:
                    w.b(f'MOVE "00" TO {status}', (self.s.file, m.line), indent + 4)
                body = m.ops.get(verb)
                if body:
                    self.emit_dsl_body(body, m.line, indent + 4)
                elif not status:
                    w.b("CONTINUE", (self.s.file, m.line), indent + 4)
            w.b("WHEN OTHER", o, indent)
            w.b(plain, o, indent + 4)
            w.b("END-EVALUATE", o, indent)

    # ------------------------------------------------------ tests
    def emit_mock_activation(self, m, origin):
        if m.cond is None:
            self.w.b(f"MOVE {m.variant} TO CBLT-MODE({m.target.mode})", origin)
            return
        self.w.b(f"MOVE 1 TO CBLT-MODE({m.slot})", origin)
        self.w.b(f"MOVE 1 TO CBLT-MODE({m.target.when_flag})", origin)

    def emit_verify(self, v, origin, text):
        w = self.w
        t = v.target
        c = t.verify_whens[v.cond] if v.cond is not None else t.counters[v.op]
        w.move_literal(cut("VERIFY " + text.strip(), 60), "CBLT-MSG", origin)
        n = v.count
        if v.mode == "exact":
            w.b(f"MOVE {n} TO CBLT-EXP-NUM", origin)
            w.b(f"MOVE CBLT-HIT({c}) TO CBLT-ACT-NUM", origin)
            lib_call(w, 'CALL "CBLTEQN" USING CBLT-CTX', origin)
        elif v.mode == "atleast":
            w.b(f"COMPUTE CBLT-EXP-NUM = {n} - 1", origin)
            w.b(f"MOVE CBLT-HIT({c}) TO CBLT-ACT-NUM", origin)
            lib_call(w, 'CALL "CBLTGT" USING CBLT-CTX', origin)
        else:
            w.b(f"COMPUTE CBLT-EXP-NUM = {n} + 1", origin)
            w.b(f"MOVE CBLT-HIT({c}) TO CBLT-ACT-NUM", origin)
            lib_call(w, 'CALL "CBLTLT" USING CBLT-CTX', origin)

    def emit_run(self, text, origin):
        """RUN [USING a b c]: executes the original flow from its entry to
        the end of the program (emit_original_end), as a CALL of the
        program does: a flow that falls from one paragraph or section into
        the next goes on, until a stop or the last statement.
        The arguments are moved to the PROCEDURE DIVISION USING items
        (which live in WORKING-STORAGE in the copy) by position, and on
        return they are copied back to those that are fields (CALL BY
        REFERENCE semantics); a literal or figurative constant only goes in."""
        p, w = self.p, self.w
        if self.entry is None:
            raise DslError(origin[1], "RUN: the program has no PROCEDURE DIVISION with a body")
        args = text.split()
        if args and args[0].upper() == "USING":
            args = args[1:]
        params = [p.tokens[j].text for j in p.procedure_using]
        if len(args) != len(params):
            raise DslError(origin[1], f"RUN USING: the program takes {len(params)} parameter(s) "
                                               f"({' '.join(params) or 'none'}) and {len(args)} were passed")
        back = []
        for arg, prm in zip(args, params):
            w.b(f"MOVE {arg} TO {prm}", origin)
            u = arg.upper()
            if not (arg[0] in "'\"" or re.match(r"^[+-]?\d", arg) or u in
                    ("ZERO", "ZEROS", "ZEROES", "SPACE", "SPACES", "LOW-VALUE", "LOW-VALUES",
                     "HIGH-VALUE", "HIGH-VALUES", "QUOTE", "QUOTES", "NULL")):
                back.append((arg, prm))
        if self.resumable:
            # a stop leaves the copy from inside this PERFORM; called again,
            # the copy goes to the paragraph that follows (CBLT-RESUME-AT)
            self.resume_points += 1
            w.b(f"MOVE {self.resume_points} TO {RESUME}", origin)
            w.b(f"PERFORM {self.entry} THRU {ORIGINAL_END}.", origin)
            w.a(f"CBLT-R-{self.resume_points}.", origin)
            w.b(f"MOVE ZERO TO {RESUME}", origin)
        else:
            w.b(f"PERFORM {self.entry} THRU {ORIGINAL_END}", origin)
        if self.keep_rc:
            w.b("IF CBLT-STOPPED", origin)
            w.b(f"MOVE {RC_STOP} TO RETURN-CODE", origin, 4)
            w.b("END-IF", origin)
        for arg, prm in back:
            w.b(f"MOVE {prm} TO {arg}", origin)

    def emit_stmts(self, items):
        f = self.s.file
        for n, kind, text in items:
            if kind == "EXPECT":
                gen_expect(self.w, (f, n), text)
            elif kind == "MOCK":
                self.emit_mock_activation(text, (f, n))
            elif kind == "VERIFY":
                self.emit_verify(text, (f, n), text.text)
            elif kind == "RUN":
                self.emit_run(text, (f, n))
            else:
                self.w.raw(text, (f, n))

    def emit_tests(self):
        s, w = self.s, self.w
        f = s.file
        if self.p.has_sections:
            w.a("CBLT-TESTS SECTION.")
        # The cases are not executed with PERFORM but dispatched with GO TO:
        # if the original flow falls off the end of the program inside a
        # case (a GO TO out of the executed paragraph), CBLT-FELL-OFF
        # records the break as a failure and dispatches the next case,
        # which would not be possible with a pending PERFORM.
        w.a("CBLT-MAIN.")
        if self.resumable:
            # the driver calls the copy until CBLT-DONE: a call that finds a
            # RUN in progress comes back from a stop of the program
            w.b(f"IF {RESUME} NOT = ZERO")
            w.b("GO TO CBLT-RESUME-AT", None, 4)
            w.b("END-IF")
            # A later call with no RUN in progress comes back from a return
            # that the copy does not rewrite, such as a GOBACK in a copybook
            # that the suite copies.
            # Starting again from the first case would repeat it forever: the
            # copy ends, and the reader of the results reports the test cases
            # that did not run (CBLT-W313).
            w.b("IF CBLT-CASE-NR NOT = ZERO")
            w.b("GO TO CBLT-DONE", None, 4)
            w.b("END-IF")
        w.b("MOVE 1 TO CBLT-CASE-NR.")
        w.a("CBLT-DISPATCH.")
        self.emit_dispatch()
        w.a("CBLT-DONE.")
        if self.cov is not None:
            self.cov.emit_flush(w)
        if self.resumable:
            w.b(f'MOVE "N" TO {MORE}')
        if self.keep_rc:
            # the return code of the last case must not become the exit code of the test binary
            w.b("MOVE ZERO TO RETURN-CODE")
        w.b("EXIT PROGRAM.")
        if self.resumable:
            self.emit_resume_at()
        w.a("CBLT-RESET.")
        w.b(f"PERFORM VARYING CBLT-I FROM 1 BY 1 UNTIL CBLT-I > {max(1, self.nmodes)}")
        w.b("MOVE ZERO TO CBLT-MODE(CBLT-I)", None, 4)
        w.b("END-PERFORM")
        w.b(f"PERFORM VARYING CBLT-I FROM 1 BY 1 UNTIL CBLT-I > {max(1, self.ncounters)}")
        w.b("MOVE ZERO TO CBLT-HIT(CBLT-I)", None, 4)
        w.b("END-PERFORM")
        w.b("MOVE ZERO TO CBLT-READ-COUNT CBLT-WRITE-COUNT CBLT-CALL-COUNT")
        w.b("SET CBLT-NOT-AT-END TO TRUE")
        if self.resumable:
            # a case that fell off the end inside a RUN never reached CBLT-R-n
            w.b(f"MOVE ZERO TO {RESUME}")
        if self.keep_rc:
            w.b(f"MOVE ZERO TO RETURN-CODE {RC_STOP}")
        w.b("SET CBLT-NOT-STOPPED TO TRUE.")
        w.a("CBLT-BEFORE.")
        self.emit_stmts(s.before)
        w.b("CONTINUE.")
        w.a("CBLT-AFTER.")
        self.emit_stmts(s.after)
        w.b("CONTINUE.")
        for i, c in enumerate(s.cases, 1):
            o = (f, c.line)
            w.a(f"CBLT-CASE-{i}.")
            w.move_literal(c.name, "CBLT-CASE-NAME", o)
            w.b(f'MOVE "{"I" if c.ignored else "C"}" TO CBLT-CASE-STAT', o)
            w.b('CALL "CBLTCAS" USING CBLT-CTX CBLT-CASE-NAME', o)
            w.b("CBLT-CASE-STAT", o, 16)
            w.b('DISPLAY "CBLT-C|" CBLT-CASE-NAME', o)
            if not c.ignored:
                w.b("PERFORM CBLT-RESET", o)
                w.b("PERFORM CBLT-BEFORE", o)
                self.emit_stmts(c.stmts)
                w.b("PERFORM CBLT-AFTER", o)
            w.b("ADD 1 TO CBLT-CASE-NR", o)
            w.b("GO TO CBLT-DISPATCH.", o)

    def emit_dispatch(self):
        """GO TO CBLT-CASE-1 ... CBLT-CASE-n CBLT-DONE DEPENDING ON
        CBLT-CASE-NR, split into lines of a few labels each."""
        w = self.w
        labels = [f"CBLT-CASE-{i}" for i in range(1, len(self.s.cases) + 1)] + ["CBLT-DONE"]
        w.b("GO TO")
        for k in range(0, len(labels), 4):
            w.b(" ".join(labels[k:k + 4]), None, 4)
        w.b("DEPENDING ON CBLT-CASE-NR.", None, 4)

    def emit_resume_at(self):
        """CBLT-RESUME-AT: where a call that finds a RUN in progress goes
        on, the paragraph after that RUN."""
        w = self.w
        total = sum(1 for c in self.s.cases if not c.ignored for _, kind, _ in c.stmts if kind == "RUN")
        labels = [f"CBLT-R-{k}" for k in range(1, total + 1)]
        w.a("CBLT-RESUME-AT.")
        if len(labels) == 1:
            w.b(f"GO TO {labels[0]}.")
            return
        w.b("GO TO")
        for k in range(0, len(labels), 4):
            w.b(" ".join(labels[k:k + 4]), None, 4)
        w.b(f"DEPENDING ON {RESUME}.", None, 4)

    def emit_original_end(self):
        """The paragraph or section right after the last statement of the
        original program: where the PERFORM ... THRU of a RUN ends. A
        program that reaches its last statement with no stop returns to
        its caller, and so does the RUN. Reached any other way (a PERFORM
        of the test case whose paragraph falls or jumps out of its range),
        it does nothing and the flow goes on to CBLT-FELL-OFF."""
        w = self.w
        if self.p.has_sections:
            w.a(f"{ORIGINAL_END} SECTION.")
            w.a("CBLT-ORIGINAL-EXIT.")
        else:
            w.a(f"{ORIGINAL_END}.")
        w.b("EXIT.")

    def emit_fell_off(self):
        """Last paragraph of the copy: only reached if the original flow
        fell off the end of the program during a case. Records it as a
        failed assert of the current case and goes on with the next one."""
        w = self.w
        if self.p.has_sections:
            w.a("CBLT-END SECTION.")
        w.a("CBLT-FELL-OFF.")
        w.comment("CBLT: original flow fell off the end of the program in a case")
        w.b("MOVE SPACES TO CBLT-MSG")
        w.move_literal("the case did not finish: the program fell off the end", "CBLT-MSG", None)
        w.b('MOVE "THE CASE TO FINISH" TO CBLT-EXP')
        w.b('MOVE "FELL OFF THE END OF THE PROGRAM" TO CBLT-ACT')
        lib_call(w, 'CALL "CBLTEQ" USING CBLT-CTX', None)
        w.b("ADD 1 TO CBLT-CASE-NR")
        w.b("GO TO CBLT-DISPATCH.")
        if self.call_no_mock:
            w.a("CBLT-CALL-NO-MOCK.")
            w.comment("CBLT: a CALL matched none of the MOCK CALL ... WHEN of the")
            w.comment("case, and no MOCK CALL without WHEN: the case fails and ends")
            lib_call(w, 'CALL "CBLTEQ" USING CBLT-CTX', None)
            w.b("ADD 1 TO CBLT-CASE-NR")
            w.b("GO TO CBLT-DISPATCH.")
        if self.sql_no_mock:
            w.a("CBLT-SQL-NO-MOCK.")
            w.comment("CBLT: an SQL statement was reached with no MOCK SQL and no")
            w.comment("database (\"exec_sql\": \"mock\"): the case fails and ends here")
            lib_call(w, 'CALL "CBLTEQ" USING CBLT-CTX', None)
            w.b("ADD 1 TO CBLT-CASE-NR")
            w.b("GO TO CBLT-DISPATCH.")
        if self.dli_no_mock:
            w.a("CBLT-DLI-NO-MOCK.")
            w.comment("CBLT: a DL/I command with no MOCK DLI, or with a DIBSTAT that")
            w.comment("ends a program, and no database: the case fails and ends here")
            lib_call(w, 'CALL "CBLTEQ" USING CBLT-CTX', None)
            w.b("ADD 1 TO CBLT-CASE-NR")
            w.b("GO TO CBLT-DISPATCH.")

    def emit_ws_items(self):
        w = self.w
        if self.dli_stub and self.has_dli:
            w.comment("CBLT: the DL/I Interface Block, with no translator")
            w.a("01  DIBBLK.")
            for name, picture, value in DIB_FIELDS:
                w.b(f"05  {name:10s} {picture} VALUE {value}.")
        w.comment("CBLT: control items for cases and mocks")
        w.a("01  CBLT-CASE-NAME            PIC X(60).")
        w.a("01  CBLT-CASE-STAT            PIC X.")
        if self.keep_rc:
            w.a(f"01  {RC_SAVE}              PIC S9(9).")
            w.a(f"01  {RC_STOP}              PIC S9(9).")
        w.a("01  CBLT-MOCK-CTL.")
        w.b("05  CBLT-I                PIC 9(3).")
        # zero until the first call of a copy the driver calls again (CBLT-MAIN)
        w.b("05  CBLT-CASE-NR          PIC 9(3)" + (" VALUE ZERO." if self.resumable else "."))
        w.b(f"05  CBLT-READ-COUNT       PIC 9({COUNTER_DIGITS}).")
        w.b(f"05  CBLT-WRITE-COUNT      PIC 9({COUNTER_DIGITS}).")
        w.b(f"05  CBLT-CALL-COUNT       PIC 9({COUNTER_DIGITS}).")
        w.b('05  CBLT-AT-END-FLAG      PIC X VALUE "N".')
        w.b('88  CBLT-AT-END       VALUE "Y".', None, 4)
        w.b('88  CBLT-NOT-AT-END   VALUE "N".', None, 4)
        w.b('05  CBLT-STOP-FLAG        PIC X VALUE "N".')
        w.b('88  CBLT-STOPPED      VALUE "Y".', None, 4)
        w.b('88  CBLT-NOT-STOPPED  VALUE "N".', None, 4)
        if self.resumable:
            w.b(f"05  {RESUME}           PIC 9(4) VALUE ZERO.")
        w.b("05  CBLT-MODE-TAB.")
        w.b(f"10  CBLT-MODE         PIC 9(3) OCCURS {max(1, self.nmodes)} TIMES.", None, 4)
        w.b("05  CBLT-HIT-TAB.")
        w.b(f"10  CBLT-HIT          PIC 9({COUNTER_DIGITS}) OCCURS {max(1, self.ncounters)} TIMES.", None, 4)
        if self.cov is not None:
            self.cov.emit_ws(w)
        if self.s.ws:
            w.comment(f"CBLT: WORKING-STORAGE of suite {os.path.basename(self.s.file)}")
            for n, _, text in self.s.ws:
                w.raw(text, (self.s.file, n))

    # ------------------------------------------------------ assembly
    def generate(self):
        p, w, s = self.p, self.w, self.s
        T = p.tokens
        self.check_program()
        self.check_any_length()
        self.collect()
        self.entry = self.entry_name()
        classify_cases(s, p, self.entry)

        pid_line = T[p.program_ids[0][1]].line
        proc_line = T[p.procedure_tok].line
        data_line = T[p.divisions["DATA"]].line if "DATA" in p.divisions else None
        dsecs = sorted(((i, name) for (div, name), i in p.sections.items() if div == "DATA"))
        sec_line = {name: T[i].line for i, name in dsecs}
        order = [name for _, name in dsecs]

        def next_line_after(name):
            k = order.index(name)
            return sec_line[order[k + 1]] if k + 1 < len(order) else proc_line

        # 1. identification and environment, with PROGRAM-ID renamed
        head_end = data_line if data_line else proc_line
        for no in range(1, head_end):
            ln = p.line_by_no[no]
            if no == pid_line:
                tok = T[p.program_ids[0][1]]
                text = ln.text[:tok.col - 1] + s.id + ln.text[tok.col - 1 + len(tok.text):]
                w.raw(cut(text, 72) if p.fmt == "fixed" else text, ln.origin)
                w.comment(f"GENERATED BY CBLT from {os.path.basename(s.file)} for")
                w.comment(f"{os.path.basename(p.path)} (in-program mode). DO NOT EDIT.")
            else:
                self.emit_line(no)
        # 2. DATA DIVISION up to the end of WORKING-STORAGE
        link_range = None
        if "LINKAGE" in sec_line:
            link_range = (sec_line["LINKAGE"], next_line_after("LINKAGE"))
        if data_line is None:
            w.a("DATA DIVISION.")
            w.a("WORKING-STORAGE SECTION.")
            tail = []
        else:
            if "WORKING-STORAGE" in sec_line:
                ws_end = next_line_after("WORKING-STORAGE")
                for no in range(data_line, ws_end):
                    self.emit_line(no)
            else:
                # goes after FILE SECTION, before any other
                ins = proc_line
                for name in ("LOCAL-STORAGE", "LINKAGE", "REPORT", "SCREEN", "COMMUNICATION"):
                    if name in sec_line:
                        ins = min(ins, sec_line[name])
                for no in range(data_line, ins):
                    self.emit_line(no)
                w.a("WORKING-STORAGE SECTION.")
                ws_end = ins
            tail = [no for no in range(ws_end, proc_line)
                    if not (link_range and link_range[0] <= no < link_range[1])]
        # 3. original LINKAGE moved to WORKING-STORAGE
        if link_range:
            w.comment("CBLT: original LINKAGE SECTION, moved to WORKING-STORAGE")
            for no in range(link_range[0] + 1, link_range[1]):
                self.emit_line(no)
        # 4. CBLT items and WORKING-STORAGE of the suite
        self.emit_ws_items()
        # 5. rest of DATA DIVISION, with our LINKAGE in the right place
        split = len(tail)
        for idx, no in enumerate(tail):
            if link_range and no >= link_range[1]:
                split = idx
                break
            for name in ("REPORT", "SCREEN", "COMMUNICATION"):
                if name in sec_line and no >= sec_line[name]:
                    split = min(split, idx)
        for no in tail[:split]:
            self.emit_line(no)
        w.a("LINKAGE SECTION.")
        w.a("01  CBLT-CTX.")
        w.b("COPY CBLTCTX.")
        if self.resumable:
            w.a(f"01  {MORE}                 PIC X.")
        for no in tail[split:]:
            self.emit_line(no)
        # 6. PROCEDURE DIVISION
        w.resumable = self.resumable
        w.a(f"PROCEDURE DIVISION USING CBLT-CTX{' ' + MORE if self.resumable else ''}.", self.origin(proc_line))
        self.last_line = T[p.procedure_body - 1].end_line
        if p.declaratives:
            self.emit_range(p.declaratives[0], p.declaratives[1])
        self.emit_tests()
        b = p.body_begin
        starts_with_header = b < p.procedure_end and (
            T[b].kind in ("word", "num") and (p.up(b + 1) == "." or p.up(b + 1) == "SECTION")
            and p.up(b) not in VERBS)
        if not starts_with_header and b < p.procedure_end:
            w.a("CBLT-ORIGINAL SECTION." if p.has_sections else "CBLT-ORIGINAL-MAIN.")
        self.emit_range(b, p.procedure_end)
        self.emit_noncode(T[p.procedure_end - 1].line + 1 if p.procedure_end > 0 else 1)
        self.emit_original_end()
        self.emit_fell_off()
        w.a(f"END PROGRAM {s.id}.")
        return self.w

    def check_program(self):
        p = self.p
        if p.procedure_tok is None:
            raise InProgramError("E406", program=p.path, detail="has no PROCEDURE DIVISION")
        if not p.program_ids:
            raise InProgramError("E406", program=p.path, detail="has no PROGRAM-ID")
        if p.nested:
            raise InProgramError("E406", program=p.path, detail="has more than one program (nested or several per file)")

    def check_any_length(self):
        """A LINKAGE item with ANY LENGTH or ANY NUMERIC takes its size from
        the argument of each CALL that reaches the program. The copy is
        not called with the arguments of the test case, and its LINKAGE
        items are in WORKING-STORAGE, where the compiler does not accept
        the clause: no copy would behave as the program does (CBLT-E406).
        An external suite calls the original, and there the size is the
        one of the argument."""
        p = self.p
        T = p.tokens
        for item in p.data_items:
            if item.section != "LINKAGE":
                continue
            j = item.tok
            while j + 1 < len(T) and T[j].text != ".":
                if p.up(j) == "ANY" and p.up(j + 1) in ("LENGTH", "NUMERIC"):
                    f, n = self.origin(T[j].line)
                    raise InProgramError("E406", program=p.path, detail=(
                        f"the LINKAGE item {item.name or 'with no name'} ({os.path.basename(f)}:{n}) is ANY "
                        f"{p.up(j + 1)}: it takes its size from the argument of each CALL, and the in-program "
                        f"copy is not called with the arguments of a test case. Test the program with an "
                        f"external suite (no PROGRAM), which calls it with CALL"))
                j += 1

    def generate_coverage_copy(self):
        """External mode of portable coverage: the program as is (PROGRAM-ID
        and LINKAGE intact) with the counter table in WORKING-STORAGE, an
        ADD 1 before each statement, the CALL to the collector before each
        EXIT PROGRAM / GOBACK and, if the flow can fall off the end, a
        CBLT-COV-END paragraph that flushes before exiting."""
        p, w, plan = self.p, self.w, self.cov
        T = p.tokens
        self.check_program()
        proc_line = T[p.procedure_tok].line
        data_line = T[p.divisions["DATA"]].line if "DATA" in p.divisions else None
        dsecs = sorted(((i, name) for (div, name), i in p.sections.items() if div == "DATA"))
        sec_line = {name: T[i].line for i, name in dsecs}
        order = [name for _, name in dsecs]

        def next_line_after(name):
            k = order.index(name)
            return sec_line[order[k + 1]] if k + 1 < len(order) else proc_line

        # 1. up to the end of WORKING-STORAGE (or where it has to be created)
        if data_line is None:
            for no in range(1, proc_line):
                self.emit_line(no)
            w.a("DATA DIVISION.")
            w.a("WORKING-STORAGE SECTION.")
            plan.emit_ws(w)
        elif "WORKING-STORAGE" in sec_line:
            ws_end = next_line_after("WORKING-STORAGE")
            for no in range(1, ws_end):
                self.emit_line(no)
            plan.emit_ws(w)
            for no in range(ws_end, proc_line):
                self.emit_line(no)
        else:
            ins = proc_line
            for name in ("LOCAL-STORAGE", "LINKAGE", "REPORT", "SCREEN", "COMMUNICATION"):
                if name in sec_line:
                    ins = min(ins, sec_line[name])
            for no in range(1, ins):
                self.emit_line(no)
            w.a("WORKING-STORAGE SECTION.")
            plan.emit_ws(w)
            for no in range(ins, proc_line):
                self.emit_line(no)
        # 2. PROCEDURE DIVISION header (it can span several lines)
        hdr_end = T[p.procedure_body - 1].end_line
        for no in range(proc_line, hdr_end + 1):
            self.emit_line(no)
        self.last_line = hdr_end
        if p.declaratives:
            self.emit_range(p.declaratives[0], p.declaratives[1])
        b = p.body_begin
        starts_with_header = b < p.procedure_end and (
            T[b].kind in ("word", "num") and (p.up(b + 1) == "." or p.up(b + 1) == "SECTION")
            and p.up(b) not in VERBS)
        if not starts_with_header and b < p.procedure_end:
            w.a("CBLT-COV-MAIN SECTION." if p.has_sections else "CBLT-COV-MAIN.")
        self.emit_range(b, p.procedure_end)
        if plan.units and not plan.ends_with_exit:
            w.a("CBLT-COV-END.")
            plan.emit_flush(w)
            w.lines[-1] += "."
        # 3. END PROGRAM and whatever follows
        if p.procedure_end < len(T):
            end_line = T[p.procedure_end].line
            self.emit_noncode(end_line)
            for no in range(end_line, len(p.lines) + 1):
                self.emit_line(no)
        else:
            self.emit_noncode(len(p.lines) + 1)
        return w


def generate(suite, prog_path, copy_dirs, with_coverage=False, exec_sql="precompiler", exec_dli="translator"):
    """In-program copy of the suite, instrumented for portable coverage if
    with_coverage. exec_sql is the "exec_sql" of the profile: "mock" when
    no precompiler will see the copy. Returns (writer, coverage plan or
    None)."""
    try:
        prog = Program(prog_path, copy_dirs, sql_stub=exec_sql == "mock")
    except ParseError as e:
        raise InProgramError("E404", detail=str(e))
    g = Generator(suite, prog, exec_sql, exec_dli)
    if with_coverage:
        g.cov = covmod.Plan(prog, keep_rc=g.keep_rc)
    return g.generate(), g.cov


def generate_coverage(prog_path, copy_dirs):
    """Instrumented copy of the program (external mode). Returns (writer, plan).
    A program with a character in column 7 that is not an indicator raises
    ValueError: the copy indents each line it rewrites with spaces, so that
    character would not reach the compiler, and the build compiles the
    original instead (CBLT-W305), which the compiler judges as written."""
    try:
        prog = Program(prog_path, copy_dirs)
    except ParseError as e:
        raise InProgramError("E404", detail=str(e))
    if prog.unknown_indicators:
        raise ValueError(unknown_indicator_text(prog.unknown_indicators)
                         + ", and the instrumented copy does not keep column 7 of the lines it rewrites")
    g = Generator(None, prog)
    g.cov = covmod.Plan(prog, keep_rc=g.keep_rc)
    return g.generate_coverage_copy(), g.cov
