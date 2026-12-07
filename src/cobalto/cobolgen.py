"""Writer for generated fixed-format COBOL that keeps a line map to the source.

Cobalto reads a program as UTF-8, and keeps every byte that is not part of a
valid UTF-8 character, such as the D1 of an Ñ saved in Latin-1, as a lone
surrogate (errors="surrogateescape", open_source). It writes the sources it
generates the same way, so the in-program copy and the instrumented copy of
a program hold its bytes, whatever its code page.

A compiler counts the columns of a fixed-format line, and the length of a
field, in bytes: GnuCOBOL 3.2 cuts a line at its 72nd byte, not at its 72nd
character. A character outside ASCII takes more than one byte in UTF-8, and
a byte kept as a surrogate takes one, so every width here is counted in the
bytes written (width) and every cut falls between two characters (cut).
"""

AREA_A = " " * 7
AREA_B = " " * 11
SOURCE_ERRORS = "surrogateescape"
# A byte kept as a surrogate (U+DC80 to U+DCFF) -> the Latin-1 character of that byte
_LATIN1_OF_KEPT_BYTE = {0xDC00 + b: b for b in range(0x80, 0x100)}


def open_source(path, mode="r", newline=None):
    """Opens a COBOL source to read, or a generated one to write, so that
    every byte of the source reaches the generated file unchanged."""
    return open(path, mode, encoding="utf-8", errors=SOURCE_ERRORS, newline=newline)


def shown(text):
    """text as a person reads it: each byte of a source that is not part of
    a valid UTF-8 character shows as its Latin-1 character, as a value of
    the results file that is not UTF-8 does (results.decode_bytes), and the
    rest of the text stays as it is. Only for text that leaves the CLI (the
    console, JSON, a prompt), never for text that goes back into a
    generated source."""
    return text.translate(_LATIN1_OF_KEPT_BYTE)


def width(text):
    """The bytes that text takes in a generated source: its columns in a
    fixed-format line, and its length in a COBOL field."""
    return len(text.encode("utf-8", SOURCE_ERRORS))


def cut(text, size):
    """The longest start of text that takes at most size bytes, without
    splitting a character and without losing a byte kept as a surrogate."""
    if width(text) <= size:
        return text
    used = 0
    for i, ch in enumerate(text):
        used += width(ch)
        if used > size:
            return text[:i]
    return text


class CobolWriter:
    """Collects fixed-format COBOL lines and remembers which line of the
    test file each one came from (to map compile errors back to it)."""

    def __init__(self, limit=72):
        self.lines = []
        self.origin = []
        self.limit = limit
        # True when the suite or the program under test uses RETURN-CODE:
        # the CALLs to Cobalto's library then keep its value (dsl.lib_call)
        self.keep_rc = False
        # True for an in-program copy that a stop inside a RUN leaves: the
        # driver calls it until it has run its last case (inprog.Generator)
        self.resumable = False

    def a(self, text, origin=None):
        self._emit(AREA_A + text, origin)

    def b(self, text, origin=None, indent=0):
        self._emit(AREA_B + " " * indent + text, origin)

    def raw(self, text, origin=None):
        self._emit(text.rstrip("\n"), origin)

    def comment(self, text):
        # *> in column 7 is a comment line in fixed format and a comment in
        # free format: an in-program copy keeps the format of its source
        self._emit("      *> " + cut(text, 63), None)

    def _emit(self, line, origin):
        if width(line) > self.limit:
            raise ValueError(f"generated line exceeds {self.limit} columns, counted in bytes: {line!r}")
        self.lines.append(line)
        self.origin.append(origin)

    def move_literal(self, text, target, origin=None, indent=0):
        """MOVE of a long literal to a field, split with reference
        modification so that no line goes past column 72. The pieces, and
        the positions and lengths of the reference modification, are
        counted in bytes, and no piece splits a character. The caller cuts
        text to the size of the field."""
        text = text.replace('"', "'")
        self.b(f'MOVE SPACES TO {target}', origin, indent)
        # 11 of margin + MOVE "..." TO target(pp:nn) has to fit in the width
        pos, chunk = 1, max(10, min(30, self.limit - 29 - len(target) - indent))
        while text:
            part = cut(text, chunk)
            size = width(part)
            self.b(f'MOVE "{part}" TO {target}({pos}:{size})', origin, indent)
            pos += size
            text = text[len(part):]

    def text(self):
        return "\n".join(self.lines) + "\n"
