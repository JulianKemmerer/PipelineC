"""Template for developing a device on its own, without a CPU or firmware.

Build this top with pypelinec. It plays the CPU by writing the compute control
wire and checking the population count on the device's status wire.
"""

import sys
from pathlib import Path

from pypeline import *

# Put the example root first so the device imports work from this test top.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compute.hardware.compute_device as compute
from compute.compute_regs import compute_ctrl_regs_t

# The inputs used by compute/software/compute.c and their Python reference counts.
OPERANDS = (0, 1, 0x80000000, 0x55555555, 0xF1230248, 0xFFFFFFFF)
EXPECTED = tuple(bin(operand).count("1") for operand in OPERANDS)

# The testbench's clock and primary reset.
rst: Input[uint1_t] = make_reset()
clk = make_clock(25.0, reset=rst)


@MAIN(clk, reset_registers="all")
def fake_cpu():
    index: Reg[uint3_t]
    operands: uint32_t[len(OPERANDS)] = OPERANDS
    expected: uint32_t[len(OPERANDS)] = EXPECTED
    compute.control = compute_ctrl_regs_t(operand=operands[index])
    sim_assert(compute.status.popcount == expected[index], "compute popcount mismatch")
    if index == len(OPERANDS) - 1:
        sim_finish()
    else:
        index += 1
