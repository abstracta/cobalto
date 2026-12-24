"""Message catalog, versions and the JSON output channel of the Cobalto CLI."""
import contextlib
import json
import sys

from . import __version__ as VERSION
from .cobolgen import shown

SCHEMA = 1              # version of the JSON files the CLI writes: results, manifest, lines, layout and coverage map
JSON_OUT = None         # with --json, the real standard output: only the JSON goes there, the console goes to stderr
# Errors (E) exit with code 2; warnings (W) do not change the exit code.
MESSAGES = {
    "E100": "no test suites found in {patterns}",
    "E101": "profile '{profile}' does not exist; available: {available}",
    "E102": "remote profile '{profile}' needs a host: --host or the \"host\" field in cblt.json",
    "E103": "{path} not found; run 'cobalto init' or pass --config",
    "E104": "the upload to the host failed (exit {rc})",
    "E105": "the remote build failed (exit {rc}, the marker {marker} did not appear)",
    "E106": "manifest {path} not found; run 'cobalto test --generate-only' with the remote profile or pass --manifest",
    "E107": "profile '{profile}': \"{field}\" is '{value}'; it has to be one of: {valid}",
    "E200": "DSL syntax error in {file}:{line}: {detail}",
    "E201": "compile error in {where}: {detail}",
    "E202": "the build failed (exit {rc})",
    "E203": "source cannot be converted to 80 columns: {detail}",
    "E300": "no results file ({path}): the process died before opening it, or the remote fetch failed",
    "W301": "{n} test(s) never started: the process died first",
    "W302": "duplicate PROGRAM-ID '{name}' in {file}; that file is not compiled",
    "W303": "{detail}",
    "W304": "there are no {kind} statements in {program}; the MOCK has no effect",
    "W305": "{program} is not instrumented for coverage ({detail}); the original is compiled",
    "W306": "no coverage records (C|...) arrived: no instrumented program reached EXIT PROGRAM or GOBACK, or the library has no CBLTCOV",
    "W307": "{n} assert record(s) arrived cut at column {col} (a complete one reaches at least column 141): the description is missing and the values may be incomplete; copy the content without trimming the lines",
    "W308": "{suite} ran {asserts} assert(s) and {failed} failed, but the detail of only {logged} arrived: the log of a suite keeps 500 entries (asserts plus test cases) and the rest are counted with no detail; split the suite",
    "W309": "{program} contains EXEC {interface} and the profile has no {tool} (\"{field}\": \"mock\"): it is left out of the build; in-program suites test it with MOCK {interface}, and an external suite that calls it by a literal name is left out of the run (CBLT-W311)",
    "W310": "{suite}, test case '{case}': the SQL statement at {where} was reached with no MOCK SQL ({sql}); the case failed and stopped there",
    "W311": "{suite} is left out of the run and counts as an error: {where} has {call}, and {program} is not in the build (CBLT-W309)",
    "W312": "{suite}: {file} is in the {phrase} phrase of the {verb} at {where}: the {verb} opens the real file itself, so MOCK FILE and VERIFY on {file} do not apply to it",
    "W313": "{suite} stopped after starting {ran} of the {declared} test case(s) it declares, in or after test case '{case}', and the rest did not run: something returned from the suite program early, such as a GOBACK or EXIT PROGRAM in the DECLARATIVES of the program of an in-program suite, or in a copybook that the suite copies",
    "W314": "{suite}, test case '{case}': the CALL at {where} matched none of the MOCK CALL ... WHEN of the test case, and no MOCK CALL without WHEN answers it (first argument or statement: [{actual}]); the case failed and stopped there",
    "W315": "{where} has {call}{more}, and no source in the build defines that routine: a CALL STATIC is resolved when the build links, so the build fails (CBLT-E202) unless the compile command of the profile links the routine; a MOCK CALL does not take the CALL out of the program. To test without the routine, add to \"sources\" a program with that PROGRAM-ID",
    "W316": "{suite}, test case '{case}': the DL/I command at {where} was reached with no MOCK DLI ({command}); the case failed and stopped there",
    "W317": "{suite}, test case '{case}': the MOCK DLI of the command at {where} ({command}) left DIBSTAT '{status}', which does not come back to the program after that command: it ends the program; the case failed and stopped there",
    "E400": "program under test '{name}' not found for {file} (searched by PROGRAM-ID and file name in {patterns})",
    "E401": "MOCK/VERIFY PARAGRAPH: paragraph '{name}' does not exist in {program} (or it is a SECTION)",
    "E402": "MOCK/VERIFY CALL: there is no CALL to '{name}' in {program}",
    "E403": "file MOCK/VERIFY: '{name}' is not declared (SELECT/FD) in {program}, or the program has no such operation on it",
    "E404": "the program under test could not be parsed: {detail}",
    "E405": "paragraph '{name}' of {program} cannot be mocked: it contains NEXT SENTENCE",
    "E406": "program {program} cannot be used in in-program mode: {detail}",
    "E407": "MOCK and VERIFY are only valid in a suite with PROGRAM (in-program mode): {file}:{line}",
    "E500": "debug: suite '{suite}' does not exist; available: {available}",
    "E501": "debug: profile '{profile}' is remote; a local profile with -g is needed (for example gnucobol-debug)",
    "E502": "debug: suite '{suite}' cannot be debugged with profile '{profile}': it is left out of the run because the build does not include {programs}, which it calls (CBLT-W311); a program with EXEC SQL or EXEC DLI is tested with an in-program suite (PROGRAM and MOCK SQL or MOCK DLI)",
    "E600": "suggest: no AI backend ({detail}); see the \"ai\" field in cblt.json or --backend",
    "E601": "suggest: the {backend} backend failed: {detail}",
    "E602": "suggest: the model's answer contains no suite (TESTSUITE); saved to {path}",
    "W601": "suggest: no round compiled; the drafts are in {dir}",
    "W602": "suggest: the best round has {fails} failure(s) and {errors} error(s); review it before adopting it",
}


