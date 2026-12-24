"""Discovery of the suites and generation of the test programs and the driver."""
import glob
import os
import re

from . import coverage as covmod
from . import inprog
from .cobolgen import open_source
from .cobparse import Line, classify, detect_format, fixed_columns, has_exec_dli, has_exec_sql, static_links, tokenize, unknown_indicators
from .config import EXEC_DLI_MODES, EXEC_SQL_MODES, copy_dirs_of
from .driver import driver_source
from .dsl import COMMENT, QUOTED, DslError, gen_suite, mentions_return_code, parse_dsl
from .messages import CobaltoError, warn
from .model import Generated, SuiteRef

PROGRAM_ID = re.compile(r"^\s{6}[\s-]\s*PROGRAM-ID\.\s*([A-Za-z0-9-]+)", re.I | re.M)


def expand(patterns):
    out = []
    for p in patterns:
        out += sorted(glob.glob(p))
    return out


# A GOBACK or EXIT PROGRAM that gives back a return code of its own sets
# RETURN-CODE without naming it. The forms of STOP RUN are left out: in an
# external suite a STOP RUN ends the test binary anyway, and STOP RUN WITH
# ERROR STATUS compiles in dialects that have no RETURN-CODE.
RETURNING_EXIT = re.compile(r"(?<![A-Za-z0-9-])(?:GOBACK|EXIT\s+PROGRAM)\s+(?:RETURNING|GIVING)(?![A-Za-z0-9-])",
                            re.I)


def sources_use_return_code(files):
    """Whether a program under test uses RETURN-CODE: it names it outside
    its comments and literals, or it has a GOBACK or EXIT PROGRAM with
    RETURNING or GIVING, which may be split across lines. An external
    suite cannot tell which of the programs its CALLs reach, so if one
    does, every external suite keeps RETURN-CODE (dsl.gen_suite). files
    are the sources in the build (built_sources): a program that the build
    leaves out cannot be called, and RETURN-CODE would not compile in a
    dialect that does not have it."""
    for f in files:
        with open_source(f) as fh:
            lines = fh.read().splitlines()
        fixed = detect_format(lines) == "fixed"
        code = []
        for line in lines:
            if fixed:
                line = line.expandtabs(8)
                c7, c8, c73 = fixed_columns(line)   # columns 7, 8 and 73, counted in bytes
                if line[c7:c7 + 1] in ("*", "/"):
                    continue                    # fixed-format comment line
                line = line[c8:c73]             # without the sequence and identification areas
            line = line.split("*>", 1)[0]
            if mentions_return_code(line):
                return True
            code.append(QUOTED.sub("", line))
        if RETURNING_EXIT.search(" ".join(code)):
            return True
    return False


def discover_legacy(files, prefix):
    """[(PROGRAM-ID, file, line)] of the hand-written test programs in files."""
    found = []
    for f in files:
        with open_source(f) as fh:
            text = fh.read()
        for m in PROGRAM_ID.finditer(text):
            if m.group(1).upper().startswith(prefix.upper()):
                found.append((m.group(1).upper(), f, text.count("\n", 0, m.start(1)) + 1))
    return found


def list_suites(cfg):
    """What the suite files of the project declare, without generating or
    compiling anything: (suites, errors). A file with a syntax error goes to
    errors and does not hide the others."""
    suites, errors, legacy_files = [], [], []
    for f in expand(cfg["tests"]):
        if not f.lower().endswith(".cblt"):
            legacy_files.append(f)
            continue
        try:
            s = parse_dsl(f)
        except DslError as e:
            e.kw["file"] = f
            errors.append({"file": f, "line": e.kw["line"], "code": f"CBLT-{e.code}", "message": e.message})
            continue
        suites.append({"id": s.id, "file": f, "line": s.line, "description": s.desc, "dsl": True,
                       "program": s.program,
                       "cases": [{"name": c.name, "line": c.line, "ignored": c.ignored} for c in s.cases]})
    dsl_ids = {s["id"] for s in suites}
    for name, f, line in discover_legacy(legacy_files, cfg["test_prefix"]):
        if name not in dsl_ids:
            suites.append({"id": name, "file": f, "line": line, "description": "", "dsl": False,
                           "program": None, "cases": []})
    return suites, errors


