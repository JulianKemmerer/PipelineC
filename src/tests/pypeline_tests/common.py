#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared infra for every category module (native_sim_tests.py,
native_vs_vhdl_sim_tests.py, elab_tests.py, elab_introspect_tests.py,
unit_tests.py, synth_tests.py, build_report_tests.py, known_issues_tests.py)
and run_all.py. See docs/pypeline_TESTS.md for what belongs in each.

synth_tests.py and build_report_tests.py each feed one category per synthesis
tool -- synth_<tool> and build_report_<tool> for every backend pypelinec can
select. See SYN_TOOLS below."""

import argparse
import dataclasses
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import (
    CancelledError,
    ThreadPoolExecutor,
    as_completed,
    wait as wait_futures,
)
from pathlib import Path

_PRINT_LOCK = threading.Lock()


def _log(msg: str) -> None:
    with _PRINT_LOCK:
        print(msg, flush=True)


_ACTIVE_PROCS_LOCK = threading.Lock()
_ACTIVE_PROCS = set()


def _register_proc(proc: subprocess.Popen) -> None:
    with _ACTIVE_PROCS_LOCK:
        _ACTIVE_PROCS.add(proc)


def _unregister_proc(proc: subprocess.Popen) -> None:
    with _ACTIVE_PROCS_LOCK:
        _ACTIVE_PROCS.discard(proc)


def _kill_active_procs() -> None:
    with _ACTIVE_PROCS_LOCK:
        procs = list(_ACTIVE_PROCS)
    for proc in procs:
        try:
            proc.kill()
        except ProcessLookupError:
            pass


REPO_ROOT = Path(__file__).resolve().parents[3]
assert (REPO_ROOT / "src" / "pypelinec").is_file(), (
    f"Could not locate src/pypelinec relative to {__file__}; "
    f"computed REPO_ROOT={REPO_ROOT} looks wrong"
)

# Test manifests import the software-only RISC-V test list and gcc discovery.
sys.path.insert(0, str(REPO_ROOT / "include/pypeline"))
from riscv.firmware import find_gcc

# utilities imports nothing from the compiler (see SYN_TOOLS below on why that matters).
sys.path.insert(0, str(REPO_ROOT / "src"))
from utilities import OSS_CAD_SUITE_PATH

# PATH the tests run with and their Test.requires tool checks search: the inherited
# PATH, then OSS CAD Suite's bin/ (the install pypelinec itself defaults to) when it
# exists, so tests calling Yosys or nextpnr by name need no PATH setup. Appended, not
# prepended: a tool installed on PATH keeps priority (OSS CAD Suite's cocotb-config
# belongs to its own bundled Python, not the one running the tests).
_OSS_CAD_SUITE_BIN = os.path.join(OSS_CAD_SUITE_PATH, "bin")
TEST_PATH = os.environ.get("PATH", "")
if os.path.isdir(_OSS_CAD_SUITE_BIN) and _OSS_CAD_SUITE_BIN not in TEST_PATH.split(
    os.pathsep
):
    TEST_PATH = os.pathsep.join(p for p in (TEST_PATH, _OSS_CAD_SUITE_BIN) if p)


def riscv_gcc():
    """Set RISCV_GCC or install riscv32-unknown-elf-gcc on PATH or in /opt/riscv/bin."""
    return find_gcc(explicit=os.environ.get("RISCV_GCC", "")) is not None


PYPELINEC = REPO_ROOT / "src" / "pypelinec"
PYPELINE_SIM = REPO_ROOT / "src" / "pypeline_sim.py"
PYPELINE_SIM_DEBUG = REPO_ROOT / "src" / "pypeline_sim_debug.py"
INST_DIR = REPO_ROOT / "src" / "tests" / "pypeline_tests" / "inst"
EXAMPLES_PYPELINE_DIR = REPO_ROOT / "examples" / "pypeline"
QOR_DIR = REPO_ROOT / "src" / "tests" / "pypeline_tests" / "qor"

# Per-category fallback timeout (seconds), used when a Test doesn't set its
# own. None of these are precise -- they only exist so a hung GHDL/synthesis
# subprocess can't block the whole suite forever. Override per-Test via
# timeout= for anything known to legitimately run longer/shorter.
# Synthesis tools a synth_*/build_report_* category can be pinned to -- every
# backend pypelinec can select, so each one has somewhere to be tested. These
# are exactly SYN.TOOL_MODULES' keys (kept as a literal so importing the test
# suite does not drag in the compiler); registration_audit_test.py checks the
# two stay in sync.
#
# device_models (real sky130 liberty STA, src/DEVICE_MODELS.py) is the default
# for tests that do not care which tool runs: measured several times faster
# than PyRTL on both single --comb builds and full sweeps (see
# docs/pypeline_TESTS.md "Choosing a synthesis tool"). The other backends carry
# only the tests that are about that backend -- Vivado-specific features
# (multi-cycle path constraints, real-part BRAM/timing checks), PyRTL-specific
# behavior, and the per-SYN_TOOL sweep matrix that exists to prove every
# backend still builds at all.
SYN_TOOLS = (
    "vivado",
    "pyrtl",
    "device_models",
    "quartus",
    "open_tools",
    "diamond",
    "efinity",
    "gowin",
    "cc_tools",
)
SYN_TOOL_CATEGORY_PREFIXES = ("synth", "build_report")
SYN_TOOL_CATEGORIES = tuple(
    f"{prefix}_{tool}" for prefix in SYN_TOOL_CATEGORY_PREFIXES for tool in SYN_TOOLS
)

# pypelinec args that select each tool. Uniform since --syn_tool accepts every
# backend: naming the tool is enough, and a tool named without a part uses its
# own DEFAULT_PART (src/<TOOL>.py). Safe on designs that do set a PART, as long
# as that PART selects the same tool -- a part and a tool that disagree are a
# hard error, not an override (SYN.RESOLVE_PART_AND_TOOL).
SYN_TOOL_ARGS = {tool: ["--syn_tool", tool] for tool in SYN_TOOLS}

# How a build log names the tool it actually synthesized with: most runs
# print "Running: <dir>/<tool module, lowercase>_<hash>....log"; Quartus,
# Efinity and CC_TOOLS name their launch scripts instead. (SYN's "Using <TOOL>
# synthesizing for part" line is not used: it only reports tool SELECTION --
# printed even by --no_synth builds that never run it, and not printed at all
# when --syn_tool preset the tool.)
_RUNNING_TOOL_RE = re.compile(
    r"^Running: \S*/(vivado|pyrtl|device_models|quartus|open_tools|diamond|"
    r"efinity|gowin|cc_tools)_[^/\s]*\.log\s*$",
    re.MULTILINE,
)
_RUNNING_SCRIPT_TOOL_RE = re.compile(
    r"^Running (Quartus|Efinity|CC_TOOLS): .+\.sh\s*$", re.MULTILINE
)


def syn_tool_category(prefix: str, tool: str) -> str:
    assert prefix in SYN_TOOL_CATEGORY_PREFIXES, prefix
    assert tool in SYN_TOOLS, tool
    return f"{prefix}_{tool}"


def category_syn_tool(category: str):
    """The tool a synth_*/build_report_* category is pinned to, else None."""
    for prefix in SYN_TOOL_CATEGORY_PREFIXES:
        for tool in SYN_TOOLS:
            if category == f"{prefix}_{tool}":
                return tool
    return None


# Per-category fallback timeout (seconds), used when a Test doesn't set its
# own. None of these are precise -- they only exist so a hung GHDL/synthesis
# subprocess can't block the whole suite forever. Override per-Test via
# timeout= for anything known to legitimately run longer/shorter.
DEFAULT_CATEGORY_TIMEOUT_S = dict(
    {
        "native_sim": 7200,
        "native_vs_vhdl_sim": 7200,
        "vhdl_sim": 7200,
        "elab": 7200,
        "elab_introspect": 7200,
        "unit": 7200,
        "known_issues": 7200,
        "multi_clock": 7200,
    },
    **{category: 7200 for category in SYN_TOOL_CATEGORIES},
)
FALLBACK_TIMEOUT_S = 7200
# A Test timeout that never fires: the longest test (pdw_tb) and --no_timeout
NO_TIMEOUT_S = 10**9

# Test.requires entries (executable names and availability checks) -> met, asked once per run
_TOOL_WHICH_CACHE = {}


def _tool_available(tool: str) -> bool:
    if tool not in _TOOL_WHICH_CACHE:
        _TOOL_WHICH_CACHE[tool] = shutil.which(tool, path=TEST_PATH) is not None
    return _TOOL_WHICH_CACHE[tool]


def _requirement_met(requirement) -> bool:
    """One Test.requires entry: an executable name on TEST_PATH, or a
    zero-argument check (asked once per run: --list asks it for every test)."""
    if callable(requirement):
        if requirement not in _TOOL_WHICH_CACHE:
            _TOOL_WHICH_CACHE[requirement] = bool(requirement())
        return _TOOL_WHICH_CACHE[requirement]
    return _tool_available(requirement)


@dataclasses.dataclass
class Test:
    name: str
    category: str  # "native_sim" | "elab" | "synth_device_models" | ... (see SYN_TOOL_CATEGORIES)
    cmd: list  # argv, without python interpreter or --out_dir
    needs_out_dir: bool = False
    expect_fail: bool = False  # this test documents a known, unfixed bug
    timeout: float = None  # seconds; None = DEFAULT_CATEGORY_TIMEOUT_S[category]
    # One of the suite's longest tests: start it before everything else,
    # whatever category it is in (see run_tests). Set it from a MEASURED
    # duration, and say what that was at the registration.
    long_pole: bool = False
    requires: list = dataclasses.field(
        default_factory=list
    )  # executable names on PATH or zero-argument availability checks
    # Extra environment variables for the subprocess, on top of the inherited
    # environment (PYTHONHASHSEED, tool settings). Design parameters go on the
    # command line instead (cmd += ["-D", "NAME=VALUE"]): that is how one design
    # file is registered several times, e.g. the per-SYN_TOOL sweep matrix
    # giving each backend its own clock goal.
    env: dict = dataclasses.field(default_factory=dict)
    # The synthesis tool a test in a category without one (multi_clock) must
    # use: the tool check (_check_syn_tool) holds it to that tool, as a
    # build_report_<tool> category does. None: no synthesis run at all.
    syn_tool: str = None


@dataclasses.dataclass
class TestResult:
    test: Test
    returncode: int  # None if skipped or timed out
    duration: float
    test_dir: Path
    timed_out: bool = False
    skip_reason: str = None
    tool_error: str = None  # set by _check_syn_tool: ran the wrong synthesis tool

    @property
    def skipped(self) -> bool:
        return self.skip_reason is not None

    @property
    def passed(self) -> bool:
        if self.skipped:
            return True  # SKIP does not fail the suite
        if self.timed_out or self.tool_error:
            return False
        ran_ok = self.returncode == 0
        return ran_ok != self.test.expect_fail  # XOR: expect_fail flips the verdict

    @property
    def status(self) -> str:
        if self.skipped:
            return "SKIP"
        if self.timed_out:
            return "TIMEOUT"
        if self.tool_error:
            return "FAIL"
        ran_ok = self.returncode == 0
        if self.test.expect_fail:
            return "XFAIL" if not ran_ok else "XPASS"
        return "PASS" if ran_ok else "FAIL"


def default_jobs() -> int:
    return max(1, (os.cpu_count() or 2) // 2)


DEFAULT_TMP_DIR = Path("/media/1TB/tmp")


def make_tmp_root() -> Path:
    parent_dir = DEFAULT_TMP_DIR if DEFAULT_TMP_DIR.is_dir() else None
    try:
        tmp_root = Path(tempfile.mkdtemp(prefix="pypeline_run_all_", dir=parent_dir))
    except OSError:
        # Some CI/sandbox mounts expose the shared evidence directory read-only
        # even though it exists and reports as writable. Keep the preferred
        # location when possible, but make the runner portable by falling back
        # to the platform temp directory if creation fails.
        tmp_root = Path(tempfile.mkdtemp(prefix="pypeline_run_all_"))
    print(f"Test output directory: {tmp_root}")
    return tmp_root


def missing_requirements(test: Test) -> list:
    """What run_test would skip the test for: the unmet Test.requires entries,
    as the executable name or the check's name and docstring."""
    return [
        f"{r.__name__} ({r.__doc__})" if callable(r) else r
        for r in test.requires
        if not _requirement_met(r)
    ]


