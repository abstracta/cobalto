#!/usr/bin/env python3
"""cobparse - minimal COBOL parser for Cobalto (CBLT). Stdlib only, written from scratch.

It is not a full parser of the language: it understands just enough for
the CLI to rewrite a program in in-program mode:

  - fixed format (columns 1-6 sequence, 7 indicator, 8-72 code) and
    free format; comments, debug lines and literal continuations with
    "-" in column 7
  - literals joined with "&" (COBOL 2002), in either format: each
    literal and each "&" is a token of its own, so a statement that
    joins literals over several lines keeps its extent
  - COPY name [OF/IN lib] [REPLACING ...] resolved by looking for the
    copybook in a list of directories; the expanded text remembers
    which file and line each line came from
  - divisions and sections, PROGRAM-ID, END PROGRAM, the USING of the
    PROCEDURE DIVISION, SELECT (name, FILE STATUS), FD and its
    records, WORKING-STORAGE/LINKAGE items with level and name
  - paragraphs and sections of the PROCEDURE DIVISION with their token
    and line ranges
  - statements with their exact extent, including multi-line ones with
    conditional phrases (AT END, NOT AT END, INVALID KEY, ON
    EXCEPTION, ON SIZE ERROR, ON OVERFLOW) and END-xxx terminators,
    IF/ELSE, EVALUATE/WHEN, inline PERFORM, SEARCH and EXEC ... END-EXEC

What it does not do: validate syntax, resolve types, REPLACE, nested
programs. If something is not understood, it advances token by token
without breaking.
"""
import os
import re

COPY_EXTS = ["", ".cpy", ".CPY", ".cob", ".COB", ".cbl", ".CBL", ".copy", ".COPY",
             ".lib", ".LIB", ".inc", ".INC"]

VERBS = {
    "ACCEPT", "ADD", "ALLOCATE", "ALTER", "CALL", "CANCEL", "CLOSE", "COMMIT",
    "COMPUTE", "CONTINUE", "DELETE", "DISABLE", "DISPLAY", "DIVIDE", "ENABLE",
    "ENTRY", "EVALUATE", "EXEC", "EXIT", "FREE", "GENERATE", "GO", "GOBACK", "IF",
    "INITIALIZE", "INITIATE", "INSPECT", "INVOKE", "JSON", "MERGE", "MOVE",
    "MULTIPLY", "OPEN", "PERFORM", "PURGE", "RAISE", "READ", "READY", "RECEIVE",
    "RELEASE", "RESET", "RESUME", "RETURN", "REWRITE", "ROLLBACK", "SEARCH",
    "SEND", "SET", "SORT", "START", "STOP", "STRING", "SUBTRACT", "SUPPRESS",
    "TERMINATE", "UNLOCK", "UNSTRING", "VALIDATE", "WRITE", "XML",
}

TERMINATORS = {
    "END-ACCEPT", "END-ADD", "END-CALL", "END-COMPUTE", "END-DELETE",
    "END-DISPLAY", "END-DIVIDE", "END-EVALUATE", "END-EXEC", "END-IF",
    "END-INVOKE", "END-JSON", "END-MULTIPLY", "END-PERFORM", "END-READ",
    "END-RECEIVE", "END-RETURN", "END-REWRITE", "END-SEARCH", "END-START",
    "END-STRING", "END-SUBTRACT", "END-UNSTRING", "END-WRITE", "END-XML",
}

ARITH = {"ADD", "SUBTRACT", "MULTIPLY", "DIVIDE", "COMPUTE"}
VERB_PHRASES = {
    "READ": {"AT END", "INVALID KEY"},
    "RETURN": {"AT END"},
    "WRITE": {"INVALID KEY", "AT EOP"},
    "REWRITE": {"INVALID KEY"},
    "DELETE": {"INVALID KEY"},
    "START": {"INVALID KEY"},
    "CALL": {"ON EXCEPTION", "ON OVERFLOW"},
    "STRING": {"ON OVERFLOW"},
    "UNSTRING": {"ON OVERFLOW"},
    "SEARCH": {"AT END"},
    # ACCEPT and DISPLAY have ON EXCEPTION in COBOL 2002, but in legacy
    # code "CALL ... ON EXCEPTION DISPLAY x NOT ON EXCEPTION ..." the NOT
    # belongs to the CALL; they are treated as simple verbs on purpose.
}
for _v in ARITH:
    VERB_PHRASES[_v] = {"ON SIZE ERROR"}

DATA_SECTIONS = ("FILE", "WORKING-STORAGE", "LOCAL-STORAGE", "LINKAGE", "REPORT",
                 "SCREEN", "COMMUNICATION")

WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_$#@-]*")
NUM_RE = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)$")

# The SQLCA that stands in for the precompiler's when a profile has none
# ("exec_sql": "mock"). Written for Cobalto from the documented field names
# and layout (136 bytes), in standard COBOL 85: COMP where the vendors use
# COMP-4 or COMP-5. Column 1 of each line is Area A.
SQLCA_LINES = (
    "01  SQLCA.",
    '    05  SQLCAID               PIC X(8) VALUE "SQLCA".',
    "    05  SQLCABC               PIC S9(9) COMP VALUE 136.",
    "    05  SQLCODE               PIC S9(9) COMP VALUE 0.",
    "    05  SQLERRM.",
    "        49  SQLERRML          PIC S9(4) COMP VALUE 0.",
    "        49  SQLERRMC          PIC X(70) VALUE SPACES.",
    "    05  SQLERRP               PIC X(8) VALUE SPACES.",
    "    05  SQLERRD               PIC S9(9) COMP OCCURS 6 TIMES.",
    "    05  SQLWARN.",
) + tuple(f"        10  SQLWARN{c}          PIC X VALUE SPACE." for c in "01234567") + (
    "    05  SQLEXT.",
    "        10  SQLWARN8          PIC X VALUE SPACE.",
    "        10  SQLWARN9          PIC X VALUE SPACE.",
    "        10  SQLWARNA          PIC X VALUE SPACE.",
    '        10  SQLSTATE          PIC X(5) VALUE "00000".',
)

_NAME_END = r"(?![A-Za-z0-9-])"
_EXEC_SQL_BLOCK = re.compile(r"^\s*EXEC\s+SQL" + _NAME_END + r"(.*?)(?<![A-Za-z0-9-])END-EXEC" + _NAME_END
                             + r"\s*(\.?)(.*)$", re.I | re.S)


def sql_verb(text):
    """The first word of an embedded SQL statement, in uppercase; for the
    declarations a precompiler resolves (they do not execute), DECLARE,
    BEGIN DECLARE, END DECLARE, INCLUDE or WHENEVER."""
    words = text.upper().split()
    if not words:
        return ""
    if words[0] in ("BEGIN", "END") and words[1:2] == ["DECLARE"]:
        return words[0] + " DECLARE"
    return words[0]


def sql_is_declaration(text):
    return sql_verb(text) in ("DECLARE", "BEGIN DECLARE", "END DECLARE", "INCLUDE", "WHENEVER")


class ParseError(Exception):
    pass


