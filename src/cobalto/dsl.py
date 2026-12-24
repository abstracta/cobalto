"""The .cblt DSL: parser, and expansion of an external suite to COBOL 85."""
import os
import re
from dataclasses import dataclass, field
from typing import NamedTuple, Optional

from .cobolgen import AREA_B, CobolWriter, cut, width
from .cobparse import fixed_columns
from .dli import parse_pattern
from .messages import CobaltoError

KW = re.compile(r"^\s*(TESTSUITE|TESTCASE|BEFORE-EACH|END-BEFORE|AFTER-EACH|END-AFTER|"
                r"IGNORE|EXPECT|WORKING-STORAGE|PROGRAM|MOCK|END-MOCK|VERIFY|RUN|ON)(?![A-Za-z0-9-])(.*)$", re.I)
MOCK_RE = re.compile(r"^(PARAGRAPH|CALL|FILE|SQL|DLI|CLOCK)(?:\s+(.+?))?\s*$", re.I)
MOCK_ON_RE = re.compile(r"^(READ|WRITE|REWRITE|DELETE|START|OPEN|CLOSE)(\s+AT\s+END)?\s*$", re.I)
CLOCK_RE = re.compile(r"^\s*(DATE|DAY|TIME|DAY-OF-WEEK)(?:\s+(YYYYMMDD|YYYYDDD))?\s+('[^']*'|\"[^\"]*\")\s*$", re.I)
VERIFY_KINDS = ("PARAGRAPH", "CALL", "READ", "WRITE", "REWRITE", "DELETE", "START", "OPEN", "CLOSE", "SQL", "DLI", "CLOCK", "STOP")
NO_NAME_KINDS = ("SQL", "DLI", "CLOCK", "STOP")


def check_dli_name(n, what, name):
    try:
        parse_pattern(name)
    except ValueError as e:
        raise DslError(n, f"{what} DLI takes 'FUNCTION [SEGMENT] [options]': {e}")


# The VERIFY counters of the in-program copy are PIC 9(COUNTER_DIGITS) and
# stop at their largest value instead of wrapping to zero. A stopped
# counter means "at least that many", so the largest count a VERIFY
# accepts is one below it: no accepted count can match a stopped counter.
COUNTER_DIGITS = 9
MAX_VERIFY_COUNT = 10 ** COUNTER_DIGITS - 2
COMMENT = re.compile(r"^(\s{6}\*|\s*\*>)")
LIT = r"""('(?:[^']|'')*'|"(?:[^"]|"")*")"""
QUOTED = re.compile(LIT)
EXPECT_RE = re.compile(
    r"^(?P<subj>\S+)\s+(?P<not>NOT\s+)?TO\s+"
    r"(?:(?P<contain>CONTAIN)\s+(?P<cval>.+)"
    r"|BE\s+(?:"
    r"(?P<numeric>NUMERIC)\s+(?P<nval>.+)"
    r"|(?P<gt>GREATER\s+THAN)\s+(?P<gval>.+)"
    r"|(?P<lt>LESS\s+THAN)\s+(?P<lval>.+)"
    r"|(?P<between>BETWEEN)\s+(?P<b1>.+?)\s+AND\s+(?P<b2>.+)"
    r"|(?P<bool>TRUE|FALSE)"
    r"|(?P<fig>SPACES?|ZEROS?|ZEROES)"
    r"|(?P<val>.+)))\s*$", re.I)