def run_test(test: Test, tmp_root: Path) -> TestResult:
    test_dir = tmp_root / test.category / test.name
    test_dir.mkdir(parents=True, exist_ok=True)
    out_log = test_dir / "out.log"

    missing = missing_requirements(test)
    if missing:
        reason = f"missing tool(s): {', '.join(missing)}"
        _log(f"[SKIP] {test.category:26s} {test.name}  ({reason})")
        return TestResult(test, None, 0.0, test_dir, skip_reason=reason)

    cmd = [sys.executable] + [str(c) for c in test.cmd]
    if test.needs_out_dir:
        cmd += ["--out_dir", str(test_dir)]

    timeout = test.timeout
    if timeout is None:
        timeout = DEFAULT_CATEGORY_TIMEOUT_S.get(test.category, FALLBACK_TIMEOUT_S)

    _log(f"[RUN ] {test.category:26s} {test.name}  log: {out_log}")

    # Force TMPDIR to this test's own directory so any tempfile.mkdtemp()/
    # TemporaryDirectory() call made INSIDE the test process (not just the
    # explicit --out_dir above, which only needs_out_dir tests receive) lands
    # under tmp_root/<category>/<name>/ instead of wherever the ambient
    # default happens to resolve to. A bare PY_TO_LOGIC.PARSE_FILE-style test
    # (e.g. clock_mhz_pragma_test.py) makes its own scratch tempdirs with no
    # awareness of run_all.py at all -- previously those leaked straight into
    # the platform tempdir (/tmp, or /media/1TB/tmp when TMPDIR happened to
    # be set that way in the invoking shell), uncontained and never cleaned
    # up alongside the rest of that test's output.
    #
    # PYPELINEC_INTERNAL_NO_LATENCY_MEMORY: a test's builds must not start from
    # latencies a previous run of the same test remembered (its out_dir is
    # reused, and a --syn_cache store may be shared), or its sweep -- and what
    # it asserts about it -- would depend on run history. Latency memory tests
    # set it back to "0" in their own env.
    #
    # PATH: TEST_PATH, the same PATH the requires check above searched.
    env = {
        **os.environ,
        "PATH": TEST_PATH,
        "TMPDIR": str(test_dir),
        "PYPELINEC_INTERNAL_NO_LATENCY_MEMORY": "1",
        **{k: str(v) for k, v in test.env.items()},
    }

    start = time.monotonic()
    timed_out = False
    # Hand the log file directly to the child process so output is written
    # (and visible via e.g. `tail -f`) as the test runs, not just on completion.
    # stdout and stderr are combined into one stream so interleaved output
    # (e.g. a traceback next to the print that triggered it) stays readable.
    with open(out_log, "w") as out_f:
        proc = subprocess.Popen(
            cmd, cwd=REPO_ROOT, stdout=out_f, stderr=subprocess.STDOUT, text=True,
            env=env
        )
        _register_proc(proc)
        try:
            try:
                returncode = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                proc.kill()
                returncode = proc.wait()
        finally:
            _unregister_proc(proc)
    duration = time.monotonic() - start

    result = TestResult(test, returncode, duration, test_dir, timed_out=timed_out)
    if not timed_out:
        result.tool_error = _check_syn_tool(test, out_log)
        if result.tool_error:
            with open(out_log, "a") as out_f:
                out_f.write(f"\n[run_all] TOOL CHECK FAILED: {result.tool_error}\n")
    _log(
        f"[{result.status}] {test.category:26s} {test.name}  ({duration:.1f}s)  log: {out_log}"
        + (f"  ({result.tool_error})" if result.tool_error else "")
    )
    return result


