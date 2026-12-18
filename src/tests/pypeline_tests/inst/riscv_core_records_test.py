"""Compare each multi-cycle core with single-cycle records and table cycle distances.

The ld_st, traps, checksum, compute and blinky programs use the SoC; cycles and
lw_sw use a lean fixture; trap_test and mmio_fields run their directed fixtures.
The riscv_{fsm,staged}_{ld_st,traps}_records and cycles registrations compare
native and GHDL prints; fixture and example registrations also select each core.
--native_only runs native alone and --config selects the table. The deadline uses
the single-cycle run's cycles times the longest RAM or MMIO instruction, plus four
cycles for startup and the mailbox finish delay. Blinky compares LED lines over a
bounded run; the other programs compare instruction records. The printed configuration
lines must describe the table.
"""

import argparse
from pathlib import Path
import re
import subprocess
import sys
from typing import NamedTuple

from _riscv_cycles import line_cycles
from _riscv_records import check_distances, compare_records, read_records, record_cycles

# Import the same cycle table as the example SoC.
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "include/pypeline"))
from cpu.mem_map import (
    AddressMap,
    MEM_MAP_RESPONSE_CYCLES,
    REGISTERED_MEM_MAP_RESPONSE_CYCLES,
)
from riscv.configurations import TABLES, parse_configuration
from riscv.tohost import FINISH_DELAY_CYCLES

# top.py pulses reset in cycle 0. Both cores launch their first fetch in cycle 1.
RESET_CYCLES = 1


class Program(NamedTuple):
    top: Path
    defines: list
    report: bool = False
    layout: AddressMap = AddressMap()
    run: int | None = None
    lines: str | None = None