class Line:
    """A physical line of the expanded source file."""
    __slots__ = ("text", "no", "origin", "kind", "code", "code_col")

    def __init__(self, text, no, origin, kind, code, code_col):
        self.text, self.no, self.origin = text, no, origin
        self.kind, self.code, self.code_col = kind, code, code_col   # kind: code cont comment blank directive

    def __repr__(self):
        return f"Line({self.no},{self.kind},{self.text!r})"


class Token:
    __slots__ = ("kind", "text", "up", "line", "col", "end_line", "end_col")

    def __init__(self, kind, text, line, col):
        self.kind, self.text, self.up = kind, text, text.upper()   # kind: word num lit sep pic
        self.line, self.col, self.end_line, self.end_col = line, col, line, col + len(text) - 1

    def __repr__(self):
        return f"{self.kind}:{self.text}@{self.line}"


class Stmt:
    """A PROCEDURE DIVISION statement: tokens [start, end)."""
    __slots__ = ("verb", "start", "end", "terminated", "phrases", "main_end", "depth", "line", "end_line")

    def __init__(self, verb, start):
        self.verb, self.start, self.end = verb, start, start
        self.terminated, self.phrases, self.main_end, self.depth = False, [], start, 0
        self.line = self.end_line = 0

    @property
    def has_phrase(self):
        return bool(self.phrases)

    def needs_terminator(self):
        """True if the statement depends on the period to be closed."""
        if self.terminated:
            return False
        if self.verb in ("IF", "EVALUATE", "SEARCH"):
            return True
        if self.verb == "PERFORM":
            return self.depth == -1          # -1 marks an inline PERFORM
        return self.has_phrase

    def terminator(self):
        return "END-" + self.verb


class Paragraph:
    __slots__ = ("name", "section", "is_section", "header", "body_start", "body_end", "line", "end_line")

    def __init__(self, name, section, is_section, header):
        self.name, self.section, self.is_section, self.header = name, section, is_section, header
        self.body_start = self.body_end = header
        self.line = self.end_line = 0


class DataItem:
    __slots__ = ("level", "name", "line", "section", "fd", "tok")

    def __init__(self, level, name, line, section, fd, tok):
        self.level, self.name, self.line, self.section, self.fd, self.tok = level, name, line, section, fd, tok


# ---------------------------------------------------------------- format and COPY
def detect_format(text_lines):
    for raw in text_lines[:400]:
        s = raw.strip()
        if re.match(r"^>>\s*SOURCE\s+(FORMAT\s+)?(IS\s+)?FREE\b", s, re.I):
            return "free"
        if re.match(r"^>>\s*SOURCE\s+(FORMAT\s+)?(IS\s+)?FIXED\b", s, re.I):
            return "fixed"
        if re.search(r"\$SET\s+SOURCEFORMAT\s*\(?\s*\"?FREE", s, re.I):
            return "free"
    for raw in text_lines:
        m = re.match(r"^(\s*)(IDENTIFICATION|ID|PROGRAM-ID)\b", raw, re.I)
        if m:
            return "free" if len(m.group(1).expandtabs(8)) < 7 else "fixed"
    return "fixed"


def fixed_columns(text):
    """Where columns 7, 8 and 73 of a fixed-format line start, as positions
    in its text. The compiler counts columns in bytes (GnuCOBOL 3.2 reads
    the indicator at the 7th byte and cuts a line at its 72nd), so they are
    counted in the bytes the line is written with: a character outside
    ASCII takes two or more in UTF-8, and a byte of a source that is not
    UTF-8, kept as a surrogate (load_lines), takes one. Column 7 is the
    character that holds the 7th byte, even when it starts before it (the
    compiler rejects such an indicator); column 8 is the first character
    that starts after it; column 73 is the first character that does not
    end by the 72nd byte, so a character cut by that column is left out of
    the code area. Written here so that the parser imports nothing."""
    if text.isascii():
        n = len(text)
        return min(6, n), min(7, n), min(72, n)
    c7 = c8 = None
    used = 0
    for i, ch in enumerate(text):
        size = len(ch.encode("utf-8", "surrogateescape"))
        if c7 is None and used + size > 6:
            c7 = i
        if c8 is None and used >= 7:
            c8 = i
        if used + size > 72:
            return c7, c8, i
        used += size
    n = len(text)
    return (n if c7 is None else c7), (n if c8 is None else c8), n


# What the parser reads in column 7 of a fixed-format line: a space, a
# comment (* and /), a continuation (-), a debugging line (D and d) and a
# directive ($, as in $SET, and >> written from column 7). GnuCOBOL 3.2.0
# rejects any other byte there ("invalid indicator"), in each of the
# dialects that tests/dialects checks, so the parser does not know what such
# a line is: unknown_indicator finds it.
INDICATORS = " */-Dd$"


def unknown_indicator(raw):
    """The byte in column 7 of a fixed-format line when it is not an
    indicator the parser knows, as a message shows it: 'X' when it is
    printable ASCII and X'91' otherwise; None when it is one, or when the
    line ends before column 7. Column 7 is the 7th byte of the line as it is
    written, as the compiler counts it: in UTF-8, a character outside ASCII
    in the sequence area moves it, and one that holds bytes 6 and 7 puts
    its second byte there, which is what the compiler reports (for
    fixed_columns, that character is column 7)."""
    data = raw.expandtabs(8).encode("utf-8", "surrogateescape")
    ind = data[6:7]
    if not ind or ind.decode("latin-1") in INDICATORS or data[6:8] == b">>":
        return None
    if 0x20 < ind[0] < 0x7F:
        return f"'{ind.decode('ascii')}'"
    return f"X'{ind[0]:02X}'"


def classify(raw, fmt):
    """Return (kind, code, code_col) for a physical line."""
    text = raw.expandtabs(8).rstrip("\n").rstrip()
    if fmt == "fixed":
        c7, c8, c73 = fixed_columns(text)
        col = c8 + 1          # column 8, as a position in the text: tokens index the line
        if not text[c7:].strip():
            return "blank", "", col
        ind = text[c7]
        code = text[c8:c73]
        if ind in "*/":
            return "comment", "", col
        if ind in "Dd":
            return "comment", "", col
        if ind == "-":
            return "cont", code, col
        if ind == "$":
            return "directive", "", col
        if code.lstrip().startswith(">>") or code.lstrip().startswith("$"):
            return "directive", "", col
        return "code", code, col
    s = text.lstrip()
    if not s:
        return "blank", "", 1
    if s.startswith("*>") or text[:1] in "*/":
        return "comment", "", 1
    if s.startswith(">>") or s.startswith("$"):
        return "directive", "", 1
    return "code", text, 1


def in_literal(text):
    """Whether text ends inside a literal that is still open."""
    quote = None
    for c in text:
        if quote is None and c in "'\"":
            quote = c
        elif c == quote:
            quote = None
    return quote is not None


def without_comment(code):
    """The code of a line without its inline comment: what is written before
    the first *> that is not inside a literal."""
    quote = None
    for i, c in enumerate(code):
        if quote is None and c in "'\"":
            quote = c
        elif c == quote:
            quote = None
        elif quote is None and code.startswith("*>", i):
            return code[:i]
    return code


# the word COPY whole: COPY-RECORD is a name, not a COPY statement
COPY_WORD = r"COPY(?![A-Za-z0-9-])"