RC_WORD = re.compile(r"(?<![A-Za-z0-9-])RETURN-CODE(?![A-Za-z0-9-])", re.I)
RC_SAVE = "CBLT-RC-SAVE"
# The statements that return from a program or end the run unit. In the
# COBOL a suite adds, they would return from the suite program in the
# middle of its test cases (see stop_in_suite).
SUITE_STOP = re.compile(r"(?<![A-Za-z0-9-])(GOBACK|EXIT\s+PROGRAM|STOP\s+RUN)(?![A-Za-z0-9-])", re.I)
# A MOCK CALL or MOCK PARAGRAPH block can end the program, as a routine
# that does not return does (an abend routine, the end activity of a
# dispatcher): with a STOP RUN on a line of its own, which the in-program
# copy replaces with a stop of the program (#81). A READ, a WRITE or an SQL
# statement never ends the program, so the other blocks cannot.
STOP_MOCK_KINDS = ("CALL", "PARAGRAPH")
MOCK_STOP_LINE = re.compile(r"^\s*STOP\s+RUN\s*\.?\s*$", re.I)
# MOCK CALL 'PROG' WHEN condition and VERIFY CALL 'PROG' WHEN condition: a
# COBOL condition on the fields of the program, checked at the CALL, for a
# program that is called with a function or activity code (#79)
WHEN_WORD = re.compile(r"(?<![A-Za-z0-9-])WHEN(?![A-Za-z0-9-])", re.I)
COUNT_FORM = re.compile(r"^(?P<head>.*?)\s*(?P<tail>(?:NEVER\s+HAPPENED|HAPPENED\s+(?:ONCE|\d+\s+TIMES?"
                        r"|AT\s+LEAST\s+\d+\s+TIMES?|(?:NO\s+MORE\s+THAN|AT\s+MOST)\s+\d+\s+TIMES?)))\s*$",
                        re.I | re.S)
# a token of a condition: a literal, with its prefix, is never split
COND_TOKEN = re.compile(r"""(?:[^\s()'"]*(?:'(?:[^']|'')*'|"(?:[^"]|"")*"))+[^\s()'"]*|[()]|[^\s()'"]+""")


class DslError(CobaltoError):
    """A syntax error in a .cblt file (CBLT-E200). The parser knows the line;
    whoever knows the file fills it in before the error leaves."""

    def __init__(self, line, detail, file="?"):
        super().__init__("E200", file=file, line=line, detail=detail)


class Stmt(NamedTuple):
    """One line of a suite: its line number in the .cblt, what it is
    ("COBOL", "EXPECT", "MOCK", "VERIFY" or "RUN") and its content: the text
    of the line, or the Mock or Verify it declares."""
    line: int
    kind: str
    payload: object


@dataclass
class Mock:
    """A MOCK ... END-MOCK block."""
    kind: str                   # PARAGRAPH, CALL, FILE, SQL or CLOCK
    name: str
    line: int
    where: str                  # "case" or "before": where it was declared
    body: list = field(default_factory=list)    # statements of a PARAGRAPH, CALL or SQL mock
    ops: dict = field(default_factory=dict)     # FILE mock: operation -> statements
    clock: dict = field(default_factory=dict)   # CLOCK mock: what is read -> literal
    op: Optional[str] = None    # FILE mock: the ON block being read by the parser
    cond: Optional[str] = None  # MOCK CALL ... WHEN condition: the condition, as written
    target: object = None       # set by the in-program generator: what it replaces
    variant: int = 0            # set by the in-program generator: its position on that target
    slot: int = 0               # set by the in-program generator: CBLT-MODE of a WHEN variant
    counter: int = 0            # set by the in-program generator: CBLT-HIT of a WHEN variant


@dataclass
class Verify:
    """A VERIFY ... HAPPENED ... line."""
    kind: str
    name: str
    mode: str                   # "exact", "atleast" or "nomore"
    count: int
    line: int
    text: str
    cond: Optional[str] = None  # VERIFY CALL ... WHEN condition: the condition, as written
    op: str = ""                # set by the in-program generator: the counted operation
    target: object = None       # set by the in-program generator


@dataclass
class Case:
    """A TESTCASE."""
    name: str
    line: int
    ignored: bool
    stmts: list = field(default_factory=list)       # Stmt
    kind: str = ""              # "interface" or "internal", set when the suite is generated
    reasons: list = field(default_factory=list)     # what makes it internal: {"construct", "line"}