def _check_syn_tool(test: Test, out_log: Path):
    """Keep a synth_*/build_report_* test on its category's synthesis tool,
    and a multi_clock test on its own Test.syn_tool (none: no synthesis).

    Any synthesis run ("Running: .../<tool>_....log") of a different tool fails the
    test (a design silently drifting back onto slow Vivado/PyRTL). synth_*
    tests run pypelinec directly, so they must also show at least one run of
    the expected tool; build_report_* and multi_clock wrappers may not echo
    their child builds' output, so only the wrong-tool half applies to them.
    Returns an error string, or None."""
    tool = category_syn_tool(test.category) or test.syn_tool
    if tool is None and test.category == "multi_clock":
        tool = ""  # synthesizes nothing: any synthesis run is the wrong tool
    if tool is None:
        return None
    try:
        text = out_log.read_text(errors="replace")
    except OSError:
        return None
    expected = tool
    used = set(_RUNNING_TOOL_RE.findall(text))
    used.update(name.lower() for name in _RUNNING_SCRIPT_TOOL_RE.findall(text))
    wrong = sorted(used - {expected})
    if wrong:
        should = f"synthesize with {expected}" if expected else "run no synthesis"
        return (
            f"{test.category} test {test.name} must {should}, but the log shows "
            f"{', '.join(wrong)}"
        )
    if test.category.startswith("synth_") and expected not in used:
        return (
            f"category {test.category} expected a {expected} synthesis run in "
            "the log and found none"
        )
    return None


