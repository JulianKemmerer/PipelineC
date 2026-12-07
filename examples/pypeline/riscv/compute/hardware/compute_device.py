"""A population count beside the CPU.

Firmware stores an operand to the control registers and reads its count from
the status registers on the next instruction. The standalone compute test top
drives those same wires directly.
"""

from pypeline import *
from compute.compute_regs import compute_ctrl_regs_t, compute_status_regs_t


@hw_func
def popcount(operand: uint32_t) -> uint6_t:
    # Count into adjacent two-, four- and eight-bit lanes, then add the
    # four byte counts in two levels.
    pairs: uint32_t = (operand & 0x55555555) + ((operand >> 1) & 0x55555555)
    nibbles: uint32_t = (pairs & 0x33333333) + ((pairs >> 2) & 0x33333333)
    byte_counts: uint32_t = (nibbles & 0x0F0F0F0F) + ((nibbles >> 4) & 0x0F0F0F0F)
    counts = uint_to_array_le(byte_counts, 8)
    low: uint5_t = counts[0] + counts[1]
    high: uint5_t = counts[2] + counts[3]
    count: uint6_t = low + high
    return count


# From the memory map's control registers, and to its status registers.
control: Wire[compute_ctrl_regs_t]
status: Wire[compute_status_regs_t]


def add_to_mem_map(mm):
    """Add the compute control and status registers to the memory map mm."""
    mm.add(
        name="compute",
        ctrl_regs_t=compute_ctrl_regs_t,
        status_regs_t=compute_status_regs_t,
    )


@MAIN
def compute_main():
    status = compute_status_regs_t(popcount=popcount(operand=control.operand))