@dataclass
class Suite:
    """A parsed .cblt file."""
    file: str
    id: Optional[str] = None
    line: int = 1                                   # line of TESTSUITE
    desc: str = ""
    program: Optional[str] = None                   # in-program mode: PROGRAM name | "path.cbl"
    ws: list = field(default_factory=list)          # Stmt of WORKING-STORAGE
    before: list = field(default_factory=list)      # Stmt of BEFORE-EACH
    after: list = field(default_factory=list)       # Stmt of AFTER-EACH
    cases: list = field(default_factory=list)       # Case
    mocks: list = field(default_factory=list)       # every Mock of the suite, in order
    verifies: list = field(default_factory=list)    # every Verify
    runs: list = field(default_factory=list)        # lines with RUN [USING ...] (in-program only)


def split_when(text):
    """(what comes before WHEN, the condition after it or None): the first
    WHEN outside the literals of text. The condition keeps its text as
    written, literals included."""
    masked = QUOTED.sub(lambda m: "x" * len(m.group(0)), text)
    m = WHEN_WORD.search(masked)
    if m is None:
        return text.strip(), None
    return text[:m.start()].strip(), text[m.end():].strip()


def condition_tokens(cond):
    """The tokens of a WHEN condition, for the generated COBOL to split it
    across lines: a literal is one token, with its prefix if it has one."""
    return COND_TOKEN.findall(cond)


def check_when(n, kind, cond, line, what):
    """CBLT-E200 for a WHEN that the suite language does not take."""
    if cond is None:
        return
    if kind != "CALL":
        raise DslError(n, f"{what} {kind} takes no WHEN: only MOCK CALL and VERIFY CALL do, to tell apart the "
                          "calls to one program by the value of its arguments")
    if not cond:
        raise DslError(n, f"{what} CALL ... WHEN needs a condition, such as WHEN CTL-ACTIVITY = 0101")
    if width(line) > 72:
        raise DslError(n, f"{what} CALL ... WHEN goes past column 72, counted in bytes: the condition is COBOL "
                          "and goes on the line of its " + what)
    # a quote left once the closed literals are masked opens one that does
    # not close: "O'NEIL" is a closed literal with a quote in it
    if re.search("['\"]", QUOTED.sub("", cond)):
        raise DslError(n, f"{what} CALL ... WHEN: a literal of the condition is not closed on its line")


def parse_verify(n, rest, line=""):
    toks = rest.split()
    if not toks or toks[0].upper() not in VERIFY_KINDS:
        raise DslError(n, "VERIFY needs PARAGRAPH, CALL, READ, WRITE, REWRITE, DELETE, START, OPEN, CLOSE, SQL, DLI, CLOCK or STOP")
    kind, name = toks[0].upper(), None
    after = rest.strip()[len(toks[0]):].strip()
    quoted = re.match(r"""^('[^']*'|"[^"]*")(.*)$""", after)
    if quoted:
        # a literal can hold spaces: VERIFY SQL 'UPDATE ACCOUNT' ...
        name, after = quoted.group(1), quoted.group(2)
    elif len(toks) > 1 and not (kind in NO_NAME_KINDS and toks[1].upper() in ("NEVER", "HAPPENED", "WHEN")):
        # the rest keeps its text: a WHEN condition can have a literal with spaces
        name, after = toks[1], after[len(toks[1]):]
    if name is None and kind not in NO_NAME_KINDS:
        raise DslError(n, f"VERIFY {kind} needs a name")
    if kind == "DLI":
        check_dli_name(n, "VERIFY", name)
    cond = None
    head, when = split_when(after)
    if when is not None and not head:
        counted = COUNT_FORM.match(when)
        cond, after = (counted.group("head"), counted.group("tail")) if counted else (when, "")
        check_when(n, kind, cond.strip(), line, "VERIFY")
        cond = cond.strip()
    tail = " ".join(after.split()).upper()
    pats = [(r"^NEVER HAPPENED$", "exact", 0), (r"^HAPPENED ONCE$", "exact", 1),
            (r"^HAPPENED (\d+) TIMES?$", "exact", None),
            (r"^HAPPENED AT LEAST (\d+) TIMES?$", "atleast", None),
            (r"^HAPPENED (?:NO MORE THAN|AT MOST) (\d+) TIMES?$", "nomore", None)]
    for pat, mode, cnt in pats:
        m = re.match(pat, tail)
        if m:
            count = cnt if cnt is not None else int(m.group(1))
            if count > MAX_VERIFY_COUNT:
                raise DslError(n, f"VERIFY: the count {count} is above {MAX_VERIFY_COUNT}, "
                                  "the largest count a VERIFY can check")
            return Verify(kind=kind, name=name or "", mode=mode, line=n, text=rest, count=count, cond=cond)
    raise DslError(n, "VERIFY: expected NEVER HAPPENED, HAPPENED ONCE, HAPPENED n TIMES, "
                      "HAPPENED AT LEAST n TIMES or HAPPENED NO MORE THAN n TIMES")