def resolve_program(spec, cfg, suite_file):
    """PROGRAM name -> searched by PROGRAM-ID or file name in sources;
    PROGRAM "path" -> path relative to the project or to the suite."""
    spec = spec.strip()
    if spec[:1] in "'\"":
        path = spec.strip("'\"")
        for cand in (path, os.path.join(os.path.dirname(suite_file), path)):
            if os.path.isfile(cand):
                return cand
        raise CobaltoError("E400", name=path, file=suite_file, patterns=cfg["sources"])
    name = spec.upper()
    for f in expand(cfg["sources"]):
        if os.path.splitext(os.path.basename(f))[0].upper() == name:
            return f
        with open_source(f) as fh:
            if any(m.group(1).upper() == name for m in PROGRAM_ID.finditer(fh.read())):
                return f
    raise CobaltoError("E400", name=name, file=suite_file, patterns=cfg["sources"])


def gen_inprogram(s, cfg, coverage, gen, exec_sql=EXEC_SQL_MODES[0], exec_dli=EXEC_DLI_MODES[0]):
    """In-program copy of the program under test with the suite injected.
    Returns (writer, path of the program under test)."""
    prog_path = resolve_program(s.program, cfg, s.file)
    w, plan = inprog.generate(s, prog_path, copy_dirs_of(cfg), with_coverage=coverage, exec_sql=exec_sql,
                              exec_dli=exec_dli)
    gen.inprog[s.id] = os.path.basename(prog_path)
    if w.resumable:
        gen.resumable.add(s.id)
    if plan is not None:
        gen.cov_map.setdefault(plan.name, plan.to_json(prog_path))
    return w, prog_path


def check_unknown_indicators(programs, compiled, cfg, exec_sql):
    """An in-program copy indents each line it rewrites with spaces, so it
    does not keep a character in column 7 that is not an indicator, which
    GnuCOBOL 3.2 rejects. When the build compiles the original program as
    written (it is in sources, and with coverage it is not instrumented:
    instrument_sources), the compiler judges that line. A program under
    test that the build does not compile, because it is not in sources or
    because without_exec_sql left it out, stops the run with CBLT-E406:
    its suites would otherwise run on a copy without that character.
    programs: the paths of the programs under test; compiled: the sources
    the build compiles, before instrument_sources."""
    built = {os.path.realpath(src) for src in compiled}
    for path in programs:
        if os.path.realpath(path) in built:
            continue
        found = unknown_indicators(path, copy_dirs_of(cfg), sql_stub=exec_sql == "mock")
        if found:
            raise CobaltoError("E406", program=path, detail=(
                f"{inprog.unknown_indicator_text(found)}; the in-program copy does not keep column 7 of the "
                f"lines it rewrites, and the build does not compile the original program (it is not in "
                f"\"sources\", or CBLT-W309 left it out)"))


def without_exec_sql(sources):
    """The sources a build with no SQL precompiler can compile. A program with
    EXEC SQL is left out, with a warning: compiling it would fail and take
    every suite of the project down with it. Its in-program suites still
    work, because their copy has no EXEC SQL left."""
    out = []
    for src in sources:
        if has_exec_sql(src):
            warn("W309", program=src, interface="SQL", tool="precompiler", field="exec_sql")
        else:
            out.append(src)
    return out


def without_exec_dli(sources):
    """The same for EXEC DLI with no translator."""
    out = []
    for src in sources:
        if has_exec_dli(src):
            warn("W309", program=src, interface="DLI", tool="translator", field="exec_dli")
        else:
            out.append(src)
    return out


def refuse_exec_dli(suite_file):
    """With no translator a test case cannot run a DL/I command of its own:
    the build would stop at it with the words of the compiler."""
    with open(suite_file, encoding="utf-8", errors="replace") as fh:
        for n, line in enumerate(fh, 1):
            if not COMMENT.match(line) and re.match(r"^\s*EXEC\s+DLI(?![A-Z0-9-])", line, re.I):
                raise DslError(n, "EXEC DLI in a suite needs a translator and a database, and the profile has "
                                  "none (\"exec_dli\": \"mock\"); use MOCK DLI", file=suite_file)


def built_sources(cfg, exec_sql, exec_dli=EXEC_DLI_MODES[0]):
    """The sources of the project that the build compiles: without a
    precompiler ("exec_sql": "mock") not those with EXEC SQL, and without a
    translator ("exec_dli": "mock") not those with EXEC DLI. It warns about
    nothing: generate reports each source left out once."""
    sources = expand(cfg["sources"])
    if exec_sql == "mock":
        sources = [src for src in sources if not has_exec_sql(src)]
    if exec_dli == "mock":
        sources = [src for src in sources if not has_exec_dli(src)]
    return sources


