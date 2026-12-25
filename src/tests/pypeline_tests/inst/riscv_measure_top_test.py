"""Check the fixed RISC-V measurement tops and their capacity firmware.

The native_sim registrations riscv_measure_arty_sim, riscv_measure_pico_ice_sim,
riscv_measure_pico_ice_fsm_sim and riscv_measure_pico_ice_staged_sim check the
passing exit, retirement count and trace at the memory boundaries.
riscv_measure_top_params_test checks errors for a different IMEM size, a
multi-cycle configuration selected with the single-cycle core, and a pico-ice
configuration with registers inside execute (#446). It also elaborates both tops
with a non-default clock goal.
The cycle bound rounds up to about four times the longer run measured with
the single-cycle core and --run all, including reset. The multi-cycle bound scales
that by the longest instruction, including the registered MMIO request. A hang
fails on the missing report.
"""

import argparse
from pathlib import Path
import re
import subprocess
import sys
from typing import NamedTuple

from _riscv_records import read_records, record_cycles

# Use the repo's driver and board examples.
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "include/pypeline"))
from cpu.mem_map import REGISTERED_MEM_MAP_RESPONSE_CYCLES
from riscv.configurations import TABLES
from riscv.tohost import FINISH_DELAY_CYCLES

# Allow about four times the longer --run all simulation, including reset.
MAX_CYCLES = 800 + FINISH_DELAY_CYCLES
# Both pin-clock tops hold reset for cycles 0 and 1.
RESET_CYCLES = 2


class Board(NamedTuple):
    top: str
    defines: dict[str, str | int]
    trap_entries: int
    imem_last: int
    dmem_last: int


# Last word addresses use the SoC's default IMEM and DMEM bases.
BOARDS = {
    "arty": Board(
        "examples/pypeline/arty/riscv/measure_top.py",
        {"PROGRAM": "software/capacity.c", "IMEM_SIZE": 65536, "DMEM_SIZE": 32768},
        trap_entries=1,
        imem_last=0x0000FFFC,
        dmem_last=0x40007FFC,
    ),
    "pico_ice": Board(
        "examples/pypeline/pico_ice/riscv/measure_top.py",
        {
            "PROGRAM": "software/capacity.c",
            "WITH_TRAPS": 0,
            "IMEM_SIZE": 4096,
            "DMEM_SIZE": 2048,
        },
        trap_entries=0,
        imem_last=0x00000FFC,
        dmem_last=0x400007FC,
    ),
}