def split_copy_stmt(code):
    """If the code area contains 'COPY' as its first word or
    right after a period, return (before, from_copy)."""
    if re.match(r"^\s*" + COPY_WORD, code, re.I):
        return "", code
    for m in re.finditer(r"\.\s+" + COPY_WORD, code, re.I):
        if not in_literal(code[:m.start()]):
            return code[:m.start() + 1], code[m.start() + 1:]
    return None


def find_copybook(name, dirs):
    name = name.strip("'\"")
    for d in dirs:
        for cand in (name, name.upper(), name.lower()):
            for ext in COPY_EXTS:
                p = os.path.join(d, cand + ext)
                if os.path.isfile(p):
                    return p
    return None


def parse_copy_clause(text):
    """'COPY X OF LIB REPLACING ==A== BY ==B== LEADING ==Y== BY ==Z==.' ->
    (name, [(a, b, part), ...]); part is "LEADING" or "TRAILING" when the
    pair replaces the start or the end of a word, and "" when it replaces
    the whole text."""
    body = text.strip()
    if body.endswith("."):
        body = body[:-1]
    m = re.match(r"^COPY\s+('[^']*'|\"[^\"]*\"|[A-Za-z0-9][A-Za-z0-9_$#@.-]*)", body, re.I)
    if not m:
        raise ParseError(f"unrecognized COPY: {text.strip()}")
    name = m.group(1)
    rest = body[m.end():]
    reps = []
    rm = re.search(r"\bREPLACING\b", rest, re.I)
    if rm:
        rest = rest[rm.end():]
        pat = re.compile(r"\s*(?:(LEADING|TRAILING)\s+)?(==.*?==|'[^']*'|\"[^\"]*\"|\S+)"
                         r"\s+BY\s+(==.*?==|'[^']*'|\"[^\"]*\"|\S+)", re.I | re.S)
        for part, a, b in pat.findall(rest):
            strip = lambda x: x[2:-2] if x.startswith("==") else x
            reps.append((strip(a).strip(), strip(b).strip(), part.upper()))
    return name, reps


_LITERAL = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*\"""")


def replace_part(text, a, b, part):
    """text with a replaced by b at the start (LEADING) or at the end
    (TRAILING) of each word that starts or ends with it. A literal is one
    word of the text, never a word that starts with a: it is left as it is."""
    a = re.escape(a)
    pat = r"(?<![A-Za-z0-9-])" + a if part == "LEADING" else a + r"(?![A-Za-z0-9-])"
    out, last = [], 0
    for m in _LITERAL.finditer(text):
        out.append(re.sub(pat, lambda _: b, text[last:m.start()], flags=re.I))
        out.append(m.group(0))
        last = m.end()
    out.append(re.sub(pat, lambda _: b, text[last:], flags=re.I))
    return "".join(out)


def apply_replacing(lines, reps):
    if not reps:
        return lines
    out = []
    for text in lines:
        for a, b, part in reps:
            if part:
                text = replace_part(text, a, b, part)
            elif re.match(r"^[A-Za-z0-9-]+$", a):
                text = re.sub(r"(?<![A-Za-z0-9-])" + re.escape(a) + r"(?![A-Za-z0-9-])", b, text, flags=re.I)
            else:
                text = text.replace(a, b)
        out.append(text)
    return out


def exec_sql_block(raw, i, fmt, pattern=_EXEC_SQL_BLOCK):
    """If the code of line i starts an EXEC SQL ... END-EXEC block, returns
    (index of its last line, the words between EXEC SQL and END-EXEC, the
    text that follows END-EXEC and its period on that line); otherwise
    None."""
    kind, code, _ = classify(raw[i], fmt)
    if kind != "code" or not re.match(r"^\s*EXEC" + _NAME_END, code, re.I):
        return None
    parts, j = [code], i
    while not re.search(r"(?<![A-Za-z0-9-])END-EXEC" + _NAME_END, parts[-1], re.I):
        j += 1
        if j >= len(raw):
            return None
        k2, c2, _ = classify(raw[j], fmt)
        if k2 in ("code", "cont"):
            parts.append(c2)
    m = pattern.match(" ".join(parts))
    if not m:
        return None
    return j, m.group(1).split(), m.group(3).strip()


def has_exec(path, interface):
    """Whether the code of a source file (not its comments, not its
    copybooks) contains EXEC interface (SQL or DLI): without a precompiler
    or a translator it cannot be compiled. The source is read as load_lines reads it, so that a byte that
    is not UTF-8 takes one column, as it does for the compiler."""
    with open(path, encoding="utf-8", errors="surrogateescape") as fh:
        raw = fh.read().splitlines()
    fmt = detect_format(raw)
    code = []
    for r in raw:
        kind, c, _ = classify(r, fmt)
        if kind in ("code", "cont"):
            code.append(without_comment(c))
    text = re.sub(r"""'(?:[^']|'')*'|"(?:[^"]|"")*\"""", " ", " ".join(code))
    return re.search(r"(?<![A-Za-z0-9-])EXEC\s+" + interface + _NAME_END, text, re.I) is not None


def has_exec_sql(path):
    return has_exec(path, "SQL")


def has_exec_dli(path):
    return has_exec(path, "DLI")


def static_links(path):
    """What a source file asks of the link and what it gives to it, read
    from its own code (not its comments, not its copybooks) without parsing
    the program: (names, calls). names are the names it defines, in
    uppercase: each PROGRAM-ID and each ENTRY literal. calls are its CALL
    STATIC statements with a literal name, [(line, literal as written, name
    in uppercase)]: GnuCOBOL resolves those when it links, not when the
    CALL runs. A CALL STDCALL changes the calling convention only, and is
    not here."""
    with open(path, encoding="utf-8", errors="surrogateescape") as fh:
        raw = fh.read().splitlines()
    fmt = detect_format(raw)
    lines = []
    for n, r in enumerate(raw, 1):
        kind, code, col = classify(r, fmt)
        lines.append(Line(r, n, None, kind, code, col))
    toks = tokenize(lines, fmt)
    names, calls = set(), []
    for i, t in enumerate(toks):
        if t.kind != "word":
            continue
        rest = toks[i + 1:i + 3]
        if t.up == "PROGRAM-ID":
            rest = [x for x in rest if x.text != "."][:1]
            if rest:
                names.add(rest[0].text.strip("'\"").upper())
        elif t.up == "ENTRY" and rest and rest[0].kind == "lit":
            names.add(rest[0].text[1:-1].upper())
        elif (t.up == "CALL" and len(rest) == 2 and rest[0].kind == "word" and rest[0].up == "STATIC"
              and rest[1].kind == "lit" and rest[1].text[:1] in "'\""):
            calls.append((t.line, rest[1].text, rest[1].text[1:-1].upper()))
    return names, calls