def text_of(code, **kw):
    """The message of a code with its fields, without the code. A field may
    quote a source that is not UTF-8: it is shown as a person reads it
    (cobolgen.shown), never with the bytes kept for a generated source."""
    return MESSAGES[code].format(**{k: shown(v) if isinstance(v, str) else v for k, v in kw.items()})


def msg(code, **kw):
    return f"CBLT-{code}: " + text_of(code, **kw)


class CobaltoError(Exception):
    """An error from the catalog: its code (for example "E200") and the
    fields of its message. It can be raised anywhere; main turns it into the
    message on stderr and exit code 2. extra holds fields that only the
    JSON error object carries, such as the "details" of a build failure."""

    def __init__(self, code, extra=None, **kw):
        super().__init__(code)
        self.code, self.kw, self.extra = code, kw, dict(extra or {})

    @property
    def message(self):
        return text_of(self.code, **self.kw)

    def as_json(self):
        """The error object of the JSON outputs: code, message and extra."""
        return dict({"code": f"CBLT-{self.code}", "message": self.message}, **self.extra)

    def __str__(self):
        return f"CBLT-{self.code}: {self.message}"


def compile_error_line(detail):
    """The CBLT-E201 line of one compile error, as the console shows it:
    detail is an entry of the "details" of a build failure."""
    where = f"{detail['file']}:{detail['line']}"
    if detail.get("generated"):
        where += f" (generated at {detail['generated']})"
    return msg("E201", where=where, detail=detail["message"])


def warn(code, **kw):
    """Prints a warning from the catalog on stderr, unless it is raised
    inside muted_warnings."""
    if not _MUTED:
        print(msg(code, **kw), file=sys.stderr)


_MUTED = []


@contextlib.contextmanager
def muted_warnings():
    """The warnings raised inside are not printed. Only for a pass whose
    warnings a later pass of the same command prints again, so that none
    is lost: 'debug' lists the suites with one call to generate and builds
    the one it debugs with another (see cmd_debug)."""
    _MUTED.append(True)
    try:
        yield
    finally:
        _MUTED.pop()


def emit_json(data):
    """With --json, writes a JSON document to standard output; without
    --json it does nothing. Every document carries the schema version and
    the CLI version."""
    if JSON_OUT is not None:
        json.dump(dict({"schema": SCHEMA, "cobalto": VERSION}, **data), JSON_OUT, indent=2, ensure_ascii=False)
        JSON_OUT.write("\n")