def run_top(board, cycles, out_dir, defines, *, no_synth=False):
    flags = [
        flag for name, value in defines.items() for flag in ("-D", f"{name}={value}")
    ]
    mode = (
        ["--no_synth", "--comb"]
        if no_synth
        else ["--sim", "--comb", "--run", str(cycles)]
    )
    run = subprocess.run(
        [
            sys.executable,
            ROOT / "src/pypelinec",
            ROOT / board.top,
            *mode,
            *flags,
            "--out_dir",
            out_dir,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    print(run.stdout, end="")
    return run


def check_capacity(board_name, core, out_dir):
    board = BOARDS[board_name]
    table = TABLES["REGFILE_BRAM"]
    longest_line = (
        1
        if core == "single_cycle"
        else max(
            table.cycles_per_instruction,
            table.cycles_outside_mem + REGISTERED_MEM_MAP_RESPONSE_CYCLES,
        )
    )
    run = run_top(
        board,
        MAX_CYCLES * longest_line,
        out_dir / board_name,
        {**board.defines, "CORE": core, "RISCV_TRACE": 1},
    )
    assert run.returncode == 0, f"{board_name} measurement top exited {run.returncode}"

    reports = list(
        re.finditer(
            r"\bexit=(?P<exit_code>[0-9A-F]{8}) cycles=(?P<cycles>[0-9A-F]{8}) "
            r"sig=[0-9A-F]{8} pc=[0-9A-F]{8} retired=(?P<retired>[0-9A-F]{8})$",
            run.stdout,
            re.MULTILINE,
        )
    )
    assert len(reports) == 1, f"expected one run report, found {len(reports)}"
    report = reports[0]
    assert report["exit_code"] == "00000001", report[0]
    assert re.search(r"\bTOHOST code=1\b", run.stdout), "missing TOHOST success"
    cycles = int(report["cycles"], 16)
    retired = int(report["retired"], 16)
    traced = read_records(run.stdout)
    traced_cycles = record_cycles(run.stdout)
    assert len(traced) == len(traced_cycles), "capacity records without cycles"
    records = [
        record for cycle, record in zip(traced_cycles, traced) if cycle >= RESET_CYCLES
    ]
    trap_entries = sum(
        r.trap is not None and r.trap.startswith("trap=1 ") for r in records
    )
    assert trap_entries == board.trap_entries, f"unexpected trap count: {trap_entries}"
    assert retired == len(records) - trap_entries, report[0]
    if core == "single_cycle":
        assert cycles == len(records), report[0]

    fields = [record.fields for record in records]
    trace = [
        (int(row["pc"], 16), int(row["instr"], 16) & 0x7F, int(row["addr"], 16))
        for row in fields
    ]
    assert any(
        pc == board.imem_last for pc, _, _ in trace
    ), f"no fetch at IMEM's last word ({board.imem_last:#010x})"
    alias = board.dmem_last - int(board.defines["DMEM_SIZE"]) // 2
    memory_ops = {(opcode, addr) for _, opcode, addr in trace}
    for addr in (board.dmem_last, alias):
        assert (0x23, addr) in memory_ops, f"no store at {addr:#010x}"
        assert (0x03, addr) in memory_ops, f"no load at {addr:#010x}"


def check_params_error(out_dir):
    for name, goal_mhz in (("arty", 137.0), ("pico_ice", 19.0)):
        board = BOARDS[name]
        run = run_top(
            board,
            1,
            out_dir / name / "clock_goal",
            {**board.defines, "GOAL_MHZ": goal_mhz},
            no_synth=True,
        )
        assert run.returncode == 0, f"{name} rejected GOAL_MHZ={goal_mhz}"
    board = BOARDS["arty"]
    run = run_top(
        board, 1, out_dir / "params_error", {**board.defines, "IMEM_SIZE": 32768}
    )
    assert run.returncode != 0, "Arty measurement top accepted a different IMEM size"
    assert "-D IMEM_SIZE=65536" in run.stdout, "missing required IMEM size"
    assert "Got IMEM_SIZE=32768" in run.stdout, "missing actual IMEM size"
    run = run_top(
        board,
        1,
        out_dir / "config_error",
        {**board.defines, "CORE_CONFIG": "STREAMSOC"},
    )
    assert run.returncode != 0, "single-cycle core accepted a multi-cycle configuration"
    assert "CORE_CONFIG=STREAMSOC" in run.stdout, "missing supplied configuration"
    assert "-D CORE=fsm" in run.stdout, "missing multi-cycle core advice"
    board = BOARDS["pico_ice"]
    run = run_top(
        board,
        1,
        out_dir / "exe_latency_error",
        {**board.defines, "CORE": "fsm", "CORE_CONFIG": "EXE_LATENCY_1"},
    )
    assert run.returncode != 0, "pico-ice measurement top accepted execute registers"
    assert "CORE_CONFIG=EXE_LATENCY_1" in run.stdout, "missing supplied configuration"
    assert "MOST_REGISTERS_COMB_EXE" in run.stdout, "missing configuration advice"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out_dir", type=Path, required=True)
    parser.add_argument(
        "--core", choices=("single_cycle", "fsm", "staged"), default="single_cycle"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--board", choices=BOARDS)
    mode.add_argument("--params_error", action="store_true")
    args = parser.parse_args()
    if args.params_error:
        check_params_error(args.out_dir)
    else:
        check_capacity(args.board, args.core, args.out_dir)
