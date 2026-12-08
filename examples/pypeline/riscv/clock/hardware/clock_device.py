"""Cycle counter: the clock status register counts clock cycles since reset.

stream_soc's clock device is its PipelineC counterpart.
"""

from pypeline import *

# This example's modules
from clock.clock_regs import clock_status_regs_t


def add_to_mem_map(mm):
    """Add the clock status registers to the memory map mm."""
    mm.add("clock", status_regs_t=clock_status_regs_t)


# To the memory map's clock status registers.
status: Wire[clock_status_regs_t]


@MAIN(reset_registers="all")
def clock_main():
    cycles: Reg[uint32_t]
    status = clock_status_regs_t(cycles)
    cycles += 1
