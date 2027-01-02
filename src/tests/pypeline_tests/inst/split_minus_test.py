"""Subtracts split over pipeline stages give the unsplit result, in both forms of VHDL
that RAW_VHDL writes for them (_MINUS_PIECE_TEXT).

A piece of a split subtract takes the carry of the bits below it: as an extra low bit of
the same subtract where Yosys synthesizes the design (SYN.TOOL_USES_YOSYS), as a third
operand for the other tools. split_minus_design.py compares ten shapes, signed and
unsigned, with one to three registers inside, against the same subtract without
registers, under cocotb and GHDL. Each variant checks one form:

- yosys: what a build without a part writes (its timing estimates come from Yosys).
- no_yosys: the same build with SYN.TOOL_USES_YOSYS answering False, the text for Vivado
  and Quartus, which needs neither of them installed.

The generated VHDL must have the variant's form in every piece with bits below it. The
yosys variant also checks that comparing against the wrong cycle (SKEW=1, simulated
natively) fails.

Run standalone: python3 split_minus_test.py --variant yosys --out_dir DIR
"""

import argparse
import glob
import os
import re
import subprocess
import sys

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(THIS_DIR, "..", "..", "..")
PYPELINEC = os.path.join(SRC_DIR, "pypelinec")
DESIGN = os.path.join(THIS_DIR, "split_minus_design.py")
# Runs pypelinec as if a tool that doesn't use Yosys had been chosen
NO_YOSYS = """
import runpy, sys
sys.path.insert(0, sys.argv[1])
import SYN
SYN.TOOL_USES_YOSYS = lambda: False
sys.argv = sys.argv[2:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
# Registers inside each of split_minus_design.SHAPES
SHAPE_REGISTERS = [1, 1, 2, 2, 2, 2, 3, 3, 3, 3]


def _run(cmd):
    result = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    print(result.stdout)
    return result.stdout, result.returncode


def _check_vhdl(out_dir, carry_is_low_bit):
    """Every split subtract under out_dir has the wanted form, in all its later pieces."""
    registers = []
    for path in sorted(
        glob.glob(os.path.join(out_dir, "built_in", "BIN_OP_MINUS_*", "*.vhd"))
    ):
        clks = int(re.search(r"_(\d+)CLK_", os.path.basename(path)).group(1))
        if clks == 0:
            continue
        with open(path) as f:
            text = f.read()
        pieces = text.count("--  bits_per_stage_dict[")
        low_bit_carries = text.count("& write_pipe.carry(0)), 1)")
        wanted = pieces - 1 if carry_is_low_bit else 0
        assert pieces == clks + 1, f"{path} has {pieces} pieces"
        assert low_bit_carries == wanted, (
            f"{low_bit_carries} of the {pieces} pieces in {path} take their carry as a "
            f"low bit, not {wanted}"
        )
        registers.append(clks)
    assert (
        sorted(registers) == SHAPE_REGISTERS
    ), f"split subtracts have {registers} registers"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", choices=["yosys", "no_yosys"], required=True)
    parser.add_argument("--out_dir", required=True)
    args = parser.parse_args()
    out_dir = os.path.abspath(args.out_dir)

    uses_yosys = args.variant == "yosys"
    command = [PYPELINEC] if uses_yosys else ["-c", NO_YOSYS, SRC_DIR, PYPELINEC]
    build_dir = os.path.join(out_dir, "ghdl")
    options = [
        "--sim",
        "--comb",
        "--cocotb",
        "--ghdl",
        "--run",
        "all",
        "--out_dir",
        build_dir,
    ]
    out, code = _run([sys.executable, *command, DESIGN, *options])
    assert code == 0 and "TESTS=1 PASS=1 FAIL=0" in out, f"GHDL run exited {code}"
    _check_vhdl(build_dir, carry_is_low_bit=uses_yosys)

    if uses_yosys:
        skew_dir = os.path.join(out_dir, "skew")
        options = [
            "--sim",
            "--comb",
            "--run",
            "all",
            "-D",
            "SKEW=1",
            "--out_dir",
            skew_dir,
        ]
        out, code = _run([sys.executable, PYPELINEC, DESIGN, *options])
        assert code != 0 and "AssertionError" in out, "comparing the wrong cycle passed"
    print(f"PASS: split subtracts match unsplit ones ({args.variant})")


if __name__ == "__main__":
    main()