def submission_order(tests: list) -> list:
    """Longest tests first."""
    return sorted(tests, key=lambda t: not t.long_pole)


def run_tests(tests: list, jobs: int, tmp_root: Path) -> list:
    # Longest tests first. Every test is submitted to the pool up front and a
    # thread pool dispatches queued work FIFO, so submission order IS start
    # order: whatever is submitted last can only overlap with whatever is
    # still running when a worker frees up. A 24-minute test submitted near
    # the end (pdw_tb, in the second-to-last category) therefore lands almost
    # entirely in the tail. run_all.py orders whole CATEGORIES heaviest-first,
    # which handles everything except a long test inside an otherwise quick
    # category -- that is what Test.long_pole is for. The sort is stable, so
    # everything else keeps its given order (run_all.py's category order, and
    # registration order within a module).
    tests = submission_order(tests)
    results = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(run_test, test, tmp_root) for test in tests]
        try:
            for future in as_completed(futures):
                results.append(future.result())
        except KeyboardInterrupt:
            _log("\nCTRL-C received - killing running tests...")
            for future in futures:
                future.cancel()
            _kill_active_procs()
            # Tests already in flight were just killed and will resolve almost
            # immediately; collect their results so the summary reflects them.
            done, _ = wait_futures(futures, timeout=10)
            for future in done:
                try:
                    results.append(future.result())
                except CancelledError:
                    pass
            print_summary(results)
            sys.exit(130)
    return results