def program_names(path):
    """The names a CALL can reach a source by, in uppercase: its PROGRAM-IDs
    and its file name without the extension."""
    with open_source(path) as fh:
        names = {m.group(1).upper() for m in PROGRAM_ID.finditer(fh.read())}
    names.add(os.path.splitext(os.path.basename(path))[0].upper())
    return names


def literal_calls(suite):
    """The CALL 'literal' statements that an external suite runs, in the
    order of the file: [(line, literal as written, name in uppercase)]. An
    ignored test case is not generated, and BEFORE-EACH and AFTER-EACH run
    only with a test case that is not ignored. A CALL identifier names its
    program at run time, so it is not here."""
    blocks = [c.stmts for c in suite.cases if not c.ignored]
    if blocks:
        blocks += [suite.before, suite.after]
    found = []
    for stmts in blocks:
        lines = []
        for n, kind, text in stmts:
            if kind == "COBOL":
                k, code, col = classify(text, "fixed")
                lines.append(Line(text, n, None, k, code, col))
        toks = tokenize(lines, "fixed")
        for t, nxt in zip(toks, toks[1:]):
            if t.kind == "word" and t.up == "CALL" and nxt.kind == "lit" and nxt.text[:1] in "'\"":
                found.append((t.line, nxt.text, nxt.text[1:-1].upper()))
    return sorted(found)


def leave_out_callers(gen, externals, left):
    """Leaves out of the run each external suite that calls, by a literal
    name, a program of left (the sources that without_exec_sql left out of
    the build): at run time that CALL would stop the process, and every
    suite after it would never start. Each such CALL is reported with
    CBLT-W311 before anything is compiled, the suite goes to gen.left_out,
    and the run counts it as an error (results.build_run): it never passes.
    A name that a source still in the build also defines is not a match,
    because that source answers the CALL. externals: suite id -> (parsed
    suite, generated file) of the external suites."""
    missing = {}
    for src in left:
        for name in sorted(program_names(src)):
            missing.setdefault(name, src)
    provided = set()
    for src in gen.sources + gen.legacy_files:
        provided |= program_names(src)
    keep = []
    for ref in gen.suites:
        suite, out = externals.get(ref.id, (None, None))
        hits = {}
        for line, literal, name in literal_calls(suite) if suite is not None else []:
            if name in missing and name not in provided:
                hits.setdefault(missing[name], (line, literal))
        if not hits:
            keep.append(ref)
            continue
        calls = [{"where": f"{ref.file}:{line}", "call": f"CALL {literal}", "program": program}
                 for program, (line, literal) in hits.items()]
        for c in calls:
            warn("W311", suite=ref.id, **c)
        gen.left_out.append({"id": ref.id, "file": ref.file, "description": ref.description, "calls": calls,
                             "cases": [{"name": c.name, "ignored": c.ignored} for c in suite.cases]})
        # not compiled either: with static CALLs the link would fail on it
        gen.gen_files.remove(out)
        gen.linemaps.pop(os.path.normpath(out), None)
    gen.suites = keep


def warn_static_calls(sources, legacy, programs):
    """Reports with CBLT-W315, before anything is compiled, each routine
    that a CALL STATIC names and no source of the build defines: the link
    resolves that call, so the build would fail with CBLT-E202 and the
    words of the linker, which do not say where the call is. One warning
    per routine, at its first CALL, with the number of the others. sources:
    the sources the build compiles; legacy: the tests written in COBOL;
    programs: the programs under test of the in-program suites, whose copy
    keeps the CALL even when a MOCK CALL answers it."""
    provided, sites, seen = set(), {}, set()
    for src in legacy:
        provided |= program_names(src)
    for path in list(sources) + list(programs):
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        names, calls = static_links(path)
        if path in sources:
            provided |= names | program_names(path)
        for line, literal, name in calls:
            sites.setdefault(name, []).append((f"{path}:{line}", literal))
    for name in sorted(sites):
        if name in provided:
            continue
        (where, literal), more = sites[name][0], len(sites[name]) - 1
        warn("W315", call=f"CALL STATIC {literal}", where=where,
             more=f" (and {more} more to the same routine)" if more else "")


