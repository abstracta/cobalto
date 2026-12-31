"""Records shared by the modules of the CLI."""
from dataclasses import dataclass, field


@dataclass
class SuiteRef:
    """A suite that takes part in a run: its program id, the file it comes
    from and its description."""
    id: str
    file: str
    description: str = ""


@dataclass
class Generated:
    """What generating the suites produced, and what reporting a run needs to
    know about them."""
    suites: list = field(default_factory=list)          # SuiteRef, in run order
    gen_files: list = field(default_factory=list)       # generated COBOL, one per DSL suite
    legacy_files: list = field(default_factory=list)    # hand-written test programs
    sources: list = field(default_factory=list)         # programs under test (instrumented copies with coverage)
    driver: str = ""                                    # path of the generated driver
    linemaps: dict = field(default_factory=dict)        # generated file -> origin of each line
    inprog: dict = field(default_factory=dict)          # suite id -> file name of the original program
    # in-program suites the driver calls again after a stop inside a RUN
    resumable: set = field(default_factory=set)
    case_kinds: dict = field(default_factory=dict)      # (suite id, case name) -> (kind, reasons)
    # DSL suite id -> how many test cases it declares, ignored ones included:
    # a suite that reports fewer returned early (CBLT-W313)
    declared: dict = field(default_factory=dict)
    cov_map: dict = field(default_factory=dict)         # PROGRAM-ID -> coverage map (coverage.Plan.to_json)
    # external suites left out of the run because they call a program that
    # is not in the build (CBLT-W311): {id, file, description, calls, cases}
    left_out: list = field(default_factory=list)

    @property
    def tests(self):
        return self.gen_files + self.legacy_files


# The failed assert an in-program copy records when an SQL statement is
# reached with no MOCK SQL and no precompiler ("exec_sql": "mock"): the
# expected value, and the start of the description, which goes on with
# "file:line". The generator writes them and the reader of results
# recognizes them (CBLT-W310).
SQL_NO_MOCK_EXPECTED = "a MOCK SQL for this statement"
SQL_NO_MOCK_MESSAGE = "SQL without a MOCK at "
# The same for a CALL that matches none of the MOCK CALL ... WHEN variants
# of its test case, with no MOCK CALL without WHEN to answer it (#79): the
# actual value is the start of the first argument of the CALL, or the CALL
# itself (CBLT-W314).
CALL_NO_MOCK_EXPECTED = "a MOCK CALL WHEN for this call"
CALL_NO_MOCK_MESSAGE = "CALL with no matching WHEN at "

# The same for a DL/I command with "exec_dli": "mock": reached with no MOCK
# DLI, or left by its mock with a DIBSTAT that ends a program.
DLI_NO_MOCK_EXPECTED = "a MOCK DLI for this command"
DLI_NO_MOCK_MESSAGE = "DL/I without a MOCK at "
DLI_STATUS_EXPECTED = "a DIBSTAT that returns to the program"
DLI_STATUS_MESSAGE = "DL/I status ends the program at "
DLI_STATUS_ACTUAL = " DIBSTAT "      # between the command and the code