def print_summary(results: list) -> int:
    results = sorted(results, key=lambda r: (r.test.category, r.test.name))
    name_width = max((len(r.test.name) for r in results), default=4)

    print()
    print("================== Test Summary ==================")
    failed = []
    skipped = []
    for r in results:
        print(
            f"[{r.status}] {r.test.category:26s} {r.test.name:{name_width}s} ({r.duration:.1f}s)"
        )
        if r.skipped:
            skipped.append(r)
        elif not r.passed:
            failed.append(r)

    num_passed = len(results) - len(failed) - len(skipped)
    print(f"\n{num_passed}/{len(results)} tests passed", end="")
    if skipped:
        print(f" ({len(skipped)} skipped)", end="")
    print(".")

    if failed:
        print("\nFailed test output directories:")
        for r in failed:
            tag = " [XPASS: bug appears fixed -- promote out of known_issues]" if r.status == "XPASS" else ""
            if r.tool_error:
                tag += f" [{r.tool_error}]"
            print(f"  {r.test.name}: {r.test_dir}{tag}")

    return 0 if not failed else 1


def make_arg_parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--jobs",
        "-j",
        type=int,
        default=default_jobs(),
        help=f"Number of tests to run in parallel. Default = (cpu count / 2) = {default_jobs()}.",
    )
    parser.add_argument(
        "--test",
        "-t",
        action="append",
        default=None,
        metavar="INDEX_OR_NAME",
        help="Run only this test: either its position in the list (0-based, see "
        "--list) or its exact name. May be repeated to run several.",
    )
    parser.add_argument(
        "-k",
        action="append",
        default=None,
        metavar="SUBSTRING",
        help="Run only tests whose name contains SUBSTRING (may match several). "
        "May be repeated: a test is selected if it contains any of them.",
    )
    parser.add_argument(
        "--list",
        "-l",
        action="store_true",
        help="Print the numbered list of tests and exit without running anything. "
        "A test whose required tools are missing is marked as one that would skip.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="Override every test's timeout (seconds). Takes precedence over "
        "both the test's own timeout and the category default.",
    )
    parser.add_argument(
        "--no_timeout",
        action="store_true",
        help="Disable timeouts entirely (equivalent to a very large --timeout).",
    )
    return parser