def load_lines(path, copy_dirs=None, fmt=None, _depth=0, _reps=None, sql_stub=False, _in_proc=False, unknown=None):
    """Read a source file, expand COPY and return (format, [Line]).

    unknown: a list that receives (file, line, character) for each line of
    the file, and then of each copybook as it is expanded, that has in
    column 7 a character that is not an indicator (unknown_indicator), read
    before REPLACING, as the compiler reads it.

    sql_stub: there is no precompiler, so this does what one would do with
    the declarations: EXEC SQL INCLUDE SQLCA becomes SQLCA_LINES, EXEC SQL
    INCLUDE member is expanded like a COPY, and in the DATA DIVISION the
    DECLARE and BEGIN/END DECLARE SECTION blocks are left out. The
    statements of the PROCEDURE DIVISION are left to the rewriter.

    The lines keep every byte of the file: a byte that is not part of a
    valid UTF-8 character is kept as a lone surrogate, as cobolgen.open_source
    does (written here so that the parser imports nothing), so the
    in-program and instrumented copies hold the bytes of the program, and
    of its copybooks, whatever their code page."""
    with open(path, encoding="utf-8", errors="surrogateescape") as fh:
        raw = written = fh.read().splitlines()
    if _reps:
        raw = apply_replacing(raw, _reps)
    if fmt is None:
        fmt = detect_format(raw)
    if unknown is not None and fmt == "fixed":
        for n, line in enumerate(written, 1):
            ind = unknown_indicator(line)
            if ind:
                unknown.append((path, n, ind))
    dirs = [os.path.dirname(os.path.abspath(path))] + list(copy_dirs or [])
    out = []
    i = 0
    while i < len(raw):
        text = raw[i].expandtabs(8).rstrip("\n").rstrip()
        kind, code, col = classify(text, fmt)
        if kind == "code" and re.search(r"(?<![A-Za-z0-9-])PROCEDURE\s+DIVISION" + _NAME_END, code, re.I):
            _in_proc = True
        if kind == "code" and sql_stub:
            block = exec_sql_block(raw, i, fmt)
            verb = sql_verb(" ".join(block[1])) if block else ""
            if verb == "INCLUDE" or (verb in ("DECLARE", "BEGIN DECLARE", "END DECLARE") and not _in_proc):
                j, words, rest = block
                if rest:
                    raise ParseError(f"text after END-EXEC of EXEC SQL {verb} at {path}:{j + 1}: "
                                     f"without a precompiler the block has to end its line")
                if verb == "INCLUDE":
                    name = words[1].strip("'\"") if len(words) > 1 else ""
                    if name.upper() == "SQLCA":
                        for s in SQLCA_LINES:
                            k3, c3, col3 = classify(" " * 7 + s, fmt)
                            out.append(Line(" " * 7 + s, 0, (path, i + 1), k3, c3, col3))
                    else:
                        cp = find_copybook(name, dirs)
                        if not cp:
                            raise ParseError(f"member '{name}' of EXEC SQL INCLUDE not found "
                                             f"(searched in {', '.join(dirs)}); referenced in {path}:{i + 1}")
                        if _depth > 20:
                            raise ParseError(f"EXEC SQL INCLUDE nested too deeply at {path}:{i + 1}")
                        _, sub = load_lines(cp, copy_dirs, fmt, _depth + 1, None, sql_stub, _in_proc, unknown)
                        out.extend(sub)
                i = j + 1
                continue
        if kind == "code":
            sp = split_copy_stmt(code)
            if sp:
                before, copy_text = sp
                # join lines up to the period that closes the COPY; a
                # comment after *> on any of them is not part of it
                j = i
                full = without_comment(copy_text)
                while not re.search(r"\.\s*$", full) and j + 1 < len(raw):
                    j += 1
                    k2, c2, _ = classify(raw[j], fmt)
                    if k2 == "code":
                        full += " " + without_comment(c2).strip()
                name, reps = parse_copy_clause(full)
                if before.strip():
                    pre = text[:col - 1] + before.rstrip()
                    out.append(Line(pre, 0, (path, i + 1), "code", before, col))
                cp = find_copybook(name, dirs)
                if not cp:
                    raise ParseError(f"copybook '{name.strip(chr(39) + chr(34))}' not found "
                                     f"(searched in {', '.join(dirs)}); referenced in {path}:{i + 1}")
                if _depth > 20:
                    raise ParseError(f"COPY nested too deeply at {path}:{i + 1}")
                _, sub = load_lines(cp, copy_dirs, fmt, _depth + 1, reps, sql_stub, _in_proc, unknown)
                out.extend(sub)
                i = j + 1
                continue
        out.append(Line(text, 0, (path, i + 1), kind, code, col))
        i += 1
    if _depth == 0:
        for n, ln in enumerate(out, 1):
            ln.no = n
    return fmt, out


def unknown_indicators(path, copy_dirs=None, sql_stub=False):
    """[(file, line, character)] of the lines of a program and of its
    copybooks that have in column 7 a character that is not an indicator,
    as Program.unknown_indicators lists them, without parsing the program."""
    found = []
    load_lines(path, copy_dirs, sql_stub=sql_stub, unknown=found)
    return found


# ---------------------------------------------------------------- tokenizer
def tokenize(lines, fmt):
    tokens = []
    pending = None        # open literal: [quote, text, line, col]
    pic_next = False
    for ln in lines:
        if ln.kind not in ("code", "cont"):
            continue
        s, n = ln.code, len(ln.code)
        base = ln.code_col
        i = 0
        if ln.kind == "cont":
            while i < n and s[i] == " ":
                i += 1
            if pending is not None:
                if i < n and s[i] == pending[0]:
                    i += 1
            elif tokens and i < n:
                # continuation of a word: it is appended to the previous token
                m = WORD_RE.match(s, i)
                if m and tokens[-1].kind in ("word", "num"):
                    tokens[-1].text += m.group(0)
                    tokens[-1].up = tokens[-1].text.upper()
                    tokens[-1].end_line, tokens[-1].end_col = ln.no, base + m.end() - 1
                    i = m.end()
        while i < n:
            if pending is not None:
                q = pending[0]
                j = i
                closed = False
                while j < n:
                    if s[j] == q:
                        if j + 1 < n and s[j + 1] == q:
                            # a doubled quote is part of the literal and stays
                            # doubled: the token is the text as written
                            pending[1] += q + q
                            j += 2
                            continue
                        closed = True
                        break
                    pending[1] += s[j]
                    j += 1
                if closed:
                    t = Token("lit", pending[4] + q + pending[1] + q, pending[2], pending[3])
                    t.end_line, t.end_col = ln.no, base + j
                    tokens.append(t)
                    pending = None
                    i = j + 1
                    continue
                if fmt == "free":
                    t = Token("lit", pending[4] + q + pending[1] + q, pending[2], pending[3])
                    tokens.append(t)
                    pending = None
                i = n
                break
            c = s[i]
            if c == " ":
                i += 1
                continue
            if s.startswith("*>", i):
                break
            if pic_next:
                m = re.match(r"\S+", s[i:])
                pic = m.group(0)
                if pic.upper() == "IS":
                    tokens.append(Token("word", pic, ln.no, base + i))
                    i += 2
                    continue
                drop = pic.endswith(".") and (i + len(pic) >= n or s[i + len(pic)] == " ")
                if drop:
                    pic = pic[:-1]
                tokens.append(Token("pic", pic, ln.no, base + i))
                i += len(pic)
                if drop:
                    tokens.append(Token("sep", ".", ln.no, base + i))
                    i += 1
                pic_next = False
                continue
            if c in "\"'":
                pending = [c, "", ln.no, base + i, ""]
                i += 1
                continue
            if c.upper() in "XNZGHB" and i + 1 < n and s[i + 1] in "\"'" and \
                    (i == 0 or not (s[i - 1].isalnum() or s[i - 1] in "-_")):
                pending = [s[i + 1], "", ln.no, base + i, c]
                i += 2
                continue
            if c == "=" and s.startswith("==", i):
                tokens.append(Token("sep", "==", ln.no, base + i))
                i += 2
                continue
            if c in "+-" and i + 1 < n and (s[i + 1].isdigit() or s[i + 1] == ".") and \
                    (i == 0 or s[i - 1] == " ") and (i + 2 >= n or s[i + 2] != " " or s[i + 1].isdigit()):
                m = re.match(r"[+-](\d+\.?\d*|\.\d+)", s[i:])
                if m and (i + m.end() >= n or not (s[i + m.end()].isalnum() or s[i + m.end()] == "-")):
                    tokens.append(Token("num", m.group(0), ln.no, base + i))
                    i += m.end()
                    continue
            if c == "." and i + 1 < n and s[i + 1].isdigit():
                m = re.match(r"\.\d+", s[i:])
                tokens.append(Token("num", m.group(0), ln.no, base + i))
                i += m.end()
                continue
            if c.isalnum():
                m = WORD_RE.match(s, i)
                word = m.group(0)
                # number with decimals: 12.5 (the period is not a separator if a digit follows)
                if word.isdigit() and i + len(word) + 1 < n and s[i + len(word)] == "." and s[i + len(word) + 1].isdigit():
                    m2 = re.match(r"\d+\.\d+", s[i:])
                    word = m2.group(0)
                kind = "num" if NUM_RE.match(word) else "word"
                t = Token(kind, word, ln.no, base + i)
                tokens.append(t)
                if t.up in ("PIC", "PICTURE"):
                    pic_next = True
                i += len(word)
                continue
            if c == ".":
                tokens.append(Token("sep", ".", ln.no, base + i))
                i += 1
                continue
            if c in ",;":
                i += 1
                continue
            two = s[i:i + 2]
            if two in ("**", ">=", "<="):
                tokens.append(Token("sep", two, ln.no, base + i))
                i += 2
                continue
            tokens.append(Token("sep", c, ln.no, base + i))
            i += 1
    if pending is not None:
        t = Token("lit", pending[4] + pending[0] + pending[1] + pending[0], pending[2], pending[3])
        tokens.append(t)
    return tokens