def parse_dsl(path):
    s = Suite(path)
    state, cur, mock = "head", None, None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for n, raw in enumerate(fh, 1):
            line = raw.rstrip("\n")
            if not line.strip() or COMMENT.match(line):
                continue
            m = KW.match(line)
            kw = m.group(1).upper() if m else None
            rest = m.group(2).strip() if m else ""
            if kw == "ON" and (mock is None or mock.kind != "FILE"):
                kw, rest = None, ""          # a bare ON is plain COBOL
            if mock is not None:
                # inside MOCK ... END-MOCK
                if kw == "END-MOCK":
                    mock = None
                elif mock.kind == "FILE" and kw == "ON":
                    mo = MOCK_ON_RE.match(rest)
                    if not mo:
                        raise DslError(n, "inside MOCK FILE: ON READ [AT END], ON WRITE, ON REWRITE, ON DELETE, ON START, ON OPEN or ON CLOSE")
                    mock.op = mo.group(1).upper()
                    body = mock.ops.setdefault(mock.op, [])
                    if mo.group(2):
                        body.append(Stmt(n, "COBOL", AREA_B + "SET CBLT-AT-END TO TRUE"))
                elif mock.kind == "CLOCK":
                    mc = CLOCK_RE.match(line)
                    if not mc:
                        raise DslError(n, "inside MOCK CLOCK: DATE 'yymmdd', DATE YYYYMMDD '...', DAY 'yyddd', DAY YYYYDDD '...', DAY-OF-WEEK 'd' or TIME 'hhmmsscc'")
                    kind = mc.group(1).upper() + (" " + mc.group(2).upper() if mc.group(2) else "")
                    mock.clock[kind] = mc.group(3)
                else:
                    if kw == "EXPECT":
                        item = Stmt(n, "EXPECT", rest)
                    elif kw is not None:
                        raise DslError(n, f"{kw} is not allowed inside a MOCK")
                    else:
                        item = Stmt(n, "COBOL", line)
                    if mock.kind == "FILE":
                        if mock.op is None:
                            raise DslError(n, "inside MOCK FILE the statements go after ON READ, ON WRITE, etc.")
                        mock.ops[mock.op].append(item)
                    else:
                        mock.body.append(item)
                continue
            if kw == "PROGRAM":
                if not rest:
                    raise DslError(n, "PROGRAM needs a program name or a quoted path")
                s.program = rest
                continue
            if kw == "MOCK":
                if state not in ("case", "before"):
                    raise DslError(n, "MOCK can only go inside a TESTCASE or BEFORE-EACH")
                mm = MOCK_RE.match(rest)
                if not mm:
                    raise DslError(n, "MOCK needs PARAGRAPH name, CALL 'PROG', FILE name, SQL ['text'], DLI ['function [segment] [options]'] or CLOCK")
                kind, name = mm.group(1).upper(), (mm.group(2) or "").strip()
                # an SQL text without quotes is SQL, which has a WHEN of its
                # own (CASE WHEN): only a quoted one can be followed by a WHEN
                if kind == "DLI":
                    check_dli_name(n, "MOCK", name)
                    cond = None
                elif kind == "CLOCK" or (kind == "SQL" and not name.startswith(("'", '"'))):
                    cond = None
                else:
                    name, cond = split_when(name)
                if kind in ("PARAGRAPH", "CALL", "FILE") and not name:
                    raise DslError(n, f"MOCK {kind} needs a name")
                check_when(n, kind, cond, line, "MOCK")
                mock = Mock(kind=kind, name=name, line=n, where=state, cond=cond)
                s.mocks.append(mock)
                (cur.stmts if state == "case" else s.before).append(Stmt(n, "MOCK", mock))
                continue
            if kw == "VERIFY":
                if state != "case":
                    raise DslError(n, "VERIFY outside a TESTCASE")
                v = parse_verify(n, rest, line)
                s.verifies.append(v)
                cur.stmts.append(Stmt(n, "VERIFY", v))
                continue
            if kw == "RUN":
                if state != "case":
                    raise DslError(n, "RUN outside a TESTCASE")
                s.runs.append(n)
                cur.stmts.append(Stmt(n, "RUN", rest))
                continue
            if kw == "TESTSUITE":
                parts = rest.split(None, 1)
                if not parts or not re.match(r"^[A-Za-z][A-Za-z0-9-]{0,29}$", parts[0]):
                    raise DslError(n, "TESTSUITE needs a program identifier (for example TSTDISC)")
                s.id, s.line = parts[0].upper(), n
                s.desc = parts[1].strip("'\"") if len(parts) > 1 else ""
                state = "head"
            elif kw == "WORKING-STORAGE":
                state = "ws"
            elif kw == "BEFORE-EACH":
                state = "before"
            elif kw == "AFTER-EACH":
                state = "after"
            elif kw in ("END-BEFORE", "END-AFTER"):
                state = "head"
            elif kw == "IGNORE":
                state = "ignore"
            elif kw == "TESTCASE":
                name = rest.strip("'\"")
                if not name:
                    raise DslError(n, "TESTCASE needs a quoted description")
                # CBLT-CASE-NAME is PIC X(60): 60 bytes, never half a character
                cur = Case(name=cut(name, 60), line=n, ignored=state == "ignore")
                s.cases.append(cur)
                state = "case"
            elif kw == "EXPECT":
                if state != "case":
                    raise DslError(n, "EXPECT outside a TESTCASE")
                cur.stmts.append(Stmt(n, "EXPECT", rest))
            else:
                item = Stmt(n, "COBOL", line)
                if state == "ws":
                    s.ws.append(item)
                elif state == "before":
                    s.before.append(item)
                elif state == "after":
                    s.after.append(item)
                elif state == "case":
                    cur.stmts.append(item)
                else:
                    raise DslError(n, "statement outside WORKING-STORAGE, BEFORE-EACH, AFTER-EACH or TESTCASE")
    if mock is not None:
        raise DslError(mock.line, "MOCK without END-MOCK")
    if not s.id:
        raise DslError(1, "TESTSUITE is missing")
    if not s.program and (s.mocks or s.verifies or s.runs):
        first = min([m.line for m in s.mocks] + [v.line for v in s.verifies] + s.runs)
        raise DslError(first, "MOCK, VERIFY and RUN are only valid in a suite with PROGRAM (in-program mode)")
    stop = stop_in_suite(s)
    if stop is not None:
        n, words, where, mock_kind = stop
        raise DslError(n, stop_message(words, where, mock_kind))
    return s


