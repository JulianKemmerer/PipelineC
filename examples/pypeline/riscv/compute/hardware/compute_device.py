"""Byte swap: a small computation the CPU reaches through registers.

Firmware stores an operand to the control registers and reads its byte-reversed value
from the status registers on the next instruction. compute/compute_tb.py tests the
device on its own, without a CPU.
"""

from pypeline import *

# This example's modules
from compute.compute_regs import compute_ctrl_regs_t, compute_status_regs_t


def add_to_mem_map(mm):
    """Add the compute control and status registers to the memory map mm."""
    mm.add(
        "compute",
        ctrl_regs_t=compute_ctrl_regs_t,
        status_regs_t=compute_status_regs_t,
    )


# From the memory map's control registers, and to its status registers.
control: Wire[compute_ctrl_regs_t]
status: Wire[compute_status_regs_t]


@MAIN
def compute_main():
    # Byte swapping is a wire permutation of the registered control value.
    status = compute_status_regs_t(bswap(control.operand))