# ---------------------------------------------------------------- program
class Program:
    def __init__(self, path, copy_dirs=None, sql_stub=False):
        """sql_stub: read the program as a precompiler would leave its
        declarations, for a profile with "exec_sql": "mock" (see load_lines)."""
        self.path = path
        self.sql_stub = sql_stub
        # [(file, line, character)]: a character in column 7 that is not an
        # indicator. The parser reads such a line as code, and a copy that
        # rewrites it does not keep that character (see load_lines).
        self.unknown_indicators = []
        self.fmt, self.lines = load_lines(path, copy_dirs, sql_stub=sql_stub, unknown=self.unknown_indicators)
        self.tokens = tokenize(self.lines, self.fmt)
        self.line_by_no = {ln.no: ln for ln in self.lines}
        self.first_tok_of_line = {}
        for idx, t in enumerate(self.tokens):
            self.first_tok_of_line.setdefault(t.line, idx)
        self.program_ids = []        # [(name, name_token_idx)]
        self.end_programs = []       # [(name, END_token_idx, name_token_idx)]
        self.divisions = {}          # name -> token idx
        self.sections = {}           # (division, name) -> token idx
        self.data_items = []
        self.files = {}              # name -> dict(status, org, records, select_tok, fd_tok)
        self.record_file = {}        # 01 record name -> file
        self.procedure_using = []
        self.procedure_tok = None    # idx of the PROCEDURE token
        self.procedure_body = None   # idx of the first token after the period of the header
        self.procedure_end = None    # idx (exclusive) of the body: END PROGRAM or end
        self.declaratives = None     # (start, end) tokens incl. END DECLARATIVES .
        self.body_begin = None       # idx of the first token of the body (after DECLARATIVES)
        self.nested = False          # there is another PROGRAM-ID after the body
        self.paragraphs = []
        self.statements = []
        # the sections, paragraphs and statements of the DECLARATIVES, apart
        # from those of the body: coverage, the paragraphs a suite names and
        # the entry of the program read only the body
        self.decl_paragraphs = []
        self.decl_statements = []
        self.has_sections = False
        self._analyze()

    # --------------------------------------------------------- utilities
    def up(self, i):
        return self.tokens[i].up if 0 <= i < len(self.tokens) else ""

    def kind(self, i):
        return self.tokens[i].kind if 0 <= i < len(self.tokens) else ""

    def origin_of_line(self, no):
        ln = self.line_by_no.get(no)
        return ln.origin if ln else (self.path, no)

    @property
    def program_id(self):
        return self.program_ids[0][0] if self.program_ids else None

    def paragraph(self, name):
        name = name.upper()
        for p in self.paragraphs:
            if p.name == name:
                return p
        return None

    def file_of_record(self, rec):
        return self.record_file.get(rec.upper())

    # --------------------------------------------------------- analysis
    def _analyze(self):
        T, n = self.tokens, len(self.tokens)
        i = 0
        division = None
        section = None
        cur_fd = None
        at_start = True             # start of statement (after a period)
        while i < n:
            t = T[i]
            u = t.up
            if at_start and self.kind(i) == "word":
                if self.up(i + 1) == "DIVISION" and u in ("IDENTIFICATION", "ID", "ENVIRONMENT", "DATA", "PROCEDURE"):
                    division = "IDENTIFICATION" if u == "ID" else u
                    self.divisions[division] = i
                    section = None
                    if division == "PROCEDURE":
                        self.procedure_tok = i
                        j = i + 2
                        using = []
                        while j < n and self.up(j) != ".":
                            if self.up(j) not in ("USING", "RETURNING", "BY", "REFERENCE", "VALUE", "CONTENT"):
                                using.append(j)
                            j += 1
                        self.procedure_using = using
                        self.procedure_body = j + 1
                        self._analyze_procedure(j + 1)
                        return
                    i += 2
                    at_start = False
                    continue
                if self.up(i + 1) == "SECTION" and division in ("ENVIRONMENT", "DATA"):
                    section = u
                    self.sections[(division, u)] = i
                    i += 2
                    at_start = False
                    continue
                if u == "PROGRAM-ID" and division == "IDENTIFICATION":
                    j = i + 1
                    if self.up(j) == ".":
                        j += 1
                    self.program_ids.append((T[j].text.strip("'\"").upper(), j))
                    i = j + 1
                    at_start = False
                    continue
                if u == "END" and self.up(i + 1) == "PROGRAM":
                    self.end_programs.append((self.up(i + 2).strip("'\""), i, i + 2))
                    i += 3
                    at_start = False
                    continue
                if u == "SELECT" and division == "ENVIRONMENT":
                    j = i + 1
                    if self.up(j) == "OPTIONAL":
                        j += 1
                    fname = self.up(j)
                    info = {"status": None, "org": None, "records": [], "select_tok": i, "fd_tok": None}
                    k = j + 1
                    while k < n and self.up(k) != ".":
                        if self.up(k) == "STATUS" and self.kind(k + 1) == "word":
                            m = k + 1
                            if self.up(m) == "IS":
                                m += 1
                            info["status"] = T[m].text
                        if self.up(k) == "ORGANIZATION":
                            m = k + 1
                            if self.up(m) == "IS":
                                m += 1
                            info["org"] = self.up(m)
                        k += 1
                    self.files[fname] = info
                    i = k
                    at_start = False
                    continue
                if u in ("FD", "SD") and section == "FILE":
                    cur_fd = self.up(i + 1)
                    if cur_fd in self.files:
                        self.files[cur_fd]["fd_tok"] = i
                    elif u == "FD":
                        self.files[cur_fd] = {"status": None, "org": None, "records": [], "select_tok": None, "fd_tok": i}
                    i += 2
                    at_start = False
                    continue
            if at_start and self.kind(i) == "num" and division == "DATA" and t.text.isdigit():
                lvl = int(t.text)
                if 1 <= lvl <= 49 or lvl in (66, 77, 88):
                    name = None
                    if self.kind(i + 1) == "word" and self.up(i + 1) not in (
                            "PIC", "PICTURE", "VALUE", "VALUES", "OCCURS", "REDEFINES", "USAGE",
                            "COMP", "COMP-3", "COMPUTATIONAL", "BINARY", "PACKED-DECIMAL", "SIGN",
                            "JUSTIFIED", "JUST", "BLANK", "EXTERNAL", "GLOBAL", "SYNC", "SYNCHRONIZED"):
                        name = self.up(i + 1)
                    item = DataItem(lvl, name, t.line, section, cur_fd if section == "FILE" else None, i)
                    self.data_items.append(item)
                    if lvl == 1 and section == "FILE" and cur_fd and name:
                        self.files.setdefault(cur_fd, {"status": None, "org": None, "records": [],
                                                       "select_tok": None, "fd_tok": None})
                        self.files[cur_fd]["records"].append(name)
                        self.record_file[name] = cur_fd
                    i += 1
                    at_start = False
                    continue
            at_start = (u == ".")
            i += 1

    def _analyze_procedure(self, start):
        T, n = self.tokens, len(self.tokens)
        # end of the body: END PROGRAM (or a nested IDENTIFICATION DIVISION) or EOF
        end = n
        for j in range(start, n):
            if self.up(j) == "END" and self.up(j + 1) == "PROGRAM":
                end = j
                self.end_programs.append((self.up(j + 2).strip("'\""), j, j + 2))
                break
            if self.up(j) in ("IDENTIFICATION", "ID") and self.up(j + 1) == "DIVISION":
                end = j
                break
        self.procedure_end = end
        self.nested = any(self.up(j) == "PROGRAM-ID" for j in range(end, n))
        i = start
        section = None
        cur = None
        if self.up(i) == "DECLARATIVES" and self.up(i + 1) == ".":
            d0 = i
            j = i + 2
            while j < end and not (self.up(j) == "END" and self.up(j + 1) == "DECLARATIVES"):
                j += 1
            self._parse_declaratives(i + 2, j)
            j += 2
            if self.up(j) == ".":
                j += 1
            self.declaratives = (d0, j)
            i = j
        body_begin = i
        self.body_begin = i
        while i < end:
            t = T[i]
            u = t.up
            if t.kind in ("word", "num") and u not in VERBS:
                if self.up(i + 1) == "SECTION" and t.kind == "word":
                    j = i + 2
                    while j < end and self.up(j) != ".":
                        j += 1
                    self._close(cur, i)
                    cur = Paragraph(u, u, True, i)
                    cur.body_start = j + 1
                    cur.line = t.line
                    self.paragraphs.append(cur)
                    self.has_sections = True
                    section = u
                    i = j + 1
                    continue
                if self.up(i + 1) == "." and (i == body_begin or self.up(i - 1) == "."):
                    self._close(cur, i)
                    cur = Paragraph(u, section, False, i)
                    cur.body_start = i + 2
                    cur.line = t.line
                    self.paragraphs.append(cur)
                    i += 2
                    continue
            if u == ".":
                i += 1
                continue
            j = self._parse_stmt(i, 0)
            if j <= i:
                j = i + 1
            i = j
        self._close(cur, end)
        self.statements.sort(key=lambda s: s.start)

    def _parse_declaratives(self, start, end):
        """The sections, paragraphs and statements of the DECLARATIVES, the
        tokens [start, end), into decl_paragraphs and decl_statements. A
        section is a paragraph too, up to its first paragraph, as in the body.
        The USE sentence of a section is not a statement: it says when the
        runtime runs the section, so it is skipped."""
        mark = len(self.statements)
        i, cur, section = start, None, None
        while i < end:
            u = self.up(i)
            if u == ".":
                i += 1
                continue
            at_sentence = i == start or self.up(i - 1) == "."
            if self.kind(i) in ("word", "num") and u not in VERBS and at_sentence:
                if self.up(i + 1) == "SECTION":
                    j = i + 2
                    while j < end and self.up(j) != ".":
                        j += 1
                    self._close(cur, i)
                    section = u
                    cur = Paragraph(u, u, True, i)
                    cur.body_start, cur.line = j + 1, self.tokens[i].line
                    self.decl_paragraphs.append(cur)
                    i = j + 1
                    continue
                if self.up(i + 1) == ".":
                    self._close(cur, i)
                    cur = Paragraph(u, section, False, i)
                    cur.body_start, cur.line = i + 2, self.tokens[i].line
                    self.decl_paragraphs.append(cur)
                    i += 2
                    continue
            if u == "USE" and at_sentence:
                while i < end and self.up(i) != ".":
                    i += 1
                continue
            j = self._parse_stmt(i, 0)
            i = j if j > i else i + 1
        self._close(cur, end)
        self.decl_statements = sorted(self.statements[mark:], key=lambda st: st.start)
        del self.statements[mark:]

    def _close(self, para, idx):
        if para is not None:
            para.body_end = idx
            para.end_line = self.tokens[idx - 1].line if idx - 1 >= 0 else para.line

    # --------------------------------------------------------- statements
    def phrase_at(self, j):
        """(name, length) if a conditional phrase starts at j."""
        u = self.up(j)
        if u == "NOT":
            inner = self.phrase_at(j + 1)
            if inner:
                return ("NOT " + inner[0], 1 + inner[1])
            return None
        if u == "AT":
            if self.up(j + 1) == "END":
                return ("AT END", 2)
            if self.up(j + 1) in ("END-OF-PAGE", "EOP"):
                return ("AT EOP", 2)
            return None
        if u in ("END-OF-PAGE", "EOP"):
            return ("AT EOP", 1)
        if u == "INVALID":
            return ("INVALID KEY", 2 if self.up(j + 1) == "KEY" else 1)
        if u == "ON":
            if self.up(j + 1) == "EXCEPTION":
                return ("ON EXCEPTION", 2)
            if self.up(j + 1) == "OVERFLOW":
                return ("ON OVERFLOW", 2)
            if self.up(j + 1) == "SIZE" and self.up(j + 2) == "ERROR":
                return ("ON SIZE ERROR", 3)
            return None
        if u == "EXCEPTION":
            return ("ON EXCEPTION", 1)
        if u == "OVERFLOW":
            return ("ON OVERFLOW", 1)
        if u == "SIZE" and self.up(j + 1) == "ERROR":
            return ("ON SIZE ERROR", 2)
        return None

    def _record(self, st, end):
        st.end = end
        st.line = self.tokens[st.start].line
        st.end_line = self.tokens[end - 1].line if end - 1 >= st.start else st.line
        self.statements.append(st)
        return end

    def _parse_stmt(self, i, depth):
        v = self.up(i)
        st = Stmt(v, i)
        st.depth = depth
        n = len(self.tokens)
        if v == "IF":
            return self._parse_if(st, depth)
        if v in ("EVALUATE", "SEARCH"):
            return self._parse_evaluate(st, depth)
        if v == "PERFORM":
            return self._parse_perform(st, depth)
        if v == "EXIT" and self.up(i + 1) == "PERFORM":
            # EXIT PERFORM [CYCLE] is one statement, not an EXIT and a PERFORM
            j = i + (3 if self.up(i + 2) == "CYCLE" else 2)
            st.main_end = j
            return self._record(st, j)
        if v == "EXEC":
            j = i + 1
            while j < n and self.up(j) != "END-EXEC":
                j += 1
            if j < n:
                st.terminated = True
                j += 1
            st.main_end = j
            return self._record(st, j)
        j = i + 1
        own = VERB_PHRASES.get(v, set())
        cur = None
        st.main_end = None
        while j < n:
            u = self.up(j)
            if u == ".":
                break
            if u == "END-" + v and u in TERMINATORS:
                st.terminated = True
                self._close_phrase(st, cur, j)
                j += 1
                st.end = j
                st.main_end = st.main_end if st.main_end is not None else j - 1
                return self._record(st, j)
            if u in TERMINATORS or u in ("ELSE", "WHEN"):
                break
            ph = self.phrase_at(j)
            if ph:
                base = ph[0][4:] if ph[0].startswith("NOT ") else ph[0]
                if base in own:
                    self._close_phrase(st, cur, j)
                    if st.main_end is None:
                        st.main_end = j
                    cur = [ph[0], j, j + ph[1], None]
                    st.phrases.append(cur)
                    j += ph[1]
                    continue
                break
            if u in VERBS or (u == "NEXT" and self.up(j + 1) == "SENTENCE"):
                if cur is None:
                    break
                if u == "NEXT":
                    j += 2
                    continue
                j = self._parse_stmt(j, depth + 1)
                continue
            j += 1
        self._close_phrase(st, cur, j)
        if st.main_end is None:
            st.main_end = j
        return self._record(st, j)

    @staticmethod
    def _close_phrase(st, cur, j):
        if cur is not None and cur[3] is None:
            cur[3] = j

    def _parse_if(self, st, depth):
        n = len(self.tokens)
        j = st.start + 1
        seen_else = False
        in_body = False
        while j < n:
            u = self.up(j)
            if u == ".":
                break
            if u == "END-IF":
                st.terminated = True
                j += 1
                return self._record(st, j)
            if u in TERMINATORS or u == "WHEN":
                break
            if u == "ELSE":
                if seen_else:
                    break
                seen_else = True
                j += 1
                continue
            if in_body and self.phrase_at(j):
                break
            if u == "NEXT" and self.up(j + 1) == "SENTENCE":
                in_body = True
                j += 2
                continue
            if u in VERBS:
                in_body = True
                j = self._parse_stmt(j, depth + 1)
                continue
            j += 1
        return self._record(st, j)

    def _parse_evaluate(self, st, depth):
        n = len(self.tokens)
        v = st.verb
        j = st.start + 1
        in_body = False
        while j < n:
            u = self.up(j)
            if u == ".":
                break
            if u == "END-" + v:
                st.terminated = True
                j += 1
                return self._record(st, j)
            if u in TERMINATORS or u == "ELSE":
                break
            if u == "WHEN":
                in_body = False
                j += 1
                continue
            if v == "SEARCH" and u == "AT" and self.up(j + 1) == "END":
                st.phrases.append(["AT END", j, j + 2, None])
                j += 2
                continue
            if in_body and self.phrase_at(j):
                break
            if u == "NEXT" and self.up(j + 1) == "SENTENCE":
                in_body = True
                j += 2
                continue
            if u in VERBS:
                in_body = True
                j = self._parse_stmt(j, depth + 1)
                continue
            j += 1
        return self._record(st, j)

    def _parse_perform(self, st, depth):
        n = len(self.tokens)
        j = st.start + 1
        u1 = self.up(j)
        inline = u1 in VERBS or u1 in ("VARYING", "UNTIL", "WITH", "TEST", "END-PERFORM") or self.up(j + 1) == "TIMES"
        # PERFORM FOREVER (GnuCOBOL, the same as PERFORM UNTIL EXIT) is followed
        # by its first statement; FOREVER is a paragraph name where it is not
        # a reserved word, as in PERFORM FOREVER. or PERFORM FOREVER THRU X
        if u1 == "FOREVER" and (self.up(j + 1) in VERBS or self.up(j + 1) == "END-PERFORM"):
            inline = True
        if inline:
            st.depth = -1
            while j < n:
                u = self.up(j)
                if u == ".":
                    break
                if u == "END-PERFORM":
                    st.terminated = True
                    j += 1
                    return self._record(st, j)
                if u in TERMINATORS or u in ("ELSE", "WHEN"):
                    break
                if u == "NEXT" and self.up(j + 1) == "SENTENCE":
                    j += 2
                    continue
                if u == "EXIT" and self.up(j - 1) == "UNTIL":
                    # PERFORM UNTIL EXIT (GnuCOBOL): EXIT is the condition of
                    # the loop, not a statement, and never the start of an
                    # EXIT PERFORM with the PERFORM that follows it
                    j += 1
                    continue
                if u in VERBS:
                    j = self._parse_stmt(j, depth + 1)
                    continue
                j += 1
            return self._record(st, j)
        while j < n:
            u = self.up(j)
            if u == "EXIT" and self.up(j - 1) == "UNTIL":
                j += 1
                continue
            if u == "." or u in VERBS or u in TERMINATORS or u in ("ELSE", "WHEN"):
                break
            if self.phrase_at(j):
                break
            j += 1
        return self._record(st, j)

    # --------------------------------------------------------- queries
    def statements_in(self, start, end):
        return [s for s in self.statements if s.start >= start and s.end <= end]

    def call_target_at(self, st):
        """The index of the token that names the program a CALL calls: the
        one after CALL, or after the STATIC or STDCALL that GnuCOBOL takes
        before the name (CALL STATIC "ROUND2")."""
        j = st.start + 1
        if self.up(j) in ("STATIC", "STDCALL") and j + 1 < st.end:
            j += 1
        return j

    def call_target(self, st):
        """For a CALL: (text_as_is, is_literal)."""
        t = self.tokens[self.call_target_at(st)]
        return t.text, t.kind == "lit"

    def file_sites(self):
        """File statements: [(stmt, file, op, details)]."""
        out = []
        for st in self.statements:
            v = st.verb
            if v in ("READ", "DELETE", "START"):
                f = self.up(st.start + 1)
                if f in self.files:
                    out.append((st, f, v, self._read_details(st) if v == "READ" else {}))
            elif v in ("WRITE", "REWRITE"):
                rec = self.up(st.start + 1)
                f = self.record_file.get(rec)
                if f:
                    out.append((st, f, v, self._write_details(st)))
            elif v in ("OPEN", "CLOSE"):
                out.append((st, None, v, self._open_details(st)))
        return out

    def sort_files(self):
        """Files named in the USING or GIVING phrase of a SORT or MERGE:
        [(stmt, phrase, file)]. Those statements open and read or write
        the files themselves, with no READ or WRITE of the program."""
        out = []
        for st in self.statements:
            if st.verb not in ("SORT", "MERGE"):
                continue
            phrase = None
            for j in range(st.start + 1, st.end):
                u = self.up(j)
                if u in ("USING", "GIVING"):
                    phrase = u
                elif phrase and u in self.files:
                    out.append((st, phrase, u))
        return out

    def _read_details(self, st):
        d = {"into": None}
        j = st.start + 2
        while j < st.main_end:
            if self.up(j) == "INTO":
                k = j + 1
                parts = []
                while k < st.main_end and self.up(k) not in ("KEY", "WITH", "NEXT", "PREVIOUS"):
                    parts.append(self.tokens[k].text)
                    k += 1
                d["into"] = " ".join(parts)
                break
            j += 1
        return d

    def _write_details(self, st):
        """The record, and the texts of the tokens after FROM (None without
        FROM). FROM can be literals joined with & over several lines, so its
        tokens are kept apart for the copy to split them."""
        d = {"record": self.tokens[st.start + 1].text, "from": None}
        j = st.start + 2
        while j < st.main_end:
            if self.up(j) == "FROM":
                k = j + 1
                parts = []
                while k < st.main_end and self.up(k) not in ("BEFORE", "AFTER", "WITH", "LOCK"):
                    parts.append(self.tokens[k].text)
                    k += 1
                d["from"] = parts
                break
            j += 1
        return d

    def _open_details(self, st):
        """OPEN INPUT A OUTPUT B / CLOSE A B -> [(mode, file)]."""
        items, mode = [], None
        skip = {"SHARING", "WITH", "NO", "OTHER", "ALL", "READ", "ONLY", "LOCK", "REWIND",
                "REVERSED", "REEL", "UNIT", "FOR", "REMOVAL"}
        for j in range(st.start + 1, st.end):
            u = self.up(j)
            if u in ("INPUT", "OUTPUT", "I-O", "EXTEND"):
                mode = u
            elif u in skip or self.kind(j) != "word":
                continue
            elif u in self.files:
                items.append((mode, u))
        return {"items": items}

    def clock_sites(self):
        """ACCEPT x FROM DATE/DAY/DAY-OF-WEEK/TIME [YYYYMMDD|YYYYDDD]."""
        out = []
        for st in self.statements:
            if st.verb != "ACCEPT":
                continue
            toks = [self.up(j) for j in range(st.start, st.main_end)]
            if "FROM" in toks:
                k = toks.index("FROM")
                src = toks[k + 1] if k + 1 < len(toks) else ""
                if src in ("DATE", "DAY", "DAY-OF-WEEK", "TIME"):
                    kind = src
                    if k + 2 < len(toks) and toks[k + 2] in ("YYYYMMDD", "YYYYDDD"):
                        kind = src + " " + toks[k + 2]
                    target = " ".join(self.tokens[j].text for j in range(st.start + 1, st.start + k))
                    out.append((st, kind, target))
        return out

    def sql_sites(self):
        return self.exec_sites("SQL")

    def dli_sites(self):
        return self.exec_sites("DLI")

    def exec_sites(self, interface):
        """[(statement, text between EXEC interface and END-EXEC)]."""
        out = []
        for st in self.statements:
            if st.verb == "EXEC" and self.up(st.start + 1) == interface:
                text = " ".join(self.tokens[j].text for j in range(st.start + 2, st.end - (1 if st.terminated else 0)))
                out.append((st, text))
        return out


