"""Check the fixed RISC-V measurement tops and their capacity firmware.

The native_sim registrations riscv_measure_arty_sim and riscv_measure_pico_ice_sim
check the passing exit, retirement count and trace at the memory boundaries.
riscv_measure_top_params_test checks the error for a different IMEM size.
The cycle bound rounds up to about four times the longer run measured with
--run all, including reset, so a hang fails on the missing report.
"""

import argparse
from pathlib import Path
import re
import subprocess
import sys
from typing import NamedTuple

# Use the repo's driver and board examples.
ROOT = Path(__file__).resolve().parents[4]
# Allow about four times the longer --run all simulation, including reset.
MAX_CYCLES = 800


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


def run_top(board, cycles, out_dir, defines):
    flags = [
        flag for name, value in defines.items() for flag in ("-D", f"{name}={value}")
    ]
    run = subprocess.run(
        [
            sys.executable,
            ROOT / "src/pypelinec",
            ROOT / board.top,
            "--sim",
            "--comb",
            "--run",
            str(cycles),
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


def check_capacity(board_name, out_dir):
    board = BOARDS[board_name]
    run = run_top(
        board, MAX_CYCLES, out_dir / board_name, {**board.defines, "RISCV_TRACE": 1}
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
    assert retired == cycles - board.trap_entries, report[0]

    trace = [
        (int(pc, 16), int(instr, 16) & 0x7F, int(addr, 16))
        for pc, instr, addr in re.findall(
            r"\bpc=([0-9A-F]{8}) instr=([0-9A-F]{8}) .*?\baddr=([0-9A-F]{8}) "
            r"store=[0-9A-F]{8} mask=[0-9A-F]+$",
            run.stdout,
            re.MULTILINE,
        )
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
    board = BOARDS["arty"]
    run = run_top(
        board, 1, out_dir / "params_error", {**board.defines, "IMEM_SIZE": 32768}
    )
    assert run.returncode != 0, "Arty measurement top accepted a different IMEM size"
    assert "-D IMEM_SIZE=65536" in run.stdout, "missing required IMEM size"
    assert "Got IMEM_SIZE=32768" in run.stdout, "missing actual IMEM size"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out_dir", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--board", choices=BOARDS)
    mode.add_argument("--params_error", action="store_true")
    args = parser.parse_args()
    if args.params_error:
        check_params_error(args.out_dir)
    else:
        check_capacity(args.board, args.out_dir)