def stop_message(words, where, mock_kind):
    """What CBLT-E200 says about a GOBACK, EXIT PROGRAM or STOP RUN that
    stop_in_suite found, by where it is."""
    if mock_kind in STOP_MOCK_KINDS and words == "STOP RUN":
        return (f"STOP RUN in {where} goes on a line of its own, with nothing else in it: the copy "
                "replaces that line with a stop of the program. To give back a return code, MOVE it to "
                "RETURN-CODE on a line before the STOP RUN")
    if mock_kind in STOP_MOCK_KINDS:
        what = "CALL" if mock_kind == "CALL" else "paragraph"
        return (f"{words} in {where} would return from the suite in the middle of its test cases, and "
                f"the ones after it would not run. The block ends where the mocked {what} returns: to "
                "end the program, as a routine that does not return, write STOP RUN on a line of its "
                "own; to leave the block early, use IF ... ELSE")
    return (f"{words} in {where} would return from the suite in the middle of its test cases, and the "
            "ones after it would not run: a suite cannot contain GOBACK, EXIT PROGRAM or STOP RUN, "
            "except a STOP RUN on a line of its own in a MOCK CALL or MOCK PARAGRAPH block, where it "
            "ends the program. This is not about the stops of the program under test: in an "
            "in-program suite they end the test case, and VERIFY STOP counts them")