SITE_VERBS = ("CALL", "READ", "WRITE", "REWRITE", "DELETE", "START", "OPEN", "CLOSE", "EXEC", "ACCEPT")


def describe(prog):
    """What the parser understands of a program, as data (cobalto parse --json)."""
    return {
        "file": prog.path, "format": prog.fmt, "lines": len(prog.lines),
        "program_ids": [n for n, _ in prog.program_ids],
        "divisions": [{"name": d, "line": prog.tokens[i].line} for d, i in prog.divisions.items()],
        "sections": [{"division": d, "name": s, "line": prog.tokens[i].line}
                     for (d, s), i in prog.sections.items()],
        "files": [{"name": f, "status": v["status"], "records": list(v["records"])} for f, v in prog.files.items()],
        "data_items": [{"level": d.level, "name": d.name, "section": d.section} for d in prog.data_items],
        "procedure_using": [prog.tokens[i].text for i in prog.procedure_using] if prog.procedure_tok is not None else [],
        "paragraphs": [{"name": p.name, "section": bool(p.is_section), "line": p.line, "end_line": p.end_line}
                       for p in prog.paragraphs],
        "statements": [{"verb": s.verb, "line": s.line, "end_line": s.end_line,
                        "phrases": [p[0] for p in s.phrases], "terminated": bool(s.terminated)}
                       for s in prog.statements if s.verb in SITE_VERBS],
    }


