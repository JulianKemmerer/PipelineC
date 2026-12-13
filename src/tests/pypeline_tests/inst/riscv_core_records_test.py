"""Compare each multi-cycle core with single-cycle records and table cycle distances.

The ld_st and traps programs use the SoC; cycles and lw_sw use a lean fixture.
The riscv_{fsm,staged}_{ld_st,traps}_records and cycles registrations compare
native and GHDL prints; --native_only runs native alone. --config selects the
table. The deadline uses the single-cycle run's cycles times the table's longest
line, plus four cycles for startup. Phases 8 and 14 reuse the comparison
(docs/cpu_planning.md#measuring-and-testing).
"""

import argparse
from pathlib import Path
import re
import subprocess
import sys

from _riscv_records import check_distances, compare_records, read_records, record_cycles

# Import the same cycle table as the example SoC.
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "include/pypeline"))
from riscv.configurations import TABLES

# top.py pulses reset in cycle 0. Both cores launch their first fetch in cycle 1.
RESET_CYCLES = 1
# Each program uses the same ELF in both cores; fixture programs print a report.
PROGRAMS = {
    "ld_st": (
        ROOT / "examples/pypeline/riscv/top.py",
        ["-D", "ISA_TEST=rv32ui/ld_st", "-D", "WITH_TRAPS=0"],
        False,
    ),
    "traps": (
        ROOT / "examples/pypeline/riscv/top.py",
        ["-D", "PROGRAM=software/traps.c"],
        False,
    ),
    "cycles": (
        ROOT / "src/tests/pypeline_tests/inst/riscv_cycles_design.py",
        ["-D", "CASE=cycles"],
        True,
    ),
    "lw_sw": (
        ROOT / "src/tests/pypeline_tests/inst/riscv_cycles_design.py",
        ["-D", "CASE=lw_sw"],
        True,
    ),
}
# The native simulator reports the number of cycles and their wall time.
TIMING = re.compile(r"^(\d+) cycles in .+$", re.MULTILINE)
EXIT = re.compile(r"\bTOHOST code=1\b")
REPORT = re.compile(
    r"\bexit=([0-9A-F]{8}) cycles=([0-9A-F]{8}) sig=[0-9A-F]{8} pc=[0-9A-F]{8} retired=([0-9A-F]{8})$"
)


def check_core(core, program, out_dir, config="REGFILE_BRAM", native_only=False):
    out_dir.mkdir(parents=True, exist_ok=True)
    top, defines, has_report = PROGRAMS[program]
    table = TABLES[config]
    args = [
        sys.executable,
        ROOT / "src/pypelinec",
        top,
        "--sim",
        "--comb",
        "--run",
        "all",
        "-D",
        "RISCV_TRACE=1",
        *defines,
    ]
    reference = subprocess.run(
        [*args, "--out_dir", out_dir / "single_cycle"], capture_output=True, text=True
    )
    (out_dir / "single_cycle.log").write_text(reference.stdout)
    assert reference.returncode == 0, reference.stderr
    assert EXIT.search(reference.stdout), "single-cycle run did not exit successfully"
    timing = TIMING.search(reference.stdout)
    assert timing, "single-cycle run has no native timing line"
    bound = int(timing[1]) * table.cycles_per_instruction + 4
    # The single-cycle core also traces the reset cycle, whose write is cancelled.
    reference_cycles = record_cycles(reference.stdout)
    records = read_records(reference.stdout)
    assert len(records) == len(reference_cycles), "single-cycle records without cycles"
    expected = [r for c, r in zip(reference_cycles, records) if c >= RESET_CYCLES]
    if program == "cycles":
        assert len(expected) < 64, f"fixture has {len(expected)} instructions"
    print(f"single-cycle: {len(expected)} records, {timing[0]}", flush=True)

    if not native_only:
        args[1] = ROOT / "src/pypeline_sim_debug.py"
    run = subprocess.run(
        [
            *args,
            "-D",
            f"CORE={core}",
            "-D",
            f"CORE_CONFIG={config}",
            "-D",
            f"MAX_CYCLES={bound}",
            "--out_dir",
            out_dir / core,
        ],
        capture_output=native_only,
        text=native_only,
    )
    native_log = out_dir / core / "native.log"
    if native_only:
        native_log.parent.mkdir(parents=True, exist_ok=True)
        native_log.write_text(run.stdout)
        if run.stderr:
            print(run.stderr, file=sys.stderr)
    assert native_log.is_file(), f"no native log (comparison exited {run.returncode})"
    native = native_log.read_text()
    actual = read_records(native)
    timing = TIMING.search(native)
    if timing:
        print(f"{core}: {len(actual)} records, {timing[0]}", flush=True)
    # A wrong write can also make firmware fail. Show its first differing record.
    compare_records(expected, actual)
    assert run.returncode == 0, f"{core} native/GHDL comparison exited {run.returncode}"
    assert timing, f"{core} run has no native timing line"

    assert len(EXIT.findall(native)) == 1, "expected one successful TOHOST line"
    assert actual[-1].opcode == 0x23, "final instruction is not the exit store"
    assert actual[-1].fields["pc"] == expected[-1].fields["pc"]
    assert actual[-1].fields["addr"] == expected[-1].fields["addr"]
    cycles = record_cycles(native)
    assert len(cycles) == len(actual), f"{core} records without cycles"
    assert (
        cycles[-1] == int(timing[1]) - 1
    ), "exit did not end on the last resolve cycle"
    # Each fixture places the mailbox at the start of its mapped device range.
    device_base = int(expected[-1].fields["addr"], 16)
    check_distances(actual, cycles, table, RESET_CYCLES, device_base)
    if has_report:
        reports = [m for line in native.splitlines() if (m := REPORT.search(line))]
        assert len(reports) == 1, f"expected one run report, found {len(reports)}"
        report = reports[0]
        assert report[1] == "00000001", report[0]
        assert int(report[2], 16) == cycles[-1] - RESET_CYCLES + 1, report[0]
        traps = sum(r.trap is not None and r.trap.startswith("trap=1 ") for r in actual)
        assert int(report[3], 16) == len(actual) - traps, report[0]
        if program == "lw_sw" and config == "REGFILE_COMB":
            assert (int(report[2], 16), int(report[3], 16)) == (5, 2), report[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out_dir", type=Path, required=True)
    parser.add_argument("--core", choices=("fsm", "staged"), required=True)
    parser.add_argument("--program", choices=PROGRAMS, required=True)
    parser.add_argument("--config", choices=TABLES, default="REGFILE_BRAM")
    parser.add_argument("--native_only", action="store_true")
    options = parser.parse_args()
    check_core(
        options.core,
        options.program,
        options.out_dir,
        options.config,
        options.native_only,
    )
