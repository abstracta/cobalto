"""Writer for generated fixed-format COBOL that keeps a line map to the source.

Cobalto writes the sources it generates in UTF-8, and a compiler counts the
columns of a fixed-format line, and the length of a field, in bytes: GnuCOBOL
3.2 cuts a line at its 72nd byte, not at its 72nd character. A character
outside ASCII takes more than one byte, so every width here is counted in
bytes (width) and every cut falls between two characters (cut).
"""

AREA_A = " " * 7
AREA_B = " " * 11


def width(text):
    """The bytes that text takes in a generated source: its columns in a
    fixed-format line, and its length in a COBOL field."""
    return len(text.encode("utf-8"))


def cut(text, size):
    """The longest start of text that takes at most size bytes, without
    splitting a character."""
    data = text.encode("utf-8")
    return text if len(data) <= size else data[:size].decode("utf-8", "ignore")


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

    def a(self, text, origin=None):
        self._emit(AREA_A + text, origin)

    def b(self, text, origin=None, indent=0):
        self._emit(AREA_B + " " * indent + text, origin)

    def raw(self, text, origin=None):
        self._emit(text.rstrip("\n"), origin)

    def comment(self, text):
        self._emit("      * " + cut(text, 64), None)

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
