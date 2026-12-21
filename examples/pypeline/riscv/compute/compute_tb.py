"""Template for developing a device on its own, without a CPU or firmware.

Build this top with pypelinec. It plays the CPU by writing the compute control
wire and checking the byte-reversed value on the device's status wire.
"""

import sys
from pathlib import Path

from pypeline import *

# This example's modules, found by putting the example root first on the import path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compute.hardware.compute_device as compute
from compute.compute_regs import compute_ctrl_regs_t

# The inputs used by compute/software/compute.c and their Python reference values.
OPERANDS = (0, 1, 0x80000000, 0x55555555, 0xF1230248, 0xFFFFFFFF, 0x12345678)
EXPECTED = tuple(int.from_bytes(operand.to_bytes(4, "little"), "big") for operand in OPERANDS)

# The testbench's clock and primary reset.
rst: Input[uint1_t] = make_reset()
clk = make_clock(25.0, reset=rst)


@MAIN(clk, reset_registers="all")
def fake_cpu():
    # One operand per cycle, with its expected byte-reversed value.
    index: Reg[uint3_t]
    operands: uint32_t[len(OPERANDS)] = OPERANDS
    expected: uint32_t[len(OPERANDS)] = EXPECTED
    # Write the control register as the CPU's store would, and check the status.
    compute.control = compute_ctrl_regs_t(operands[index])
    sim_assert(compute.status.swapped == expected[index], "compute byte swap mismatch")
    # Finish after the last operand.
    if index == len(OPERANDS) - 1:
        sim_finish()
    else:
        index += 1