# Each program uses the same ELF in both cores; fixture programs print a report.
PROGRAMS = {
    "ld_st": Program(
        ROOT / "examples/pypeline/riscv/top.py",
        ["-D", "ISA_TEST=rv32ui/ld_st", "-D", "WITH_TRAPS=0"],
        False,
    ),
    "traps": Program(
        ROOT / "examples/pypeline/riscv/top.py",
        ["-D", "PROGRAM=software/traps.c"],
        False,
    ),
    "cycles": Program(
        ROOT / "src/tests/pypeline_tests/inst/riscv_cycles_design.py",
        ["-D", "CASE=cycles"],
        True,
    ),
    "lw_sw": Program(
        ROOT / "src/tests/pypeline_tests/inst/riscv_cycles_design.py",
        ["-D", "CASE=lw_sw"],
        True,
        AddressMap(
            imem_size=0x100,
            dmem_base=0x100,
            dmem_size=0x100,
            mmio_base=0x200,
            mmio_size=0x100,
            tohost=0x200,
        ),
    ),
    "trap_test": Program(ROOT / "src/tests/pypeline_tests/inst/riscv_trap_test.py", []),
    "mmio_fields": Program(
        ROOT / "src/tests/pypeline_tests/inst/riscv_mmio_fields_test.py",
        [],
        layout=AddressMap(imem_size=4096),
    ),
    "checksum": Program(
        ROOT / "examples/pypeline/riscv/top.py", ["-D", "WITH_TRAPS=0"]
    ),
    "compute": Program(
        ROOT / "examples/pypeline/riscv/top.py",
        ["-D", "PROGRAM=compute/software/compute.c"],
    ),
    "blinky": Program(
        ROOT / "examples/pypeline/riscv/top.py",
        ["-D", "PROGRAM=gpio/software/blinky.c", "-D", "BLINK_CYCLES=32"],
        run=160,
        lines="LEDs ",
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
    spec = PROGRAMS[program]
    table = TABLES[config]
    args = [
        sys.executable,
        ROOT / "src/pypelinec",
        spec.top,
        "--sim",
        "--comb",
        "--run",
        str(spec.run) if spec.run is not None else "all",
        "-D",
        "RISCV_TRACE=1",
        *spec.defines,
    ]
    reference = subprocess.run(
        [*args, "--out_dir", out_dir / "single_cycle"], capture_output=True, text=True
    )
    (out_dir / "single_cycle.log").write_text(reference.stdout)
    assert reference.returncode == 0, reference.stderr
    assert not re.search(
        r"^Configuration .*:", reference.stdout, re.MULTILINE
    ), "single-cycle reference printed a configuration"
    if spec.lines is None:
        assert EXIT.search(
            reference.stdout
        ), "single-cycle run did not exit successfully"
    timing = TIMING.search(reference.stdout)
    assert timing, "single-cycle run has no native timing line"
    extra_device_cycles = 0
    if spec.top == ROOT / "examples/pypeline/riscv/top.py":
        extra_device_cycles = REGISTERED_MEM_MAP_RESPONSE_CYCLES - MEM_MAP_RESPONSE_CYCLES
    longest_line = max(
        table.cycles_per_instruction,
        line_cycles(table, "device") + extra_device_cycles,
    )
    bound = int(timing[1]) * longest_line + 4 + FINISH_DELAY_CYCLES
    if spec.lines is not None:
        bound = spec.run * longest_line
        args[6] = str(bound)
    # The single-cycle core also traces the reset cycle, whose write is cancelled.
    reference_cycles = record_cycles(reference.stdout)
    records = read_records(reference.stdout)
    assert len(records) == len(reference_cycles), "single-cycle records without cycles"
    expected = [r for c, r in zip(reference_cycles, records) if c >= RESET_CYCLES]
    if program == "cycles":
        assert len(expected) < 96, f"fixture has {len(expected)} instructions"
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
    # Check every printed block, including builds that re-import the design.
    lines = native.splitlines()
    headers = [i for i, line in enumerate(lines) if line.startswith("Configuration ")]
    assert headers, f"{core} printed no configuration"
    for i in headers:
        assert lines[i].startswith(f"Configuration {config}:"), lines[i]
        assert i + 2 < len(lines), "incomplete configuration block"
        printed = "\n".join(line.strip() for line in lines[i + 1 : i + 3])
        assert parse_configuration(config, printed) == table, printed
    actual = read_records(native)
    timing = TIMING.search(native)
    if timing:
        print(f"{core}: {len(actual)} records, {timing[0]}", flush=True)
    # A wrong write can also make firmware fail. Show its first differing record.
    if spec.lines is None:
        compare_records(expected, actual)
    assert run.returncode == 0, f"{core} native/GHDL comparison exited {run.returncode}"
    assert timing, f"{core} run has no native timing line"

    if spec.lines is not None:

        def line_payloads(text):
            return [
                line[len(spec.lines) :]
                for line in text.splitlines()
                if line.startswith(spec.lines)
            ]

        expected_lines = line_payloads(reference.stdout)
        actual_lines = line_payloads(native)
        assert len(expected_lines) >= 4, "reference emitted fewer than four lines"
        assert (
            actual_lines[: len(expected_lines)] == expected_lines
        ), "device lines differ"
        return

    assert len(EXIT.findall(native)) == 1, "expected one successful TOHOST line"
    assert actual[-1].opcode == 0x23, "final instruction is not the exit store"
    assert actual[-1].fields["pc"] == expected[-1].fields["pc"]
    assert actual[-1].fields["addr"] == expected[-1].fields["addr"]
    cycles = record_cycles(native)
    assert len(cycles) == len(actual), f"{core} records without cycles"
    assert (
        cycles[-1] == int(timing[1]) - 1 - FINISH_DELAY_CYCLES
    ), "simulation did not finish at the expected delay after exit completion"
    check_distances(
        actual,
        cycles,
        table,
        RESET_CYCLES,
        range(spec.layout.mmio_base, spec.layout.mmio_last + 1),
        extra_device_cycles=extra_device_cycles,
    )
    if spec.report:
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