def stop_word(text):
    """The GOBACK, EXIT PROGRAM or STOP RUN in a line of COBOL of a suite,
    in its code area and outside its literals and comments, or None. A
    literal that goes on in the next line is cut where it opens."""
    c7, c8, c73 = fixed_columns(text)
    if text[c7:c8] in ("*", "/"):
        return None
    code = QUOTED.sub(" ", text[c8:c73]).split("*>", 1)[0]
    code = re.split(r"['\"]", code, maxsplit=1)[0]
    m = SUITE_STOP.search(code)
    return " ".join(m.group(1).upper().split()) if m else None


def mock_stop_line(text):
    """Whether a line of COBOL of a suite is a STOP RUN on its own: nothing
    else in its code area but STOP RUN and a period, which may be left
    out, and a comment after them."""
    c7, c8, c73 = fixed_columns(text)
    if text[c7:c8] in ("*", "/"):
        return False
    return bool(MOCK_STOP_LINE.match(text[c8:c73].split("*>", 1)[0]))


def mock_has_stop(m):
    """Whether a MOCK block ends the program: a MOCK CALL or MOCK
    PARAGRAPH with a STOP RUN on a line of its own (#81)."""
    return m.kind in STOP_MOCK_KINDS and any(k == "COBOL" and mock_stop_line(t) for _, k, t in m.body)


def stop_in_suite(s):
    """The first GOBACK, EXIT PROGRAM or STOP RUN in the COBOL of a suite
    that the generated program runs, as (line, statement, where it is,
    kind of the MOCK block it is in or None), or None: in BEFORE-EACH,
    AFTER-EACH, the test cases that are not ignored and the MOCK blocks
    they declare. The generated program is called by the driver once per
    suite, or again after a stop inside a RUN, and such a statement would
    return to the driver in the middle of a test case: the test cases
    after it would never run. A STOP RUN on a line of its own in a MOCK
    CALL or MOCK PARAGRAPH block is not one: the in-program copy replaces
    it with a stop of the program (mock_has_stop). A COPY in the suite is
    not read, so the driver's check of the test cases a suite reported
    (CBLT-W313) is what catches one inside a copybook."""
    blocks = [("BEFORE-EACH", s.before), ("AFTER-EACH", s.after)]
    blocks += [(f"test case '{c.name}'", c.stmts) for c in s.cases if not c.ignored]
    found = []
    for where, stmts in blocks:
        for n, kind, payload in stmts:
            lines = [(n, payload, where, None)] if kind == "COBOL" else []
            if kind == "MOCK":
                inner = list(payload.body) + [x for body in payload.ops.values() for x in body]
                lines = [(m, text, f"the MOCK {payload.kind} block of {where}", payload.kind)
                         for m, k, text in inner if k == "COBOL"]
            for m, text, at, mock_kind in lines:
                words = stop_word(text)
                if words and not (mock_kind in STOP_MOCK_KINDS and mock_stop_line(text)):
                    found.append((m, words, at, mock_kind))
    return min(found, key=lambda x: x[0]) if found else None


def mentions_return_code(text):
    """Whether a line of COBOL names the RETURN-CODE special register,
    outside its literals."""
    return bool(RC_WORD.search(QUOTED.sub("", text)))