def filter_tests(tests: list, args) -> list:
    if args.list:
        # In the order they will actually be submitted/started.
        for i, t in enumerate(submission_order(tests)):
            missing = missing_requirements(t)
            note = f"  (would SKIP, missing tool(s): {', '.join(missing)})" if missing else ""
            print(f"  {i:3d}  [{t.category}]  {t.name}{note}")
        sys.exit(0)
    if args.test:
        by_name = {t.name: t for t in tests}
        chosen = []
        for value in args.test:
            if value in by_name:
                test = by_name[value]
            else:
                try:
                    idx = int(value)
                except ValueError:
                    print(
                        f"Error: --test {value!r} matches no test name and is not "
                        f"a valid index",
                        file=sys.stderr,
                    )
                    sys.exit(1)
                if idx < 0 or idx >= len(tests):
                    print(
                        f"Error: --test {idx} out of range (0-{len(tests) - 1})",
                        file=sys.stderr,
                    )
                    sys.exit(1)
                test = tests[idx]
            if all(test is not c for c in chosen):
                chosen.append(test)
        tests = chosen
    if getattr(args, "k", None):
        for substring in args.k:
            if not any(substring in t.name for t in tests):
                print(f"Error: -k {substring!r} matched no tests", file=sys.stderr)
                sys.exit(1)
        tests = [t for t in tests if any(substring in t.name for substring in args.k)]
    if getattr(args, "no_timeout", False):
        tests = [dataclasses.replace(t, timeout=NO_TIMEOUT_S) for t in tests]
    elif getattr(args, "timeout", None) is not None:
        tests = [dataclasses.replace(t, timeout=args.timeout) for t in tests]
    return tests


def main(get_tests, description: str) -> int:
    parser = make_arg_parser(description)
    args = parser.parse_args()

    tests = filter_tests(get_tests(), args)
    tmp_root = make_tmp_root()
    results = run_tests(tests, args.jobs, tmp_root)
    return print_summary(results)