def instrument_sources(cfg, sources, gen):
    """Instrumented copy of each program under test in build/cov/. If a
    source cannot be instrumented (several programs in one file, a missing
    copybook), a warning is shown and the original is compiled."""
    cov_dir = os.path.join(cfg["build"], "cov")
    os.makedirs(cov_dir, exist_ok=True)
    out = []
    for src in sources:
        try:
            w, plan = inprog.generate_coverage(src, copy_dirs_of(cfg))
        except (CobaltoError, ValueError) as e:
            warn("W305", program=src, detail=str(e))
            out.append(src)
            continue
        dst = os.path.join(cov_dir, os.path.basename(src))
        with open_source(dst, "w") as fh:
            fh.write(w.text())
        gen.linemaps[os.path.normpath(dst)] = w.origin
        gen.cov_map.setdefault(plan.name, plan.to_json(src))
        out.append(dst)
    covmod.save_map(gen.cov_map, os.path.join(cov_dir, "map.json"))
    return out


def generate(cfg, prof, suite_filter=None, coverage=False):
    """Discovers the suites, expands the DSL, instruments the sources when
    coverage is on, and writes the driver. suite_filter keeps only the suites
    whose id contains that text. Without a precompiler, the sources with
    EXEC SQL are left out of the build, and so are the external suites that
    call them (leave_out_callers). Returns a Generated."""
    build = cfg["build"]
    os.makedirs(build, exist_ok=True)
    exec_sql = prof.get("exec_sql", EXEC_SQL_MODES[0])
    exec_dli = prof.get("exec_dli", EXEC_DLI_MODES[0])
    gen = Generated()
    sources_rc = None                   # computed for the first external suite
    externals = {}
    programs = []                       # the programs under test of the in-program suites
    for f in expand(cfg["tests"]):
        if not f.lower().endswith(".cblt"):
            gen.legacy_files.append(f)
            continue
        try:
            s = parse_dsl(f)
            if exec_dli == "mock":
                refuse_exec_dli(f)
            if s.program:
                w, prog_path = gen_inprogram(s, cfg, coverage, gen, exec_sql, exec_dli)
                if prog_path not in programs:
                    programs.append(prog_path)
            else:
                if sources_rc is None:
                    sources_rc = sources_use_return_code(built_sources(cfg, exec_sql, exec_dli))
                w = gen_suite(s, keep_rc=sources_rc)
        except DslError as e:
            e.kw["file"] = f
            raise
        except ValueError as e:
            raise CobaltoError("E200", file=f, line="?", detail=str(e))
        for c in s.cases:
            gen.case_kinds[(s.id, c.name)] = (c.kind, c.reasons)
        gen.declared[s.id] = len(s.cases)
        out = os.path.join(build, f"{s.id}.cbl")
        with open_source(out, "w") as fh:
            fh.write(w.text())
        gen.linemaps[os.path.normpath(out)] = w.origin
        gen.gen_files.append(out)
        gen.suites.append(SuiteRef(s.id, f, s.desc))
        if not s.program:
            externals[s.id] = (s, out)
    # a legacy test whose PROGRAM-ID repeats that of a DSL suite is not
    # compiled: the link would fail on the duplicate symbol
    prefix = cfg["test_prefix"]
    dsl_ids = {s.id for s in gen.suites}
    dup_files = set()
    for name, f, _ in discover_legacy(gen.legacy_files, prefix):
        if name in dsl_ids:
            warn("W302", name=name, file=f)
            dup_files.add(f)
    gen.legacy_files = [f for f in gen.legacy_files if f not in dup_files]
    gen.suites += [SuiteRef(name, f) for name, f, _ in discover_legacy(gen.legacy_files, prefix)]
    if suite_filter:
        gen.suites = [s for s in gen.suites if suite_filter.upper() in s.id]
    if not gen.suites:
        raise CobaltoError("E100", patterns=cfg["tests"])
    gen.sources = expand(cfg["sources"])
    if exec_sql == "mock" or exec_dli == "mock":
        kept = without_exec_sql(gen.sources) if exec_sql == "mock" else gen.sources
        if exec_dli == "mock":
            kept = without_exec_dli(kept)
        left = [src for src in gen.sources if src not in kept]
        gen.sources = kept
        if left:
            # every suite asked for may end up left out: the driver then
            # runs none, and the run reports each of them as an error
            leave_out_callers(gen, externals, left)
    check_unknown_indicators(programs, gen.sources, cfg, exec_sql)
    warn_static_calls(gen.sources, gen.legacy_files, programs)
    if coverage:
        gen.sources = instrument_sources(cfg, gen.sources, gen)
    gen.driver = os.path.join(build, "CBLTDRV.cbl")
    with open_source(gen.driver, "w") as fh:
        fh.write(driver_source([s.id for s in gen.suites], prof["results_path"], prof["results_org"], coverage,
                               again=gen.resumable))
    return gen
