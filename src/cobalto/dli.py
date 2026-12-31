"""EXEC DLI: the commands a MOCK DLI can replace, and how the text of a
MOCK DLI or VERIFY DLI is compared with a command of the program.

The commands, their options, the fields of the DL/I Interface Block and the
status codes are those of IBM's "EXEC DLI Commands for CICS and IMS"
(SC18-7811-04), chapters 2 and 4.
"""
import re
from typing import NamedTuple, Optional

GET = ("GU", "GN", "GNP", "GHU", "GHN", "GHNP")
GET_NEXT = ("GN", "GNP", "GHN", "GHNP")
CHANGE = ("ISRT", "REPL", "DLET")
FUNCTIONS = GET + CHANGE + ("CHKP", "SYMCHKP", "XRST")
LONG_NAMES = (("GET HOLD NEXT IN PARENT", "GHNP"), ("GET HOLD UNIQUE", "GHU"), ("GET HOLD NEXT", "GHN"),
              ("GET NEXT IN PARENT", "GNP"), ("GET UNIQUE", "GU"), ("GET NEXT", "GN"), ("INSERT", "ISRT"),
              ("REPLACE", "REPL"), ("DELETE", "DLET"), ("CHECKPOINT", "CHKP"))

# The options of each command that the mocks know. Any other, such as OFFSET,
# AIB or the subset pointers of a DEDB, stops the build.
SEGMENT_OPTIONS = ("USING", "PCB", "SEGMENT", "INTO", "FROM", "SEGLENGTH", "WHERE", "FIELDLENGTH", "KEYS",
                   "KEYLENGTH", "KEYFEEDBACK", "FEEDBACKLEN", "VARIABLE", "FIRST", "LAST", "CURRENT", "SETPARENT",
                   "LOCKED", "LOCKCLASS")
AREA_OPTIONS = tuple(f"{word}{n}" for n in range(1, 8) for word in ("AREA", "LENGTH"))
OPTIONS = {"CHKP": ("ID",), "SYMCHKP": ("ID",) + AREA_OPTIONS, "XRST": ("MAXLENGTH", "ID") + AREA_OPTIONS}

# The DL/I Interface Block: chapter 2, "Specifying the DL/I Interface Block
# (DIB)". A translator declares it and, without one, Cobalto does.
DIB_FIELDS = (("DIBVER", "PIC X(2)", "SPACES"), ("DIBSTAT", "PIC X(2)", "SPACES"),
              ("DIBSEGM", "PIC X(8)", "SPACES"), ("DIBSEGLV", "PIC X(2)", "SPACES"),
              ("DIBKFBL", "PIC S9(4) COMP", "ZERO"), ("DIBDBDNM", "PIC X(8)", "SPACES"),
              ("DIBDBORG", "PIC X(8)", "SPACES"))
# The commands after which DIBSEGM starts with the segment of the command
NAMES_SEGMENT = GET + ("ISRT",)

# The status codes that come back to the program after each command, besides
# blanks (the same chapter, "Status Codes (DIBSTAT)"). Any other ends the
# program. For XRST only blanks come back (chapter 4, "XRST Command").
RETURNED = (("BA", GET + CHANGE), ("BC", CHANGE), ("FH", GET + CHANGE + ("CHKP", "SYMCHKP")), ("FW", GET + CHANGE),
            ("GA", GET_NEXT), ("GB", ("GN", "GHN")), ("GD", ("ISRT",)), ("GE", GET + ("ISRT",)), ("GG", GET),
            ("GK", GET_NEXT), ("II", ("ISRT",)), ("NI", ("ISRT", "REPL")))
UNQUALIFIED = ("GA", "GK")          # only from a command with no SEGMENT option