def suite_uses_return_code(s):
    """Whether a statement of the suite names RETURN-CODE: in its test
    cases, BEFORE-EACH, AFTER-EACH or the body of a mock. RETURN-CODE is an
    extension to COBOL 85, so the generators only add the statements that
    keep it when the suite or the program under test already uses it."""
    stmts = list(s.before) + list(s.after)
    for c in s.cases:
        stmts.extend(c.stmts)
    for m in s.mocks:
        stmts.extend(m.body)
        for body in m.ops.values():
            stmts.extend(body)
    conds = [m.cond for m in s.mocks if m.cond] + [v.cond for v in s.verifies if v.cond]
    return any(isinstance(text, str) and mentions_return_code(text) for _, _, text in stmts) or \
        any(mentions_return_code(c) for c in conds)


def lib_call(w, text, origin, indent=0):
    """A CALL to Cobalto's library. With the compilers that have RETURN-CODE,
    a CALL sets it to the return code of the called program, zero. When the
    writer keeps it (w.keep_rc), it is saved before the CALL and restored
    after, so that an assert does not change what the program under test
    left in it."""
    if w.keep_rc:
        w.b(f"MOVE RETURN-CODE TO {RC_SAVE}", origin, indent)
    w.b(text, origin, indent)
    if w.keep_rc:
        w.b(f"MOVE {RC_SAVE} TO RETURN-CODE", origin, indent)


def gen_expect(w, origin, text):
    m = EXPECT_RE.match(text.strip())
    if not m:
        raise DslError(origin[1], f"unrecognized EXPECT: {text}")
    subj = m.group("subj")
    neg = bool(m.group("not"))
    fig = (m.group("fig") or "").upper()
    if neg and (m.group("contain") or m.group("numeric") or m.group("gt") or m.group("lt")
                or m.group("between") or fig.startswith("ZERO")):
        # the core has no negated form of these checks: saying so is better
        # than a check that passes whatever the value is
        raise DslError(origin[1], "NOT is only supported with 'text', SPACES, TRUE or FALSE; "
                                  "for a number, write the opposite check (for example LESS THAN)")
    w.move_literal(cut("EXPECT " + text.strip(), 60), "CBLT-MSG", origin)
    if m.group("contain"):
        w.b(f"MOVE {m.group('cval').strip()} TO CBLT-EXP", origin)
        w.b(f"MOVE {subj} TO CBLT-ACT", origin)
        lib_call(w, 'CALL "CBLTCT" USING CBLT-CTX', origin)
    elif m.group("numeric"):
        w.b(f"MOVE {m.group('nval').strip()} TO CBLT-EXP-NUM", origin)
        w.b(f"MOVE {subj} TO CBLT-ACT-NUM", origin)
        lib_call(w, 'CALL "CBLTEQN" USING CBLT-CTX', origin)
    elif m.group("gt") or m.group("lt"):
        val = (m.group("gval") or m.group("lval")).strip()
        w.b(f"COMPUTE CBLT-EXP-NUM = {val}", origin)
        w.b(f"MOVE {subj} TO CBLT-ACT-NUM", origin)
        prog = "CBLTGT" if m.group("gt") else "CBLTLT"
        lib_call(w, f'CALL "{prog}" USING CBLT-CTX', origin)
    elif m.group("between"):
        w.b(f"COMPUTE CBLT-EXP-NUM = {m.group('b1').strip()}", origin)
        w.b(f"COMPUTE CBLT-EXP-NUM2 = {m.group('b2').strip()}", origin)
        w.b(f"MOVE {subj} TO CBLT-ACT-NUM", origin)
        lib_call(w, 'CALL "CBLTBT" USING CBLT-CTX', origin)
    elif m.group("bool"):
        want = m.group("bool").upper()
        w.b(f"IF {subj}", origin)
        w.b('MOVE "TRUE" TO CBLT-ACT', origin, 4)
        w.b("ELSE", origin)
        w.b('MOVE "FALSE" TO CBLT-ACT', origin, 4)
        w.b("END-IF", origin)
        w.b(f'MOVE "{want}" TO CBLT-EXP', origin)
        lib_call(w, f'CALL "{"CBLTNE" if neg else "CBLTEQ"}" USING CBLT-CTX', origin)
    elif fig:
        if fig.startswith("SPACE"):
            w.b("MOVE SPACES TO CBLT-EXP", origin)
            w.b(f"MOVE {subj} TO CBLT-ACT", origin)
            lib_call(w, f'CALL "{"CBLTNE" if neg else "CBLTEQ"}" USING CBLT-CTX', origin)
        else:
            w.b("MOVE ZERO TO CBLT-EXP-NUM", origin)
            w.b(f"MOVE {subj} TO CBLT-ACT-NUM", origin)
            lib_call(w, 'CALL "CBLTEQN" USING CBLT-CTX', origin)
    else:
        val = m.group("val").strip()
        w.b(f"MOVE {val} TO CBLT-EXP", origin)
        w.b(f"MOVE {subj} TO CBLT-ACT", origin)
        lib_call(w, f'CALL "{"CBLTNE" if neg else "CBLTEQ"}" USING CBLT-CTX', origin)


