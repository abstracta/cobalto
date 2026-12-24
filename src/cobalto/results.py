"""Results protocol: reading the records the driver writes, and the run model.

The fields of a record are at fixed byte positions, so a record is read one
character per byte (as Latin-1) and split by position first; then each field
is decoded on its own (decode_field). The verdict never depends on how a
field is decoded: the COBOL code compared the bytes.
"""
import codecs
import os
import string

from .messages import MESSAGES, SCHEMA, VERSION
from .model import (CALL_NO_MOCK_EXPECTED, CALL_NO_MOCK_MESSAGE, DLI_NO_MOCK_EXPECTED, DLI_NO_MOCK_MESSAGE,
                    DLI_STATUS_ACTUAL, DLI_STATUS_EXPECTED, DLI_STATUS_MESSAGE, SQL_NO_MOCK_EXPECTED,
                    SQL_NO_MOCK_MESSAGE)

# The padding a reader trims: ASCII white space only. Python's own strip()
# would also remove "\x85" and "\xa0", which in a record read one character
# per byte are bytes of UTF-8 characters such as "Å" (C3 85) and "à" (C3 A0).
PAD = string.whitespace
# Entries of the log of a suite, test cases plus asserts: CBLT-LOG OCCURS
# 500 TIMES in lib/CBLTCTX.cpy. Past it, records of test cases are lost too.
LOG_ENTRIES = 500


def read_records(path, fmt):
    """The records as they arrived, with their space padding, one character
    per byte."""
    if not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        data = fh.read()
    if fmt == "fixed200" and b"\n" not in data:
        # fixed 200-byte records with no separator (SEQUENTIAL on VMS or
        # GnuCOBOL); if the transfer added line breaks, the branch below
        recs = [data[i:i + 200] for i in range(0, len(data), 200)]
    else:
        # split as bytes: as text, a line would also end at "\x85"
        recs = data.splitlines()
    return [r.decode("latin-1") for r in recs if r.strip()]


def trim(records):
    """The records without the padding at their end."""
    return [r.rstrip(PAD) for r in records]


def read_results(path, fmt):
    recs = read_records(path, fmt)
    return None if recs is None else trim(recs)