def summary(prog):
    """Readable summary, for debugging: cobalto parse FILE."""
    L = [f"file: {prog.path}  format: {prog.fmt}  lines: {len(prog.lines)}  tokens: {len(prog.tokens)}",
         f"PROGRAM-ID: {', '.join(n for n, _ in prog.program_ids)}",
         "divisions: " + ", ".join(f"{d}@{prog.tokens[i].line}" for d, i in prog.divisions.items()),
         "sections: " + ", ".join(f"{d}/{s}@{prog.tokens[i].line}" for (d, s), i in prog.sections.items())]
    if prog.files:
        L.append("files: " + ", ".join(f"{f} (status {v['status']}, rec {','.join(v['records'])})" for f, v in prog.files.items()))
    ws = [d for d in prog.data_items if d.section in ("WORKING-STORAGE", "LINKAGE")]
    L.append("WS/LINKAGE items: " + ", ".join(f"{d.level} {d.name or 'FILLER'}" for d in ws[:60]) + (" ..." if len(ws) > 60 else ""))
    if prog.procedure_tok is not None:
        L.append("PROCEDURE DIVISION USING: " + " ".join(prog.tokens[i].text for i in prog.procedure_using))
    for p in prog.paragraphs:
        L.append(f"  {'SECTION   ' if p.is_section else 'paragraph '}{p.name:30s} lines {p.line}-{p.end_line}")
    for s in prog.statements:
        if s.verb in ("CALL", "READ", "WRITE", "REWRITE", "DELETE", "START", "OPEN", "CLOSE", "EXEC", "ACCEPT"):
            ph = " ".join(p[0] for p in s.phrases)
            L.append(f"  {s.verb:8s} lines {s.line}-{s.end_line}  tokens {s.start}-{s.end}"
                     + (f"  phrases: {ph}" if ph else "") + ("  [END-x]" if s.terminated else ""))
    return "\n".join(L)

