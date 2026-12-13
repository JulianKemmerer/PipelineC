"""Compare each multi-cycle core with single-cycle records and table cycle distances.

The riscv_fsm_{ld_st,traps}_records and riscv_staged_{ld_st,traps}_records
registrations also compare native and GHDL prints cycle by cycle. The deadline
uses the single-cycle run's cycles times REGFILE_BRAM's longest line, plus
four cycles for startup. Phases 7, 8 and 14 reuse the comparison
(docs/cpu_planning.md#measuring-and-testing).
"""

import argparse
from pathlib import Path
import re
import subprocess
import sys

from _riscv_records import compare_records, read_records, record_cycles

# Import the same cycle table as the example SoC.
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "include/pypeline"))
from riscv.configurations import REGFILE_BRAM

# top.py pulses reset in cycle 0. Both cores launch their first fetch in cycle 1.
RESET_CYCLES = 1
# The two programs use the same ELFs in both cores.
PROGRAMS = {
    "ld_st": ["-D", "ISA_TEST=rv32ui/ld_st", "-D", "WITH_TRAPS=0"],
    "traps": ["-D", "PROGRAM=software/traps.c"],
}
# The native simulator reports the number of cycles and their wall time.
TIMING = re.compile(r"^(\d+) cycles in .+$", re.MULTILINE)
EXIT = re.compile(r"\bTOHOST code=1\b")


def check_core(core, program, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    args = [
        sys.executable,
        ROOT / "src/pypelinec",
        ROOT / "examples/pypeline/riscv/top.py",
        "--sim",
        "--comb",
        "--run",
        "all",
        "-D",
        "RISCV_TRACE=1",
        *PROGRAMS[program],
    ]
    reference = subprocess.run(
        [*args, "--out_dir", out_dir / "single_cycle"], capture_output=True, text=True
    )
    (out_dir / "single_cycle.log").write_text(reference.stdout)
    assert reference.returncode == 0, reference.stderr
    assert EXIT.search(reference.stdout), "single-cycle run did not exit successfully"
    timing = TIMING.search(reference.stdout)
    assert timing, "single-cycle run has no native timing line"
    bound = int(timing[1]) * REGFILE_BRAM.cycles_per_instruction + 4
    # The single-cycle core also traces the reset cycle, whose write is cancelled.
    reference_cycles = record_cycles(reference.stdout)
    records = read_records(reference.stdout)
    assert len(records) == len(reference_cycles), "single-cycle records without cycles"
    expected = [r for c, r in zip(reference_cycles, records) if c >= RESET_CYCLES]
    print(f"single-cycle: {len(expected)} records, {timing[0]}", flush=True)

    args[1] = ROOT / "src/pypeline_sim_debug.py"
    run = subprocess.run(
        [
            *args,
            "-D",
            f"CORE={core}",
            "-D",
            f"MAX_CYCLES={bound}",
            "--out_dir",
            out_dir / core,
        ]
    )
    native_log = out_dir / core / "native.log"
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
    assert actual[-1].fields["addr"] == "80000000"
    cycles = record_cycles(native)
    assert len(cycles) == len(actual), f"{core} records without cycles"
    assert (
        cycles[-1] == int(timing[1]) - 1
    ), "exit did not end on the last resolve cycle"
    previous = RESET_CYCLES
    for index, (cycle, record) in enumerate(zip(cycles, actual)):
        distance = REGFILE_BRAM.other_cycles
        if record.opcode in (0x03, 0x23):
            assert record.trap is None or not record.trap.startswith(
                "trap=1 "
            ), f"record {index}: the cycle check assumes no load or store traps"
            distance = REGFILE_BRAM.memory_cycles
        assert (
            cycle == previous + distance
        ), f"record {index} at cycle {cycle}, expected {previous + distance}"
        previous = cycle


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out_dir", type=Path, required=True)
    parser.add_argument("--core", choices=("fsm", "staged"), required=True)
    parser.add_argument("--program", choices=PROGRAMS, required=True)
    options = parser.parse_args()
    check_core(options.core, options.program, options.out_dir)