def decode_bytes(data):
    """Text of bytes that a COBOL program wrote: UTF-8 when they are valid
    UTF-8, Latin-1 otherwise. A guess, for the reports only; the profile
    does not say which code page the data is in."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def decode_lines(data):
    """Text of output a program wrote, guessed line by line (decode_bytes)."""
    return "\n".join(decode_bytes(line) for line in data.split(b"\n"))


def decode_output(data):
    """Text of what a command wrote to a stream, from its bytes: the line
    ends read as universal newlines read them ("\\r\\n" and a lone "\\r"
    end a line, as a remote host may send them), then each line guessed on
    its own (decode_lines)."""
    return decode_lines(data.replace(b"\r\n", b"\n").replace(b"\r", b"\n"))


def output_lines(text):
    """The lines of decode_output's text, split at "\\n" only: splitlines()
    would also split at "\\x85", what the byte 85 of a line decoded as
    Latin-1 becomes ("…" in Windows-1252). A final "\\n" ends the last
    line instead of starting an empty one."""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def decode_field(raw):
    """Text of a field of a record, from raw as read_records leaves it (one
    character per byte): UTF-8 when its bytes are valid UTF-8, Latin-1
    otherwise (decode_bytes). A field is cut at its size in bytes, which
    can fall inside a UTF-8 character: the start of a character left
    unfinished at the end of the field is dropped. A field with padding
    ends in spaces, so a byte that starts a character right before them
    makes the field Latin-1 instead."""
    try:
        data = raw.encode("latin-1")
    except UnicodeEncodeError:
        return raw                          # already text
    try:
        return codecs.getincrementaldecoder("utf-8")().decode(data)
    except UnicodeDecodeError:
        return raw


def field_text(raw):
    """decode_field, without the padding."""
    return decode_field(raw).strip(PAD)


def split_assert(r):
    """A|s|nnnnn|kind(8)|exp(60)|act(60)|msg(60): by position, so that a
    '|' inside a value does not shift the fields; if the record does not
    have that shape, by separator."""
    if len(r) > 19 and r[1] == r[3] == r[9] == r[18] == "|" and (len(r) <= 79 or r[79] == "|") \
            and (len(r) <= 140 or r[140] == "|"):
        return ["A", r[2], r[4:9], r[10:18], r[19:79], r[80:140], r[141:201]]
    f = r.split("|")
    return (f + [""] * 7)[:7]


def truncated_asserts(raw):
    """Lengths, as they arrived, of the A records that were cut. A complete
    one has the description separator at column 141 even when the fields are
    empty, so trimming trailing spaces never makes it shorter than that; a
    shorter one lost data (a copy from a terminal that cuts lines at the
    screen width). The longest one marks the column of the cut."""
    return [len(r) for r in raw
            if 19 < len(r.rstrip(PAD)) < 141 and r[0] == "A" and r[1] == r[3] == r[9] == r[18] == "|"]


def parse_results(records):
    suites, cur, case = [], None, None
    for r in records:
        f = r.split("|")
        if f[0] == "T":
            cur = {"name": field_text(f[1]), "cases": [], "ended": False}
            case = None
            suites.append(cur)
        elif f[0] == "A" and cur:
            f = split_assert(r)
            status, kind = f[1], field_text(f[3])
            if kind == "CASE":
                case = {"name": field_text(f[4]), "ignored": status == "I", "asserts": []}
                cur["cases"].append(case)
            else:
                if case is None:
                    case = {"name": cur["name"], "ignored": False, "asserts": []}
                    cur["cases"].append(case)
                case["asserts"].append({"status": status, "nr": int(f[2]), "kind": kind,
                                        "exp": field_text(f[4]), "act": field_text(f[5]),
                                        "msg": field_text(f[6])})
        elif f[0] == "E" and cur:
            cur["ended"] = True
            try:
                # what the suite counted, whether or not the detail fit in its log
                cur["asserts"], cur["failed"] = int(f[2]), int(f[3])
            except (IndexError, ValueError):
                pass
    return suites


def split_output(stdout):
    """Splits the executable's output by suite and by test case, using the
    CBLT-T| and CBLT-C| markers that the COBOL code writes with DISPLAY."""
    out, suite, case = {}, None, None
    for line in output_lines(stdout):
        if line.startswith("CBLT-T|"):
            suite, case = line[7:].strip(), None
            out.setdefault((suite, None), [])
        elif line.startswith("CBLT-C|"):
            case = line[7:].strip()
            out.setdefault((suite, case), [])
        elif suite is not None:
            out.setdefault((suite, case), []).append(line)
    return out


def reason_text(reason):
    return f"{reason['construct']} (line {reason['line']})" if reason.get("line") else reason["construct"]


def build_run(gen, parsed, outputs, rc, raw, profile):
    """The single model of a run: the console, junit.xml, sonar-tests.xml
    and results.json are all rendered from it, and it is what 'suggest' and
    --json read. gen: the Generated with the suites that were asked to run
    and what is known about them; parsed: what the results file says ran;
    raw: its records as they arrived.

    A suite with no declared test cases (a hand-written test program) gets
    one implicit case named after it. If the suite also aborted, that case
    is left out of the totals and of the console: only the error shows.

    A suite that generating left out of the run (gen.left_out, CBLT-W311)
    comes after the others, with no cases, "ended" false and "left_out"
    saying why; it counts as one error.

    A DSL suite that reached its end record with fewer test cases than it
    declares (gen.declared) returned early: something returned from the
    suite program in the middle of a test case. It has "ended" false, as an
    aborted suite, and CBLT-W313 says where it stopped. When its log is
    full, the missing records may be lost ones, so it is not checked."""
    meta = {s.id: (s.file, s.description) for s in gen.suites}
    tot = {"cases": 0, "asserts": 0, "failed_asserts": 0, "failed_cases": 0, "skipped": 0, "errors": 0,
           "interface": 0, "internal": 0}
    out, unlogged_warnings, no_mock_warnings, early_warnings = [], [], [], []
    for s in parsed:
        file, desc = meta.get(s["name"], ("", ""))
        original = gen.inprog.get(s["name"])
        implicit = not s["cases"]
        ended = s["ended"]
        declared = gen.declared.get(s["name"])
        entries = len(s["cases"]) + sum(len(c["asserts"]) for c in s["cases"])
        if ended and declared is not None and len(s["cases"]) < declared and entries < LOG_ENTRIES:
            ended = False
            early_warnings.append({"code": "CBLT-W313", "message": MESSAGES["W313"].format(
                suite=s["name"], ran=len(s["cases"]), declared=declared,
                case=s["cases"][-1]["name"] if s["cases"] else "?")})
        cases = []
        for c in s["cases"] or [{"name": s["name"], "ignored": False, "asserts": []}]:
            kind, reasons = gen.case_kinds.get((s["name"], c["name"]), ("", []))
            asserts = [{"nr": x["nr"], "status": "failed" if x["status"] == "F" else "passed", "kind": x["kind"],
                        "expected": x["exp"], "actual": x["act"], "message": x["msg"]} for x in c["asserts"]]
            failed = sum(1 for x in asserts if x["status"] == "failed")
            no_mock = next((x for x in asserts if x["status"] == "failed"
                            and x["expected"].strip() == SQL_NO_MOCK_EXPECTED), None)
            if no_mock is not None:
                no_mock_warnings.append({"code": "CBLT-W310", "message": MESSAGES["W310"].format(
                    suite=s["name"], case=c["name"], sql=no_mock["actual"].strip(),
                    where=no_mock["message"].strip()[len(SQL_NO_MOCK_MESSAGE):]
                    if no_mock["message"].startswith(SQL_NO_MOCK_MESSAGE) else "?")})
            for code, expected, message in (("W316", DLI_NO_MOCK_EXPECTED, DLI_NO_MOCK_MESSAGE),
                                            ("W317", DLI_STATUS_EXPECTED, DLI_STATUS_MESSAGE)):
                hit = next((x for x in asserts if x["status"] == "failed" and x["expected"].strip() == expected), None)
                if hit is not None:
                    # in a W316 the actual value is the command, and in a W317 also the status it was left with
                    command, status = hit["actual"], ""
                    if code == "W317":
                        command, _, status = command.rpartition(DLI_STATUS_ACTUAL)
                    no_mock_warnings.append({"code": "CBLT-" + code, "message": MESSAGES[code].format(
                        suite=s["name"], case=c["name"], command=command.strip(), status=status[:2],
                        where=hit["message"].strip()[len(message):]
                        if hit["message"].startswith(message) else "?")})
            no_call = next((x for x in asserts if x["status"] == "failed"
                            and x["expected"].strip() == CALL_NO_MOCK_EXPECTED), None)
            if no_call is not None:
                no_mock_warnings.append({"code": "CBLT-W314", "message": MESSAGES["W314"].format(
                    suite=s["name"], case=c["name"], actual=no_call["actual"].strip(),
                    where=no_call["message"].strip()[len(CALL_NO_MOCK_MESSAGE):]
                    if no_call["message"].startswith(CALL_NO_MOCK_MESSAGE) else "?")})
            cases.append({"name": c["name"],
                          "status": "skipped" if c["ignored"] else "failed" if failed else "passed",
                          "kind": kind, "reasons": reasons, "implicit": implicit, "asserts": asserts,
                          "output": outputs.get((s["name"], None if implicit else c["name"]), [])})
            if implicit and not ended:
                continue
            tot["cases"] += 1
            tot["asserts"] += len(asserts)
            tot["failed_asserts"] += failed
            tot["failed_cases"] += 1 if failed and not c["ignored"] else 0
            tot["skipped"] += 1 if c["ignored"] else 0
            if kind:
                tot[kind] += 1
        if not ended:
            tot["errors"] += 1
        # The suite counts every assert, but its log keeps a fixed number of
        # entries. Past that, the end record still says how many ran and how
        # many failed: a failure with no detail is an error of the suite, never
        # a silent pass.
        logged = sum(len(c["asserts"]) for c in cases)
        logged_failed = sum(1 for c in cases for x in c["asserts"] if x["status"] == "failed")
        unlogged = max(0, s.get("asserts", logged) - logged)
        hidden = max(0, s.get("failed", logged_failed) - logged_failed)
        if unlogged or hidden:
            tot["asserts"] += unlogged
            tot["failed_asserts"] += hidden
            tot["errors"] += 1 if hidden else 0
            unlogged_warnings.append({"code": "CBLT-W308", "message": MESSAGES["W308"].format(
                suite=s["name"], asserts=s.get("asserts", logged), failed=s.get("failed", logged_failed),
                logged=logged)})
        out.append({"id": s["name"], "file": os.path.relpath(file) if file else "", "description": desc or "",
                    "in_program": original is not None, "program": original, "ended": ended,
                    "unlogged_asserts": unlogged, "unlogged_failures": hidden, "left_out": None, "cases": cases})
    left_warnings = []
    for x in gen.left_out:
        # left out of the run before it was compiled (CBLT-W311): it never
        # ran, so it has no cases with a status, did not end, and is an
        # error of the run. left_out keeps why, and the test cases it
        # declares, for the reports that list them
        warns = [{"code": "CBLT-W311", "message": MESSAGES["W311"].format(suite=x["id"], **c)} for c in x["calls"]]
        left_warnings += warns
        tot["errors"] += 1
        out.append({"id": x["id"], "file": os.path.relpath(x["file"]), "description": x["description"],
                    "in_program": False, "program": None, "ended": False,
                    "unlogged_asserts": 0, "unlogged_failures": 0,
                    "left_out": {"warnings": warns, "cases": x["cases"]}, "cases": []})
    missing = max(0, len(gen.suites) - len(parsed))
    tot["errors"] += missing
    cut = truncated_asserts(raw)
    warnings = []
    if missing:
        warnings.append({"code": "CBLT-W301", "message": MESSAGES["W301"].format(n=missing)})
    if cut:
        warnings.append({"code": "CBLT-W307", "message": MESSAGES["W307"].format(n=len(cut), col=max(cut))})
    warnings += unlogged_warnings + early_warnings + no_mock_warnings + left_warnings
    return {"schema": SCHEMA, "cobalto": VERSION, "profile": profile, "binary_exit": rc,
            "ok": not (tot["failed_asserts"] or tot["errors"] or rc),
            "totals": tot, "suites": out, "missing_suites": missing,
            "stderr": outputs.get(("__stderr__", None), []), "warnings": warnings, "coverage": None}


def error_run(profile, error):
    """The model of a run that stopped with an error before it read any
    results: a configuration, suite, build or fetch error. It has the shape
    of build_run, with no suites, one error in the totals, "ok" false and
    the error itself (code, message and, after a build failure, "details"
    or "output"), so that a reader of results.json or junit.xml that does
    not look at the exit code still sees that nothing passed, instead of
    the reports of an earlier run."""
    tot = {"cases": 0, "asserts": 0, "failed_asserts": 0, "failed_cases": 0, "skipped": 0, "errors": 1,
           "interface": 0, "internal": 0}
    return {"schema": SCHEMA, "cobalto": VERSION, "profile": profile, "binary_exit": None, "ok": False,
            "totals": tot, "suites": [], "missing_suites": 0, "stderr": [], "warnings": [], "coverage": None,
            "error": dict(error)}