def gen_suite(s, keep_rc=False):
    """COBOL of an external suite. keep_rc: a program under test uses
    RETURN-CODE (the suite itself is checked here)."""
    w = CobolWriter()
    w.keep_rc = keep_rc or suite_uses_return_code(s)
    f = s.file
    w.a("IDENTIFICATION DIVISION.")
    w.a(f"PROGRAM-ID. {s.id}.")
    w.comment(f"GENERATED BY CBLT from {os.path.basename(f)}. DO NOT EDIT.")
    w.a("DATA DIVISION.")
    w.a("WORKING-STORAGE SECTION.")
    w.a("01  CBLT-CASE-NAME            PIC X(60).")
    w.a("01  CBLT-CASE-STAT            PIC X.")
    if w.keep_rc:
        w.a(f"01  {RC_SAVE}              PIC S9(9).")
    for n, _, text in s.ws:
        w.raw(text, (f, n))
    w.a("LINKAGE SECTION.")
    w.a("01  CBLT-CTX.")
    w.b("COPY CBLTCTX.")
    w.a("PROCEDURE DIVISION USING CBLT-CTX.")
    w.a("CBLT-MAIN.")
    for i, _ in enumerate(s.cases, 1):
        w.b(f"PERFORM CBLT-CASE-{i}")
    if w.keep_rc:
        # the return code of the last case must not become the exit code of the test binary
        w.b("MOVE ZERO TO RETURN-CODE")
    w.b("EXIT PROGRAM.")
    w.a("CBLT-BEFORE.")
    for n, _, text in s.before:
        w.raw(text, (f, n))
    w.b("CONTINUE.")
    w.a("CBLT-AFTER.")
    for n, _, text in s.after:
        w.raw(text, (f, n))
    w.b("CONTINUE.")
    for i, c in enumerate(s.cases, 1):
        o = (f, c.line)
        c.kind, c.reasons = "interface", []     # external mode: always through CALL
        w.a(f"CBLT-CASE-{i}.")
        w.move_literal(c.name, "CBLT-CASE-NAME", o)
        w.b(f'MOVE "{"I" if c.ignored else "C"}" TO CBLT-CASE-STAT', o)
        w.b('CALL "CBLTCAS" USING CBLT-CTX CBLT-CASE-NAME', o)
        w.b("CBLT-CASE-STAT", o, 16)
        w.b('DISPLAY "CBLT-C|" CBLT-CASE-NAME', o)
        if not c.ignored:
            if w.keep_rc:
                w.b("MOVE ZERO TO RETURN-CODE", o)
            w.b("PERFORM CBLT-BEFORE", o)
            for n, kind, text in c.stmts:
                if kind == "EXPECT":
                    gen_expect(w, (f, n), text)
                else:
                    w.raw(text, (f, n))
            w.b("PERFORM CBLT-AFTER", o)
        w.b("CONTINUE.")
    w.a(f"END PROGRAM {s.id}.")
    return w