_TOKEN = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|[A-Z0-9$#@_-]+|[^\s,]""", re.I)
_WORD = re.compile(r"[A-Z0-9$#@_-]+$")


class Command(NamedTuple):
    function: str
    segment: Optional[str]          # of the last SEGMENT option; None if there is none or a variable names it
    options: tuple                  # each option as written, without the spaces: ("WHERE", "(", "A", "=", "B", ")")

    def words(self):
        return [option[0] for option in self.options]

    def unknown_option(self):
        known = OPTIONS.get(self.function, SEGMENT_OPTIONS)
        return next((word for word in self.words() if word not in known), None)

    def label(self):
        return f"{self.function} {self.segment}" if self.segment else self.function

    def returned(self):
        """The status codes, besides blanks, that come back to the program."""
        return [code for code, functions in RETURNED
                if self.function in functions and not (code in UNQUALIFIED and "SEGMENT" in self.words())]


class Pattern(NamedTuple):
    """The text of a MOCK DLI or VERIFY DLI: 'FUNCTION [SEGMENT] [options]'."""
    function: str = ""
    segment: Optional[str] = None
    options: tuple = ()

    def covers(self, command):
        return (self.function in ("", command.function) and self.segment in (None, command.segment)
                and all(option in command.options for option in self.options))

    def text(self):
        parts = [self.function, self.segment or ""] + [" ".join(option) for option in self.options]
        return " ".join(part for part in parts if part)

    def order(self):
        """Sort key of the patterns that cover one command: the one that
        applies comes first."""
        return (self.segment is None, -len(self.text()))


def _tokens(text):
    """The words and signs of a text: in capitals, except the literals, and
    without the commas, which in COBOL are spaces."""
    out = []
    for m in _TOKEN.finditer(text):
        t = m.group(0)
        if t[0] in "'\"" and len(t) > 1:
            quote = t[0]
            t = '"' + t[1:-1].replace(quote * 2, quote).replace('"', '""') + '"'     # 'A' and "A" are the same literal
        else:
            t = t.upper()
        out.append(t)
    return out


def _options(tokens):
    """The options of a list of tokens, or None if a parenthesis is not
    closed or something that is not a word stands between two options."""
    out, i = [], 0
    while i < len(tokens):
        start = i
        if not _WORD.match(tokens[i]):
            return None
        i += 1
        if i < len(tokens) and tokens[i] == "(":
            depth = 0
            while i < len(tokens):
                depth += (tokens[i] == "(") - (tokens[i] == ")")
                i += 1
                if depth == 0:
                    break
            if depth:
                return None
        if tokens[start] != "USING":        # USING PCB(n) is the option PCB(n)
            out.append(tuple(tokens[start:i]))
    return tuple(out)


def parse_command(text):
    """The Command of the text between EXEC DLI and END-EXEC."""
    tokens = _tokens(text)
    for long, short in LONG_NAMES:
        words = long.split()
        if tokens[:len(words)] == words:
            tokens[:len(words)] = [short]
            break
    options = _options(tokens[1:])
    if options is None:
        options = (tuple(tokens[1:]),)      # not an option of any command
    segment = next((option for option in reversed(options) if option[0] == "SEGMENT"), ())
    return Command(tokens[0] if tokens else "", segment[2] if len(segment) == 4 else None, options)


def parse_pattern(name):
    """The Pattern of the quoted text of a MOCK DLI or VERIFY DLI, which is
    empty for all the commands. ValueError if it cannot name a command."""
    if not name:
        return Pattern()
    if len(name) < 2 or name[0] not in "'\"" or name[-1] != name[0]:
        raise ValueError("the text goes between quotes, such as 'GN ORDROOT'")
    return pattern_of(name[1:-1])


def pattern_of(text):
    """The Pattern of a text without its quotes, or of a Pattern.text()."""
    tokens = _tokens(text)
    if not tokens:
        return Pattern()
    function, rest, segment = tokens[0], tokens[1:], None
    if function not in FUNCTIONS:
        raise ValueError(f"{function} is not one of the commands it can name: {', '.join(FUNCTIONS)}")
    known = OPTIONS.get(function, SEGMENT_OPTIONS)
    if rest and rest[0] not in known and _WORD.match(rest[0]) and rest[1:2] != ["("]:
        segment, rest = rest[0], rest[1:]
        if len(segment) > 8 or "SEGMENT" not in known:
            raise ValueError(f"{segment} is not an option of {function}" if "SEGMENT" not in known else
                             f"{segment} is longer than the 8 characters of a segment name")
    options = _options(rest)
    if options is None:
        raise ValueError("what follows the function and the segment has to be options as they stand in the command, "
                         "such as WHERE(ORDKEY = WS-KEY)")
    unknown = Command(function, segment, options).unknown_option()
    if unknown:
        raise ValueError(f"{unknown} is not an option of {function} that Cobalto knows")
    # In one order: two texts that cover the same commands are the same mock
    return Pattern(function, segment, tuple(sorted(set(options))))
